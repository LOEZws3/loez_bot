"""
Команда /checknorm — проверка нормы сообщений.
"""

import os
import time
import asyncio
import datetime
import html
import logging
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.exceptions import TelegramBadRequest

from config import GENERAL_CHAT_ID
from utils.admin_utils import is_admin, get_admin_rank
from utils.user_utils import load_users, get_user_by_id, update_user_info
from utils.norm_utils import (
    CATEGORY_GOOD, CATEGORY_WARN, CATEGORY_BAN,
)
from utils.counters import get_message_count, is_new_user
from utils.flood_resolver import is_known_flood
from utils.text_utils import esc
from utils.settings_utils import (
    get_messages_norm, get_messages_norm_low,
    get_warns_accumulate,
    get_checknorm_time_window_enabled,
)

logger = logging.getLogger(__name__)
router = Router()


class CheckNormStates(StatesGroup):
    choosing = State()
    preview = State()
    iris_check = State()


CHECKNORM_COOLDOWN = {}
CHECKNORM_COOLDOWN_SECONDS = 300
FSM_TIMEOUT = 900
ACTIVE_SESSIONS = {}
CHECKNORM_STARTED_AT = 0

WARN_MINUTES_DEFAULT = 6 * 24 * 60
WARN_MINUTES_ACCUMULATE = 21 * 24 * 60
BAN_MINUTES = 90 * 24 * 60

CHECKNORM_ITEMS_PER_PAGE = 10


def _cleanup_session(admin_id: int):
    if admin_id in ACTIVE_SESSIONS:
        del ACTIVE_SESSIONS[admin_id]


def _has_active_sessions() -> bool:
    return len(ACTIVE_SESSIONS) > 0


async def _safe_answer(callback: CallbackQuery, text: str = None, show_alert: bool = False):
    try:
        await callback.answer(text=text, show_alert=show_alert)
    except TelegramBadRequest as e:
        if "query is too old" not in str(e):
            logger.warning(f"Ошибка callback.answer: {e}")
    except Exception as e:
        logger.warning(f"Неизвестная ошибка callback.answer: {e}")


def _get_mention(user_id: int, full_name: str, username: str = None) -> str:
    safe_name = esc(full_name or f"ID {user_id}")
    if username:
        return f'<a href="tg://user?id={user_id}">{safe_name} (@{esc(username)})</a>'
    return f'<a href="tg://user?id={user_id}">{safe_name}</a> (ID: <code>{user_id}</code>)'


def _build_checklist_keyboard(admin_id: int) -> InlineKeyboardMarkup:
    session = ACTIVE_SESSIONS.get(admin_id, {})
    selected = session.get('selected', set())
    users_by_cat = session.get('users_by_cat', {})
    current_page = session.get('page', 0)

    all_users = {u['id']: u for u in load_users()}

    targets = []
    for uid, count in users_by_cat.get(CATEGORY_WARN, []):
        targets.append((uid, count, "⚠️ ВАРН"))
    for uid, count in users_by_cat.get(CATEGORY_BAN, []):
        targets.append((uid, count, "🚫 БАН"))

    if not targets:
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="checknorm_cancel")]
        ])

    total_pages = (len(targets) + CHECKNORM_ITEMS_PER_PAGE - 1) // CHECKNORM_ITEMS_PER_PAGE
    current_page = max(0, min(current_page, total_pages - 1))
    start_idx = current_page * CHECKNORM_ITEMS_PER_PAGE
    end_idx = start_idx + CHECKNORM_ITEMS_PER_PAGE
    page_targets = targets[start_idx:end_idx]

    buttons = []
    current_cat_header = None
    for uid, count, cat in page_targets:
        if cat != current_cat_header:
            buttons.append([InlineKeyboardButton(text=f"{cat}:", callback_data="checknorm_ignore")])
            current_cat_header = cat

        user = all_users.get(uid, {})
        username = user.get('username')
        full_name = user.get('full_name', f'ID {uid}')

        if username:
            display_name = f"{full_name} (@{username})"
        else:
            display_name = full_name

        if len(display_name) > 30:
            display_name = display_name[:27] + "..."

        mark = "✅" if uid in selected else "❌"

        buttons.append([InlineKeyboardButton(
            text=f"{mark} {display_name} ({count})",
            callback_data=f"checknorm_toggle_{uid}"
        )])

    nav_row = []
    if current_page > 0:
        nav_row.append(InlineKeyboardButton(text="◀️ Назад", callback_data=f"checknorm_page_{current_page - 1}"))
    nav_row.append(InlineKeyboardButton(text=f"📄 {current_page + 1}/{total_pages}", callback_data="checknorm_ignore"))
    if current_page < total_pages - 1:
        nav_row.append(InlineKeyboardButton(text="Вперёд ▶️", callback_data=f"checknorm_page_{current_page + 1}"))

    if nav_row:
        buttons.append(nav_row)

    buttons.append([InlineKeyboardButton(text="📋 Показать итог", callback_data="checknorm_preview")])
    buttons.append([InlineKeyboardButton(text="❌ Отмена", callback_data="checknorm_cancel")])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def _build_preview(admin_id: int) -> str:
    session = ACTIVE_SESSIONS.get(admin_id, {})
    selected = session.get('selected', set())
    users_by_cat = session.get('users_by_cat', {})

    all_users = {u['id']: u for u in load_users()}

    warn_users = [u for u in users_by_cat.get(CATEGORY_WARN, []) if u[0] in selected]
    ban_users = [u for u in users_by_cat.get(CATEGORY_BAN, []) if u[0] in selected]
    excluded = (
            [u for u in users_by_cat.get(CATEGORY_WARN, []) if u[0] not in selected] +
            [u for u in users_by_cat.get(CATEGORY_BAN, []) if u[0] not in selected]
    )

    text = "📋 <b>ИТОГ ЧИСТКИ</b>\n\n"

    if excluded:
        text += f"✅ <b>Исключены ({len(excluded)}):</b>\n"
        for uid, count in excluded[:10]:
            user = all_users.get(uid, {})
            text += f"• {_get_mention(uid, user.get('full_name', ''), user.get('username'))}\n"
        if len(excluded) > 10:
            text += f"... и ещё {len(excluded) - 10}\n"
        text += "\n"

    if warn_users:
        text += f"⚠️ <b>Получат ВАРН ({len(warn_users)}):</b>\n"
        for uid, count in warn_users[:15]:
            user = all_users.get(uid, {})
            text += f"• {_get_mention(uid, user.get('full_name', ''), user.get('username'))} — {count} соо\n"
        if len(warn_users) > 15:
            text += f"... и ещё {len(warn_users) - 15}\n"
        text += "\n"

    if ban_users:
        text += f"🚫 <b>Получат БАН ({len(ban_users)}):</b>\n"
        for uid, count in ban_users[:15]:
            user = all_users.get(uid, {})
            text += f"• {_get_mention(uid, user.get('full_name', ''), user.get('username'))} — {count} соо\n"
        if len(ban_users) > 15:
            text += f"... и ещё {len(ban_users) - 15}\n"

    return text


def _build_preview_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Изменить", callback_data="checknorm_edit")],
        [InlineKeyboardButton(text="✅ Подтвердить", callback_data="checknorm_confirm")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="checknorm_cancel")],
    ])


def _consume_cleanup_pass(uid) -> bool:
    """
    🆕 12.12.2026: пропуск чистки (расходник cleanup_pass).
    Списываем товар только когда читы включены; иначе санкция как обычно.
    """
    try:
        from utils.settings_utils import get_setting
        if not get_setting('cheats_enabled', False):
            return False
        from utils import economy
        if economy.consume_item(uid, 'cleanup_pass'):
            logger.info(f"🎟️ cleanup_pass: {uid}")
            return True
    except Exception as e:
        logger.error(f"❌ cleanup_pass check({uid}): {e}")
    return False


def _build_commands(admin_id: int) -> list:
    session = ACTIVE_SESSIONS.get(admin_id, {})
    selected = session.get('selected', set())
    users_by_cat = session.get('users_by_cat', {})

    all_users = {u['id']: u for u in load_users()}
    warns_accumulate = get_warns_accumulate()
    warn_minutes = WARN_MINUTES_ACCUMULATE if warns_accumulate else WARN_MINUTES_DEFAULT
    warn_days = warn_minutes // (24 * 60)
    ban_days = BAN_MINUTES // (24 * 60)

    commands = []

    for uid, count in users_by_cat.get(CATEGORY_WARN, []):
        if uid not in selected:
            continue
        if _consume_cleanup_pass(uid):
            continue
        user = all_users.get(uid, {})
        username = user.get('username')
        target = f"@{username}" if username else str(uid)
        commands.append(f"Варн {warn_days} дней {target}\nНеактив")

    for uid, count in users_by_cat.get(CATEGORY_BAN, []):
        if uid not in selected:
            continue
        if _consume_cleanup_pass(uid):
            continue
        user = all_users.get(uid, {})
        username = user.get('username')
        target = f"@{username}" if username else str(uid)
        commands.append(f"Бан {ban_days} дней {target}\nНеактив")

    return commands


def _build_summary(users_by_cat: dict, norm: int, norm_low: int) -> str:
    """Сводка: наказываемые + кто в расчёт не входит (но виден админу)."""
    return (
        f"📊 <b>Проверка нормы за неделю</b>\n"
        f"Норма: <b>{norm}</b> · НПНДБ: <b>{norm_low}</b>\n\n"
        f"⚠️ Варн: <b>{len(users_by_cat.get(CATEGORY_WARN, []))}</b>\n"
        f"🚫 Бан: <b>{len(users_by_cat.get(CATEGORY_BAN, []))}</b>\n"
        f"✅ Хороших: <b>{len(users_by_cat.get(CATEGORY_GOOD, []))}</b>\n\n"
        f"<i>В расчёт наказаний не идут:</i>\n"
        f"👶 Нью (&lt;7 дней): {len(users_by_cat.get('new', []))}\n"
        f"⏳ Рест: {len(users_by_cat.get('rest', []))}\n"
        f"⭕ Без роли: {len(users_by_cat.get('no_role', []))}"
    )


@router.message(Command('checknorm', 'чекнорм', 'проверка_нормы', 'чистка'))
async def cmd_checknorm(message: Message, state: FSMContext = None):
    user_id = message.from_user.id

    if not (message.chat.id == GENERAL_CHAT_ID or is_known_flood(message.chat.id)):
        await message.answer("⛔ Эта команда доступна только во флуд-чате.")
        return

    if not is_admin(user_id):
        await message.answer("⛔ Доступ запрещён.")
        return

    if get_checknorm_time_window_enabled():
        from utils.settings_utils import get_setting
        from utils.time_utils import now_msk as _now_msk
        from datetime import datetime as _dt

        day_ru = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
        cleanup_day = int(get_setting('cleanup_day', 5)) % 7
        cleanup_hour = int(get_setting('cleanup_hour', 20)) % 24
        now = _now_msk()
        if not (now.weekday() == cleanup_day and now.hour == cleanup_hour):
            await message.answer(
                f"⏰ <b>Чистка доступна только в {day_ru[cleanup_day]} "
                f"с {cleanup_hour:02d}:00 до {(cleanup_hour + 1) % 24:02d}:00 МСК.</b>\n\nПопробуйте позже.",
                parse_mode="HTML"
            )
            return

    rank = get_admin_rank(user_id)
    if rank == 2:
        now = time.time()
        last = CHECKNORM_COOLDOWN.get(user_id, 0)
        if now - last < CHECKNORM_COOLDOWN_SECONDS:
            remaining = int(CHECKNORM_COOLDOWN_SECONDS - (now - last))
            await message.answer(f"⏳ Подождите {remaining} сек перед следующим запуском.")
            return
        CHECKNORM_COOLDOWN[user_id] = now

    norm = get_messages_norm()
    norm_low = get_messages_norm_low()

    users = load_users()
    users_by_cat = {
        CATEGORY_WARN: [], CATEGORY_BAN: [], CATEGORY_GOOD: [],
        'new': [], 'rest': [], 'no_role': [],
    }

    for u in users:
        uid = u.get('id')
        if not uid:
            continue

        count = get_message_count(uid)

        # Нет роли = ещё не принят. Не наказываем, но показываем в сводке.
        role = u.get('role')
        if not role or str(role) == '0':
            users_by_cat['no_role'].append((uid, count))
            continue

        # В ресте — не наказываем, показываем отдельно
        if u.get('rest', False):
            users_by_cat['rest'].append((uid, count))
            continue

        # Новичок — не наказываем, показываем отдельно
        if is_new_user(uid, days=7):
            users_by_cat['new'].append((uid, count))
            continue

        # Категория строго по цифрам за текущую неделю (сб 21:00 → сб 21:00)
        if count >= norm:
            users_by_cat[CATEGORY_GOOD].append((uid, count))
        elif count >= norm_low:
            users_by_cat[CATEGORY_WARN].append((uid, count))
        else:
            users_by_cat[CATEGORY_BAN].append((uid, count))

    warn_count = len(users_by_cat[CATEGORY_WARN])
    ban_count = len(users_by_cat[CATEGORY_BAN])
    good_count = len(users_by_cat[CATEGORY_GOOD])
    logger.info(
        f"📊 /checknorm chat={message.chat.id}: warn={warn_count}, ban={ban_count}, "
        f"good={good_count}, new={len(users_by_cat['new'])}, rest={len(users_by_cat['rest'])}, "
        f"no_role={len(users_by_cat['no_role'])}"
    )

    # Обновляем ники из Telegram перед показом
    all_targets = users_by_cat[CATEGORY_WARN] + users_by_cat[CATEGORY_BAN]
    if all_targets:
        await message.answer("🔄 Обновляю данные пользователей из Telegram...")
        for uid, _ in all_targets:
            try:
                chat = await message.bot.get_chat(uid)
                update_user_info(uid, chat.username, chat.full_name)
                await asyncio.sleep(0.05)  # Чтобы не забанили за флуд
            except Exception as e:
                logger.warning(f"Не удалось обновить данные для {uid}: {e}")

    selected = set()
    for uid, _ in users_by_cat[CATEGORY_WARN]:
        selected.add(uid)
    for uid, _ in users_by_cat[CATEGORY_BAN]:
        selected.add(uid)

    if not selected:
        await message.answer(
            _build_summary(users_by_cat, norm, norm_low)
            + "\n\n✅ <b>Целей на наказание нет.</b>\n"
              "<i>Если ждал кого-то в списке — проверь роль, рест и дату входа.</i>",
            parse_mode="HTML"
        )
        return

    global CHECKNORM_STARTED_AT
    CHECKNORM_STARTED_AT = time.time()

    ACTIVE_SESSIONS[user_id] = {
        'started_at': time.time(),
        'selected': selected,
        'users_by_cat': users_by_cat,
        'page': 0,
    }

    await message.answer(
        _build_summary(users_by_cat, norm, norm_low)
        + "\n\nВсе целыми отмечены ✅ по умолчанию.\n"
          "Нажмите на юзера чтобы исключить (станет ❌).\n\n"
          "⏰ У вас 15 минут на завершение.",
        parse_mode="HTML",
        reply_markup=_build_checklist_keyboard(user_id)
    )


@router.callback_query(F.data == "checknorm_ignore")
async def checknorm_ignore(callback: CallbackQuery):
    await _safe_answer(callback)


@router.callback_query(F.data.startswith("checknorm_page_"))
async def checknorm_page(callback: CallbackQuery):
    await _safe_answer(callback)
    admin_id = callback.from_user.id

    session = ACTIVE_SESSIONS.get(admin_id)
    if not session:
        return

    try:
        page = int(callback.data.replace("checknorm_page_", ""))
    except ValueError:
        return

    session['page'] = page

    try:
        await callback.message.edit_reply_markup(reply_markup=_build_checklist_keyboard(admin_id))
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            logger.error(f"Ошибка пагинации чек-листа: {e}")


@router.callback_query(F.data.startswith("checknorm_toggle_"))
async def checknorm_toggle(callback: CallbackQuery):
    await _safe_answer(callback)
    admin_id = callback.from_user.id

    if not is_admin(admin_id):
        return

    session = ACTIVE_SESSIONS.get(admin_id)
    if not session:
        return

    if time.time() - session['started_at'] > FSM_TIMEOUT:
        _cleanup_session(admin_id)
        return

    try:
        target_id = int(callback.data.replace("checknorm_toggle_", ""))
    except ValueError:
        return

    if target_id in session['selected']:
        session['selected'].discard(target_id)
    else:
        session['selected'].add(target_id)

    try:
        await callback.message.edit_reply_markup(reply_markup=_build_checklist_keyboard(admin_id))
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            logger.error(f"Ошибка переключения чек-листа: {e}")


@router.callback_query(F.data == "checknorm_preview")
async def checknorm_preview(callback: CallbackQuery):
    await _safe_answer(callback)
    admin_id = callback.from_user.id

    session = ACTIVE_SESSIONS.get(admin_id)
    if not session:
        return

    text = _build_preview(admin_id)

    try:
        await callback.message.edit_text(
            text,
            parse_mode="HTML",
            reply_markup=_build_preview_keyboard()
        )
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            logger.error(f"Ошибка превью чек-листа: {e}")


@router.callback_query(F.data == "checknorm_edit")
async def checknorm_edit(callback: CallbackQuery):
    await _safe_answer(callback)
    admin_id = callback.from_user.id
    session = ACTIVE_SESSIONS.get(admin_id)
    if not session:
        return

    try:
        await callback.message.edit_text(
            "📊 <b>Отметьте кого наказывать</b>\n\n✅ — наказать, ❌ — исключить.",
            parse_mode="HTML",
            reply_markup=_build_checklist_keyboard(admin_id)
        )
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            logger.error(f"Ошибка возврата к чек-листу: {e}")


@router.callback_query(F.data == "checknorm_cancel")
async def checknorm_cancel(callback: CallbackQuery):
    await _safe_answer(callback)
    admin_id = callback.from_user.id
    _cleanup_session(admin_id)
    try:
        await callback.message.edit_text("❌ Проверка отменена.")
    except TelegramBadRequest:
        pass


@router.callback_query(F.data == "checknorm_confirm")
async def checknorm_confirm(callback: CallbackQuery):
    await _safe_answer(callback)
    admin_id = callback.from_user.id

    session = ACTIVE_SESSIONS.get(admin_id)
    if not session:
        return

    try:
        await callback.message.edit_text(
            "📋 <b>Готово к отправке</b>\n\n"
            "Бот отправит список команд вам в <b>ЛС</b>.\n"
            "Скопируйте и выдайте вручную.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="📋 Отправить команды в ЛС", callback_data="checknorm_send_ls")],
                [InlineKeyboardButton(text="❌ Отмена", callback_data="checknorm_cancel")],
            ])
        )
    except TelegramBadRequest:
        pass


@router.callback_query(F.data == "checknorm_send_ls")
async def checknorm_send_ls(callback: CallbackQuery):
    await _safe_answer(callback)
    admin_id = callback.from_user.id

    session = ACTIVE_SESSIONS.get(admin_id)
    if not session:
        return

    commands = _build_commands(admin_id)

    if not commands:
        _cleanup_session(admin_id)
        try:
            await callback.message.edit_text("❌ Некого наказывать.")
        except TelegramBadRequest:
            pass
        return

    text = "📋 <b>Команды для ручной выдачи</b>\n\n<code>"
    text += "\n---\n".join(commands)
    text += "</code>\n\n📌 Скопируйте и отправьте в чат вручную."

    try:
        await callback.bot.send_message(admin_id, text, parse_mode="HTML")
        await callback.message.edit_text(
            "✅ Список команд отправлен вам в ЛС.\n"
            "Выдайте наказания вручную."
        )
    except Exception as e:
        await callback.message.edit_text(f"❌ Ошибка отправки в ЛС: {e}")

    _cleanup_session(admin_id)