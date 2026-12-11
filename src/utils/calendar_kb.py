"""Inline-календарь для выбора даты (11.12.2026)."""

import calendar
import datetime

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

MONTHS_RU = ["", "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
             "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]
DAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

PREFIX = "settings_fldate"
NAV_PREFIX = "settings_fldate_nav"


def build_calendar(year: int, month: int, selected: datetime.date | None = None) -> InlineKeyboardMarkup:
    """Календарь на месяц: дни + навигация по месяцам."""
    month = max(1, min(12, int(month)))
    year = max(2020, min(2100, int(year)))

    rows = [[
        InlineKeyboardButton(text="<<", callback_data=f"{NAV_PREFIX}_{_shift(year, month, -1)}"),
        InlineKeyboardButton(text=f"{MONTHS_RU[month]} {year}", callback_data="settings_fldate_noop"),
        InlineKeyboardButton(text=">>", callback_data=f"{NAV_PREFIX}_{_shift(year, month, 1)}"),
    ]]
    rows.append([InlineKeyboardButton(text=d, callback_data="settings_fldate_noop") for d in DAYS_RU])

    for week in calendar.Calendar(firstweekday=0).monthdayscalendar(year, month):
        row = []
        for day in week:
            if day == 0:
                row.append(InlineKeyboardButton(text=" ", callback_data="settings_fldate_noop"))
                continue
            date = datetime.date(year, month, day)
            mark = "•" if selected and date == selected else ""
            row.append(InlineKeyboardButton(
                text=f"{mark}{day}" if mark else str(day),
                callback_data=f"{PREFIX}_{date.isoformat()}",
            ))
        rows.append(row)

    rows.append([InlineKeyboardButton(text="🔙 Назад в настройки", callback_data="settings_back_main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _shift(year: int, month: int, delta: int) -> str:
    m = month + delta
    y = year + (m - 1) // 12
    m = (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"
