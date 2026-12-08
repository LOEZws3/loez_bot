"""
Приватность: скрываем личные данные от незарегистрированных (08.12.2026).

Зарегистрирован = у юзера есть роль (`role` не None/''/'0'/0).
Админ/владелец (rank 1-2) видит всё. Своя карточка видна всегда.
"""

import logging

from utils import parsers

logger = logging.getLogger(__name__)

MASK_NAME = 'Участник'
MASK_TEXT = '🔒 Скрыто'

PERSONAL_KEYS = (
    'id', 'username', 'full_name', 'custom_nickname', 'birthday',
    'invite_link', 'invite_expire', 'extra', 'owner_id', 'coins',
    'purchased_title', 'title_name', 'title_emoji', 'title_css',
)


def _role(user_id) -> str:
    try:
        user = parsers.get_user(user_id)
        return str((user or {}).get('role') or '')
    except Exception as e:
        logger.debug(f"privacy._role({user_id}): {e}")
        return ''


def is_registered(user_id) -> bool:
    """Есть роль = зарегистрирован."""
    return _role(user_id) not in ('', '0', 'None')


def is_admin_viewer(user_id) -> bool:
    try:
        return int(parsers.get_admin_rank(user_id)) in (1, 2)
    except Exception:
        return False


def sees_personal(viewer_id) -> bool:
    """Может ли зритель видеть чужие личные данные."""
    if viewer_id is None:
        return False
    return is_registered(viewer_id) or is_admin_viewer(viewer_id)


def mask_top_row(row: dict, viewer_id):
    """Строка топа: своя или для «зрячего» зрителя — как есть, иначе обезличить."""
    if not isinstance(row, dict):
        return row
    if str(row.get('id')) == str(viewer_id) or sees_personal(viewer_id):
        return row

    masked = {'name': MASK_NAME, 'masked': True}
    for key in ('rating', 'count', 'place', 'count_in_week'):
        if key in row:
            masked[key] = row[key]
    return masked


def mask_role(role: dict, viewer_id):
    """Убрать владельца/extra из карточки роли для незарегистрированного зрителя."""
    if not isinstance(role, dict) or sees_personal(viewer_id):
        return role
    masked = dict(role)
    for key in ('owner_id', 'username', 'extra'):
        masked.pop(key, None)
    return masked


def mask_user(user: dict, viewer_id):
    """Полная маска карточки чужого юзера (если нужна)."""
    if not isinstance(user, dict):
        return user
    if str(user.get('id')) == str(viewer_id) or sees_personal(viewer_id):
        return user
    masked = {'name': MASK_NAME, 'masked': True}
    for key in ('rating', 'role', 'rest'):
        if key in user:
            masked[key] = user[key]
    return masked
