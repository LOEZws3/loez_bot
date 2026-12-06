"""Реестр фоновых задач: тип → обработчик → расписание (З3, 06.12.2026)."""

import logging

from utils import task_queue

from . import jobs

logger = logging.getLogger(__name__)

# Расписания повторяют прежние интервалы/времена циклов main.py (МСК)
SCHEDULES = {
    'auto_backup': {'interval': 86400},
    'tts_cleanup': {'daily': '04:00'},
    'stats_collector': {'interval': 60},
    'network_monitor': {'interval': 10},
    'check_rests': {'interval': 60},
    'sync_roles': {'daily': '03:33'},
    'expire_warns': {'interval': 3600},
    'norm_reminder': {'weekly': {'day': 5, 'time': '19:00'}},
    'norm_reminder_low': {'weekly': {'day': 4, 'time': '19:00'}},
    'norm_reset': {'weekly': {'day': 5, 'time': '21:00'}},
    'check_kicked': {'interval': 60},
    'birthday_personal': {'daily': '00:00'},
    'birthday_group': {'daily': '12:00'},
    'cleanup_tick': {'interval': 300},
    'bot_control': {'interval': 5},
}

HANDLERS = {
    'auto_backup': jobs.auto_backup,
    'tts_cleanup': jobs.tts_cleanup,
    'stats_collector': jobs.stats_collector,
    'network_monitor': jobs.network_monitor,
    'check_rests': jobs.check_rests,
    'sync_roles': jobs.sync_roles,
    'expire_warns': jobs.expire_warns,
    'norm_reminder': jobs.norm_reminder,
    'norm_reminder_low': jobs.norm_reminder_low,
    'norm_reset': jobs.norm_reset,
    'check_kicked': jobs.check_kicked,
    'birthday_personal': jobs.birthday_personal,
    'birthday_group': jobs.birthday_group,
    'cleanup_tick': jobs.cleanup_tick,
    'bot_control': jobs.bot_control,
}


def register_all():
    for task_type, handler in HANDLERS.items():
        task_queue.register(task_type, handler, SCHEDULES.get(task_type))
    logger.info(f"🧩 Зарегистрировано фоновых задач: {len(HANDLERS)}")
    return len(HANDLERS)
