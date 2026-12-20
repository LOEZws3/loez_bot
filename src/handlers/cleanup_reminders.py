"""Callback «⏭ Скип» для напоминаний о чистке (12.12.2026)."""

import logging

from aiogram import F, Router
from aiogram.types import CallbackQuery

from utils import parsers
from utils.cleanup_reminders import REMINDER_KEY, get_state
from utils.settings_utils import load_settings, save_settings

logger = logging.getLogger(__name__)
router = Router(name="cleanup_reminders")


def _is_admin(user_id) -> bool:
    try:
        return int(parsers.get_admin_rank(user_id)) in (1, 2)
    except Exception:
        return False


@router.callback_query(F.data.startswith("cleanup_skip_"))
async def cleanup_skip_callback(callback: CallbackQuery):
    if not callback.from_user or not _is_admin(callback.from_user.id):
        await callback.answer("⛔ Только администрация", show_alert=True)
        return

    settings = load_settings()
    state = get_state(settings)
    if not state.get("window_start"):
        await callback.answer("Окно чистки уже закрыто", show_alert=True)
        return

    state["skipped"] = True
    settings[REMINDER_KEY] = state
    save_settings(settings)
    logger.info(
        f"🧹 cleanup reminder: skipped (window={state.get('window_start')}, "
        f"by={callback.from_user.id})"
    )

    await callback.answer("⏭ Напоминания отключены до конца окна")
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
