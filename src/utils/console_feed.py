"""
Фид для консоли наблюдения WebApp (P5).

Пишет data/system/console_feed.json:
{
  "heartbeat": "ISO",
  "recent_messages": [{"user_id":1,"chat_id":-100...,"time":"21:30","ts":...,"text":"..."}],
  "fsm": {"<user_id>": {"state": "...", "chat_id": ..., "ts": ...}}
}

WebApp работает отдельным процессом, поэтому общается с ботом только через файл.
Запись троттлится (не чаще 1 раза в секунду), чтобы не долбить диск на каждом сообщении.
"""

import datetime
import logging
import os
import time

from config import DATA_DIR
from utils.parsers import load_json, save_json

logger = logging.getLogger(__name__)

FEED_FILE = os.path.join(DATA_DIR, 'system', 'console_feed.json')

MAX_RECENT_MESSAGES = 20
MAX_FSM_ENTRIES = 50
FSM_TTL_SECONDS = 15 * 60
WRITE_INTERVAL_SECONDS = 1.0

_state = {'last_write': 0.0, 'dirty': False}


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec='seconds')


def _load() -> dict:
    data = load_json(FEED_FILE, default={})
    if not isinstance(data, dict):
        data = {}
    data.setdefault('recent_messages', [])
    data.setdefault('fsm', {})
    return data


def _flush(force: bool = False):
    now = time.monotonic()
    if not force and (now - _state['last_write']) < WRITE_INTERVAL_SECONDS:
        _state['dirty'] = True
        return
    _state['last_write'] = now
    _state['dirty'] = False
    save_json(FEED_FILE, _state['data'])


def note_message(chat_id: int, user_id: int, text: str = ''):
    try:
        data = _state.get('data') or _load()
        _state['data'] = data

        now = datetime.datetime.now()
        preview = (text or '').replace('\n', ' ')[:80]
        data['recent_messages'].insert(0, {
            'user_id': user_id,
            'chat_id': chat_id,
            'time': now.strftime('%H:%M:%S'),
            'ts': now.timestamp(),
            'text': preview,
        })
        data['recent_messages'] = data['recent_messages'][:MAX_RECENT_MESSAGES]
        data['heartbeat'] = _now()
        _flush()
    except Exception as e:
        logger.debug(f"console_feed.note_message: {e}")


def note_fsm(chat_id: int, user_id: int, state: str):
    if not state:
        return
    try:
        data = _state.get('data') or _load()
        _state['data'] = data

        now = time.time()
        data['fsm'][str(user_id)] = {
            'state': str(state),
            'chat_id': chat_id,
            'ts': now,
        }
        # чистим старые/лишние
        fresh = {
            uid: info for uid, info in data['fsm'].items()
            if isinstance(info, dict) and (now - float(info.get('ts', 0))) < FSM_TTL_SECONDS
        }
        if len(fresh) > MAX_FSM_ENTRIES:
            ordered = sorted(fresh.items(), key=lambda kv: kv[1].get('ts', 0), reverse=True)
            fresh = dict(ordered[:MAX_FSM_ENTRIES])
        data['fsm'] = fresh
        data['heartbeat'] = _now()
        _flush(force=True)
    except Exception as e:
        logger.debug(f"console_feed.note_fsm: {e}")


def note_heartbeat():
    try:
        data = _state.get('data') or _load()
        _state['data'] = data
        data['heartbeat'] = _now()
        _flush()
    except Exception as e:
        logger.debug(f"console_feed.note_heartbeat: {e}")


def snapshot() -> dict:
    """Читает файл (для WebApp; без кэша состояния бота)."""
    data = _load()
    now = time.time()

    fsm = {}
    for uid, info in (data.get('fsm') or {}).items():
        if not isinstance(info, dict):
            continue
        if (now - float(info.get('ts', 0))) < FSM_TTL_SECONDS:
            fsm[uid] = info
    data['fsm'] = fsm
    return data
