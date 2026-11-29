"""
Утилита для работы с уникальными ID ролей (ЭТАП 3: ID принадлежат флуду).
ID хранятся в roles_status.json флуда (поле "id").
Свободные ID — в data/flood_personal/{chat_id}/system/free_role_ids.json.
"""

import os
import logging

from config import get_flood_system_dir
from utils.parsers import load_json, save_json

logger = logging.getLogger(__name__)


def free_ids_file(chat_id: int = None) -> str:
    return os.path.join(get_flood_system_dir(chat_id), 'free_role_ids.json')


def load_free_ids(chat_id: int = None) -> list:
    """Загружает список свободных ID."""
    try:
        data = load_json(free_ids_file(chat_id), default=[])
        if not isinstance(data, list):
            return []
        return sorted([int(x) for x in data if isinstance(x, (int, str)) and str(x).isdigit()])
    except Exception as e:
        logger.error(f"Ошибка загрузки free_role_ids.json: {e}")
        return []


def save_free_ids(ids: list, chat_id: int = None) -> bool:
    """Сохраняет список свободных ID (атомарно)."""
    return save_json(free_ids_file(chat_id), sorted(ids))


def get_next_id(roles_status: dict, chat_id: int = None) -> int:
    """
    Возвращает следующий доступный ID.
    Сначала из free_role_ids, иначе max+1.
    """
    free = load_free_ids(chat_id)
    if free:
        next_id = free.pop(0)
        save_free_ids(free, chat_id)
        return next_id

    # Ищем максимальный ID среди ролей
    max_id = 0
    for role_key, info in roles_status.items():
        if isinstance(info, dict):
            rid = info.get('id')
            if isinstance(rid, int) and rid > max_id:
                max_id = rid
    return max_id + 1


def add_free_id(role_id: int, chat_id: int = None) -> bool:
    """Добавляет ID в список свободных."""
    if not isinstance(role_id, int) or role_id <= 0:
        return False
    free = load_free_ids(chat_id)
    if role_id not in free:
        free.append(role_id)
        return save_free_ids(free, chat_id)
    return True


def get_stats(roles_status: dict, chat_id: int = None) -> dict:
    """Возвращает статистику по ID."""
    used_ids = []
    missing_id = 0

    for role_key, info in roles_status.items():
        if not isinstance(info, dict):
            continue
        rid = info.get('id')
        if isinstance(rid, int):
            used_ids.append(rid)
        else:
            missing_id += 1

    free_ids = load_free_ids(chat_id)

    return {
        'total_roles': len(roles_status),
        'with_id': len(used_ids),
        'missing_id': missing_id,
        'max_id': max(used_ids) if used_ids else 0,
        'free_count': len(free_ids),
        'free_ids': free_ids,
    }
