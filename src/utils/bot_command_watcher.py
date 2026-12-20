"""
Исполнитель команд диагностики из WebApp (багфикс 08.12.2026).

Почему отдельно от очереди: общий worker последовательный, и лёгкая команда
могла ждать часовой self-check. Здесь свой asyncio-таск с интервалом 2 с.

Протокол:
  data/system/bot_command.json         {id, action, requested_by, ts}
  data/system/bot_command_result.json  {id, action, status, message, report, ts}
"""

import asyncio
import json
import logging
import os
import subprocess
import sys
import time
import uuid

from config import DATA_DIR, GENERAL_CHAT_ID
from utils import parsers
from utils.time_utils import now_msk, parse_msk

logger = logging.getLogger(__name__)

COMMAND_FILE = os.path.join(DATA_DIR, "system", "bot_command.json")
RESULT_FILE = os.path.join(DATA_DIR, "system", "bot_command_result.json")

POLL_INTERVAL = 2
MIN_FREE_BYTES = 500 * 1024 * 1024  # 500 МБ перед перезапуском
STALE_SECONDS = 120
ACTIONS = ("backup", "clear_cache", "fix_integrity", "selfcheck", "restart_bot", "shutdown")


def submit(action: str, requested_by=None) -> dict:
    """Кладёт команду в файл. Возвращает {id, action, status}."""
    action = (action or "").strip().lower()
    if action not in ACTIONS:
        raise ValueError(f"Неизвестное действие: {action}")

    command = {
        "id": uuid.uuid4().hex[:12],
        "action": action,
        "requested_by": requested_by,
        "ts": now_msk().isoformat(timespec="seconds"),
    }
    if not parsers.save_json(COMMAND_FILE, command):
        raise RuntimeError("Не удалось записать bot_command.json")
    return {"id": command["id"], "action": action, "status": "queued"}


def get_result(action_id: str):
    data = parsers.load_json(RESULT_FILE, default=None)
    if not isinstance(data, dict):
        return None
    if str(data.get("id")) != str(action_id):
        return None
    return data


def _write_result(action_id: str, action: str, status: str, message: str = "", report: str = ""):
    payload = {
        "id": action_id,
        "action": action,
        "status": status,
        "message": message[:1500],
        "report": report[:3000],
        "ts": now_msk().isoformat(timespec="seconds"),
    }
    parsers.save_json(RESULT_FILE, payload)
    return payload


_last_cleanup_reason = None


def _read_command():
    """Читает команду БЕЗ .bak-фолбэка: мусорный файл сразу вычищаем (без спама в WARNING)."""
    global _last_cleanup_reason
    if not os.path.exists(COMMAND_FILE):
        return None

    try:
        with open(COMMAND_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        _clear_command()
        if _last_cleanup_reason != "broken":
            logger.debug(f"⌨️ bot_command.json битый — удалил ({type(e).__name__})")
            _last_cleanup_reason = "broken"
        return None

    if not isinstance(data, dict):
        _clear_command()
        if _last_cleanup_reason != "not_dict":
            logger.debug("⌨️ bot_command.json — не словарь, удалил")
            _last_cleanup_reason = "not_dict"
        return None

    action_id = data.get("id")
    action = (data.get("action") or "").strip().lower()
    if not action_id:
        _clear_command()
        if _last_cleanup_reason != "no_id":
            logger.debug("⌨️ bot_command.json без id — удалил (старый мусор)")
            _last_cleanup_reason = "no_id"
        return None
    if action not in ACTIONS:
        _clear_command()
        if _last_cleanup_reason != "bad_action":
            logger.debug(f"⌨️ bot_command.json: неизвестное действие '{action}' — удалил")
            _last_cleanup_reason = "bad_action"
        return None
    try:
        ts = parse_msk(data.get("ts"))
        if ts and (now_msk() - ts).total_seconds() > STALE_SECONDS:
            logger.warning("⚠️ bot_command просрочен — игнорирую")
            return None
    except Exception:
        pass
    return data


def _clear_command():
    try:
        if os.path.exists(COMMAND_FILE):
            os.remove(COMMAND_FILE)
    except OSError as e:
        logger.warning(f"⚠️ Не удалил bot_command.json: {e}")


def _free_space_bytes():
    """Свободно на системном диске (C: на Windows). None — не удалось узнать."""
    try:
        import psutil
        path = 'C:\\' if os.name == 'nt' else '/'
        return int(psutil.disk_usage(path).free)
    except Exception as e:
        logger.warning(f"⚠️ Не удалось проверить свободное место: {type(e).__name__}: {e}")
        return None


def _disk_warning() -> str:
    free = _free_space_bytes()
    if free is None:
        return ''
    if free < MIN_FREE_BYTES:
        logger.warning(f"⚠️ Мало места на диске: {free / 1024 / 1024:.0f} МБ (< 500 МБ)")
        return '⚠️ Мало места на диске, перезапуск может не сработать'
    logger.info(f"💾 Свободно на диске: {free / 1024 / 1024:.0f} МБ")
    return ''


def _spawn_new_process() -> None:
    """Новый процесс без os.execl (на Windows execl падает с OSError 12)."""
    argv = [sys.executable, *sys.argv]
    kwargs = {'cwd': os.getcwd(), 'close_fds': False}
    if os.name == 'nt':
        flags = 0
        flags |= getattr(subprocess, 'CREATE_NEW_CONSOLE', 0)
        flags |= getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
        kwargs['creationflags'] = flags
    logger.info(f"🚀 Запуск нового процесса: {argv}")
    subprocess.Popen(argv, **kwargs)


def _fix_integrity() -> int:
    users = parsers.load_users(GENERAL_CHAT_ID)
    roles = parsers.load_roles_status(GENERAL_CHAT_ID)
    user_ids = {str(k) for k in users.keys()}
    fixed = 0
    for role_key, info in roles.items():
        if not isinstance(info, dict):
            continue
        owner_id = info.get("owner_id")
        if owner_id and str(owner_id) not in user_ids:
            info["status"] = "свободна"
            info["owner_id"] = None
            info["username"] = None
            fixed += 1
            logger.info(f"🛠️ Роль '{role_key}' освобождена (юзер {owner_id} не найден)")
    if fixed:
        parsers.save_roles_status(roles, GENERAL_CHAT_ID)
    return fixed


async def _execute(command: dict, bot=None):
    action_id = command["id"]
    action = command["action"]

    if action == "backup":
        from utils.backup_utils import create_backup
        path = create_backup()
        return _write_result(action_id, action, "ok", f"Бэкап создан: {os.path.basename(str(path))}")

    if action == "clear_cache":
        from utils.counters import clear_counters_cache
        parsers.clear_cache(None)
        clear_counters_cache(None)
        return _write_result(action_id, action, "ok", "Кэш сброшен")

    if action == "fix_integrity":
        fixed = _fix_integrity()
        return _write_result(action_id, action, "ok", f"Исправлено связей: {fixed}")

    if action == "selfcheck":
        from utils.self_check_utils import format_report, run_self_check
        result = await run_self_check()
        report = format_report(result)
        critical = len(result.get("critical") or [])
        warnings = len(result.get("warning") or [])
        return _write_result(
            action_id, action, "ok",
            f"Self-check: критично {critical}, предупреждений {warnings}", report,
        )

    if action in ("restart_bot", "shutdown"):
        # сначала результат (WebApp должен успеть увидеть), потом действие
        disk_warning = _disk_warning() if action == "restart_bot" else ''
        message = "Перезапуск бота..." if action == "restart_bot" else "Остановка бота..."
        if disk_warning:
            message = f"{message} {disk_warning}"
        payload = _write_result(action_id, action, "ok", message)

        if action == "restart_bot":
            logger.warning("🔄 WebApp: перезапуск бота (subprocess)")
            # мягко закрываем polling, чтобы не было 409 Conflict у нового процесса
            if bot is not None:
                try:
                    await bot.session.close()
                    logger.info("🛑 Сессия старого бота закрыта")
                except Exception as e:
                    logger.warning(f"⚠️ Не удалось закрыть сессию: {e}")
            await asyncio.sleep(0.5)
            try:
                _spawn_new_process()
            except Exception as e:
                logger.exception(f"❌ Не удалось запустить новый процесс: {e}")
                _write_result(action_id, action, "error", f"Запуск не удался: {type(e).__name__}: {e}")
                return _write_result(action_id, action, "error", str(e))
            await asyncio.sleep(0.5)
            os._exit(0)

        logger.warning("🛑 WebApp: остановка бота")
        if bot is not None:
            try:
                await bot.session.close()
            except Exception:
                pass
        os._exit(0)
        return payload

    return _write_result(action_id, action, "error", f"Неизвестное действие {action}")


async def bot_command_loop(bot=None):
    """Отдельный лёгкий watcher: не зависит от длинных задач очереди."""
    logger.info("⌨️ Watcher команд WebApp запущен (интервал 2 c)")
    while True:
        try:
            command = _read_command()
            if command:
                _clear_command()
                try:
                    await _execute(command, bot)
                except Exception as e:
                    logger.exception(f"❌ Ошибка выполнения команды {command.get('action')}")
                    _write_result(
                        command.get("id"), command.get("action") or "?",
                        "error", f"{type(e).__name__}: {e}",
                    )
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"❌ bot_command_loop: {e}")
        await asyncio.sleep(POLL_INTERVAL)


def start_watcher(bot=None) -> asyncio.Task:
    return asyncio.create_task(bot_command_loop(bot), name="bot_command_watcher")
