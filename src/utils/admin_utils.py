"""
Обёртка над parsers.py для обратной совместимости.
Все данные читаются/пишутся через parsers.
Логика рангов: admins_global (ранги 1-2) + flood_personal/{chat_id}/admins.json (1-3).
ЭТАП 3: все функции принимают chat_id: int = None.
"""

import logging

from utils import parsers

logger = logging.getLogger(__name__)
admin_logger = logging.getLogger('admin_actions')


def load_admins(chat_id: int = None) -> list:
    """Совместимость: возвращает list"""
    data = parsers.load_admins(chat_id)
    result = []
    for uid_str, info in data.items():
        try:
            uid = int(uid_str)
        except ValueError:
            continue
        result.append({
            'id': uid,
            'username': info.get('username', ''),
            'full_name': info.get('full_name', ''),
            'rank': int(info.get('rank', 2)),
        })
    return result


def save_admins(admins: list, chat_id: int = None, scope: str = None) -> bool:
    data = {}
    for a in admins:
        aid = a.get('id')
        if aid is None:
            continue
        data[str(aid)] = {
            'username': a.get('username', ''),
            'full_name': a.get('full_name', ''),
            'rank': int(a.get('rank', 2)),
        }
    return parsers.save_admins(data, chat_id, scope)


def is_admin(user_id: int, chat_id: int = None) -> bool:
    return parsers.is_admin(user_id, chat_id)


def is_owner(user_id: int, chat_id: int = None) -> bool:
    return parsers.is_owner(user_id, chat_id)


def get_owner_ids(chat_id: int = None) -> list:
    return parsers.get_owner_ids(chat_id)


def get_admin_rank(user_id: int, chat_id: int = None) -> int:
    return parsers.get_admin_rank(user_id, chat_id)


def add_admin(user_id, username=None, full_name=None, rank=2,
              chat_id: int = None, scope: str = None) -> bool:
    success = parsers.add_admin(user_id, username or '', full_name or '', rank, chat_id, scope)
    if success:
        admin_logger.info(f"✅ Добавлен админ: {user_id} (@{username or 'без юзернейма'}), ранг {rank}, chat_id={chat_id}")
    return success


def remove_admin(user_id, chat_id: int = None, scope: str = None) -> bool:
    success = parsers.remove_admin(user_id, chat_id, scope)
    if success:
        admin_logger.info(f"🗑️ Удалён админ: {user_id}, chat_id={chat_id}")
    return success


def set_rank(user_id, rank, chat_id: int = None, scope: str = None) -> bool:
    success = parsers.set_rank(user_id, rank, chat_id, scope)
    if success:
        admin_logger.info(f"⭐ Изменён ранг: {user_id} → {rank}, chat_id={chat_id}")
    return success


def get_admin_info(user_id, chat_id: int = None):
    return parsers.get_admin(user_id, chat_id)
