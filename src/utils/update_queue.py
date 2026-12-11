"""
Двухполосная очередь апдейтов на SQLite (11.12.2026).

Зачем: тяжёлые апдейты (админка, покупки, apply, checknorm, вложения) не должны
блокировать лёгкие команды (/start, /help, меню, листалки). Поэтому:

  * fast  — сразу в handler, без БД;
  * slow  — INSERT в data/system/queue.db, дальше их по одному берут воркеры
            (round-robin по чатам, чтобы один флуд не заедал остальные).

Антифлуд стоит ДО очереди: in-memory token bucket на user_id.
Ответ «⏳ Не так быстро» — не чаще одного раза в 10 c на юзера.

Формат БД:
  updates(id, chat_id, user_id, lane, payload, status, created_at, error)
  status: pending → processing → done | error
"""

import asyncio
import datetime
import logging
import os
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple

from aiogram import BaseMiddleware
from aiogram.types import Update

from config import DATA_DIR
from utils.time_utils import now_msk

logger = logging.getLogger(__name__)

# путь можно подменить в тестах (monkeypatch update_queue.DB_PATH)
DB_PATH = os.path.join(DATA_DIR, 'system', 'queue.db')

WORKER_SLEEP = 0.2
MAINTENANCE_INTERVAL = 600          # 10 минут
DONE_TTL_SECONDS = 3600             # done старше 1 часа — удаляем
ERROR_TTL_SECONDS = 86400           # error старше суток — удаляем
TOO_FAST_TEXT = '⏳ Не так быстро'
TOO_FAST_COOLDOWN = 10.0

# --- лёгкие команды/кнопки (всё остальное = slow) ---
FAST_COMMANDS = {
    'start', 'help', 'about', 'aboutme', 'menu', 'hide',
    # русские алиасы из handlers/base_commands.py
    'старт', 'помощь', 'хелп', 'о_боте', 'инфо', 'обо_мне', 'я', 'меню',
    'скрыть', 'спрятать',
}
FAST_CALLBACKS = {'members_ignore', 'help_group_'}
FAST_CALLBACK_PREFIXES = ('members_ignore', 'help_group_')
FAST_CALLBACK_MARKERS = ('_page_',)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS updates(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER,
  user_id INTEGER,
  lane TEXT NOT NULL DEFAULT 'slow',
  payload TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  created_at TEXT,
  error TEXT
);
CREATE INDEX IF NOT EXISTS idx_updates_status_chat ON updates(status, chat_id, id);
"""

# пути, для которых схема уже создана (не гоняем DDL на каждый коннект)
_initialized = set()


# ============================================================
# SQLITE-ХЕЛПЕРЫ
# ============================================================

def _connect() -> sqlite3.Connection:
    path = DB_PATH
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA journal_mode=WAL")
        if path not in _initialized:
            conn.executescript(_SCHEMA)
            conn.commit()
            _initialized.add(path)
    except Exception:
        conn.close()
        raise
    return conn


def _is_locked(exc: Exception) -> bool:
    return isinstance(exc, sqlite3.OperationalError) and 'locked' in str(exc).lower()


def _sync_retry(func, *args, **kwargs):
    """Синхронный вызов с retry 3×0.1 c на 'database is locked'."""
    for attempt in range(3):
        try:
            return func(*args, **kwargs)
        except sqlite3.OperationalError as e:
            if not _is_locked(e) or attempt == 2:
                raise
            time.sleep(0.1)


async def _async_retry(func, *args, **kwargs):
    """То же самое, но не блокирует event loop (asyncio.sleep)."""
    for attempt in range(3):
        try:
            return func(*args, **kwargs)
        except sqlite3.OperationalError as e:
            if not _is_locked(e) or attempt == 2:
                raise
            await asyncio.sleep(0.1)


def init_db() -> None:
    """Идемпотентно создаёт файл/схему (удобно для тестов и диагностики)."""
    conn = _connect()
    conn.close()


def reset_processing() -> int:
    """processing → pending (апдейты, застрявшие при рестарте, не теряются)."""
    def _op() -> int:
        conn = _connect()
        try:
            with conn:
                cur = conn.execute("UPDATE updates SET status='pending' WHERE status='processing'")
                return cur.rowcount
        finally:
            conn.close()

    count = _sync_retry(_op)
    if count:
        logger.info(f"♻️ Очередь апдейтов: processing → pending ({count})")
    return count


# ============================================================
# КЛАССИФИКАЦИЯ
# ============================================================

_ATTACHMENT_FIELDS = (
    'photo', 'document', 'video', 'audio', 'voice', 'video_note',
    'sticker', 'animation', 'location', 'contact', 'poll', 'dice',
    'venue', 'invoice', 'successful_payment',
)


def _pick_message(event: Any):
    if event is None:
        return None
    for field in ('message', 'edited_message', 'channel_post'):
        msg = getattr(event, field, None)
        if msg is not None:
            return msg
    return None


def _has_attachment(msg: Any) -> bool:
    for field in _ATTACHMENT_FIELDS:
        if getattr(msg, field, None):
            return True
    return False


def _command_of(text: str) -> str:
    if not text or not text.startswith('/'):
        return ''
    first = text.split()[0][1:]
    return first.split('@')[0].strip().lower()


def classify(update: Any) -> str:
    """'fast' — можно обработать сразу; 'slow' — только через очередь."""
    try:
        msg = _pick_message(update)
        if msg is not None:
            if _has_attachment(msg):
                return 'slow'
            text = getattr(msg, 'text', None) or getattr(msg, 'caption', None) or ''
            if _command_of(text) in FAST_COMMANDS:
                return 'fast'
            return 'slow'

        callback = getattr(update, 'callback_query', None)
        if callback is not None:
            data = getattr(callback, 'data', None) or ''
            if data in FAST_CALLBACKS:
                return 'fast'
            if data.startswith(FAST_CALLBACK_PREFIXES):
                return 'fast'
            if any(marker in data for marker in FAST_CALLBACK_MARKERS):
                return 'fast'
            return 'slow'

        inline = getattr(update, 'inline_query', None)
        if inline is not None:
            return 'slow'
    except Exception as e:
        logger.debug(f"⚠️ classify: не смог разобрать апдейт ({type(e).__name__}: {e}) — slow")
    return 'slow'


def _extract_ids(update: Any) -> Tuple[int, Optional[int]]:
    try:
        msg = _pick_message(update)
        if msg is not None:
            chat = getattr(msg, 'chat', None)
            user = getattr(msg, 'from_user', None)
            return int(getattr(chat, 'id', 0) or 0), getattr(user, 'id', None)

        callback = getattr(update, 'callback_query', None)
        if callback is not None:
            cb_msg = getattr(callback, 'message', None)
            chat = getattr(cb_msg, 'chat', None) if cb_msg is not None else None
            user = getattr(callback, 'from_user', None)
            return int(getattr(chat, 'id', 0) or 0), getattr(user, 'id', None)
    except Exception as e:
        logger.debug(f"⚠️ update_queue: не смог достать chat_id/user_id ({e})")
    return 0, None


# ============================================================
# АНТИФЛУД (in-memory token bucket)
# ============================================================

class _TokenBucket:
    """Классический token bucket: capacity токенов на окно `window` секунд."""

    def __init__(self, capacity: int, window: float):
        self.capacity = float(capacity)
        self.window = float(window)
        self._rate = self.capacity / self.window
        self._state: Dict[int, list] = {}

    def allow(self, user_id: Optional[int]) -> bool:
        if user_id is None:
            return True
        now = time.monotonic()
        state = self._state.get(user_id)
        if state is None:
            state = [self.capacity, now]
            self._state[user_id] = state
        else:
            elapsed = max(0.0, now - state[1])
            state[0] = min(self.capacity, state[0] + elapsed * self._rate)
            state[1] = now
        if state[0] < 1.0:
            return False
        state[0] -= 1.0
        return True

    def prune(self, max_idle: float = 600.0) -> None:
        now = time.monotonic()
        for user_id in [u for u, st in self._state.items() if now - st[1] > max_idle]:
            self._state.pop(user_id, None)


_bucket_short = _TokenBucket(5, 2.0)     # 5 за 2 секунды
_bucket_long = _TokenBucket(20, 10.0)    # 20 за 10 секунд
_last_warn: Dict[int, float] = {}


def allow(user_id: Optional[int]) -> bool:
    """False — юзер флудит, апдейт дропаем (и, может быть, ругаемся)."""
    if len(_bucket_short._state) > 5000:
        _bucket_short.prune()
        _bucket_long.prune()
    if not _bucket_short.allow(user_id):
        return False
    return _bucket_long.allow(user_id)


def _should_warn(user_id: Optional[int]) -> bool:
    """Не чаще одного «Не так быстро» в 10 c на юзера."""
    if user_id is None:
        return False
    now = time.monotonic()
    last = _last_warn.get(user_id)
    if last is not None and now - last < TOO_FAST_COOLDOWN:
        return False
    _last_warn[user_id] = now
    if len(_last_warn) > 5000:
        cutoff = now - TOO_FAST_COOLDOWN
        for uid in [u for u, ts in _last_warn.items() if ts < cutoff]:
            _last_warn.pop(uid, None)
    return True


async def _notify_too_fast(update: Any) -> None:
    try:
        msg = _pick_message(update)
        if msg is not None:
            await msg.answer(TOO_FAST_TEXT)
            return
        callback = getattr(update, 'callback_query', None)
        if callback is not None:
            await callback.answer(TOO_FAST_TEXT, show_alert=False)
    except Exception as e:
        logger.debug(f"⚠️ update_queue: не смог ответить 'Не так быстро' ({e})")


# ============================================================
# ХРАНИЛИЩЕ
# ============================================================

def _insert_update(chat_id: int, user_id: Optional[int], lane: str,
                   payload: str, status: str = 'pending') -> int:
    created_at = now_msk().isoformat(timespec='seconds')
    conn = _connect()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO updates(chat_id, user_id, lane, payload, status, created_at) "
                "VALUES(?,?,?,?,?,?)",
                (int(chat_id or 0), user_id, lane, payload, status, created_at),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def save_update(update: Any) -> int:
    """Кладёт апдейт в slow-полосу. Возвращает id строки."""
    chat_id, user_id = _extract_ids(update)
    lane = classify(update)
    payload = update.model_dump_json()
    return _sync_retry(_insert_update, chat_id, user_id, lane, payload)


def _set_status(update_id: int, status: str, error: Optional[str] = None) -> None:
    conn = _connect()
    try:
        with conn:
            conn.execute(
                "UPDATE updates SET status=?, error=? WHERE id=?",
                (status, error, int(update_id)),
            )
    finally:
        conn.close()


def _take_next_update() -> Optional[Tuple[int, str, int]]:
    """Round-robin по чатам: сначала самый старый pending из «первого» чата."""
    conn = _connect()
    try:
        with conn:
            row = conn.execute(
                "SELECT chat_id FROM updates WHERE status='pending' "
                "GROUP BY chat_id ORDER BY MIN(id) LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            chat_id = row['chat_id']
            task = conn.execute(
                "UPDATE updates SET status='processing' "
                "WHERE id=(SELECT id FROM updates WHERE status='pending' AND chat_id=? "
                "ORDER BY id LIMIT 1) "
                "RETURNING id, payload, chat_id",
                (chat_id,),
            ).fetchone()
            if task is None:
                return None
            return int(task['id']), task['payload'], int(task['chat_id'] or 0)
    finally:
        conn.close()


def pending_count() -> int:
    def _op() -> int:
        conn = _connect()
        try:
            return int(conn.execute("SELECT COUNT(*) FROM updates WHERE status='pending'").fetchone()[0])
        finally:
            conn.close()

    return _sync_retry(_op)


# ============================================================
# MIDDLEWARE
# ============================================================

class QueueMiddleware(BaseMiddleware):
    """slow → в SQLite и return; fast → сразу handler; флуд → дроп."""

    async def __call__(self, handler, event, data):
        if data.get('from_queue'):
            return await handler(event, data)

        user_id = _extract_ids(event)[1]

        if not allow(user_id):
            if _should_warn(user_id):
                await _notify_too_fast(event)
            logger.debug(f"⏳ Антифлуд: апдейт юзера {user_id} дропнут")
            return None

        if classify(event) == 'fast':
            return await handler(event, data)

        try:
            await _async_retry(_insert_update, *_extract_ids(event),
                               classify(event), event.model_dump_json())
        except Exception as e:
            # БД недоступна — не теряем апдейт, обрабатываем как раньше
            logger.exception(f"❌ Очередь апдейтов: не смог записать апдейт ({e}) — обрабатываю напрямую")
            return await handler(event, data)
        return None


# ============================================================
# WORKERS
# ============================================================

async def worker_loop(dp, bot, worker_id: int = 0) -> None:
    logger.info(f"🧵 Update worker #{worker_id} запущен")
    while True:
        try:
            row = await _async_retry(_take_next_update)
            if row is None:
                await asyncio.sleep(WORKER_SLEEP)
                continue

            update_id, payload, chat_id = row
            try:
                update = Update.model_validate_json(payload)
            except Exception as e:
                logger.exception(f"❌ Апдейт #{update_id} (чат {chat_id}): битый payload")
                await _async_retry(_set_status, update_id, 'error', f"{type(e).__name__}: {e}")
                continue

            try:
                await dp.feed_update(bot, update, from_queue=True)
            except asyncio.CancelledError:
                await _async_retry(_set_status, update_id, 'error', 'cancelled')
                raise
            except Exception as e:
                logger.exception(f"❌ Апдейт #{update_id} (чат {chat_id}) упал")
                await _async_retry(_set_status, update_id, 'error', f"{type(e).__name__}: {e}")
                continue

            await _async_retry(_set_status, update_id, 'done')
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.exception(f"❌ Update worker #{worker_id}: {e}")
            await asyncio.sleep(1.0)


def _cleanup_old() -> Tuple[int, int]:
    now = now_msk()
    done_before = (now - datetime.timedelta(seconds=DONE_TTL_SECONDS)).isoformat(timespec='seconds')
    error_before = (now - datetime.timedelta(seconds=ERROR_TTL_SECONDS)).isoformat(timespec='seconds')
    conn = _connect()
    try:
        with conn:
            done = conn.execute(
                "DELETE FROM updates WHERE status='done' AND created_at < ?", (done_before,)
            ).rowcount
            errors = conn.execute(
                "DELETE FROM updates WHERE status='error' AND created_at < ?", (error_before,)
            ).rowcount
            return int(done), int(errors)
    finally:
        conn.close()


async def maintenance_loop() -> None:
    logger.info("🧹 Update maintenance запущен (каждые 10 мин)")
    while True:
        try:
            await _async_retry(_cleanup_old)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"❌ Update maintenance: {e}")
        await asyncio.sleep(MAINTENANCE_INTERVAL)


_worker_tasks: List[asyncio.Task] = []
_worker_bot = None


def start_workers(dp, bot, n: int = 2) -> List[asyncio.Task]:
    """
    reset processing + N воркеров + maintenance. Возвращает список задач.

    Идемпотентно: повторный вызов с тем же bot ничего не плодит (важно для
    run_bot(), который перезапускает on_startup() при смене прокси).
    Если bot пересоздан — старые задачи отменяются, воркеры стартуют заново.
    """
    global _worker_bot
    alive = [task for task in _worker_tasks if not task.done()]
    if alive and _worker_bot is bot:
        return alive
    for task in alive:
        task.cancel()

    try:
        reset_processing()
    except Exception as e:
        logger.error(f"❌ Очередь апдейтов: reset_processing не удался: {e}")

    tasks: List[asyncio.Task] = []
    for i in range(1, max(1, int(n)) + 1):
        tasks.append(asyncio.create_task(worker_loop(dp, bot, i), name=f"update_queue_worker_{i}"))
    tasks.append(asyncio.create_task(maintenance_loop(), name="update_queue_maintenance"))
    _worker_tasks[:] = tasks
    _worker_bot = bot
    logger.info(f"🧵 Очередь апдейтов запущена: воркеров {n} + maintenance")
    return tasks
