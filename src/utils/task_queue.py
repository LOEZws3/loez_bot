"""
Очередь фоновых задач (З3, 06.12.2026).

Файл: data/system/task_queue.json
Всё считается ПОСЛЕДОВАТЕЛЬНО одним worker'ом (никаких параллельных циклов).

Формат:
{
  "seq": 12,
  "dropped": 0,
  "items": [
    {"id": 1, "type": "stats_collector", "payload": {},
     "schedule": {"interval": 60}, "next_run_at": "ISO",
     "created_at": "ISO", "attempts": 0}
  ]
}

schedule:
  {"interval": 60}                          — каждые N секунд
  {"daily": "04:00"}                        — каждый день в HH:MM (МСК)
  {"weekly": {"day": 5, "time": "21:00"}}   — день недели (Пн=0)
"""

import asyncio
import datetime
import logging
import threading
from typing import Dict, Any, Optional

from config import DATA_DIR
from utils import parsers
from utils.time_utils import MSK, now_msk

logger = logging.getLogger(__name__)

QUEUE_FILE = DATA_DIR + "/system/task_queue.json"
FAILED_FILE = DATA_DIR + "/system/task_queue_failed.json"

MAX_TASKS = 1000
MAX_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 60

_lock = threading.RLock()
_specs = {}       # type -> schedule (регистрируется при bootstrap)
_handlers = {}    # type -> async callable(payload, ctx)


# ============================================================
# ХРАНИЛИЩЕ
# ============================================================

def _load() -> dict:
    data = parsers.load_json(QUEUE_FILE, default={"seq": 0, "dropped": 0, "items": []})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("seq", 0)
    data.setdefault("dropped", 0)
    items = data.get("items")
    if not isinstance(items, list):
        data["items"] = []
    return data


def _save(data: dict) -> bool:
    # 🆕 retry-делей 0.1 c вместо 1 c (конкуренция за файл)
    return parsers.save_json(QUEUE_FILE, data, retry_delay=0.1)


def size() -> int:
    return len(_load()["items"])


def summary() -> dict:
    data = _load()
    by_type = {}
    for task in data["items"]:
        by_type[task.get("type")] = by_type.get(task.get("type"), 0) + 1
    return {"size": len(data["items"]), "dropped": data.get("dropped", 0), "by_type": by_type}


def list_tasks(limit: int = 100) -> list:
    items = _load()["items"]
    return sorted(items, key=lambda t: t.get("next_run_at") or "")[:limit]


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
    """Добавляет задачу. При переполнении выкидывает самые старые."""
    with _lock:
        data = _load()
        if schedule:
            # 🆕 анти-дубль: одна периодическая задача на тип
            for existing in data["items"]:
                if existing.get("type") == task_type:
                    logger.debug(f"queue: '{task_type}' уже в очереди — пропуск дубля")
                    return existing
        data["seq"] = int(data.get("seq", 0)) + 1
        task = {
            "id": data["seq"],
            "type": task_type,
            "payload": payload or {},
            "schedule": schedule,
            "next_run_at": next_run_at or compute_next(schedule) or now_msk().isoformat(timespec="seconds"),
            "created_at": now_msk().isoformat(timespec="seconds"),
            "attempts": int(attempts),
        }
        data["items"].append(task)

        if len(data["items"]) > MAX_TASKS:
            overflow = len(data["items"]) - MAX_TASKS
            # самые старые = минимальный next_run_at/id
            data["items"].sort(key=lambda t: (t.get("next_run_at") or "", t.get("id", 0)))
            data["items"] = data["items"][overflow:]
            data["dropped"] = int(data.get("dropped", 0)) + overflow
            logger.warning(f"⚠️ Очередь переполнена: выкинуто {overflow} старейших задач")

        _save(data)
        return task


def _take_due() -> Optional[dict]:
    """Забирает самую раннюю готовую задачу (удаляет из очереди)."""
    with _lock:
        data = _load()
        items = data["items"]
        if not items:
            return None
        now = now_msk().isoformat(timespec="seconds")
        due = [t for t in items if (t.get("next_run_at") or "") <= now]
        if not due:
            return None
        task = min(due, key=lambda t: (t.get("next_run_at") or "", t.get("id", 0)))
        data["items"] = [t for t in items if t.get("id") != task.get("id")]
        _save(data)
        return task


def next_wait_seconds(cap: float = 30.0) -> float:
    items = _load()["items"]
    if not items:
        return cap
    earliest = min(t.get("next_run_at") or "" for t in items)
    try:
        dt = datetime.datetime.fromisoformat(earliest)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=MSK)
        wait = (dt - now_msk()).total_seconds()
    except (ValueError, TypeError):
        return cap
    return max(0.5, min(cap, wait))


def _fail(task: dict, error: str):
    data = parsers.load_json(FAILED_FILE, default={"items": []})
    if not isinstance(data, dict):
        data = {"items": []}
    data.setdefault("items", [])
    task = dict(task)
    task["error"] = error
    task["failed_at"] = now_msk().isoformat(timespec="seconds")
    data["items"].append(task)
    data["items"] = data["items"][-200:]
    parsers.save_json(FAILED_FILE, data)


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
    added = []

    # 🆕 чистим дубли, накопленные старым багом (оставляем самый ранний next_run_at)
    with _lock:
        data = _load()
        seen = {}
        cleaned = []
        for task in data["items"]:
            ttype = task.get("type")
            if ttype in seen and task.get("schedule"):
                prev = seen[ttype]
                if (task.get("next_run_at") or "") < (prev.get("next_run_at") or ""):
                    cleaned = [t for t in cleaned if t.get("id") != prev.get("id")]
                    cleaned.append(task)
                    seen[ttype] = task
                logger.warning(f"⚠️ Очередь: удалён дубль '{ttype}'")
                continue
            seen[ttype] = task
            cleaned.append(task)
        if len(cleaned) != len(data["items"]):
            data["items"] = cleaned
            _save(data)

    # 🆕 08.12.2026: чистим задачи от старых версий (типов, которых больше нет)
    with _lock:
        data = _load()
        known = set(_handlers.keys()) | set(_specs.keys())
        pruned = [t for t in data["items"] if t.get("type") in known]
        if len(pruned) != len(data["items"]):
            removed = len(data["items"]) - len(pruned)
            data["items"] = pruned
            _save(data)
            logger.debug(f"🧹 Очередь: удалено задач неизвестных типов: {removed}")

    existing = {t.get("type") for t in _load()["items"]}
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
            task = _take_due()
            if task is None:
                await asyncio.sleep(next_wait_seconds())
                continue

            task_type = task.get("type")
            handler = _handlers.get(task_type)
            if handler is None:
                # 🆕 08.12.2026: старый мусор в очереди (например bot_control) просто выкидываем
                logger.debug(f"🧹 Очередь: нет обработчика для '{task_type}' — задача удалена")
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
                    logger.error(f"💀 Задача [{task_type}] отправлена в failed после {attempts} попыток")
                    # после исчерпания попыток периодическую цепочку НЕ плодим
                else:
                    # одна задача: retry с сохранением schedule (после успеха она сама перепланируется)
                    await asyncio.sleep(0.1)  # 🆕 дать ОС отпустить файловые дескрипторы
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
    # 🆕 08.12.2026: отдельный лёгкий watcher команд WebApp (не в общей очереди)
    try:
        from utils.bot_command_watcher import start_watcher
        start_watcher(bot)
    except Exception as e:
        logger.error(f"❌ Не удалось запустить watcher команд: {e}")
    return asyncio.create_task(process_loop({"bot": bot}), name="task_queue_worker")
