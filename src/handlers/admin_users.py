import html
import asyncio
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.exceptions import TelegramRetryAfter, TelegramBadRequest

from config import GENERAL_CHAT_ID, OWNER_ID
from utils.admin_utils import is_admin, is_owner, load_admins, get_admin_rank, add_admin
from utils.user_utils import (
    load_users, add_user, remove_user, get_users_count,
    get_changes_count, reset_changes_count,
)
from utils.role_utils import (
    free_role, get_user_role as get_user_role_from_roles,
)
from utils.norm_utils import get_user_category, get_emoji, get_category_label
from utils.requests_utils import get_request_by_user_id
from .keyboards import get_main_keyboard
import logging

logger = logging.getLogger(__name__)
router = Router()

ROLE_NAMES = {
    '0': 'Участник',
    '1': 'Небезопасный клиент',
    '2': 'Неприемлемый ник',
    '3': 'Временный статус (рест/нью)',
    '4': 'Администрация',
    '5': 'Администрация в ресте'
}

USERS_PER_PAGE = 30

# ============================================================
# 📊 СТАТИСТИКА ПОЛЬЗОВАТЕЛЯ
# ============================================================

class UserStatsStates(StatesGroup):
    waiting_for_user_id = State()

@router.message(Command('userstats'), Command('стата_юзера'))
async def cmd_userstats(message: Message, state: FSMContext):
    user_id = message.from_user.id
    if not is_admin(user_id):
        await message.answer("⛔ Доступ запрещён.")
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("❌ Используйте: /userstats [ID]")
        return

    try:
        target_id = int(parts[1])
    except ValueError:
        await message.answer("❌ Неверный ID. Введите число.")
        return

    await _show_user_stats(message, target_id, caller_id=user_id)

async def _show_user_stats(message: Message, target_id: int, caller_id: int = None):
    from utils.user_utils import get_user_by_id

    user_data = get_user_by_id(target_id)
    role = get_user_role_from_roles(target_id)
    changes = get_changes_count(target_id)

    from handlers.settings_commands import load_settings
    settings = load_settings()
    max_changes = int(settings.get('max_role_changes', 3))

    text = f"📊 <b>Статистика пользователя</b>\n\n"
    text += f"🆔 ID: <code>{target_id}</code>\n"
    text += f"🔗 <a href='tg://user?id={target_id}'>Открыть профиль</a>\n"

    if user_data:
        safe_name = html.escape(user_data.get('full_name', '?'))
        text += f"👤 Имя: {safe_name}\n"
        username = user_data.get('username')
        text += f"🔖 Юзернейм: @{username if username else 'не указан'}\n"
    else:
        text += f"👤 Не найден в users.json\n"

    text += f"🎭 Роль: {html.escape(role) if role else 'нет'}\n"
    text += f"🔄 Смен роли: <b>{changes} / {max_changes}</b>\n"

    try:
        category = get_user_category(target_id)
        emoji = get_emoji(category)
        category_label = get_category_label(category)
        from utils.counters import get_message_count
        msg_count = get_message_count(target_id)
        text += f"{emoji} Норма: {category_label} ({msg_count} соо)\n"
    except Exception as e:
        logger.error(f"Ошибка получения нормы для {target_id}: {e}")

    buttons = [
        [InlineKeyboardButton(
            text="🔄 Сбросить счётчик смен",
            callback_data=f"reset_changes_{target_id}"
        )],
        [InlineKeyboardButton(
            text="🗑️ Сбросить пользователя",
            callback_data=f"confirm_reset_{target_id}"
        )],
    ]

    if caller_id and caller_id == OWNER_ID and caller_id != target_id:
        buttons.append([InlineKeyboardButton(
            text="🗑️ Очистить данные (полностью)",
            callback_data=f"clearme_other_{target_id}"
        )])

    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)

    await message.answer(text, parse_mode="HTML", reply_markup=keyboard, disable_web_page_preview=True)

@router.callback_query(F.data.startswith("reset_changes_"))
async def reset_changes_callback(callback: CallbackQuery):
    try:
        await callback.answer()
    except Exception:
        pass

    admin_id = callback.from_user.id
    if not is_admin(admin_id):
        await callback.answer("⛔ Доступ запрещён.", show_alert=True)
        return

    target_id = int(callback.data.replace("reset_changes_", ""))

    if reset_changes_count(target_id):
        logger.info(f"🔄 Админ {admin_id} сбросил счётчик смен роли для {target_id}")
        try:
            await callback.message.edit_text(
                f"✅ Счётчик смен роли пользователя <code>{target_id}</code> сброшен на 0.",
                parse_mode="HTML"
            )
        except Exception:
            pass
    else:
        await callback.answer("❌ Не удалось сбросить (юзер не найден).", show_alert=True)

@router.callback_query(F.data.startswith("confirm_reset_"))
async def confirm_reset_callback(callback: CallbackQuery):
    try:
        await callback.answer()
    except Exception:
        pass

    admin_id = callback.from_user.id
    if not is_admin(admin_id):
        await callback.answer("⛔ Доступ запрещён.", show_alert=True)
        return

    target_id = int(callback.data.replace("confirm_reset_", ""))

    try:
        await callback.message.edit_text(
            f"⚠️ <b>Вы уверены?</b>\n\n"
            f"Сбросить пользователя <code>{target_id}</code>?\n"
            f"Роль будет освобождена, юзер удалён из users.json.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [
                    InlineKeyboardButton(text="✅ Да, сбросить", callback_data=f"do_reset_{target_id}"),
                    InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_reset")
                ]
            ])
        )
    except Exception:
        pass

@router.callback_query(F.data.startswith("do_reset_"))
async def do_reset_callback(callback: CallbackQuery):
    try:
        await callback.answer("⏳ Сбрасываю...")
    except Exception:
        pass

    admin_id = callback.from_user.id
    if not is_admin(admin_id):
        await callback.answer("⛔ Доступ запрещён.", show_alert=True)
        return

    target_id = int(callback.data.replace("do_reset_", ""))

    if is_admin(target_id):
        try:
            await callback.message.edit_text("⛔ Нельзя сбросить администратора.")
        except Exception:
            pass
        return

    old_role = get_user_role_from_roles(target_id)
    freed_role = free_role(target_id) if old_role else None
    removed = remove_user(target_id)

    response = "✅ <b>Пользователь сброшен:</b>\n"
    if freed_role:
        response += f"📌 Освобождена роль: {html.escape(old_role)}\n"
    if removed:
        response += f"👤 Удалён из users.json.\n"
    if not freed_role and not removed:
        response += "ℹ️ Нечего было сбрасывать.\n"

    try:
        await callback.message.edit_text(response, parse_mode="HTML")
    except Exception:
        try:
            await callback.message.answer(response, parse_mode="HTML")
        except Exception:
            pass

    logger.info(f"Админ {admin_id} сбросил пользователя {target_id}")

@router.callback_query(F.data == "cancel_reset")
async def cancel_reset_callback(callback: CallbackQuery):
    try:
        await callback.answer()
    except Exception:
        pass
    try:
        await callback.message.edit_text("❌ Сброс отменён.")
    except Exception:
        pass

# ============================================================
# 📝 РЕГИСТРАЦИЯ И РОЛИ
# ============================================================

@router.message(Command('admins'), Command('админы'), Command('администрация'))
async def cmd_admins(message: Message):
    user_id = message.from_user.id
    if not is_admin(user_id):
        await message.answer("⛔ Доступ запрещён.")
        return

    admins = load_admins()
    if not admins:
        await message.answer("📭 Нет администраторов.")
        return

    text = "👥 <b>Список администраторов:</b>\n\n"
    for a in admins:
        rank_name = {1: "👑 Владелец", 2: "🔐 Админ", 3: "🛡️ Модератор"}.get(a['rank'], "Неизвестно")
        username = f"@{a['username']}" if a['username'] else "без юзернейма"
        text += f"• {html.escape(a['full_name'])} ({username}) – {rank_name} (ID: <code>{a['id']}</code>)\n"

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer(text, parse_mode="HTML")
    else:
        await message.answer(text, parse_mode="HTML", reply_markup=get_main_keyboard(user_id, message.chat.id))

# ============================================================
# 👥 СПИСОК УЧАСТНИКОВ (ПАГИНАЦИЯ)
# ============================================================

def _build_users_page(page: int) -> tuple[str, InlineKeyboardMarkup]:
    users = load_users()
    if not users:
        return "📭 Нет участников.", None

    total_pages = (len(users) + USERS_PER_PAGE - 1) // USERS_PER_PAGE
    page = max(0, min(page, total_pages - 1))
    start_idx = page * USERS_PER_PAGE
    end_idx = start_idx + USERS_PER_PAGE
    page_users = users[start_idx:end_idx]

    text = f"👥 <b>Список участников (стр. {page+1}/{total_pages}):</b>\n\n"
    
    for u in page_users:
        username = f"@{u['username']}" if u.get('username') else "без юзернейма"
        role_name = ROLE_NAMES.get(u.get('role', '0'), 'Неизвестно')
        character = get_user_role_from_roles(u['id']) or "Нет роли"
        
        try:
            category = get_user_category(u['id'])
            emoji = get_emoji(category)
        except Exception:
            emoji = ''

        safe_name = html.escape(u.get('full_name', '?'))
        text += f"{emoji} • {safe_name} ({username}) – {role_name} ({html.escape(character)}) (ID: <code>{u['id']}</code>)\n"

    buttons = []
    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="◀️ Назад", callback_data=f"users_page_{page-1}"))
    nav_row.append(InlineKeyboardButton(text=f"📄 {page+1}/{total_pages}", callback_data="users_ignore"))
    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton(text="Вперёд ▶️", callback_data=f"users_page_{page+1}"))
    
    if nav_row:
        buttons.append(nav_row)

    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None
    return text, keyboard

@router.message(Command('users'), Command('юзеры'), Command('пользователи'))
async def cmd_users(message: Message):
    user_id = message.from_user.id
    if not is_admin(user_id):
        await message.answer("⛔ Доступ запрещён.")
        return

    text, keyboard = _build_users_page(0)
    if not keyboard:
        await message.answer(text)
        return

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer(text, parse_mode="HTML", reply_markup=keyboard)
    else:
        await message.answer(text, parse_mode="HTML", reply_markup=keyboard)

@router.callback_query(F.data.startswith("users_page_"))
async def users_page_callback(callback: CallbackQuery):
    try:
        await callback.answer()
    except Exception:
        pass

    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Доступ запрещён.", show_alert=True)
        return

    page = int(callback.data.replace("users_page_", ""))
    text, keyboard = _build_users_page(page)
    
    try:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            logger.error(f"Ошибка пагинации /users: {e}")

@router.callback_query(F.data == "users_ignore")
async def users_ignore_callback(callback: CallbackQuery):
    try:
        await callback.answer()
    except Exception:
        pass

# ============================================================
# 📝 ОСТАЛЬНЫЕ КОМАНДЫ
# ============================================================

@router.message(Command('adduser'), Command('добавить_юзера'))
async def cmd_adduser(message: Message):
    user_id = message.from_user.id
    if not is_admin(user_id):
        await message.answer("⛔ Доступ запрещён.")
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("❌ Используйте: /adduser [ID]")
        return

    try:
        new_user_id = int(parts[1])
    except ValueError:
        await message.answer("❌ Неверный ID. Введите число.")
        return

    users = load_users()
    for u in users:
        if u['id'] == new_user_id:
            await message.answer(f"ℹ️ Пользователь с ID {new_user_id} уже есть.")
            return

    if add_user(new_user_id, None, f"User {new_user_id}"):
        text = f"✅ Пользователь с ID {new_user_id} добавлен."
        if message.chat.id == GENERAL_CHAT_ID:
            await message.answer(text)
        else:
            await message.answer(text, reply_markup=get_main_keyboard(user_id, message.chat.id))
        logger.info(f"Админ {user_id} добавил участника {new_user_id}")
    else:
        await message.answer("❌ Ошибка при добавлении.")

@router.message(Command('removeuser'), Command('удалить_юзера'))
async def cmd_removeuser(message: Message):
    user_id = message.from_user.id
    if not is_admin(user_id):
        await message.answer("⛔ Доступ запрещён.")
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("❌ Используйте: /removeuser [ID]")
        return

    try:
        remove_user_id = int(parts[1])
    except ValueError:
        await message.answer("❌ Неверный ID. Введите число.")
        return

    if remove_user(remove_user_id):
        text = f"✅ Пользователь с ID {remove_user_id} удалён."
        if message.chat.id == GENERAL_CHAT_ID:
            await message.answer(text)
        else:
            await message.answer(text, reply_markup=get_main_keyboard(user_id, message.chat.id))
        logger.info(f"Админ {user_id} удалил участника {remove_user_id}")
    else:
        await message.answer(f"❌ Пользователь с ID {remove_user_id} не найден.")

@router.message(Command('resetuser'), Command('сбросить_юзера'))
async def cmd_resetuser(message: Message):
    admin_id = message.from_user.id
    if not is_admin(admin_id):
        await message.answer("⛔ Доступ запрещён. Только для администраторов.")
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("❌ Используйте: /resetuser [ID]")
        return

    try:
        target_id = int(parts[1])
    except ValueError:
        await message.answer("❌ Неверный ID. Введите число.")
        return

    if is_admin(target_id):
        await message.answer("⛔ Нельзя сбросить администратора.")
        return

    old_role = get_user_role_from_roles(target_id)
    freed_role = free_role(target_id) if old_role else None
    removed = remove_user(target_id)

    if freed_role or removed:
        response = "✅ Пользователь сброшен:\n"
        if freed_role:
            response += f"📌 Освобождена роль: {html.escape(old_role)}\n"
        if removed:
            response += f"👤 Удалён из списка участников.\n"

        if message.chat.id == GENERAL_CHAT_ID:
            await message.answer(response)
        else:
            await message.answer(response, reply_markup=get_main_keyboard(admin_id, message.chat.id))
        logger.info(f"Админ {admin_id} сбросил пользователя {target_id}")
    else:
        await message.answer(f"ℹ️ Пользователь {target_id} не найден.")

@router.message(Command('refresh'), Command('обновить_список'))
async def cmd_refresh(message: Message):
    user_id = message.from_user.id
    if not is_admin(user_id):
        await message.answer("⛔ Доступ запрещён.")
        return

    count = get_users_count()
    text = f"🔄 Список участников обновлён. Всего: {count} человек."

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer(text)
    else:
        await message.answer(text, reply_markup=get_main_keyboard(user_id, message.chat.id))

@router.message(Command('find'), Command('найти'))
async def cmd_find(message: Message):
    user_id = message.from_user.id
    if not is_admin(user_id):
        await message.answer("⛔ Доступ запрещён.")
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("❌ Используйте: /find [ID]")
        return

    try:
        target_id = int(parts[1])
    except ValueError:
        await message.answer("❌ Неверный ID. Введите число.")
        return

    users = load_users()
    user_data = None
    for u in users:
        if u['id'] == target_id:
            user_data = u
            break

    request = get_request_by_user_id(target_id)
    role = get_user_role_from_roles(target_id)

    text = f"🔍 <b>Информация о пользователе</b>\n\n"
    text += f"🆔 ID: <code>{target_id}</code>\n"
    text += f"🔗 <a href='tg://user?id={target_id}'>Открыть профиль</a>\n"

    if user_data:
        safe_name = html.escape(user_data['full_name'])
        text += f"👤 Имя: {safe_name}\n"
        text += f"🔖 Юзернейм: @{user_data['username'] if user_data['username'] else 'не указан'}\n"
    else:
        text += f"👤 Пользователь не найден.\n"

    if role:
        text += f"📌 Текущая роль: {html.escape(role)}\n"
    else:
        text += f"📌 Роль: не занята\n"

    if request and request['status'] == 'pending':
        text += f"\n📝 <b>Есть активная заявка!</b>\n"
        text += f"📌 Роль в заявке: {html.escape(request['role'])}\n"
        text += f"🏷️ Должность: {html.escape(request['position'])}\n"

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer(text, parse_mode="HTML")
    else:
        await message.answer(text, parse_mode="HTML", reply_markup=get_main_keyboard(user_id, message.chat.id))

@router.message(Command('finduser'), Command('найти_юзера'))
async def cmd_finduser(message: Message):
    user_id = message.from_user.id
    if not is_admin(user_id):
        await message.answer("⛔ Доступ запрещён.")
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("❌ Используйте: /finduser [@username]")
        return

    query = parts[1].strip().lstrip('@').lower()
    users = load_users()
    found = [u for u in users if (u.get('username') or '').lower() == query]

    if not found:
        await message.answer(f"❌ Пользователь с юзернеймом @{html.escape(query)} не найден.")
        return

    text = f"🔍 <b>Найдено: {len(found)}</b>\n\n"
    for u in found:
        role = get_user_role_from_roles(u['id']) or "нет"
        text += f"• {html.escape(u['full_name'])} – {html.escape(role)} (ID: <code>{u['id']}</code>)\n"

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer(text, parse_mode="HTML")
    else:
        await message.answer(text, parse_mode="HTML", reply_markup=get_main_keyboard(user_id, message.chat.id))

@router.message(Command('close'), Command('закрыть_набор'))
async def cmd_close(message: Message):
    user_id = message.from_user.id
    if not is_owner(user_id):
        await message.answer("⛔ Только для владельца.")
        return

    from utils.role_utils import set_closed_mode
    set_closed_mode(True)
    await message.answer("🔒 Набор ролей закрыт.")

@router.message(Command('open'), Command('открыть_набор'))
async def cmd_open(message: Message):
    user_id = message.from_user.id
    if not is_owner(user_id):
        await message.answer("⛔ Только для владельца.")
        return

    from utils.role_utils import set_closed_mode
    set_closed_mode(False)
    await message.answer("🔓 Набор ролей открыт.")

# ============================================================
# 📢 /message_all — рассылка с обработкой RetryAfter
# ============================================================

class MessageAllStates(StatesGroup):
    waiting_for_text = State()

@router.message(Command('message_all'), Command('рассылка'))
async def cmd_message_all(message: Message, state: FSMContext):
    user_id = message.from_user.id
    if not is_owner(user_id):
        await message.answer("⛔ Только для владельца.")
        return

    await state.set_state(MessageAllStates.waiting_for_text)
    await message.answer(
        "📢 <b>Рассылка</b>\n\n"
        "Отправьте текст сообщения (HTML разрешён).\n"
        "Для отмены — /cancel",
        parse_mode="HTML"
    )

@router.message(MessageAllStates.waiting_for_text, Command('cancel'))
async def cancel_message_all(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Рассылка отменена.")

@router.message(MessageAllStates.waiting_for_text)
async def do_message_all(message: Message, state: FSMContext):
    user_id = message.from_user.id
    if not is_owner(user_id):
        await state.clear()
        return

    text = message.html_text or message.text or ""
    if not text:
        await message.answer("❌ Пустое сообщение. Отмена.")
        await state.clear()
        return

    users = load_users()
    sent, failed = 0, 0

    progress_msg = await message.answer(f"📢 Начинаю рассылку для {len(users)} юзеров...")

    for i, u in enumerate(users, 1):
        try:
            await message.bot.send_message(u['id'], text, parse_mode="HTML")
            sent += 1
        except TelegramRetryAfter as e:
            # Если уперлись в лимит, ждем и повторяем
            logger.warning(f"⚠️ Flood control на {u['id']}, ждём {e.retry_after} сек.")
            await asyncio.sleep(e.retry_after)
            try:
                await message.bot.send_message(u['id'], text, parse_mode="HTML")
                sent += 1
            except Exception:
                failed += 1
        except Exception:
            failed += 1
        
        # Обновляем прогресс каждые 20 юзеров
        if i % 20 == 0:
            try:
                await progress_msg.edit_text(f"⏳ Рассылка: {i}/{len(users)} (✅{sent} | ❌{failed})")
            except Exception:
                pass
        
        await asyncio.sleep(0.1)

    await state.clear()
    await progress_msg.edit_text(
        f"✅ <b>Рассылка завершена</b>\n\n"
        f"📨 Отправлено: {sent}\n"
        f"❌ Ошибок: {failed}",
        parse_mode="HTML"
    )
    logger.info(f"Владелец {user_id} сделал рассылку: {sent} ок, {failed} ошибок")

@router.message(Command('sync_norm'), Command('начислить_норму'))
async def cmd_sync_norm(message: Message):
    """Ручное начисление нормы (только владелец)"""
    user_id = message.from_user.id
    if not is_owner(user_id):
        await message.answer("⛔ Только для владельца.")
        return

    parts = message.text.split()
    if len(parts) < 3:
        await message.answer("❌ Используйте: /sync_norm [дни] [сообщений_в_день]\nПример: /sync_norm 2 15")
        return

    try:
        days = int(parts[1])
        msgs_per_day = int(parts[2])
    except ValueError:
        await message.answer("❌ Неверные аргументы. Введите числа.")
        return

    total_to_add = days * msgs_per_day

    from utils.counters import load_counters, save_counters
    from utils.user_utils import load_users

    counters = load_counters()
    users = load_users()
    count_added = 0

    for u in users:
        uid_str = str(u['id'])
        if uid_str in counters:
            counters[uid_str]['count'] = counters[uid_str].get('count', 0) + total_to_add
            count_added += 1

    save_counters(counters)

    await message.answer(
        f"✅ <b>Синхронизация завершена</b>\n\n"
        f"📊 Начислено: <b>{total_to_add}</b> сообщений\n"
        f"👥 Юзеров затронуто: <b>{count_added}</b>",
        parse_mode="HTML"
    )
    logger.info(f"Владелец {user_id} начислил {total_to_add} сообщений для {count_added} юзеров")