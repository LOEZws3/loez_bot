"""
Вспомогательные утилиты хендлеров (ЭТАП 3).

- Отписавшиеся от калов: глобальный файл general_flood_info/unsubscribed_calls.json
- Заявки на рест: файл флуда flood_personal/{chat_id}/system/rest_requests.json
"""

import os
import datetime
import calendar

from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from config import UNSUBSCRIBED_GLOBAL_FILE, get_flood_system_dir
from utils.parsers import load_json, save_json

# ЭТАП 3: отписки глобальные (юзер один на всех флудах)
UNSUBSCRIBED_FILE = UNSUBSCRIBED_GLOBAL_FILE


def rest_requests_file(chat_id: int = None) -> str:
    """Путь к rest_requests.json конкретного флуда."""
    return os.path.join(get_flood_system_dir(chat_id), 'rest_requests.json')


# ======================== ОТПИСАВШИЕСЯ ОТ КАЛОВ ========================

def load_unsubscribed() -> dict:
    data = load_json(UNSUBSCRIBED_FILE, default={})
    if not isinstance(data, dict):
        return {}
    return data


def save_unsubscribed(data: dict) -> bool:
    return save_json(UNSUBSCRIBED_FILE, data)


def is_unsubscribed(user_id: int) -> bool:
    data = load_unsubscribed()
    return str(user_id) in data


def add_unsubscribed(user_id: int) -> bool:
    data = load_unsubscribed()
    data[str(user_id)] = True
    return save_unsubscribed(data)


def remove_unsubscribed(user_id: int) -> bool:
    data = load_unsubscribed()
    if str(user_id) in data:
        del data[str(user_id)]
        return save_unsubscribed(data)
    return True


# ======================== ЗАЯВКИ НА РЕСТ (по флуду) ========================

def load_rest_requests(chat_id: int = None) -> dict:
    data = load_json(rest_requests_file(chat_id), default={})
    if not isinstance(data, dict):
        return {}
    return data


def save_rest_requests(data: dict, chat_id: int = None) -> bool:
    return save_json(rest_requests_file(chat_id), data)


def get_rest_request(user_id: int, chat_id: int = None) -> dict:
    data = load_rest_requests(chat_id)
    return data.get(str(user_id), {})


def add_rest_request(user_id: int, request_data: dict, chat_id: int = None) -> bool:
    data = load_rest_requests(chat_id)
    data[str(user_id)] = request_data
    return save_rest_requests(data, chat_id)


def remove_rest_request(user_id: int, chat_id: int = None) -> bool:
    data = load_rest_requests(chat_id)
    if str(user_id) in data:
        del data[str(user_id)]
        return save_rest_requests(data, chat_id)
    return True


def update_rest_request(user_id: int, key: str, value, chat_id: int = None) -> bool:
    data = load_rest_requests(chat_id)
    uid_str = str(user_id)
    if uid_str not in data:
        return False
    data[uid_str][key] = value
    return save_rest_requests(data, chat_id)


def get_pending_rests(chat_id: int = None) -> list:
    data = load_rest_requests(chat_id)
    result = []
    for uid_str, req in data.items():
        if isinstance(req, dict) and req.get('status') == 'pending':
            try:
                result.append((int(uid_str), req))
            except ValueError:
                continue
    return result


# ======================== КАЛЕНДАРЬ ДЛЯ РЕСТОВ ========================

def generate_calendar_keyboard(year, month, callback_prefix="rest_cal"):
    """
    Календарь. Callback data:
    - выбор дня:    {prefix}_day_YYYY_M_D
    - пред. месяц:  {prefix}_prev_YYYY_M
    - след. месяц:  {prefix}_next_YYYY_M
    - прошедший:    {prefix}_past
    - пусто/рамка:  {prefix}_ignore
    - отмена:       cancel_rest_request
    """
    cal = calendar.monthcalendar(year, month)
    keyboard = []

    month_names = [
        "", "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
        "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"
    ]
    keyboard.append([InlineKeyboardButton(
        text=f"{month_names[month]} {year}",
        callback_data=f"{callback_prefix}_ignore"
    )])

    week_days = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    keyboard.append([InlineKeyboardButton(
        text=day,
        callback_data=f"{callback_prefix}_ignore"
    ) for day in week_days])

    today = datetime.date.today()

    for week in cal:
        row = []
        for day in week:
            if day == 0:
                row.append(InlineKeyboardButton(text=" ", callback_data=f"{callback_prefix}_ignore"))
            else:
                date_obj = datetime.date(year, month, day)
                if date_obj < today:
                    # Прошедший день
                    row.append(InlineKeyboardButton(
                        text=f"·{day}",
                        callback_data=f"{callback_prefix}_past"
                    ))
                else:
                    row.append(InlineKeyboardButton(
                        text=str(day),
                        callback_data=f"{callback_prefix}_day_{year}_{month}_{day}"
                    ))
        keyboard.append(row)

    # Навигация
    nav_row = []

    if month > 1:
        prev_y, prev_m = year, month - 1
    else:
        prev_y, prev_m = year - 1, 12
    nav_row.append(InlineKeyboardButton(
        text="⬅️",
        callback_data=f"{callback_prefix}_prev_{prev_y}_{prev_m}"
    ))

    nav_row.append(InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_rest_request"))

    if month < 12:
        next_y, next_m = year, month + 1
    else:
        next_y, next_m = year + 1, 1
    nav_row.append(InlineKeyboardButton(
        text="➡️",
        callback_data=f"{callback_prefix}_next_{next_y}_{next_m}"
    ))

    keyboard.append(nav_row)
    return InlineKeyboardMarkup(inline_keyboard=keyboard)
