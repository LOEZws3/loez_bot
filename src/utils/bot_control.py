"""
Мост управления ботом из WebApp (З2, 06.12.2026).

WebApp не может убить/перезапустить процесс бота, поэтому пишет команду в
data/system/bot_command.json, а бот исполняет её из очереди (задача bot_control).

Формат: {"action": "restart"|"shutdown", "requested_by": id, "ts": ISO}
"""

import datetime
import logging
import os
import sys

from config import DATA_DIR
from utils import parsers

logger = logging.getLogger(__name__)

COMMAND_FILE = os.path.join(DATA_DIR, "system", "bot_command.json")
STALE_SECONDS = 120


def write_command(action: str, requested_by=None) -> bool:
    if action not in ("restart", "shutdown"):
        return False
    payload = {
        "action": action,
        "requested_by": requested_by,
        "ts": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    return parsers.save_json(COMMAND_FILE, payload)


def _read_command():
    data = parsers.load_json(COMMAND_FILE, default=None)
    if not isinstance(data, dict):
        return None
    action = data.get("action")
    if action not in ("restart", "shutdown"):
        return None
    try:
        ts = datetime.datetime.fromisoformat(str(data.get("ts")))
        age = (datetime.datetime.now() - ts).total_seconds()
        if age > STALE_SECONDS:
            logger.warning(f"⚠️ bot_command просрочен ({age:.0f} c) — игнорирую")
            return None
    except (ValueError, TypeError):
        return None
    return data


def _clear():
    try:
        if os.path.exists(COMMAND_FILE):
            os.remove(COMMAND_FILE)
    except OSError as e:
        logger.warning(f"⚠️ Не удалил bot_command.json: {e}")


async def bot_control(payload, ctx):
    """Задача очереди: исполняет команду из WebApp."""
    command = _read_command()
    if not command:
        return

    action = command["action"]
    actor = command.get("requested_by")
    _clear()

    if action == "restart":
        logger.warning(f"🔄 WebApp запросил ПЕРЕЗАПУСК бота (actor={actor})")
        try:
            import asyncio

            await asyncio.sleep(0.5)
        except Exception:
            pass
        os.execl(sys.executable, sys.executable, *sys.argv)

    if action == "shutdown":
        logger.warning(f"🛑 WebApp запросил ОСТАНОВКУ бота (actor={actor})")
        os._exit(0)
