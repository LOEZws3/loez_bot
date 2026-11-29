"""
Резолвер флуда (ЭТАП 3).

Определяет, к какому флуду относится событие (сообщение / callback),
по реестру data/system/floods.json:
    { "<user_id>": "<chat_id>", ... }

Логика:
  1. Если chat.id == GENERAL_CHAT_ID или chat.id уже известен как флуд
     (значение в реестре) — возвращаем chat.id.
  2. Иначе ищем from_user.id в реестре.
  3. Не нашли / файла нет / битый — GENERAL_CHAT_ID (обратная совместимость).
"""

import logging
import os

from config import FLOODS_REGISTRY_FILE, GENERAL_CHAT_ID
from utils.parsers import load_json, save_json

logger = logging.getLogger(__name__)

# Кэш по mtime: реестр маленький, но читать его на каждое событие незачем
_cache = {
    'mtime': None,
    'data': {},
}


def load_floods() -> dict:
    """Возвращает реестр {str(user_id): str(chat_id)} с кэшем по mtime."""
    try:
        mtime = os.path.getmtime(FLOODS_REGISTRY_FILE)
    except OSError:
        mtime = None

    if _cache['data'] is None or _cache['mtime'] != mtime:
        data = load_json(FLOODS_REGISTRY_FILE, default={})
        if not isinstance(data, dict):
            logger.warning("⚠️ floods.json — не словарь, считаем пустым")
            data = {}
        _cache['data'] = {str(k): str(v) for k, v in data.items()}
        _cache['mtime'] = mtime

    return _cache['data']


def save_floods(data: dict) -> bool:
    """Атомарно сохраняет реестр (через parsers.save_json) и сбрасывает кэш."""
    normalized = {str(k): str(v) for k, v in data.items()}
    ok = save_json(FLOODS_REGISTRY_FILE, normalized)
    if ok:
        _cache['mtime'] = None
        _cache['data'] = normalized
    return ok


def clear_floods_cache():
    _cache['mtime'] = None
    _cache['data'] = {}


def get_user_flood(user_id) -> str:
    """chat_id флуда для юзера (строкой) или None."""
    if user_id is None:
        return None
    return load_floods().get(str(user_id))


def set_user_flood(user_id, chat_id) -> bool:
    """Привязывает юзера к флуду. Возвращает True при успешной записи."""
    data = dict(load_floods())
    data[str(user_id)] = str(chat_id)
    return save_floods(data)


def remove_user_flood(user_id) -> bool:
    data = dict(load_floods())
    if str(user_id) not in data:
        return False
    del data[str(user_id)]
    return save_floods(data)


def get_known_floods() -> set:
    """Множество известных chat_id флудов (строки)."""
    return set(load_floods().values())


def is_known_flood(chat_id) -> bool:
    if chat_id is None:
        return False
    return str(chat_id) in get_known_floods()


def _extract_chat_and_user(event):
    """Достаёт chat и from_user из Message / CallbackQuery."""
    chat = getattr(event, 'chat', None)
    user = getattr(event, 'from_user', None)

    # CallbackQuery: chat лежит в event.message.chat
    if chat is None:
        message = getattr(event, 'message', None)
        chat = getattr(message, 'chat', None)

    return chat, user


def resolve_flood_id_from_ids(chat_id=None, user_id=None, chat_type=None) -> int:
    """Та же логика, но по сырым id (удобно для middleware / фоновых задач)."""
    # 1) Мы уже в известном флуде
    if chat_id is not None and (chat_id == GENERAL_CHAT_ID or is_known_flood(chat_id)):
        return int(chat_id)

    # ⚠️ Групповой чат, которого нет в реестре: пока фоллбэк на GENERAL,
    # но это надо чинить руками — иначе данные второго флуда поедут в общий.
    if chat_id is not None and chat_id != GENERAL_CHAT_ID and chat_type in ('group', 'supergroup'):
        logger.warning(
            f"⚠️ Чат {chat_id} не найден в floods.json — работаю с GENERAL_CHAT_ID. "
            f"Добавь юзеров второго флуда через flood_resolver.set_user_flood()."
        )

    # 2) Ищем юзера в реестре
    if user_id is not None:
        mapped = get_user_flood(user_id)
        if mapped:
            try:
                return int(mapped)
            except (ValueError, TypeError):
                logger.warning(f"⚠️ floods.json: кривой chat_id '{mapped}' для юзера {user_id}")

    # 3) Фоллбэк
    return GENERAL_CHAT_ID


def resolve_flood_id(event) -> int:
    """
    Основная точка входа: message или callback → chat_id флуда.
    Никогда не бросает исключений — в худшем случае GENERAL_CHAT_ID.
    """
    try:
        chat, user = _extract_chat_and_user(event)
        chat_id = getattr(chat, 'id', None)
        chat_type = getattr(chat, 'type', None)
        user_id = getattr(user, 'id', None)
        return resolve_flood_id_from_ids(chat_id=chat_id, user_id=user_id, chat_type=chat_type)
    except Exception as e:
        logger.error(f"❌ resolve_flood_id: {e}")
        return GENERAL_CHAT_ID
