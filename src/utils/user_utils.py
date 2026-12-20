"""
Обёртка над parsers.py для обратной совместимости.
Все данные читаются/пишутся через parsers.
ЭТАП 3: все функции принимают chat_id: int = None (по умолчанию GENERAL_CHAT_ID).
"""

import logging

from config import UNSUBSCRIBED_GLOBAL_FILE
from utils import parsers

logger = logging.getLogger(__name__)

# Глобальный файл (общий для всех флудов) — оставлен для совместимости импортов
UNSUBSCRIBED_FILE = UNSUBSCRIBED_GLOBAL_FILE


# ======================== ПОЛЬЗОВАТЕЛИ ========================

def load_users(chat_id: int = None) -> list:
    """Участники флуда с подтянутыми глобальными полями профиля."""
    data = parsers.load_users(chat_id)
    result = []
    for uid_str, info in data.items():
        try:
            uid = int(uid_str)
        except ValueError:
            continue
        result.append({
            'id': uid,
            'username': info.get('username', ''),
            'full_name': info.get('full_name', ''),
            'role': info.get('role', '0'),
            'extra': info.get('extra', '-993'),
            'changes_count': int(info.get('changes_count', 0)),
            'birthday': info.get('birthday', None),
            'notify_norm': bool(info.get('notify_norm', True)),
            'grace_until': info.get('grace_until', None),
            'rest': bool(info.get('rest', False)),
            'rest_end_date': info.get('rest_end_date', None),
            'agreed_to_privacy': bool(info.get('agreed_to_privacy', False)),
            'is_fully_registered': bool(info.get('is_fully_registered', False)),
            'apply_sent': bool(info.get('apply_sent', False)),
            'invite_link': info.get('invite_link', None),
            'invite_expire': info.get('invite_expire', None),
            'rating': float(info.get('rating', 50)),
            'coins': float(info.get('coins', 0.0)),
            'purchased_title': info.get('purchased_title'),
            'fire_anim_disabled': bool(info.get('fire_anim_disabled', False)),
            'consent_given': bool(info.get('consent_given', False)),
            'consent_date': info.get('consent_date'),
            'consent_version': info.get('consent_version'),
            'policy_notice_version': info.get('policy_notice_version'),
        })
    return result


def save_users(users: list, chat_id: int = None) -> bool:
    data = {}
    for u in users:
        uid = u.get('id')
        if uid is None:
            continue
        data[str(uid)] = {
            'username': u.get('username', ''),
            'full_name': u.get('full_name', ''),
            'role': u.get('role', '0'),
            'extra': u.get('extra', '-993'),
            'changes_count': int(u.get('changes_count', 0)),
            'birthday': u.get('birthday', None),
            'notify_norm': bool(u.get('notify_norm', True)),
            'grace_until': u.get('grace_until', None),
            'rest': bool(u.get('rest', False)),
            'rest_end_date': u.get('rest_end_date', None),
            'agreed_to_privacy': bool(u.get('agreed_to_privacy', False)),
            'is_fully_registered': bool(u.get('is_fully_registered', False)),
            'apply_sent': bool(u.get('apply_sent', False)),
            'invite_link': u.get('invite_link', None),
            'invite_expire': u.get('invite_expire', None),
            'rating': float(u.get('rating', 50)),
            'coins': float(u.get('coins', 0.0)),
            'purchased_title': u.get('purchased_title'),
            'fire_anim_disabled': bool(u.get('fire_anim_disabled', False)),
            'consent_given': bool(u.get('consent_given', False)),
            'consent_date': u.get('consent_date'),
            'consent_version': u.get('consent_version'),
            'policy_notice_version': u.get('policy_notice_version'),
        }
    return parsers.save_users(data, chat_id)


def add_user(user_id, username, full_name, role='0', extra='-993',
             changes_count: int = 0,
             birthday=None, notify_norm: bool = True, grace_until: str = None,
             chat_id: int = None) -> bool:
    return parsers.add_user(user_id, username, full_name, role, extra,
                            changes_count, birthday, notify_norm, grace_until,
                            chat_id)


def remove_user(user_id, chat_id: int = None) -> bool:
    return parsers.remove_user(user_id, chat_id)


def get_users_count(chat_id: int = None) -> int:
    return len(parsers.load_users(chat_id))


def get_user_by_id(user_id, chat_id: int = None):
    return parsers.get_user(user_id, chat_id)


def update_user_role(user_id, new_role, chat_id: int = None) -> bool:
    return parsers.update_user_role(user_id, new_role, chat_id)


def get_user_role(user_id, chat_id: int = None):
    user = parsers.get_user(user_id, chat_id)
    return user.get('role', '0') if user else None


def get_users_by_role(role_key, chat_id: int = None) -> list:
    return [u for u in load_users(chat_id) if u.get('role') == role_key]


def get_role_stats(chat_id: int = None) -> dict:
    stats = {}
    for u in load_users(chat_id):
        role = u.get('role', '0')
        stats[role] = stats.get(role, 0) + 1
    return stats


def get_user_role_stats(chat_id: int = None) -> dict:
    return get_role_stats(chat_id)


def get_role_names(chat_id: int = None) -> list:
    return list(set(u.get('role', '0') for u in load_users(chat_id)))


def get_user_info(user_id: int, chat_id: int = None) -> dict:
    try:
        user = parsers.get_user(user_id, chat_id)
        if user:
            return {
                'user_id': user_id,
                'username': user.get('username', ''),
                'full_name': user.get('full_name', ''),
                'role': user.get('role', ''),
            }
        return {'user_id': user_id, 'username': '', 'full_name': '', 'role': ''}
    except Exception as e:
        logger.error(f"Ошибка получения пользователя {user_id}: {e}")
        return {'user_id': user_id, 'username': '', 'full_name': '', 'role': ''}


def is_user_registered(user_id: int, chat_id: int = None) -> bool:
    return parsers.get_user(user_id, chat_id) is not None


# ======================== СМЕНЫ РОЛЕЙ ========================

def get_changes_count(user_id, chat_id: int = None) -> int:
    return parsers.get_changes_count(user_id, chat_id)


def increment_changes_count(user_id, chat_id: int = None) -> bool:
    return parsers.increment_changes_count(user_id, chat_id)


def reset_changes_count(user_id, chat_id: int = None) -> bool:
    return parsers.reset_changes_count(user_id, chat_id)


# ======================== ДЕНЬ РОЖДЕНИЯ ========================

def set_birthday(user_id: int, birthday: str, chat_id: int = None) -> bool:
    return parsers.set_birthday(user_id, birthday, chat_id)


def get_birthday(user_id: int, chat_id: int = None):
    return parsers.get_birthday(user_id, chat_id)


def get_users_with_birthday(day: int, month: int, chat_id: int = None) -> list:
    return parsers.get_users_with_birthday(day, month, chat_id)


# ======================== ПОДПИСКА НА НОРМУ ========================

def set_notify_norm(user_id: int, value: bool, chat_id: int = None) -> bool:
    return parsers.set_notify_norm(user_id, value, chat_id)


def get_notify_norm(user_id: int, chat_id: int = None) -> bool:
    return parsers.get_notify_norm(user_id, chat_id)


# ======================== ЛЬГОТНЫЙ ПЕРИОД (GRACE PERIOD) ========================

def set_grace_period(user_id: int, days: int = 4, chat_id: int = None) -> bool:
    """Устанавливает льготный период, чтобы синхронизация не удалила пользователя."""
    return parsers.set_grace_period(user_id, days, chat_id)


def set_rest_status(user_id: int, rest: bool, end_date: str = None, chat_id: int = None) -> bool:
    return parsers.set_rest_status(user_id, rest, end_date, chat_id)


def set_agreed_to_privacy(user_id: int, value: bool = True, chat_id: int = None) -> bool:
    """Устанавливает флаг согласия с политикой."""
    users = parsers.load_users(chat_id)
    uid_str = str(user_id)
    if uid_str not in users:
        return False
    users[uid_str]['agreed_to_privacy'] = value

    # 🚀 ФИКС: Сохраняем и сбрасываем кэш, чтобы другие модули прочитали свежие данные
    res = parsers.save_users(users, chat_id)
    parsers.clear_cache(None)
    return res


def set_consent(user_id: int, version: str = "2.0", agreed: bool = True,
                chat_id: int = None, notice: bool = False) -> bool:
    """🆕 20.12.2026: фиксирует явное согласие (Закон РБ №99-З)."""
    import datetime as _dt
    users = parsers.load_users_global()
    uid_str = str(user_id)
    if uid_str not in users:
        return False
    user = users[uid_str]
    user['agreed_to_privacy'] = bool(agreed)
    user['consent_given'] = bool(agreed)
    user['consent_version'] = version
    user['consent_date'] = _dt.datetime.now().isoformat(timespec="seconds")
    if notice:
        user['policy_notice_version'] = version
    ok = parsers.save_users_global(users)
    parsers.clear_cache(None)
    return ok


def set_fully_registered(user_id: int, value: bool = True, chat_id: int = None) -> bool:
    users = parsers.load_users(chat_id)
    uid_str = str(user_id)
    if uid_str not in users:
        return False
    users[uid_str]['is_fully_registered'] = value
    return parsers.save_users(users, chat_id)


def set_invite_link(user_id: int, link: str, expire_date: str, chat_id: int = None) -> bool:
    """Сохраняет персональную ссылку и дату её истечения."""
    users = parsers.load_users(chat_id)
    uid_str = str(user_id)
    if uid_str not in users:
        return False
    users[uid_str]['invite_link'] = link
    users[uid_str]['invite_expire'] = expire_date
    return parsers.save_users(users, chat_id)


def set_apply_sent(user_id: int, value: bool = True, chat_id: int = None) -> bool:
    users = parsers.load_users(chat_id)
    uid_str = str(user_id)
    if uid_str not in users:
        return False
    users[uid_str]['apply_sent'] = value
    return parsers.save_users(users, chat_id)


# ======================== ОБНОВЛЕНИЕ ИНФО ИЗ ТЕЛЕГРАМ ========================

def update_user_info(user_id: int, username: str, full_name: str, chat_id: int = None) -> bool:
    """Обновляет username и full_name юзера, если они изменились."""
    users = load_users(chat_id)
    changed = False

    for u in users:
        if u.get('id') == user_id:
            # 🚀 ФИКС: Записываем даже если username=None (чтобы удалить старый ник)
            new_username = username or ''
            new_full_name = full_name or ''

            if u.get('username') != new_username:
                u['username'] = new_username
                changed = True
            if u.get('full_name') != new_full_name:
                u['full_name'] = new_full_name
                changed = True
            break

    if changed:
        return save_users(users, chat_id)
    return True
