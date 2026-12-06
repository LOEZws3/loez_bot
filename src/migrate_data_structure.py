#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
migrate_data_structure.py — ЭТАП 3: миграция data/ под мультифлуд.

Раскладывает текущие плоские файлы в новую структуру:
  data/general_flood_info/      — общее для всех флудов
  data/flood_personal/{chat_id}/ — уникальное для флуда

Запуск (из корня проекта):
    python src/migrate_data_structure.py --dry-run     # только показать план
    python src/migrate_data_structure.py               # выполнить
    python src/migrate_data_structure.py --force       # поверх существующих целевых файлов
    python src/migrate_data_structure.py --chat-id -100...   # другой флуд вместо GENERAL

Что делает:
  1. Стоп-проверка идемпотентности (повторный запуск без --force не пройдёт).
  2. Бэкап всей data/ в data/_pre_migration_backup_<timestamp>/.
  3. Создаёт папки новой структуры.
  4. Split users.json → users_global.json + flood_personal/{gid}/users.json.
  5. Split admins.json → admins_global.json (ранги 1-2) + flood_personal/{gid}/admins.json (все).
  6. Переносит остальные файлы по карте.
  7. Заполняет data/system/floods.json (все юзеры → chat_id, merge без перетирания).
  8. Сверяет количества (до переименования оригиналов).
  9. Переименовывает оригиналы в *.old (НЕ удаляет).
 10. Пишет отчёт в консоль и data/migration.log (без персональных данных).
"""

import argparse
import datetime
import json
import logging
import os
import shutil
import sys
import traceback

# --- Импорт config (папка src должна быть в sys.path) ---
SRC_DIR = os.path.dirname(os.path.abspath(__file__))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

# Windows-консоль по умолчанию cp1251 и падает на эмодзи — принудительно UTF-8
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

from config import (
    DATA_DIR, GENERAL_CHAT_ID,
    GENERAL_FLOOD_INFO_DIR, FLOOD_PERSONAL_DIR, FLOODS_REGISTRY_FILE,
    USERS_GLOBAL_FILE, ADMINS_GLOBAL_FILE, SYSTEM_SETTINGS_GLOBAL_FILE,
    ALIASES_GLOBAL_FILE, UNSUBSCRIBED_GLOBAL_FILE, USERS_HISTORY_GLOBAL_DIR,
    ENGINE_TTS_DIR, get_flood_dir, get_flood_system_dir,
)

logger = logging.getLogger('migration')


# ============================================================
# НАБОРЫ ПОЛЕЙ (единые с parsers.py и планом ЭТАПА 3)
# ============================================================
GLOBAL_USER_FIELDS = {
    'username', 'full_name', 'birthday', 'agreed_to_privacy',
    'notify_norm', 'rating', 'custom_nickname', 'theme', 'avatar_emoji',
    'coins', 'purchased_title',
}

PERSONAL_USER_FIELDS = {
    'role', 'extra', 'changes_count', 'rest', 'rest_end_date',
    'invite_link', 'invite_expire', 'apply_sent', 'grace_until',
    'is_fully_registered',
}

DEFAULT_GLOBAL = {
    'username': '',
    'full_name': '',
    'birthday': None,
    'agreed_to_privacy': False,
    'notify_norm': True,
    'rating': 50.0,
    'custom_nickname': '',
    'theme': 'default',
    'avatar_emoji': '',
    'coins': 0.0,
    'purchased_title': None,
}

DEFAULT_PERSONAL = {
    'role': '0',
    'extra': '-993',
    'changes_count': 0,
    'rest': False,
    'rest_end_date': None,
    'invite_link': None,
    'invite_expire': None,
    'apply_sent': False,
    'grace_until': None,
    'is_fully_registered': False,
}


# ============================================================
# БАЗОВЫЕ ПОМОЩНИКИ
# ============================================================

def read_json(path: str, default=None):
    """Читает JSON. Ошибку парсинга НЕ глотает молча — поднимает исключение."""
    if not os.path.exists(path):
        return default
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)


def write_json_atomic(path: str, data) -> bool:
    """Атомарная запись: tmp + os.replace + .bak (как в parsers.save_json)."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)

        if os.path.exists(path):
            try:
                shutil.copy2(path, path + '.bak')
            except Exception as e:
                logger.warning(f"⚠️ Не удалось создать бэкап {path}: {e}")

        tmp_path = path + '.tmp'
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
        return True
    except Exception as e:
        logger.error(f"❌ Ошибка записи {path}: {e}")
        return False


def load_floods_registry() -> dict:
    data = read_json(FLOODS_REGISTRY_FILE, default={})
    if not isinstance(data, dict):
        logger.warning("⚠️ floods.json не словарь — начинаем с пустого")
        return {}
    return data


def log(msg: str, level: int = logging.INFO):
    # Печатает только logging (у него уже есть console handler) — без дублей
    logger.log(level, msg)


# ============================================================
# АРГУМЕНТЫ
# ============================================================

def parse_args():
    parser = argparse.ArgumentParser(
        description='Миграция data/ под мультифлуд (ЭТАП 3)'
    )
    parser.add_argument('--dry-run', action='store_true',
                        help='только показать план, ничего не писать и не переименовывать')
    parser.add_argument('--force', action='store_true',
                        help='перезаписать существующие целевые файлы и записи floods.json')
    parser.add_argument('--chat-id', type=int, default=None,
                        help='chat_id флуда (по умолчанию GENERAL_CHAT_ID из .env)')
    return parser.parse_args()


# ============================================================
# ШАГИ МИГРАЦИИ
# ============================================================

def build_paths(flood_id: int) -> dict:
    """Старые пути, новые пути и карта переноса."""
    flood_dir = get_flood_dir(flood_id)
    flood_sys = get_flood_system_dir(flood_id)

    old = {
        'users': os.path.join(DATA_DIR, 'users', 'users.json'),
        'admins': os.path.join(DATA_DIR, 'admins', 'admins.json'),
        'roles': os.path.join(DATA_DIR, 'roles', 'roles_status.json'),
        'message_counts': os.path.join(DATA_DIR, 'system', 'message_counts.json'),
        'daily_counts': os.path.join(DATA_DIR, 'system', 'daily_counts.json'),
        'requests': os.path.join(DATA_DIR, 'system', 'requests.json'),
        'warns': os.path.join(DATA_DIR, 'system', 'warns.json'),
        'norm_history': os.path.join(DATA_DIR, 'system', 'norm_history.json'),
        'free_role_ids': os.path.join(DATA_DIR, 'system', 'free_role_ids.json'),
        'leftdata': os.path.join(DATA_DIR, 'system', 'leftdata.json'),
        'settings': os.path.join(DATA_DIR, 'system', 'system_settings.json'),
        'aliases': os.path.join(DATA_DIR, 'users', 'aliases.json'),
        'unsubscribed': os.path.join(DATA_DIR, 'users', 'unsubscribed_calls.json'),
    }

    # Файлы флуда (корень и system/)
    flood_files = {
        'roles': os.path.join(flood_dir, 'roles_status.json'),
        'message_counts': os.path.join(flood_dir, 'message_counts.json'),
        'daily_counts': os.path.join(flood_dir, 'daily_counts.json'),
        'requests': os.path.join(flood_sys, 'requests.json'),
        'warns': os.path.join(flood_sys, 'warns.json'),
        'norm_history': os.path.join(flood_sys, 'norm_history.json'),
        'free_role_ids': os.path.join(flood_sys, 'free_role_ids.json'),
        'leftdata': os.path.join(flood_sys, 'leftdata.json'),
    }

    # Глобальные файлы
    global_files = {
        'settings': SYSTEM_SETTINGS_GLOBAL_FILE,
        'aliases': ALIASES_GLOBAL_FILE,
        'unsubscribed': UNSUBSCRIBED_GLOBAL_FILE,
    }

    return {
        'flood_id': flood_id,
        'flood_dir': flood_dir,
        'flood_sys': flood_sys,
        'old': old,
        'flood_files': flood_files,
        'global_files': global_files,
        'old_history_dir': os.path.join(DATA_DIR, 'users_history'),
        'old_tts_dir': os.path.join(DATA_DIR, 'tts'),
    }


def check_idempotency(paths: dict, force: bool) -> bool:
    """Возвращает True, если можно продолжать."""
    markers = [
        USERS_GLOBAL_FILE,
        os.path.join(paths['flood_dir'], 'users.json'),
        FLOODS_REGISTRY_FILE,
    ]
    existing = [p for p in markers if os.path.exists(p)]

    if existing and not force:
        log("⛔ СТОП: целевые файлы уже существуют:")
        for p in existing:
            log(f"   • {p}")
        log("   Похоже, миграция уже выполнялась. Нужна повторная? "
            "Запусти с --force (данные будут перезаписаны, оригиналы останутся в .old).")
        return False

    if existing and force:
        log("⚠️ --force: существующие целевые файлы будут перезаписаны.")
    return True


def backup_data(dry_run: bool) -> str:
    """Копирует всю data/ в data/_pre_migration_backup_<ts>/."""
    timestamp = datetime.datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
    backup_dir = os.path.join(DATA_DIR, f'_pre_migration_backup_{timestamp}')

    if dry_run:
        log(f"📦 [dry-run] бэкап был бы создан: {backup_dir}")
        return backup_dir

    # not exist_ok: если вдруг папка есть — не затираем
    shutil.copytree(
        DATA_DIR, backup_dir,
        ignore=shutil.ignore_patterns(
            '_pre_migration_backup_*', '*.tmp', '*.old',
            'flood_personal', 'general_flood_info', 'migration.log',
        ),
    )
    log(f"📦 Бэкап создан: {backup_dir}")
    return backup_dir


def ensure_target_dirs(paths: dict, dry_run: bool):
    dirs = [
        GENERAL_FLOOD_INFO_DIR,
        USERS_HISTORY_GLOBAL_DIR,
        FLOOD_PERSONAL_DIR,
        paths['flood_dir'],
        paths['flood_sys'],
        ENGINE_TTS_DIR,
    ]
    for d in dirs:
        if dry_run:
            if os.path.isdir(d):
                log(f"📁 [dry-run] папка уже есть: {d}")
            else:
                log(f"📁 [dry-run] была бы создана папка: {d}")
            continue
        os.makedirs(d, exist_ok=True)


def split_users(paths: dict, dry_run: bool) -> dict:
    """users.json → users_global.json + flood_personal/{gid}/users.json."""
    src = paths['old']['users']
    if not os.path.exists(src):
        log("⚠️ users.json не найден — split пропущен (новые файлы будут пустыми)")
        return {'global': {}, 'personal': {}, 'unknown_fields': set()}

    data = read_json(src, default={})
    if not isinstance(data, dict):
        raise ValueError(f'users.json — не словарь: {type(data)}')

    global_users = {}
    personal_users = {}
    unknown_fields = set()

    for uid_str, info in data.items():
        if not isinstance(info, dict):
            logger.warning(f"⚠️ Пользователь {uid_str}: запись не словарь — пропущен")
            continue

        unknown_fields.update(set(info.keys()) - GLOBAL_USER_FIELDS - PERSONAL_USER_FIELDS)

        g = {field: info.get(field, DEFAULT_GLOBAL[field]) for field in GLOBAL_USER_FIELDS}
        p = {field: info.get(field, DEFAULT_PERSONAL[field]) for field in PERSONAL_USER_FIELDS}

        # Неизвестные поля не теряем: кладём в global
        for field in set(info.keys()) - GLOBAL_USER_FIELDS - PERSONAL_USER_FIELDS:
            g[field] = info[field]

        global_users[uid_str] = g
        personal_users[uid_str] = p

    if unknown_fields:
        log(f"⚠️ Неизвестные поля (уйдут в users_global): {', '.join(sorted(unknown_fields))}")

    log(f"👥 users: {len(data)} записей → global {len(global_users)} / personal {len(personal_users)}")

    if not dry_run:
        if not write_json_atomic(USERS_GLOBAL_FILE, global_users):
            raise IOError(f"не удалось записать {USERS_GLOBAL_FILE}")
        if not write_json_atomic(os.path.join(paths['flood_dir'], 'users.json'), personal_users):
            raise IOError("не удалось записать flood users.json")
    else:
        log(f"👥 [dry-run] записал бы: {USERS_GLOBAL_FILE} ({len(global_users)})")
        log(f"👥 [dry-run] записал бы: {os.path.join(paths['flood_dir'], 'users.json')} ({len(personal_users)})")

    return {'global': global_users, 'personal': personal_users, 'unknown_fields': unknown_fields}


def split_admins(paths: dict, dry_run: bool) -> dict:
    """admins.json → admins_global.json (1-2) + flood admins.json (все)."""
    src = paths['old']['admins']
    if not os.path.exists(src):
        log("⚠️ admins.json не найден — split пропущен")
        return {'global': {}, 'personal': {}}

    data = read_json(src, default={})
    if not isinstance(data, dict):
        raise ValueError(f'admins.json — не словарь: {type(data)}')

    global_admins = {}
    personal_admins = {}

    for uid_str, info in data.items():
        if not isinstance(info, dict):
            logger.warning(f"⚠️ Админ {uid_str}: запись не словарь — пропущен")
            continue

        record = {
            'username': info.get('username', ''),
            'full_name': info.get('full_name', ''),
            'rank': int(info.get('rank', 2)),
        }
        personal_admins[uid_str] = record
        if record['rank'] <= 2:
            global_admins[uid_str] = dict(record)

    log(f"🛡️ admins: {len(data)} записей → global(1-2) {len(global_admins)} / personal {len(personal_admins)}")

    if not dry_run:
        if not write_json_atomic(ADMINS_GLOBAL_FILE, global_admins):
            raise IOError(f"не удалось записать {ADMINS_GLOBAL_FILE}")
        if not write_json_atomic(os.path.join(paths['flood_dir'], 'admins.json'), personal_admins):
            raise IOError("не удалось записать flood admins.json")
    else:
        log(f"🛡️ [dry-run] записал бы: {ADMINS_GLOBAL_FILE} ({len(global_admins)})")
        log(f"🛡️ [dry-run] записал бы: {os.path.join(paths['flood_dir'], 'admins.json')} ({len(personal_admins)})")

    return {'global': global_admins, 'personal': personal_admins}


def move_simple_files(paths: dict, dry_run: bool) -> dict:
    """Переносит остальные JSON-файлы по карте."""
    counts = {}
    mapping = {}
    mapping.update(paths['flood_files'])
    mapping.update(paths['global_files'])

    for key, target in mapping.items():
        src = paths['old'][key]
        if not os.path.exists(src):
            log(f"➖ {key}: исходника нет, пропуск")
            continue

        data = read_json(src, default={})
        if isinstance(data, dict):
            counts[key] = len(data)
        elif isinstance(data, list):
            counts[key] = len(data)
        else:
            counts[key] = 1

        if dry_run:
            log(f"➡️ [dry-run] {key}: {src} → {target} (записей: {counts[key]})")
            continue

        if not write_json_atomic(target, data):
            raise IOError(f"не удалось записать {target}")
        log(f"➡️ {key}: {src} → {target} (записей: {counts[key]})")

    return counts


def migrate_users_history(paths: dict, dry_run: bool):
    src_dir = paths['old_history_dir']
    if not os.path.isdir(src_dir):
        log("➖ users_history/: папки нет, пропуск")
        return 0

    files = [f for f in os.listdir(src_dir) if f.endswith('.json')]
    if dry_run:
        log(f"➡️ [dry-run] users_history/: {len(files)} файлов → {USERS_HISTORY_GLOBAL_DIR}")
        return len(files)

    os.makedirs(USERS_HISTORY_GLOBAL_DIR, exist_ok=True)
    copied = 0
    for name in files:
        src_file = os.path.join(src_dir, name)
        dst_file = os.path.join(USERS_HISTORY_GLOBAL_DIR, name)
        shutil.copy2(src_file, dst_file)
        copied += 1
    log(f"➡️ users_history/: {copied} файлов → {USERS_HISTORY_GLOBAL_DIR}")
    return copied


def migrate_tts(paths: dict, dry_run: bool):
    src_dir = paths['old_tts_dir']
    if not os.path.isdir(src_dir):
        log("➖ tts/: папки нет, пропуск")
        return

    if dry_run:
        log(f"➡️ [dry-run] tts/ → {ENGINE_TTS_DIR}")
        return

    os.makedirs(ENGINE_TTS_DIR, exist_ok=True)
    for name in os.listdir(src_dir):
        src_item = os.path.join(src_dir, name)
        dst_item = os.path.join(ENGINE_TTS_DIR, name)
        if os.path.isdir(src_item):
            if not os.path.exists(dst_item):
                shutil.copytree(src_item, dst_item)
        elif not os.path.exists(dst_item):
            shutil.copy2(src_item, dst_item)
    log(f"➡️ tts/ → {ENGINE_TTS_DIR}")


def fill_floods_registry(flood_id: int, user_ids, dry_run: bool, force: bool) -> dict:
    """Все текущие юзеры → chat_id. Существующие записи не перетираем (кроме --force)."""
    registry = load_floods_registry()
    added = 0
    kept = 0
    overwritten = 0

    for uid_str in user_ids:
        if uid_str in registry and not force:
            kept += 1
            continue
        if uid_str in registry and force:
            overwritten += 1
        registry[uid_str] = str(flood_id)
        added += 1

    log(f"🗺️ floods.json: +{added} записей, сохранено существующих {kept}, перезаписано {overwritten}")

    if dry_run:
        log(f"🗺️ [dry-run] записал бы: {FLOODS_REGISTRY_FILE} (всего {len(registry)})")
        return registry

    if not write_json_atomic(FLOODS_REGISTRY_FILE, registry):
        raise IOError(f"не удалось записать {FLOODS_REGISTRY_FILE}")
    return registry


def verify_counts(paths: dict, expected: dict):
    """Сверяет количества в новых файлах с ожидаемыми. Бросает исключение при расхождении."""
    checks = [
        ('users_global', USERS_GLOBAL_FILE, expected.get('users')),
        ('flood users', os.path.join(paths['flood_dir'], 'users.json'), expected.get('users')),
        ('admins_global', ADMINS_GLOBAL_FILE, expected.get('admins_global')),
        ('flood admins', os.path.join(paths['flood_dir'], 'admins.json'), expected.get('admins_personal')),
        ('roles', paths['flood_files']['roles'], expected.get('roles')),
        ('requests', paths['flood_files']['requests'], expected.get('requests')),
    ]

    problems = []
    for name, path, exp in checks:
        if exp is None:
            continue
        if not os.path.exists(path):
            problems.append(f"{name}: файл не создан ({path})")
            continue
        data = read_json(path, default={})
        got = len(data) if isinstance(data, (dict, list)) else 1
        status = "OK" if got == exp else "MISMATCH"
        log(f"🔎 {name}: {got} / ожидалось {exp} — {status}")
        if got != exp:
            problems.append(f"{name}: {got} != {exp}")

    if problems:
        raise ValueError("Сверка количеств провалилась: " + "; ".join(problems))


def rename_originals_to_old(paths: dict, dry_run: bool):
    """Переименовывает исходные файлы/папки в *.old (не удаляет)."""
    sources = list(paths['old'].values()) + [paths['old_history_dir'], paths['old_tts_dir']]

    for src in sources:
        if not os.path.exists(src):
            continue

        target = src + '.old'
        if os.path.exists(target):
            stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
            target = f"{src}.old_{stamp}"

        if dry_run:
            log(f"🏷️ [dry-run] {src} → {target}")
            continue

        try:
            os.replace(src, target)
            log(f"🏷️ {src} → {target}")
        except Exception as e:
            logger.error(f"❌ Не удалось переименовать {src}: {e}")


# ============================================================
# MAIN
# ============================================================

def setup_logging(dry_run: bool):
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    logger.addHandler(console)

    if not dry_run:
        log_path = os.path.join(DATA_DIR, 'migration.log')
        os.makedirs(DATA_DIR, exist_ok=True)
        file_handler = logging.FileHandler(log_path, encoding='utf-8')
        file_handler.setFormatter(fmt)
        logger.addHandler(file_handler)
        logger.info(f"📝 Лог миграции: {log_path}")


def main() -> int:
    args = parse_args()
    setup_logging(args.dry_run)

    flood_id = args.chat_id if args.chat_id is not None else GENERAL_CHAT_ID

    log("=" * 60)
    log("🔄 МИГРАЦИЯ data/ ПОД МУЛЬТИФЛУД (ЭТАП 3)")
    log(f"   Режим: {'DRY-RUN (ничего не пишем)' if args.dry_run else 'БОЕВОЙ'}")
    log(f"   chat_id флуда: {flood_id}")
    log(f"   DATA_DIR: {DATA_DIR}")
    log("=" * 60)

    if not flood_id:
        log("⛔ GENERAL_CHAT_ID не задан — укажи --chat-id")
        return 1

    paths = build_paths(flood_id)

    if not check_idempotency(paths, args.force):
        return 2

    if not args.dry_run:
        backup_data(dry_run=False)
    else:
        backup_data(dry_run=True)

    ensure_target_dirs(paths, args.dry_run)

    expected = {}
    try:
        users_result = split_users(paths, args.dry_run)
        expected['users'] = len(users_result['global'])

        admins_result = split_admins(paths, args.dry_run)
        expected['admins_global'] = len(admins_result['global'])
        expected['admins_personal'] = len(admins_result['personal'])

        simple_counts = move_simple_files(paths, args.dry_run)
        expected['roles'] = simple_counts.get('roles')
        expected['requests'] = simple_counts.get('requests')

        migrate_users_history(paths, args.dry_run)
        migrate_tts(paths, args.dry_run)

        fill_floods_registry(flood_id, users_result['global'].keys(),
                             args.dry_run, args.force)

        if not args.dry_run:
            verify_counts(paths, expected)
            rename_originals_to_old(paths, dry_run=False)
        else:
            log("🔎 [dry-run] сверка количеств пропущена (файлы не создаются)")
            rename_originals_to_old(paths, dry_run=True)

    except Exception as e:
        logger.error(f"❌ МИГРАЦИЯ ПРЕРВАНА: {e}")
        logger.error(traceback.format_exc())
        log("   Оригиналы НЕ переименованы (если ошибка до шага сверки).")
        log(f"   Бэкап: см. data/_pre_migration_backup_*")
        return 3

    log("=" * 60)
    if args.dry_run:
        log("✅ DRY-RUN завершён. Ничего не записано. Запусти без --dry-run, чтобы применить.")
    else:
        log("✅ МИГРАЦИЯ ЗАВЕРШЕНА.")
        log("   Старые файлы переименованы в *.old (НЕ удалены).")
        log("   ⚠️ Не запускай бота до этапа C: parsers.py ещё смотрит на старые пути.")
    log("=" * 60)
    return 0


if __name__ == '__main__':
    sys.exit(main())
