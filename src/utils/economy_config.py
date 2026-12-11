"""
Конфиг экономики (12.12.2026).

Файл: data/system/economy_config.json
Хранит цены титулов/товаров, награды и штрафы. НЕ хардкод в economy.py:
все значения читаются отсюда при каждом вызове (кэш по mtime).

Правила:
  - отсутствующий файл создаётся при первом load_config();
  - битый JSON / не-dict → DEFAULTS;
  - deep-merge с DEFAULTS: неизвестные ключи отбрасываются;
  - save_config() валидирует: цены > 0, все числа finite.
"""

import copy
import json
import logging
import math
import os

from config import DATA_DIR
from utils.parsers import save_json

logger = logging.getLogger(__name__)

CONFIG_FILE = os.path.join(DATA_DIR, 'system', 'economy_config.json')

DEFAULTS = {
    "titles": {
        "fire": {
            "name": "Огонь",
            "emoji": "🔥",
            "price": 100.0,
            "css": "fire",
            "desc": "Пламя рядом с ником (анимация в WebApp)",
        },
        "legend": {
            "name": "Легенда",
            "emoji": "🌟",
            "price": 500.0,
            "css": "legend",
            "desc": "Золотая звезда в профиле и списках",
        },
        "floodgod": {
            "name": "Бог флуда",
            "emoji": "👑",
            "price": 1000.0,
            "css": "floodgod",
            "desc": "Корона повелителя флуда",
        },
    },
    "items": {
        "warn_immunity": {
            "name": "Иммунитет от варна",
            "emoji": "🛡️",
            "price": 200.0,
            "desc": "Следующий варн не выдаётся",
        },
        "cleanup_pass": {
            "name": "Освобождение от чистки",
            "emoji": "🎟️",
            "price": 300.0,
            "desc": "Пропуск одной чистки",
        },
    },
    "rewards": {
        "message_rating": 0.1,
        "message_coins": 0.2,
        "norm_rating": 1.0,
        "norm_coins": 2.0,
        "week_rating": 0.5,
        "week_coins": 1.0,
        "month_rating": 7.0,
        "month_coins": 14.0,
    },
    "penalties": {
        "warn_rating": -17.0,
        "ban_rating": -50.0,
    },
}

# Кэш: mtime файла → нормализованный конфиг.
_cache = {"mtime": None, "config": None}


def _is_number(value) -> bool:
    """True только для настоящих finite-чисел (bool не число)."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _normalize(raw, strict: bool = False) -> dict:
    """
    Приводит произвольный dict к структуре DEFAULTS.
    strict=True (save_config): невалидные цены/числа → ValueError.
    strict=False (load_config): невалидные значения → дефолт.
    Неизвестные ключи всегда отбрасываются.
    """
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("конфиг должен быть объектом JSON")
        raw = {}

    result = copy.deepcopy(DEFAULTS)

    for section in ("titles", "items"):
        raw_section = raw.get(section)
        if raw_section is None:
            if strict:
                raise ValueError(f"{section} обязательны")
            raw_section = {}
        if not isinstance(raw_section, dict):
            if strict:
                raise ValueError(f"{section} должен быть объектом")
            raw_section = {}

        for key in DEFAULTS[section]:
            raw_entry = raw_section.get(key)
            if not isinstance(raw_entry, dict):
                continue
            target = result[section][key]

            for field in ("name", "emoji", "css", "desc"):
                if field not in raw_entry:
                    continue
                value = raw_entry[field]
                if not isinstance(value, str) or not value.strip():
                    if strict:
                        raise ValueError(f"{section}.{key}.{field}: нужна непустая строка")
                    continue
                target[field] = value.strip()

            if "price" not in raw_entry:
                continue
            price = raw_entry["price"]
            if not _is_number(price) or price <= 0:
                if strict:
                    raise ValueError(f"{section}.{key}.price: цена должна быть > 0")
                continue
            target["price"] = float(price)

    for section in ("rewards", "penalties"):
        raw_section = raw.get(section)
        if raw_section is None:
            raw_section = {}
        if not isinstance(raw_section, dict):
            if strict:
                raise ValueError(f"{section} должен быть объектом")
            raw_section = {}

        for key in DEFAULTS[section]:
            if key not in raw_section:
                continue
            value = raw_section[key]
            if not _is_number(value):
                if strict:
                    raise ValueError(f"{section}.{key}: нужно конечное число")
                continue
            result[section][key] = float(value)

    return result


def _write(cfg: dict) -> bool:
    ok = save_json(CONFIG_FILE, cfg)
    if ok:
        try:
            _cache["mtime"] = os.path.getmtime(CONFIG_FILE)
        except OSError:
            _cache["mtime"] = None
        _cache["config"] = copy.deepcopy(cfg)
    return ok


def load_config() -> dict:
    """
    Читает конфиг с кэшем по mtime. Если файла нет — создаёт DEFAULTS.
    Битый/невалидный файл → DEFAULTS (не затирая файл).
    """
    try:
        if not os.path.exists(CONFIG_FILE):
            if _write(copy.deepcopy(DEFAULTS)):
                logger.info(f"🆕 economy_config: создан дефолтный {CONFIG_FILE}")

        mtime = os.path.getmtime(CONFIG_FILE)
        if _cache["config"] is not None and _cache["mtime"] == mtime:
            return copy.deepcopy(_cache["config"])

        try:
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                raw = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            # Спека: битый файл → DEFAULTS (не подхватываем .bak, чтобы не
            # вернуть случайно устаревший конфиг).
            logger.error(f"❌ economy_config: битый JSON {CONFIG_FILE}: {e} — DEFAULTS")
            raw = {}

        if not isinstance(raw, dict):
            logger.error(f"❌ economy_config: {CONFIG_FILE} не объект — DEFAULTS")
            raw = {}

        cfg = _normalize(raw, strict=False)
        _cache["mtime"] = mtime
        _cache["config"] = copy.deepcopy(cfg)
        return copy.deepcopy(cfg)
    except Exception as e:
        logger.error(f"❌ economy_config.load_config: {e}")
        return copy.deepcopy(DEFAULTS)


def save_config(cfg: dict) -> bool:
    """
    Валидирует и атомарно сохраняет конфиг.
    ValueError — невалидные числа/цены/структура.
    """
    normalized = _normalize(cfg, strict=True)
    ok = _write(normalized)
    if not ok:
        raise RuntimeError("не удалось сохранить economy_config.json")
    return True


def reload() -> dict:
    """Сбрасывает кэш и перечитывает файл."""
    _cache["mtime"] = None
    _cache["config"] = None
    return load_config()


def get(path: str, default=None):
    """Доступ по точечному пути: get('titles.fire.price', 100)."""
    if not path:
        return default
    cfg = load_config()
    current = cfg
    for part in str(path).split('.'):
        if not isinstance(current, dict) or part not in current:
            return default
        current = current[part]
    return current
