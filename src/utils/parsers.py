"""
Единый модуль работы с JSON-файлами (ЭТАП 3: мультифлуд).
Все данные бота читаются/пишутся ТОЛЬКО через parsers.

Структура данных:
  data/general_flood_info/users_global.json  — общие поля юзера (профиль)
  data/general_flood_info/admins_global.json — админы ранга 1-2 (действуют во всех флудах)
  data/general_flood_info/system_settings.json — глобальные настройки
  data/flood_personal/{chat_id}/users.json    — поля юзера в конкретном флуде
  data/flood_personal/{chat_id}/admins.json   — персональные админы флуда (ранги 1-3)
  data/flood_personal/{chat_id}/roles_status.json
  data/flood_personal/{chat_id}/system/requests.json

Все функции данных принимают chat_id: int = None.
Если chat_id не передан — используется GENERAL_CHAT_ID (обратная совместимость).
"""

import json
import logging
import os
import shutil
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from config import (
    OWNER_ID, GENERAL_CHAT_ID,
    USERS_GLOBAL_FILE, ADMINS_GLOBAL_FILE, SYSTEM_SETTINGS_GLOBAL_FILE,
    get_flood_dir, get_flood_system_dir, resolve_chat_id,
)

logger = logging.getLogger(__name__)


# ============================================================
# НАБОРЫ ПОЛЕЙ (единые с migrate_data_structure.py)
# ============================================================

# Поля, которые живут глобально (одни на всех флудах)
GLOBAL_USER_FIELDS = {
    'username', 'full_name', 'birthday', 'agreed_to_privacy',
    'notify_norm', 'rating', 'custom_nickname', 'theme', 'avatar_emoji',
    # 🆕 З3 (02.12.2026): геймификация и экономика
    'coins', 'purchased_title',
    # 🆕 webapp (06.12.2026): отключение анимации огня (глобально на юзера)
    'fire_anim_disabled',
    # 🆕 20.12.2026: согласие (Закон РБ №99-З)
    'consent_given', 'consent_date', 'consent_version', 'policy_notice_version',
}

# Поля, которые живут в папке конкретного флуда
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
    # 🆕 З3 (02.12.2026)
    'coins': 0.0,
    'purchased_title': None,
    # 🆕 webapp: анимация огня включена по умолчанию
    'fire_anim_disabled': False,
    'consent_given': False,
    'consent_date': None,
    'consent_version': None,
    'policy_notice_version': None,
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

# Для обратной совместимости (старый код мог импортировать DEFAULT_USER_FIELDS)
DEFAULT_USER_FIELDS = {**DEFAULT_GLOBAL, **DEFAULT_PERSONAL}


# ============================================================
# КЭШ (многоключевой по chat_id)
# ============================================================

_cache = {
    'users': {},        # {chat_key: {uid: {...}}}
    'admins': {},       # {chat_key: {uid: {...}}}
    'roles_status': {}, # {chat_key: {...}}
}


def _chat_key(chat_id: int = None) -> str:
    """Нормализует chat_id в ключ кэша (учитывает контекст флуда)."""
    return str(resolve_chat_id(chat_id))


def clear_cache(chat_id: int = None):
    """
    Сбрасывает кэш.
    Без аргумента — весь (все флуды). С chat_id — только этот флуд.
    """
    global _cache
    if chat_id is None:
        _cache['users'] = {}
        _cache['admins'] = {}
        _cache['roles_status'] = {}
        logger.info("🧹 Кэш JSON сброшен (все флуды)")
        return

    key = _chat_key(chat_id)
    for section in _cache.values():
        section.pop(key, None)
    logger.info(f"🧹 Кэш JSON сброшен (chat_id={key})")


# ============================================================
# ЛОГГЕР ДЛЯ ДЕЙСТВИЙ АДМИНОВ (движковый, вне флудов)
# ============================================================

admin_logger = logging.getLogger('admin_actions')
admin_logger.setLevel(logging.INFO)
from config import DATA_DIR  # noqa: E402  (нужен только для лога)
admin_log_path = os.path.join(DATA_DIR, 'logs', 'admin_actions.log')
os.makedirs(os.path.dirname(admin_log_path), exist_ok=True)
admin_handler = logging.FileHandler(admin_log_path, encoding='utf-8')
admin_handler.setFormatter(logging.Formatter('%(asctime)s - %(message)s'))
admin_logger.addHandler(admin_handler)


# ============================================================
# ПУТИ
# ============================================================

def _users_personal_path(chat_id: int = None) -> str:
    return os.path.join(get_flood_dir(chat_id), 'users.json')


def _admins_personal_path(chat_id: int = None) -> str:
    return os.path.join(get_flood_dir(chat_id), 'admins.json')


def _roles_status_path(chat_id: int = None) -> str:
    return os.path.join(get_flood_dir(chat_id), 'roles_status.json')


def _requests_path(chat_id: int = None) -> str:
    return os.path.join(get_flood_system_dir(chat_id), 'requests.json')


# ============================================================
# БАЗОВЫЕ ФУНКЦИИ (атомарность сохраняется как была)
# ============================================================

def load_json(path: str, default: Any = None) -> Any:
    """Загружает JSON. При ошибке возвращает default, но НЕ затирает файл."""
    if not os.path.exists(path):
        return default if default is not None else {}

    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (json.JSONDecodeError, IOError) as e:
        logger.error(f"❌ Ошибка чтения {path}: {e}")
        # Пытаемся загрузить резервную копию
        backup_path = path + '.bak'
        if os.path.exists(backup_path):
            try:
                with open(backup_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                logger.warning(f"⚠️ Загружена резервная копия {backup_path}")
                return data
            except Exception:
                pass
        return default if default is not None else {}

    return data


def save_json(path, data: Any, retry_delay: float = 1.0) -> bool:
    """Атомарная запись JSON с резервной копией. Принимает str и Path."""
    path = str(path)
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)

        # Создаём резервную копию (если файл существует)
        if os.path.exists(path):
            backup_path = path + '.bak'
            try:
                shutil.copy2(path, backup_path)
            except Exception as e:
                logger.debug(f"Не удалось создать бэкап {path}: {e}")

        # Пишем во временный файл
        tmp_path = path + '.tmp'
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

        # Атомарно заменяем. WinError 5 (файл занят антивирусом/редактором)
        # ретраим: 5 попыток по 1 секунде. После 5 — CRITICAL + raise.
        retryable = False
        last_error = None
        for attempt in range(1, 6):
            try:
                os.replace(tmp_path, path)
                return True
            except OSError as e:
                last_error = e
                winerror = getattr(e, 'winerror', None)
                errno = getattr(e, 'errno', None)
                retryable = (winerror == 5) or (errno in (5, 13))
                if not retryable:
                    break
                if attempt < 5:
                    # 🆕 11.12.2026: промежуточные попытки — DEBUG, чтобы не спамить
                    logger.debug(
                        f"WinError 5 при записи {path} "
                        f"(попытка {attempt}/5), повтор через {retry_delay} с"
                    )
                    time.sleep(retry_delay)

        # Сюда дошли: либо не-WinError5, либо все 5 попыток провалились
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass

        if retryable:
            logger.critical(
                f"❌ КРИТИЧНО: {path} не записан за 5 попыток (WinError 5): {last_error}"
            )
            raise RuntimeError(
                f"Не удалось записать {path} после 5 попыток (WinError 5): {last_error}"
            )

        logger.error(f"❌ Ошибка сохранения {path}: {last_error}")
        return False

    except RuntimeError:
        # наш собственный CRITICAL-выход — пробрасываем наверх
        raise
    except Exception as e:
        # не-OSError (например, json не сериализуется) — старое поведение
        logger.error(f"❌ Ошибка сохранения {path}: {e}")
        try:
            tmp_cleanup = path + '.tmp'
            if os.path.exists(tmp_cleanup):
                os.remove(tmp_cleanup)
        except OSError:
            pass
        return False


# ============================================================
# ПОЛЬЗОВАТЕЛИ (merge global + personal)
# ============================================================

def _normalize_user(user: dict) -> dict:
    for key, default in DEFAULT_USER_FIELDS.items():
        if key not in user:
            user[key] = default
    return user


def load_users(chat_id: int = None) -> Dict[str, dict]:
    """
    Состав флуда = записи в flood_personal/{chat_id}/users.json.
    Профиль (username/birthday/theme/...) подтягивается из users_global.json.
    Юзер, который есть только в global и не состоит в этом флуде, НЕ попадает в список.
    """
    key = _chat_key(chat_id)
    if _cache['users'].get(key) is not None:
        return _cache['users'][key]

    global_data = load_json(USERS_GLOBAL_FILE, default={})
    personal_data = load_json(_users_personal_path(chat_id), default={})

    if not isinstance(global_data, dict):
        global_data = {}
    if not isinstance(personal_data, dict):
        personal_data = {}

    merged = {}
    for uid_str, info in personal_data.items():
        if not isinstance(info, dict):
            continue
        profile = global_data.get(uid_str)
        if not isinstance(profile, dict):
            profile = {}
        record = dict(profile)
        record.update(info)
        merged[uid_str] = _normalize_user(record)

    _cache['users'][key] = merged
    return merged


def save_users(users: Dict[str, dict], chat_id: int = None) -> bool:
    """
    Split на два файла:
      • персональный (этого флуда) — перезаписывается целиком;
      • глобальный — update-merge (не удаляем юзеров других флудов).
    """
    key = _chat_key(chat_id)

    personal_data = {}
    global_updates = {}

    for raw_uid, info in users.items():
        uid_str = str(raw_uid)
        if not isinstance(info, dict):
            logger.warning(f"⚠️ save_users: запись {uid_str} не словарь — пропущена")
            continue

        glob = {field: info.get(field, DEFAULT_GLOBAL[field]) for field in GLOBAL_USER_FIELDS}
        # Неизвестные поля не теряем — кладём в глобальную часть
        for field in set(info.keys()) - GLOBAL_USER_FIELDS - PERSONAL_USER_FIELDS:
            glob[field] = info[field]

        pers = {field: info.get(field, DEFAULT_PERSONAL[field]) for field in PERSONAL_USER_FIELDS}

        global_updates[uid_str] = glob
        personal_data[uid_str] = pers

    # 1) Персональный файл флуда — полная перезапись
    if not save_json(_users_personal_path(chat_id), personal_data):
        logger.error(f"❌ save_users: не удалось записать персональный файл (chat_id={key})")
        return False

    # 2) Глобальный файл — только обновление затронутых юзеров
    existing_global = load_json(USERS_GLOBAL_FILE, default={})
    if not isinstance(existing_global, dict):
        existing_global = {}
    existing_global.update(global_updates)

    if not save_json(USERS_GLOBAL_FILE, existing_global):
        logger.error("❌ save_users: не удалось записать users_global.json (данные флуда сохранены)")
        return False

    _cache['users'][key] = {
        str(uid): _normalize_user(dict(info)) for uid, info in users.items()
    }
    _cache['users'].pop(GLOBAL_USERS_CACHE_KEY, None)
    return True


GLOBAL_USERS_CACHE_KEY = '__global__'


def load_users_global() -> Dict[str, dict]:
    """
    Только глобальные профили (users_global.json), БЕЗ привязки к флуду.
    Нужно для экономики/рейтинга: rating, coins, purchased_title — глобальные.
    """
    key = GLOBAL_USERS_CACHE_KEY
    if _cache['users'].get(key) is not None:
        return _cache['users'][key]

    data = load_json(USERS_GLOBAL_FILE, default={})
    if not isinstance(data, dict):
        data = {}

    result = {}
    for uid_str, info in data.items():
        if not isinstance(info, dict):
            continue
        result[str(uid_str)] = _normalize_user(dict(info))

    _cache['users'][key] = result
    return result


def get_user_global(user_id) -> Optional[dict]:
    """Профиль юзера из users_global.json (без membership-проверки)."""
    user = load_users_global().get(str(user_id))
    if user is None:
        return None
    return _normalize_user(user)


def save_users_global(users: Dict[str, dict]) -> bool:
    """
    Полная запись users_global.json (только глобальные поля).
    Персональные caches флудов сбрасываются, т.к. merge видит global.
    """
    payload = {}
    for raw_uid, info in users.items():
        if not isinstance(info, dict):
            continue
        uid_str = str(raw_uid)
        glob = {field: info.get(field, DEFAULT_GLOBAL[field]) for field in GLOBAL_USER_FIELDS}
        for field in set(info.keys()) - GLOBAL_USER_FIELDS - PERSONAL_USER_FIELDS:
            glob[field] = info[field]
        payload[uid_str] = glob

    ok = save_json(USERS_GLOBAL_FILE, payload)
    if ok:
        _cache['users'] = {}
        _cache['users'][GLOBAL_USERS_CACHE_KEY] = {
            uid: _normalize_user(dict(v)) for uid, v in payload.items()
        }
    return ok


def get_global_profile(user_id) -> Optional[dict]:
    """
    Профиль юзера из users_global.json БЕЗ привязки к флуду.
    Нужен для глобальных проверок (/start, 152-ФЗ) в мультифлуде.
    """
    data = load_json(USERS_GLOBAL_FILE, default={})
    if not isinstance(data, dict):
        return None
    info = data.get(str(user_id))
    if not isinstance(info, dict):
        return None
    record = dict(info)
    return _normalize_user(record)


def get_user(user_id, chat_id: int = None) -> Optional[dict]:
    users = load_users(chat_id)
    user = users.get(str(user_id))
    if user is None:
        return None
    return _normalize_user(user)


def add_user(user_id, username, full_name, role='0', extra='-993',
             changes_count: int = 0, birthday=None, notify_norm: bool = True,
             grace_until: str = None, chat_id: int = None):
    users = load_users(chat_id)
    user_id_str = str(user_id)

    if user_id_str in users:
        return False

    # Сохраняем существующий глобальный профиль (theme, avatar_emoji, rating, birthday...),
    # чтобы регистрация во втором флуде не затёрла его дефолтами
    global_data = load_json(USERS_GLOBAL_FILE, default={})
    existing_profile = global_data.get(user_id_str) if isinstance(global_data, dict) else None

    new_user = dict(DEFAULT_USER_FIELDS)
    if isinstance(existing_profile, dict):
        new_user.update(existing_profile)

    new_user["username"] = username or new_user.get("username", "")
    new_user["full_name"] = full_name or new_user.get("full_name", "")
    new_user["role"] = str(role)
    new_user["extra"] = str(extra)
    new_user["changes_count"] = int(changes_count)
    new_user["birthday"] = birthday if birthday is not None else new_user.get("birthday")
    new_user["notify_norm"] = bool(notify_norm)
    new_user["grace_until"] = grace_until
    new_user.setdefault("custom_nickname", "")

    users[user_id_str] = new_user
    return save_users(users, chat_id)


def remove_user(user_id: int, chat_id: int = None) -> bool:
    """
    Удаляет юзера из персонального файла флуда.
    Глобальный профиль НЕ трогаем: он может использоваться другими флудами.
    """
    key = _chat_key(chat_id)
    personal = load_json(_users_personal_path(chat_id), default={})
    if not isinstance(personal, dict):
        personal = {}

    if str(user_id) not in personal:
        return False

    del personal[str(user_id)]
    if not save_json(_users_personal_path(chat_id), personal):
        return False

    # Сбрасываем кэш этого флуда
    _cache['users'].pop(key, None)
    logger.info(f"🗑️ Пользователь {user_id} удалён из флуда {key}")
    return True


def update_user_role(user_id: int, new_role: str, chat_id: int = None) -> bool:
    users = load_users(chat_id)
    if str(user_id) in users:
        users[str(user_id)]['role'] = new_role
        return save_users(users, chat_id)
    return False


def get_changes_count(user_id: int, chat_id: int = None) -> int:
    users = load_users(chat_id)
    info = users.get(str(user_id))
    if not info or not isinstance(info, dict):
        return 0
    return int(info.get('changes_count', 0))


def increment_changes_count(user_id: int, chat_id: int = None) -> bool:
    users = load_users(chat_id)
    uid_str = str(user_id)
    if uid_str not in users:
        return False
    current = int(users[uid_str].get('changes_count', 0))
    users[uid_str]['changes_count'] = current + 1
    return save_users(users, chat_id)


def reset_changes_count(user_id: int, chat_id: int = None) -> bool:
    users = load_users(chat_id)
    uid_str = str(user_id)
    if uid_str not in users:
        return False
    users[uid_str]['changes_count'] = 0
    return save_users(users, chat_id)


# ======================== ЛЬГОТНЫЙ ПЕРИОД ========================

def set_grace_period(user_id: int, days: int = 4, chat_id: int = None) -> bool:
    users = load_users(chat_id)
    uid_str = str(user_id)
    if uid_str not in users:
        return False

    grace_until = (datetime.now() + timedelta(days=days)).isoformat()
    users[uid_str]['grace_until'] = grace_until
    return save_users(users, chat_id)


# ======================== ДЕНЬ РОЖДЕНИЯ (глобальное поле) ========================

def set_birthday(user_id: int, birthday: str, chat_id: int = None) -> bool:
    """birthday — глобальное поле, но пишем через merge/split (chat_id нужен для чтения)."""
    users = load_users(chat_id)
    uid_str = str(user_id)
    if uid_str not in users:
        return False
    users[uid_str]['birthday'] = birthday
    return save_users(users, chat_id)


def get_birthday(user_id: int, chat_id: int = None) -> Optional[str]:
    users = load_users(chat_id)
    info = users.get(str(user_id))
    if not info or not isinstance(info, dict):
        return None
    return info.get('birthday', None)


def get_users_with_birthday(day: int, month: int, chat_id: int = None) -> List[dict]:
    users = load_users(chat_id)
    result = []
    target = f"{day:02d}.{month:02d}"
    for uid_str, info in users.items():
        if not isinstance(info, dict):
            continue
        bday = info.get('birthday')
        if bday == target:
            try:
                uid = int(uid_str)
            except ValueError:
                continue
            result.append({
                'id': uid,
                'username': info.get('username', ''),
                'full_name': info.get('full_name', ''),
                'role': info.get('role', '0'),
                'birthday': bday,
            })
    return result


# ======================== ПОДПИСКА НА НОРМУ (глобальное поле) ========================

def set_notify_norm(user_id: int, value: bool, chat_id: int = None) -> bool:
    users = load_users(chat_id)
    uid_str = str(user_id)
    if uid_str not in users:
        return False
    users[uid_str]['notify_norm'] = bool(value)
    return save_users(users, chat_id)


def get_notify_norm(user_id: int, chat_id: int = None) -> bool:
    users = load_users(chat_id)
    info = users.get(str(user_id))
    if not info or not isinstance(info, dict):
        return True
    return bool(info.get('notify_norm', True))


# ============================================================
# АДМИНИСТРАТОРЫ (global rank 1-2 + personal rank 1-3)
# ============================================================

def load_admins(chat_id: int = None) -> Dict[str, dict]:
    """
    Merge admins_global.json + flood_personal/{chat_id}/admins.json.
    Эффективный ранг = min(global, personal): меньше число — больше прав.
    """
    key = _chat_key(chat_id)
    if _cache['admins'].get(key) is not None:
        return _cache['admins'][key]

    global_data = load_json(ADMINS_GLOBAL_FILE, default={})
    personal_data = load_json(_admins_personal_path(chat_id), default={})

    if not isinstance(global_data, dict):
        global_data = {}
    if not isinstance(personal_data, dict):
        personal_data = {}

    merged = {}
    for uid_str, info in global_data.items():
        if isinstance(info, dict):
            merged[uid_str] = dict(info)

    for uid_str, info in personal_data.items():
        if not isinstance(info, dict):
            continue
        if uid_str in merged:
            try:
                g_rank = int(merged[uid_str].get('rank', 2))
                p_rank = int(info.get('rank', 2))
            except (ValueError, TypeError):
                g_rank, p_rank = 2, 2
            merged[uid_str]['rank'] = min(g_rank, p_rank)
        else:
            merged[uid_str] = dict(info)

    _cache['admins'][key] = merged
    return merged


def save_admins(admins: Dict[str, dict], chat_id: int = None, scope: str = None) -> bool:
    """
    Пишет админов.
      scope=None        — авто: ранг 1-2 → global, все → personal;
      scope='global'    — только admins_global.json;
      scope='personal'  — только admins.json флуда.
    global-файл пишется целиком: передавай полный список из load_admins(chat_id).
    """
    key = _chat_key(chat_id)
    personal_data = {}
    global_data = {}

    for uid_str, info in admins.items():
        if not isinstance(info, dict):
            continue
        record = {
            'username': info.get('username', ''),
            'full_name': (info.get('full_name', '') or f"User {uid_str}").replace('|', '¦'),
            'rank': int(info.get('rank', 2)),
        }
        personal_data[uid_str] = dict(record)
        if scope == 'global' or (scope is None and record['rank'] <= 2):
            global_data[uid_str] = dict(record)

    ok = True
    if scope in (None, 'personal'):
        ok = save_json(_admins_personal_path(chat_id), personal_data) and ok
    if scope in (None, 'global'):
        ok = save_json(ADMINS_GLOBAL_FILE, global_data) and ok

    if ok:
        _cache['admins'].pop(key, None)
    return ok


def get_admin(user_id: int, chat_id: int = None) -> Optional[dict]:
    admins = load_admins(chat_id)
    info = admins.get(str(user_id))
    if not info or not isinstance(info, dict):
        return None
    return {
        'id': user_id,
        'username': info.get('username', ''),
        'full_name': info.get('full_name', ''),
        'rank': int(info.get('rank', 2)),
    }


def add_admin(user_id: int, username: str = '', full_name: str = '',
              rank: int = 2, chat_id: int = None, scope: str = None) -> bool:
    admins = load_admins(chat_id)
    if str(user_id) in admins:
        return False
    admins[str(user_id)] = {
        'username': username or '',
        'full_name': (full_name or f"User {user_id}").replace('|', '¦'),
        'rank': rank,
    }
    return save_admins(admins, chat_id, scope)


def remove_admin(user_id: int, chat_id: int = None, scope: str = None) -> bool:
    if user_id == OWNER_ID:
        logger.warning(f"⛔ Попытка удалить главного владельца {user_id}")
        return False

    admins = load_admins(chat_id)
    if str(user_id) not in admins:
        return False

    del admins[str(user_id)]
    return save_admins(admins, chat_id, scope)


def set_rank(user_id: int, rank: int, chat_id: int = None, scope: str = None) -> bool:
    if user_id == OWNER_ID:
        return False

    admins = load_admins(chat_id)
    if str(user_id) not in admins:
        return False

    admins[str(user_id)]['rank'] = rank
    return save_admins(admins, chat_id, scope)


# ======================== ВЛАДЕЛЬЦЫ ========================

def get_owner_ids(chat_id: int = None) -> List[int]:
    owners = set()
    if OWNER_ID:
        owners.add(OWNER_ID)

    admins = load_admins(chat_id)
    for uid_str, info in admins.items():
        if isinstance(info, dict):
            try:
                uid_int = int(uid_str)
                if int(info.get('rank', 0)) == 1:
                    owners.add(uid_int)
            except (ValueError, TypeError):
                continue

    return list(owners)


def is_owner(user_id: int, chat_id: int = None) -> bool:
    return user_id in get_owner_ids(chat_id)


def is_admin(user_id: int, chat_id: int = None) -> bool:
    if is_owner(user_id, chat_id):
        return True
    admins = load_admins(chat_id)
    return str(user_id) in admins


def get_admin_rank(user_id: int, chat_id: int = None) -> int:
    if is_owner(user_id, chat_id):
        return 1
    admins = load_admins(chat_id)
    info = admins.get(str(user_id))
    if info and isinstance(info, dict):
        try:
            return int(info.get('rank', 2))
        except (ValueError, TypeError):
            return 2
    return 0


# ============================================================
# ЗАЯВКИ (по флуду)
# ============================================================

def load_requests(chat_id: int = None) -> Dict[str, dict]:
    data = load_json(_requests_path(chat_id), default={})
    if not isinstance(data, dict):
        return {}
    return data


def save_requests(requests: Dict[str, dict], chat_id: int = None) -> bool:
    return save_json(_requests_path(chat_id), requests)


# ============================================================
# НАСТРОЙКИ (глобальные)
# ============================================================

def load_settings() -> dict:
    default = {
        'closed_mode': False,
        'reminder_enabled': True,
        'max_rest_days': 14,
        'call_cooldown': 20,
        'callfal_cooldown': 30,
        'welcome_enabled': True,
        'auto_rest_removal': True,
        'forward_enabled': False,
        'anonymous_mode': False,
        'max_role_changes': 3,
    }
    data = load_json(SYSTEM_SETTINGS_GLOBAL_FILE, default=default)
    if not isinstance(data, dict):
        return default
    return data


def save_settings(settings: dict) -> bool:
    return save_json(SYSTEM_SETTINGS_GLOBAL_FILE, settings)


# ============================================================
# РОЛИ (по флуду)
# ============================================================

def load_roles_status(chat_id: int = None) -> dict:
    key = _chat_key(chat_id)
    if _cache['roles_status'].get(key) is not None:
        return _cache['roles_status'][key]

    data = load_json(_roles_status_path(chat_id), default={})
    if not isinstance(data, dict):
        data = {}

    _cache['roles_status'][key] = data
    return data


def save_roles_status(roles: dict, chat_id: int = None) -> bool:
    key = _chat_key(chat_id)
    if save_json(_roles_status_path(chat_id), roles):
        _cache['roles_status'][key] = roles
        return True
    return False


# ============================================================
# РЕСТЫ (поле флуда)
# ============================================================

def set_rest_status(user_id: int, rest: bool, end_date: str = None, chat_id: int = None) -> bool:
    users = load_users(chat_id)
    uid_str = str(user_id)
    if uid_str not in users:
        return False

    users[uid_str]['rest'] = bool(rest)
    users[uid_str]['rest_end_date'] = end_date if rest else None
    return save_users(users, chat_id)
