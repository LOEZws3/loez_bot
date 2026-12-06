"""
Утилита для счётчиков сообщений (ЭТАП 3: данные флуда).

Файлы флуда:
  data/flood_personal/{chat_id}/message_counts.json
  data/flood_personal/{chat_id}/daily_counts.json
  data/flood_personal/{chat_id}/system/norm_history.json

Все функции принимают chat_id: int = None (по умолчанию GENERAL_CHAT_ID).
"""

import os
import datetime
import logging
from utils.time_utils import parse_msk, now_msk, days_ago_msk
from zoneinfo import ZoneInfo

from config import get_flood_dir, get_flood_system_dir, resolve_chat_id
from utils.parsers import load_json, save_json

logger = logging.getLogger(__name__)

# ⚠️ Часовой пояс МСК
MSK_TZ = ZoneInfo("Europe/Moscow")

_counters_cache = {}


def _chat_key(chat_id: int = None) -> str:
    return str(resolve_chat_id(chat_id))


def counters_file(chat_id: int = None) -> str:
    return os.path.join(get_flood_dir(chat_id), 'message_counts.json')


def norm_history_file(chat_id: int = None) -> str:
    return os.path.join(get_flood_system_dir(chat_id), 'norm_history.json')


def daily_counts_file(chat_id: int = None) -> str:
    return os.path.join(get_flood_dir(chat_id), 'daily_counts.json')


def _now_msk() -> datetime.datetime:
    return datetime.datetime.now(MSK_TZ)


def clear_counters_cache(chat_id: int = None):
    global _counters_cache
    if chat_id is None:
        _counters_cache = {}
        return
    _counters_cache.pop(_chat_key(chat_id), None)


def load_counters(chat_id: int = None) -> dict:
    key = _chat_key(chat_id)
    if key in _counters_cache:
        return _counters_cache[key]

    data = load_json(counters_file(chat_id), {})
    if not isinstance(data, dict):
        data = {}

    _counters_cache[key] = data
    return data


def save_counters(data: dict, chat_id: int = None) -> bool:
    key = _chat_key(chat_id)
    _counters_cache[key] = data
    return save_json(counters_file(chat_id), data)


def _get_current_week_start() -> str:
    """
    Дата начала текущей недели (последняя суббота 21:00 МСК).
    """
    now = _now_msk()
    days_since_saturday = (now.weekday() - 5) % 7
    if days_since_saturday == 0 and now.hour < 21:
        days_since_saturday = 7
    saturday = now.date() - datetime.timedelta(days=days_since_saturday)
    return saturday.isoformat()


def increment_message_count(user_id: int, chat_id: int = None) -> bool:
    data = load_counters(chat_id)
    uid_str = str(user_id)
    current_week = _get_current_week_start()

    if uid_str not in data or not isinstance(data[uid_str], dict):
        data[uid_str] = {'count': 0, 'week_start': current_week}

    if data[uid_str].get('week_start') != current_week:
        old_joined = data[uid_str].get('joined_at', '')
        old_last_msg = data[uid_str].get('last_message_at', '')
        # 🆕 З3: маркеры бонусов переживают ролловер недели
        old_markers = {k: data[uid_str][k] for k in ('bonus_week', 'bonus_month')
                       if k in data[uid_str]}
        # ⚠️ Поле 'history' больше не пишем: подневная статистика живёт в daily_counts.json.
        # Старые 'history' в файле просто игнорируются и исчезнут сами при ролловере недели.
        data[uid_str] = {'count': 0, 'week_start': current_week}
        if old_joined:
            data[uid_str]['joined_at'] = old_joined
        if old_last_msg:
            data[uid_str]['last_message_at'] = old_last_msg
        data[uid_str].update(old_markers)

    data[uid_str]['count'] = int(data[uid_str].get('count', 0)) + 1
    data[uid_str]['last_message_at'] = _now_msk().isoformat()

    return save_counters(data, chat_id)


# 🆕 ФУНКЦИЯ ИНКРЕМЕНТА ДЛЯ ДНЕЙ
def increment_daily_count(user_id: int, chat_id: int = None) -> bool:
    """Плюсует 1 сообщение к статистике текущего дня (по МСК) во флуде."""
    try:
        today = _now_msk().strftime("%Y-%m-%d")
        path = daily_counts_file(chat_id)
        data = load_json(path, {})

        if today not in data:
            data[today] = {}

        uid_str = str(user_id)
        data[today][uid_str] = int(data[today].get(uid_str, 0)) + 1

        return save_json(path, data)
    except Exception as e:
        logger.error(f"Ошибка в increment_daily_count: {e}")
        return False


# 🆕 ФУНКЦИЯ ПОЛУЧЕНИЯ СТАТИСТИКИ ПО ДНЯМ
def get_daily_counts(user_id: int, days: int = 7, chat_id: int = None) -> list:
    """Возвращает список статистики по дням за последние N дней."""
    data = load_json(daily_counts_file(chat_id), {})
    uid_str = str(user_id)

    result = []
    today = _now_msk()

    for i in range(days - 1, -1, -1):
        date_obj = today - datetime.timedelta(days=i)
        date_str = date_obj.strftime("%Y-%m-%d")
        display_date = date_obj.strftime("%d.%m")

        count = int(data.get(date_str, {}).get(uid_str, 0))
        result.append({"date": display_date, "count": count})

    return result


# 🆕 ФУНКЦИЯ ПОЛУЧЕНИЯ СТАТИСТИКИ ПО ДНЯМ НОРМ-НЕДЕЛИ
def get_week_daily_counts(user_id: int, chat_id: int = None) -> list:
    """
    Дни текущей норм-недели (от субботы 21:00 МСК) до сегодня.
    Что-то вроде: [{'date': '28.11', 'count': 4}, ..., {'date': '29.11', 'count': 12}]
    """
    data = load_json(daily_counts_file(chat_id), {})
    uid_str = str(user_id)
    today = _now_msk().date()

    try:
        start = datetime.date.fromisoformat(_get_current_week_start())
    except (ValueError, TypeError):
        start = today

    # Страховка от мусорной даты/сбитых часов, чтобы не получить пустой список
    if start > today:
        start = today

    result = []
    current = start
    while current <= today:
        key = current.strftime("%Y-%m-%d")
        result.append({
            "date": current.strftime("%d.%m"),
            "count": int(data.get(key, {}).get(uid_str, 0)),
        })
        current += datetime.timedelta(days=1)

    return result


def get_message_count(user_id: int, chat_id: int = None) -> int:
    data = load_counters(chat_id)
    uid_str = str(user_id)
    if uid_str not in data or not isinstance(data[uid_str], dict):
        return 0
    current_week = _get_current_week_start()
    if data[uid_str].get('week_start') != current_week:
        return 0
    return int(data[uid_str].get('count', 0))


def get_all_counts(chat_id: int = None) -> dict:
    data = load_counters(chat_id)
    current_week = _get_current_week_start()
    result = {}
    for uid_str, info in data.items():
        if not isinstance(info, dict):
            continue
        if info.get('week_start') != current_week:
            continue
        result[uid_str] = int(info.get('count', 0))
    return result


def save_weekly_norm_history(chat_id: int = None) -> bool:
    data = load_counters(chat_id)
    current_week = _get_current_week_start()

    week_stats = {}
    for uid_str, info in data.items():
        if not isinstance(info, dict):
            continue
        if info.get('week_start') == current_week:
            count = int(info.get('count', 0))
            if count > 0:
                week_stats[uid_str] = count

    if not week_stats:
        return True

    history = get_norm_history(chat_id)
    history[current_week] = week_stats

    keys = sorted(history.keys())
    if len(keys) > 52:
        for k in keys[:-52]:
            del history[k]

    return save_json(norm_history_file(chat_id), history)


def get_norm_history(chat_id: int = None) -> dict:
    data = load_json(norm_history_file(chat_id), {})
    if not isinstance(data, dict):
        return {}
    return data


def reset_all_counters(chat_id: int = None) -> bool:
    data = load_counters(chat_id)
    current_week = _get_current_week_start()

    new_data = {}
    for uid_str, info in data.items():
        joined_at = ''
        last_message_at = ''
        if isinstance(info, dict):
            joined_at = info.get('joined_at', '')
            last_message_at = info.get('last_message_at', '')
        new_data[uid_str] = {
            'count': 0,
            'week_start': current_week,
            'joined_at': joined_at,
            'last_message_at': last_message_at,
            'norm_notified': False,
        }

    return save_counters(new_data, chat_id)


def clear_all_counters(chat_id: int = None) -> bool:
    return save_counters({}, chat_id)


def set_joined_at(user_id: int, joined_at: str = None, chat_id: int = None) -> bool:
    if joined_at is None:
        joined_at = _now_msk().isoformat()

    data = load_counters(chat_id)
    uid_str = str(user_id)

    if uid_str not in data or not isinstance(data[uid_str], dict):
        data[uid_str] = {'count': 0, 'week_start': _get_current_week_start()}

    data[uid_str]['joined_at'] = joined_at
    data[uid_str]['last_message_at'] = _now_msk().isoformat()
    return save_counters(data, chat_id)


def get_joined_at(user_id: int, chat_id: int = None) -> str:
    data = load_counters(chat_id)
    uid_str = str(user_id)
    if uid_str not in data or not isinstance(data[uid_str], dict):
        return ''
    return data[uid_str].get('joined_at', '')


def is_new_user(user_id: int, days: int = 7, chat_id: int = None) -> bool:
    """
    «Новый» = явно свежий joined_at (< N дней).

    ⚠️ Отсутствие joined_at — это НЕ «новый»: у легаси-юзеров его просто нет
    (пишется с первого сообщения, теряется при сбросе счётчиков). Раньше
    из-за этого /checknorm и напоминания о норме молча пропускали половину состава.
    """
    joined = get_joined_at(user_id, chat_id)
    if not joined:
        return False
    try:
        joined_dt = parse_msk(joined)
        if joined_dt is None:
            return False
        return (_now_msk() - joined_dt).days < days
    except (ValueError, TypeError):
        return False


def update_last_message_at(user_id: int, chat_id: int = None) -> bool:
    data = load_counters(chat_id)
    uid_str = str(user_id)
    if uid_str not in data or not isinstance(data[uid_str], dict):
        return False
    data[uid_str]['last_message_at'] = _now_msk().isoformat()
    return save_counters(data, chat_id)


def mark_norm_notified(user_id: int, chat_id: int = None) -> bool:
    data = load_counters(chat_id)
    uid_str = str(user_id)
    current_week = _get_current_week_start()

    if uid_str not in data or not isinstance(data[uid_str], dict):
        data[uid_str] = {'count': 0, 'week_start': current_week}

    if data[uid_str].get('week_start') != current_week:
        data[uid_str]['count'] = 0
        data[uid_str]['week_start'] = current_week

    if 'joined_at' not in data[uid_str]:
        old_data = load_counters(chat_id).get(uid_str, {})
        if isinstance(old_data, dict) and old_data.get('joined_at'):
            data[uid_str]['joined_at'] = old_data['joined_at']

    data[uid_str]['norm_notified'] = True
    return save_counters(data, chat_id)


def is_norm_notified(user_id: int, chat_id: int = None) -> bool:
    data = load_counters(chat_id)
    uid_str = str(user_id)
    if uid_str not in data or not isinstance(data[uid_str], dict):
        return False
    current_week = _get_current_week_start()
    if data[uid_str].get('week_start') != current_week:
        return False
    return bool(data[uid_str].get('norm_notified', False))


def get_last_message_at(user_id: int, chat_id: int = None) -> str:
    data = load_counters(chat_id)
    uid_str = str(user_id)
    if uid_str not in data or not isinstance(data[uid_str], dict):
        return ''
    return data[uid_str].get('last_message_at', '')


def get_last_7_days_count(user_id: int, days: int = 7, chat_id: int = None) -> int:
    """Сообщений за последние N календарных дней (по МСК) из daily_counts.json."""
    return sum(int(d.get('count', 0)) for d in get_daily_counts(user_id, days, chat_id))
