"""
Утилита для работы с варнами (ЭТАП 3: варны принадлежат флуду).

Файл: data/flood_personal/{chat_id}/system/warns.json

Формат (не менялся):
{
    "8076284478": [
        {
            "id": 1,
            "issued_at": "2026-09-28T21:00:00",
            "expire_at": "2026-10-05T21:00:00",
            "issued_by": 8076284478,
            "reason": "Не набрал норму",
            "duration_minutes": 10080
        }
    ]
}

⚠️ 02.10.2026: перешли на МИНУТЫ (было дни).
   add_warn(user_id, minutes, ...) — срок в минутах.
"""

import os
import datetime
import logging

from config import get_flood_system_dir
from utils.parsers import load_json, save_json

logger = logging.getLogger(__name__)

# Дефолт: 7 дней = 10080 минут
DEFAULT_WARN_MINUTES = 7 * 24 * 60


def warns_file(chat_id: int = None) -> str:
    """Путь к warns.json конкретного флуда."""
    return os.path.join(get_flood_system_dir(chat_id), 'warns.json')


def load_warns(chat_id: int = None) -> dict:
    data = load_json(warns_file(chat_id), default={})
    if not isinstance(data, dict):
        return {}
    return data


def save_warns(data: dict, chat_id: int = None) -> bool:
    return save_json(warns_file(chat_id), data)


def get_user_warns(user_id: int, chat_id: int = None) -> list:
    """Все активные варны юзера."""
    data = load_warns(chat_id)
    return data.get(str(user_id), [])


def get_warns_count(user_id: int, chat_id: int = None) -> int:
    """Количество активных варнов."""
    return len(get_user_warns(user_id, chat_id))


def add_warn(user_id: int, minutes: int, issued_by: int, reason: str = "",
             chat_id: int = None) -> dict:
    """
    Добавляет варн юзеру во флуде.
    minutes — срок в МИНУТАХ (02.10.2026: было дни).
    Возвращает созданный варн.

    🆕 12.12.2026: если читы включены и у юзера есть warn_immunity —
    варн не выдаётся, товар списывается, возвращается 0.
    """
    # Иммунитет от варна (расходник из экономики). Ленивый импорт — без циклов.
    try:
        from utils.settings_utils import get_setting
        if get_setting('cheats_enabled', False):
            from utils import economy
            if economy.consume_item(user_id, 'warn_immunity'):
                logger.info(f"🛡️ warn_immunity: варн для {user_id} отменён (chat_id={chat_id})")
                return 0
    except Exception as e:
        logger.error(f"⚠️ warn_immunity check({user_id}): {e}")

    data = load_warns(chat_id)
    uid_str = str(user_id)
    if uid_str not in data or not isinstance(data[uid_str], list):
        data[uid_str] = []

    now = datetime.datetime.now()
    expire_at = now + datetime.timedelta(minutes=minutes)

    # Генерируем id
    existing_ids = [w.get('id', 0) for w in data[uid_str] if isinstance(w, dict)]
    new_id = max(existing_ids, default=0) + 1

    warn = {
        'id': new_id,
        'issued_at': now.isoformat(),
        'expire_at': expire_at.isoformat(),
        'issued_by': issued_by,
        'reason': reason,
        'duration_minutes': minutes,
    }
    data[uid_str].append(warn)
    save_warns(data, chat_id)
    logger.info(f"⚠️ Варн #{new_id} выдан {user_id} на {minutes} мин (chat_id={chat_id})")
    return warn


def remove_warn(user_id: int, warn_id: int, chat_id: int = None) -> bool:
    """Удаляет конкретный варн."""
    data = load_warns(chat_id)
    uid_str = str(user_id)
    if uid_str not in data:
        return False
    original_len = len(data[uid_str])
    data[uid_str] = [w for w in data[uid_str] if w.get('id') != warn_id]
    if len(data[uid_str]) < original_len:
        save_warns(data, chat_id)
        return True
    return False


def clear_user_warns(user_id: int, chat_id: int = None) -> bool:
    """Удаляет все варны юзера."""
    data = load_warns(chat_id)
    uid_str = str(user_id)
    if uid_str in data:
        del data[uid_str]
        save_warns(data, chat_id)
        return True
    return True


def expire_old_warns(chat_id: int = None) -> int:
    """Удаляет истёкшие варны. Возвращает количество удалённых."""
    data = load_warns(chat_id)
    now = datetime.datetime.now()
    removed = 0

    for uid_str in list(data.keys()):
        if not isinstance(data[uid_str], list):
            continue
        before = len(data[uid_str])
        new_list = []
        for w in data[uid_str]:
            if not isinstance(w, dict):
                continue
            expire_str = w.get('expire_at')
            if not expire_str:
                new_list.append(w)
                continue
            try:
                expire_at = datetime.datetime.fromisoformat(expire_str)
                if expire_at > now:
                    new_list.append(w)
                else:
                    removed += 1
            except (ValueError, TypeError):
                new_list.append(w)

        if len(new_list) != before:
            data[uid_str] = new_list

    if removed > 0:
        save_warns(data, chat_id)
        logger.info(f"🕐 Удалено истёкших варнов: {removed} (chat_id={chat_id})")

    return removed


def get_last_warn_number(user_id: int, limit: int = 3, chat_id: int = None) -> str:
    """
    Возвращает текстовое описание: сколько варнов осталось до лимита.
    Например: '2 из 3'
    """
    count = get_warns_count(user_id, chat_id)
    return f"{count} из {limit}"
