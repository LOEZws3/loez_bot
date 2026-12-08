import os
import json
import datetime
import logging
from config import DATA_DIR

logger = logging.getLogger(__name__)
STATS_FILE = os.path.join(DATA_DIR, 'system', 'stats_history.json')
# 🆕 08.12.2026: почасовая агрегация для графика uptime (день/неделя/месяц)
STATS_HOURLY_FILE = os.path.join(DATA_DIR, 'system', 'stats_hourly.json')
HOURLY_KEEP = 48

def _load_stats():
    if not os.path.exists(STATS_FILE):
        return {}
    try:
        with open(STATS_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}

def _save_stats(data):
    try:
        os.makedirs(os.path.dirname(STATS_FILE), exist_ok=True)
        with open(STATS_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        logger.error(f"Ошибка сохранения stats_history.json: {e}")

def add_time(uptime=0, bugtime=0, downtime=0):
    """Добавляет секунды к сегодняшнему дню."""
    today = datetime.date.today().isoformat()
    data = _load_stats()
    
    if today not in data:
        data[today] = {"uptime": 0, "bugtime": 0, "downtime": 0}
        
    data[today]["uptime"] += uptime
    data[today]["bugtime"] += bugtime
    data[today]["downtime"] += downtime
    
    # Ограничиваем историю 365 днями, чтобы файл не рос бесконечно
    if len(data) > 365:
        oldest = sorted(data.keys())[0]
        del data[oldest]
        
    _save_stats(data)

    # 🆕 08.12.2026: та же дельта — в часовой бакет
    try:
        now = datetime.datetime.now()
        hour_key = now.strftime("%Y-%m-%dT%H:00")
        hourly = _load_hourly()
        if hour_key not in hourly:
            hourly[hour_key] = {"uptime": 0, "bugtime": 0, "downtime": 0}
        hourly[hour_key]["uptime"] += uptime
        hourly[hour_key]["bugtime"] += bugtime
        hourly[hour_key]["downtime"] += downtime
        # храним только последние HOURLY_KEEP часов
        for key in sorted(hourly.keys())[:-HOURLY_KEEP]:
            del hourly[key]
        _save_hourly(hourly)
    except Exception as e:
        logger.error(f"Ошибка часовой агрегации: {e}")


def _load_hourly():
    if not os.path.exists(STATS_HOURLY_FILE):
        return {}
    try:
        with open(STATS_HOURLY_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_hourly(data):
    try:
        os.makedirs(os.path.dirname(STATS_HOURLY_FILE), exist_ok=True)
        with open(STATS_HOURLY_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        logger.error(f"Ошибка сохранения stats_hourly.json: {e}")


def get_hourly_stats(hours=24):
    """Последние N часов: список (key, {uptime,bugtime,downtime}) от старого к новому."""
    data = _load_hourly()
    now = datetime.datetime.now().replace(minute=0, second=0, microsecond=0)
    result = []
    for i in range(hours - 1, -1, -1):
        dt = now - datetime.timedelta(hours=i)
        key = dt.strftime("%Y-%m-%dT%H:00")
        result.append((key, data.get(key, {"uptime": 0, "bugtime": 0, "downtime": 0})))
    return result


def get_daily_stats(days=7):
    """Совместимость: по дням (как get_stats)."""
    return get_stats(days)

def get_stats(days=7):
    """Возвращает список последних N дней с данными."""
    data = _load_stats()
    today = datetime.date.today()
    result = []
    
    for i in range(days - 1, -1, -1):
        d = (today - datetime.timedelta(days=i)).isoformat()
        if d in data:
            result.append((d, data[d]))
        else:
            result.append((d, {"uptime": 0, "bugtime": 0, "downtime": 0}))
            
    return result