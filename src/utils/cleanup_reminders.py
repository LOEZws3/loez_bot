"""
Состояние напоминаний о чистке (12.12.2026).

Одна структура в глобальном system_settings.json — её читают/пишут и
cleanup_tick, и callback «Скип» (общий путь, иначе skipped не подхватится).

"cleanup_reminder": {
  "window_start": "2026-12-12T16:00:00+03:00",
  "notified_start": false,
  "notified_mid": false,
  "notified_final": false,
  "skipped": false
}
"""

import datetime
import logging

from utils.time_utils import now_msk

logger = logging.getLogger(__name__)

REMINDER_KEY = "cleanup_reminder"
STAGES = ("start", "mid", "final")


def default_state() -> dict:
    return {
        "window_start": None,
        "notified_start": False,
        "notified_mid": False,
        "notified_final": False,
        "skipped": False,
    }


def normalize(state) -> dict:
    result = default_state()
    if isinstance(state, dict):
        for key in result:
            if key in state:
                result[key] = state[key]
    result["notified_start"] = bool(result["notified_start"])
    result["notified_mid"] = bool(result["notified_mid"])
    result["notified_final"] = bool(result["notified_final"])
    result["skipped"] = bool(result["skipped"])
    return result


def window_start_for(now: datetime.datetime, hour: int) -> datetime.datetime:
    return now.replace(hour=int(hour), minute=0, second=0, microsecond=0)


def is_in_window(now: datetime.datetime, day: int, hour: int) -> bool:
    start = window_start_for(now, hour)
    return now.weekday() == int(day) and start <= now < start + datetime.timedelta(hours=1)


def elapsed_minutes(now: datetime.datetime, hour: int) -> int:
    return int((now - window_start_for(now, hour)).total_seconds() // 60)


def stage_for(elapsed: int) -> str | None:
    """Какой этап пора отправить (по флагам решает вызывающий)."""
    if elapsed >= 45:
        return "final"
    if elapsed >= 30:
        return "mid"
    if elapsed >= 0:
        return "start"
    return None


def get_state(settings: dict) -> dict:
    return normalize((settings or {}).get(REMINDER_KEY))


def apply_reset(settings: dict, now: datetime.datetime | None = None) -> dict:
    """Сброс флагов. window_start = None (вне окна)."""
    state = default_state()
    settings[REMINDER_KEY] = state
    return state


def start_window(settings: dict, hour: int, now: datetime.datetime | None = None) -> dict:
    now = now or now_msk()
    state = default_state()
    state["window_start"] = window_start_for(now, hour).isoformat()
    settings[REMINDER_KEY] = state
    return state
