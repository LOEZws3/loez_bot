"""
Очередь фоновых задач на SQLite (11.12.2026, перенос с task_queue.json).

Файл: data/system/tasks.db
Всё считается ПОСЛЕДОВАТЕЛЬНО одним worker'ом (никаких параллельных циклов).

Таблицы:
  tasks(id, type UNIQUE, payload, schedule, next_run_at, attempts, created_at)
  tasks_failed(id, type, payload, error, ts)
  meta(key, value)          — например dropped (счётчик выкинутых задач)

schedule:
  {"interval": 60}                          — каждые N секунд
  {"daily": "04:00"}                        — каждый день в HH:MM (МСК)
  {"weekly": {"day": 5, "time": "21:00"}}   — день недели (Пн=0)

Старый data/system/task_queue.json НЕ читаем и НЕ удаляем (пусть лежит).
"""

import asyncio
import datetime
import json
import logging
import os
import sqlite3
import threading
import time
from typing import Dict, Any, Optional, List

from config import DATA_DIR
from utils.time_utils import MSK, now_msk

logger = logging.getLogger(__name__)

# путь можно подменить в тестах (monkeypatch task_queue.DB_PATH)
DB_PATH = os.path.join(DATA_DIR, 'system', 'tasks.db')

MAX_TASKS = 1000
MAX_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 60
MAX_FAILED_ROWS = 200

_lock = threading.RLock()
_specs = {}       # type -> schedule (регистрируется при bootstrap)
_handlers = {}    # type -> async callable(payload, ctx)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  type TEXT UNIQUE NOT NULL,
  payload TEXT,
  schedule TEXT,
  next_run_at TEXT,
  attempts INTEGER DEFAULT 0,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS tasks_failed(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  type TEXT,
  payload TEXT,
  error TEXT,
  ts TEXT
);
CREATE TABLE IF NOT EXISTS meta(
  key TEXT PRIMARY KEY,
  value TEXT
);
"""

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


def _retry(func, *args, **kwargs):
    for attempt in range(3):
        try:
            return func(*args, **kwargs)
        except sqlite3.OperationalError as e:
            if not _is_locked(e) or attempt == 2:
                raise
            time.sleep(0.1)


async def _aretry(func, *args, **kwargs):
    for attempt in range(3):
        try:
            return func(*args, **kwargs)
        except sqlite3.OperationalError as e:
            if not _is_locked(e) or attempt == 2:
                raise
            await asyncio.sleep(0.1)


def _meta_get(conn, key: str, default: str = "0") -> str:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row['value'] if row is not None else default


def _meta_set(conn, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def _decode_task(row) -> dict:
    task = {
        "id": int(row['id']),
        "type": row['type'],
        "payload": {},
        "schedule": None,
        "next_run_at": row['next_run_at'],
        "created_at": row['created_at'],
        "attempts": int(row['attempts'] or 0),
    }
    raw_payload = row['payload']
    try:
        payload = json.loads(raw_payload) if raw_payload else {}
    except (ValueError, TypeError):
        payload = {}
        task["bad_payload"] = True
    if not isinstance(payload, dict):
        payload = {}
        task["bad_payload"] = True
    task["payload"] = payload

    raw_schedule = row['schedule']
    if raw_schedule:
        try:
            schedule = json.loads(raw_schedule)
            task["schedule"] = schedule if isinstance(schedule, dict) else None
        except (ValueError, TypeError):
            task["schedule"] = None
    return task


def _enqueue_rows(conn, items: List[dict]) -> None:
    for task in items:
        conn.execute(
            "INSERT INTO tasks(type, payload, schedule, next_run_at, attempts, created_at) "
            "VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(type) DO UPDATE SET payload=excluded.payload, "
            "schedule=excluded.schedule, next_run_at=excluded.next_run_at, "
            "attempts=excluded.attempts",
            (
                task["type"],
                json.dumps(task["payload"], ensure_ascii=False, default=str),
                json.dumps(task["schedule"], ensure_ascii=False) if task.get("schedule") else None,
                task["next_run_at"],
                int(task.get("attempts", 0)),
                task["created_at"],
            ),
        )


# ============================================================
# ПУБЛИЧНОЕ ХРАНИЛИЩЕ
# ============================================================

def size() -> int:
    def _op() -> int:
        conn = _connect()
        try:
            return int(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])
        finally:
            conn.close()

    return _retry(_op)


def summary() -> dict:
    def _op() -> dict:
        conn = _connect()
        try:
            by_type = {}
            for row in conn.execute("SELECT type, COUNT(*) AS c FROM tasks GROUP BY type"):
                by_type[row['type']] = int(row['c'])
            total = sum(by_type.values())
            dropped = int(_meta_get(conn, "dropped", "0") or 0)
            return {"size": total, "dropped": dropped, "by_type": by_type}
        finally:
            conn.close()

    return _retry(_op)


def list_tasks(limit: int = 100) -> list:
    def _op() -> list:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT * FROM tasks ORDER BY next_run_at, id LIMIT ?", (int(limit),)
            ).fetchall()
            return [_decode_task(row) for row in rows]
        finally:
            conn.close()

    return _retry(_op)


def compute_next(schedule: Optional[dict], base: Optional[datetime.datetime] = None) -> Optional[str]:
    if not schedule:
        return None
    base = base or now_msk()

    if "interval" in schedule:
        try:
            interval = int(schedule["interval"])
        except (ValueError, TypeError):
            return None
        if interval <= 0:
            logger.warning(f"⚠️ Некорректный interval={interval}, задача не будет повторяться")
            return None
        return (base + datetime.timedelta(seconds=interval)).isoformat(timespec="seconds")

    if "daily" in schedule:
        hh, mm = [int(x) for x in str(schedule["daily"]).split(":")]
        target = base.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if target <= base:
            target += datetime.timedelta(days=1)
        return target.isoformat(timespec="seconds")

    if "weekly" in schedule:
        spec = schedule["weekly"]
        day = int(spec.get("day", 5))
        hh, mm = [int(x) for x in str(spec.get("time", "21:00")).split(":")]
        target = base.replace(hour=hh, minute=mm, second=0, microsecond=0)
        delta_days = (day - base.weekday()) % 7
        target += datetime.timedelta(days=delta_days)
        if target <= base:
            target += datetime.timedelta(days=7)
        return target.isoformat(timespec="seconds")

    return None


def enqueue(task_type: str, payload: Optional[dict] = None, schedule: Optional[dict] = None,
            next_run_at: Optional[str] = None, attempts: int = 0) -> dict:
    """Добавляет задачу. При переполнении выкидывает старейшие (по next_run_at)."""
    with _lock:
        created_at = now_msk().isoformat(timespec="seconds")
        task = {
            "id": 0,
            "type": task_type,
            "payload": payload or {},
            "schedule": schedule,
            "next_run_at": next_run_at or compute_next(schedule) or created_at,
            "created_at": created_at,
            "attempts": int(attempts),
        }

        def _op() -> dict:
            conn = _connect()
            try:
                with conn:
                    if schedule:
                        existing = conn.execute(
                            "SELECT * FROM tasks WHERE type=?", (task_type,)
                        ).fetchone()
                        if existing is not None:
                            logger.debug(f"queue: '{task_type}' уже в очереди — пропуск дубля")
                            return _decode_task(existing)

                    _enqueue_rows(conn, [task])
                    row = conn.execute(
                        "SELECT * FROM tasks WHERE type=?", (task_type,)
                    ).fetchone()
                    result = _decode_task(row) if row is not None else dict(task)

                    total = int(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])
                    if total > MAX_TASKS:
                        overflow = total - MAX_TASKS
                        conn.execute(
                            "DELETE FROM tasks WHERE id IN "
                            "(SELECT id FROM tasks ORDER BY next_run_at, id LIMIT ?)",
                            (overflow,),
                        )
                        dropped = int(_meta_get(conn, "dropped", "0") or 0) + overflow
                        _meta_set(conn, "dropped", str(dropped))
                        logger.warning(
                            f"⚠️ Очередь переполнена: выкинуто {overflow} старейших задач"
                        )
                    return result
            finally:
                conn.close()

        return _retry(_op)


def _take_due() -> Optional[dict]:
    """Атомарно забирает самую раннюю готовую задачу (DELETE ... RETURNING)."""
    now = now_msk().isoformat(timespec="seconds")

    def _op() -> Optional[dict]:
        conn = _connect()
        try:
            with conn:
                row = conn.execute(
                    "DELETE FROM tasks WHERE id=("
                    "SELECT id FROM tasks WHERE next_run_at<=? "
                    "ORDER BY next_run_at, id LIMIT 1"
                    ") RETURNING *",
                    (now,),
                ).fetchone()
                return _decode_task(row) if row is not None else None
        finally:
            conn.close()

    return _retry(_op)


def next_wait_seconds(cap: float = 30.0) -> float:
    def _op():
        conn = _connect()
        try:
            row = conn.execute("SELECT MIN(next_run_at) AS earliest FROM tasks").fetchone()
            return row['earliest'] if row is not None else None
        finally:
            conn.close()

    earliest = _retry(_op)
    if not earliest:
        return cap
    try:
        dt = datetime.datetime.fromisoformat(earliest)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=MSK)
        wait = (dt - now_msk()).total_seconds()
    except (ValueError, TypeError):
        return cap
    return max(0.5, min(cap, wait))


def _fail(task: dict, error: str) -> None:
    def _op() -> None:
        conn = _connect()
        try:
            with conn:
                conn.execute(
                    "INSERT INTO tasks_failed(type, payload, error, ts) VALUES(?,?,?,?)",
                    (
                        task.get("type"),
                        json.dumps(task.get("payload") or {}, ensure_ascii=False, default=str),
                        error,
                        now_msk().isoformat(timespec="seconds"),
                    ),
                )
                conn.execute(
                    "DELETE FROM tasks_failed WHERE id NOT IN "
                    "(SELECT id FROM tasks_failed ORDER BY id DESC LIMIT ?)",
                    (MAX_FAILED_ROWS,),
                )
        finally:
            conn.close()

    _retry(_op)


# ============================================================
# РЕГИСТРАЦИЯ И WORKER
# ============================================================

def register(task_type: str, handler, schedule: Optional[dict] = None):
    _handlers[task_type] = handler
    if schedule:
        _specs[task_type] = schedule


def bootstrap(bot=None):
    """
    Идемпотентно ставит периодические задачи (по одной на type).
    Возвращает список добавленных типов.
    """
    # чистим задачи от старых версий (типов, которых больше нет)
    with _lock:
        known = set(_handlers.keys()) | set(_specs.keys())

        def _prune() -> int:
            conn = _connect()
            try:
                with conn:
                    if known:
                        placeholders = ",".join("?" for _ in known)
                        cur = conn.execute(
                            f"DELETE FROM tasks WHERE type NOT IN ({placeholders})",
                            tuple(known),
                        )
                    else:
                        cur = conn.execute("DELETE FROM tasks")
                    return int(cur.rowcount or 0)
            finally:
                conn.close()

        removed = _retry(_prune)
        if removed:
            logger.debug(f"🧹 Очередь: удалено задач неизвестных типов: {removed}")

    existing = {task.get("type") for task in list_tasks(limit=MAX_TASKS)}
    added = []
    for task_type, schedule in _specs.items():
        if task_type in existing:
            continue
        enqueue(task_type, schedule=schedule)
        added.append(task_type)
    logger.info(f"🧩 Очередь: добавлено периодических задач {len(added)}: {added}")
    return added


async def process_loop(ctx: Optional[dict] = None, stop_event: Optional[asyncio.Event] = None):
    """Единственный worker: строго по одной задаче."""
    ctx = ctx or {}
    logger.info("🧵 Worker очереди запущен")
    while True:
        if stop_event is not None and stop_event.is_set():
            logger.info("🧵 Worker очереди остановлен")
            return
        try:
            task = await _aretry(_take_due)
            if task is None:
                await asyncio.sleep(next_wait_seconds())
                continue

            task_type = task.get("type")
            handler = _handlers.get(task_type)
            if handler is None:
                # задачи неизвестных типов уже удалены при DELETE ... RETURNING
                logger.debug(f"🧹 Очередь: нет обработчика для '{task_type}' — задача удалена")
                continue
            if task.get("bad_payload"):
                logger.debug(f"🧹 Очередь: битый payload у '{task_type}' — задача удалена")
                continue

            logger.debug(f"⚙️ Задача #{task.get('id')} [{task_type}]")
            try:
                await handler(task.get("payload") or {}, ctx)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                attempts = int(task.get("attempts", 0)) + 1
                logger.error(f"❌ Задача [{task_type}] упала ({attempts}/{MAX_ATTEMPTS}): {e}")
                if attempts >= MAX_ATTEMPTS:
                    _fail(task, str(e))
                    logger.warning(f"💀 Задача [{task_type}] отправлена в failed после {attempts} попыток")
                    # после исчерпания попыток периодическую цепочку НЕ плодим
                else:
                    # одна задача: retry с сохранением schedule (после успеха она сама перепланируется)
                    await asyncio.sleep(0.1)
                    retry_at = (now_msk() + datetime.timedelta(seconds=RETRY_DELAY_SECONDS)).isoformat(timespec="seconds")
                    enqueue(task_type, task.get("payload"), task.get("schedule"),
                            next_run_at=retry_at, attempts=attempts)
                continue

            if task.get("schedule"):
                enqueue(task_type, task.get("payload"), task.get("schedule"))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"❌ Очередь: критическая ошибка worker'а: {e}")
            await asyncio.sleep(5)


def start_worker(bot=None) -> asyncio.Task:
    bootstrap(bot)
    # отдельный лёгкий watcher команд WebApp (не в общей очереди)
    try:
        from utils.bot_command_watcher import start_watcher
        start_watcher(bot)
    except Exception as e:
        logger.error(f"❌ Не удалось запустить watcher команд: {e}")
    return asyncio.create_task(process_loop({"bot": bot}), name="task_queue_worker")
