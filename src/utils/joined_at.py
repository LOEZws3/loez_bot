"""joined_at: бэкфилл по истории daily_counts (11.12.2026)."""
import datetime
import logging

from utils import parsers
from utils.time_utils import now_msk

logger = logging.getLogger(__name__)


def ensure_joined_at(user_id) -> str:
    """Возвращает итоговое значение joined_at (и сохраняет при необходимости)."""
    from utils.counters import get_joined_at, set_joined_at, daily_counts_file

    existing = get_joined_at(user_id)
    if existing:
        logger.debug(f"📅 joined_at уже есть у {user_id}: {existing}")
        return existing

    earliest = None
    try:
        daily = parsers.load_json(daily_counts_file(), default={})
        if isinstance(daily, dict):
            days = []
            for day_key, day_data in daily.items():
                if not isinstance(day_data, dict) or str(user_id) not in day_data:
                    continue
                try:
                    days.append(datetime.date.fromisoformat(day_key))
                except (ValueError, TypeError):
                    continue
            earliest = min(days) if days else None
    except Exception as e:
        logger.debug(f"📅 joined_at: история недоступна для {user_id}: {e}")

    today = now_msk().date()
    age_days = (today - earliest).days if earliest else None
    if earliest and age_days is not None and age_days >= 2:
        value = (now_msk() - datetime.timedelta(days=14)).isoformat()
        set_joined_at(user_id, value)
        logger.info(f"📅 joined_at бэкфилл: {user_id} = now-14d (earliest={earliest}, days={age_days})")
        return value

    set_joined_at(user_id)
    logger.debug(f"📅 joined_at = now для {user_id} (earliest={earliest}, days={age_days})")
    return (get_joined_at(user_id) or "")
