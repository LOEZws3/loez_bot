"""
Единые даты проекта: ВСЕГДА aware, таймзона Europe/Moscow (З2, 02.12.2026).

Зачем: `datetime.fromisoformat()` возвращает naive, если в строке нет смещения,
а `datetime.now()` — naive; сравнение naive с aware падает
(`TypeError: can't compare offset-naive and offset-aware datetimes`).
"""

import datetime
from zoneinfo import ZoneInfo

MSK = ZoneInfo("Europe/Moscow")


def now_msk() -> datetime.datetime:
    """Текущее время, aware, Europe/Moscow."""
    return datetime.datetime.now(MSK)


def today_msk() -> datetime.date:
    return now_msk().date()


def parse_msk(value):
    """
    Приводит дату к aware Europe/Moscow.

    Принимает ISO-строку, datetime или None.
    naive-дата получает tzinfo=MSK; aware — переводится в MSK.
    Невалидное/пустое → None.
    """
    if not value:
        return None

    dt = value
    if isinstance(dt, str):
        try:
            dt = datetime.datetime.fromisoformat(dt.strip())
        except (ValueError, TypeError):
            return None

    if not isinstance(dt, datetime.datetime):
        # date → datetime на полночь
        if isinstance(dt, datetime.date):
            dt = datetime.datetime.combine(dt, datetime.time.min)
        else:
            return None

    if dt.tzinfo is None:
        return dt.replace(tzinfo=MSK)
    return dt.astimezone(MSK)


def days_ago_msk(days: int) -> datetime.datetime:
    """now_msk() минус N дней (aware)."""
    return now_msk() - datetime.timedelta(days=days)
