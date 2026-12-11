"""
SedrikAI — второй (встроенный) бот-пересыльщик + тикеты поддержки.

Работает параллельно с основным ботом отдельным Dispatcher'ом.
Свои файлы (НЕ трогает users.json / admins.json):
  data/system/tickets.json      — тикеты (utils.tickets_utils)
  data/system/forward_map.json  — {str(message_id в админке): user_id}
  data/logs/sedrikai_bot.log    — лог

Токен: SEDRIKAI_BOT_TOKEN. Нет токена → run_sedrikai_bot() возвращает None,
основной бот продолжает жить.
"""

import asyncio
import html
import logging
import os

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    ErrorEvent,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from config import SUPPORT_GROUP_ID, DATA_DIR, FORWARD_FILE, OWNER_ID, PRIORITY_PROXY, USE_PROXY
from utils import parsers, tickets_utils

# ======================== ЛОГИРОВАНИЕ ========================

LOG_PATH = os.path.join(DATA_DIR, 'logs', 'sedrikai_bot.log')
os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)

logger = logging.getLogger('sedrikai_bot')

# 🆕 08.12.2026: состояние группы поддержки (проверяется при старте)
_support_ready = False
_support_reason = ''
_owner_warned = False

logger.setLevel(logging.INFO)
logger.propagate = False
if not any(isinstance(h, logging.FileHandler) and getattr(h, 'baseFilename', '') == os.path.abspath(LOG_PATH)
           for h in logger.handlers):
    _file_handler = logging.FileHandler(LOG_PATH, encoding='utf-8')
    _file_handler.setFormatter(
        logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
    )
    logger.addHandler(_file_handler)

# ======================== КОНСТАНТЫ ========================

PAGE_SIZE = 10
TICKET_PAGE_SIZE = 10
ADMIN_STATUSES = ('administrator', 'creator', 'member')

STATUS_LABELS = {
    tickets_utils.STATUS_OPEN: '🟢 открыт',
    tickets_utils.STATUS_ANSWERED: '💬 отвечен',
    tickets_utils.STATUS_CLOSED: '🔒 закрыт',
}


def _esc(value) -> str:
    return html.escape(str(value or ''), quote=True)


# ======================== FSM ========================

class ReplyStates(StatesGroup):
    waiting_reply = State()


class TicketStates(StatesGroup):
    subject = State()
    description = State()
    confirm = State()


class TicketAnswerStates(StatesGroup):
    waiting_answer = State()


# ======================== FORWARD MAP ========================

def _load_forward_map() -> dict:
    data = parsers.load_json(FORWARD_FILE, default={})
    if not isinstance(data, dict):
        return {}
    result = {}
    for key, value in data.items():
        try:
            result[str(int(key))] = int(value)
        except (ValueError, TypeError):
            continue
    return result


def _save_forward_map(data: dict) -> bool:
    return parsers.save_json(FORWARD_FILE, data)


def _remember_forward(admin_message_id: int, user_id: int):
    data = _load_forward_map()
    data[str(admin_message_id)] = int(user_id)
    if not _save_forward_map(data):
        logger.error(f"❌ Не удалось сохранить forward_map для {user_id}")


def _lookup_forward(admin_message_id: int):
    return _load_forward_map().get(str(admin_message_id))


# ======================== ОБЩИЕ ХЕЛПЕРЫ ========================

async def _is_admin(bot: Bot, user_id: int) -> bool:
    """OWNER_ID или участник админ-группы (administrator/creator/member)."""
    if not user_id:
        return False
    if OWNER_ID and int(user_id) == int(OWNER_ID):
        return True
    if not SUPPORT_GROUP_ID:
        return False
    try:
        member = await bot.get_chat_member(SUPPORT_GROUP_ID, user_id)
        return getattr(member, 'status', None) in ADMIN_STATUSES
    except Exception as e:
        logger.warning(f"⚠️ Не удалось проверить админа {user_id}: {e}")
        return False


async def _safe_send(bot: Bot, chat_id, text: str, reply_markup=None):
    """Отправка в ЛС/группу без падения polling'а."""
    if not chat_id:
        return None
    try:
        return await bot.send_message(
            chat_id, text, parse_mode='HTML', reply_markup=reply_markup
        )
    except Exception as e:
        # 🆕 08.12.2026: полный traceback — без него причина падения терялась
        logger.exception(f"❌ Не удалось отправить сообщение в {chat_id}: {e}")
        return None


def _cancel_keyboard(callback_data: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data=callback_data)]]
    )


def _close_ticket_keyboard(ticket_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[
            InlineKeyboardButton(
                text="🔒 Закрыть тикет",
                callback_data=f"ticket_close_{ticket_id}",
            )
        ]]
    )


def _admin_ticket_keyboard(ticket_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📂 Открыть", callback_data=f"ticket_open_{ticket_id}"),
                InlineKeyboardButton(text="💬 Ответить", callback_data=f"ticket_answer_{ticket_id}"),
                InlineKeyboardButton(text="🔒 Закрыть", callback_data=f"ticket_close_{ticket_id}"),
            ]
        ]
    )


def _ticket_card(ticket: dict, with_title: bool = True) -> str:
    status = STATUS_LABELS.get(ticket.get('status'), ticket.get('status') or '—')
    username = ticket.get('username') or ''
    author = ticket.get('full_name') or f"ID {ticket.get('user_id')}"
    if username:
        author += f" (@{username})"

    created = str(ticket.get('created_at') or '')
    if 'T' in created:
        created = created[:19].replace('T', ' ')

    parts = []
    if with_title:
        parts.append(f"🎫 <b>Тикет #{ticket.get('id')}</b>")
    parts += [
        f"📊 Статус: {status}",
        f"👤 Автор: {_esc(author)} (ID: {ticket.get('user_id')})",
        f"📅 Создан: {_esc(created)}",
        "",
        f"📌 <b>Тема:</b> {_esc(ticket.get('subject'))}",
        "",
        f"📄 <b>Описание:</b>\n{_esc(ticket.get('description'))}",
    ]

    if ticket.get('status') == tickets_utils.STATUS_ANSWERED and ticket.get('answer'):
        parts += ["", f"💬 <b>Ответ:</b>\n{_esc(ticket.get('answer'))}"]

    return "\n".join(parts)


def _ticket_menu(page: int):
    _, total = tickets_utils.list_tickets(limit=1)
    pages = max(1, (total + TICKET_PAGE_SIZE - 1) // TICKET_PAGE_SIZE)
    page = max(0, min(int(page or 0), pages - 1))
    items, _ = tickets_utils.list_tickets(
        offset=page * TICKET_PAGE_SIZE, limit=TICKET_PAGE_SIZE
    )

    if total == 0:
        text = "📭 <b>Тикетов нет.</b>"
    else:
        text = (
            f"🎫 <b>Тикеты</b> — всего {total}\n"
            f"Страница {page + 1}/{pages}\n\n"
        )
        for ticket in items:
            status = STATUS_LABELS.get(ticket.get('status'), ticket.get('status') or '—')
            subject = str(ticket.get('subject') or '')
            if len(subject) > 60:
                subject = subject[:57] + '...'
            text += f"#{ticket.get('id')} · {status} · {_esc(subject)}\n"

    rows = []
    for ticket in items:
        subject = str(ticket.get('subject') or '')
        if len(subject) > 30:
            subject = subject[:27] + '...'
        rows.append([
            InlineKeyboardButton(
                text=f"#{ticket.get('id')} · {subject}",
                callback_data=f"ticket_open_{ticket.get('id')}",
            )
        ])

    nav = []
    if page > 0:
        nav.append(
            InlineKeyboardButton(text="⬅️", callback_data=f"tickets_page_{page - 1}")
        )
    nav.append(
        InlineKeyboardButton(text=f"{page + 1}/{pages}", callback_data="tickets_page_noop")
    )
    if page < pages - 1:
        nav.append(
            InlineKeyboardButton(text="➡️", callback_data=f"tickets_page_{page + 1}")
        )
    if nav:
        rows.append(nav)

    return text, (InlineKeyboardMarkup(inline_keyboard=rows) if rows else None)


async def _send_ticket_menu(message: Message, page: int, edit: bool = False):
    text, keyboard = _ticket_menu(page)
    if edit:
        try:
            await message.edit_text(text, parse_mode='HTML', reply_markup=keyboard)
            return
        except Exception as e:
            logger.warning(f"⚠️ Не удалось обновить меню тикетов: {e}")
    await message.answer(text, parse_mode='HTML', reply_markup=keyboard)


async def _notify_admin_group(bot: Bot, text: str, reply_markup=None):
    if not SUPPORT_GROUP_ID:
        logger.warning("⚠️ SUPPORT_GROUP_ID не задан — уведомление пропущено")
        return None
    return await _safe_send(bot, SUPPORT_GROUP_ID, text, reply_markup)


async def _notify_new_ticket(bot: Bot, ticket: dict):
    await _notify_admin_group(
        bot,
        f"🆕 <b>Тикет #{ticket['id']}</b>\n\n" + _ticket_card(ticket, with_title=False),
        _admin_ticket_keyboard(ticket['id']),
    )


async def _send_ticket_answer_to_user(bot: Bot, ticket: dict) -> bool:
    sent = await _safe_send(
        bot,
        ticket.get('user_id'),
        f"📬 <b>Ответ по тикету #{ticket.get('id')}</b>\n\n{_esc(ticket.get('answer'))}",
        _close_ticket_keyboard(ticket['id']),
    )
    return sent is not None


def _start_ticket_wizard(state: FSMContext):
    return state.set_state(TicketStates.subject)


# ======================== РОУТЕР: ЛС ЮЗЕРА ========================

def _build_user_router() -> Router:
    router = Router(name='sedrikai_user')
    router.message.filter(F.chat.type == 'private')

    @router.message(Command('start'))
    async def cmd_start(message: Message):
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[[
                InlineKeyboardButton(text="💬 Поддержка", callback_data="support_start"),
                InlineKeyboardButton(text="❓ Задать вопрос", callback_data="question_new"),
            ]]
        )
        await message.answer(
            "👋 Привет! Я бот поддержки SedrikAI.\n\n"
            "Напиши сообщение — передам администраторам.\n"
            "Или задай вопрос через тикет: /question",
            reply_markup=keyboard,
        )

    @router.message(Command('help'))
    async def cmd_help(message: Message):
        await message.answer(
            "ℹ️ <b>Помощь</b>\n\n"
            "• Просто напиши сообщение — оно уйдёт администраторам.\n"
            "• /question — создать тикет (тема + описание).\n"
            "• /support — как связаться с поддержкой.\n"
            "• /cancel — отменить текущее действие.", parse_mode='HTML')

    @router.message(Command('support'))
    async def cmd_support(message: Message):
        await message.answer(
            "💬 Напиши сообщение одним текстом — передам администраторам."
        )

    @router.message(Command('cancel'))
    async def cmd_cancel(message: Message, state: FSMContext):
        await state.clear()
        await message.answer("❌ Действие отменено.")

    @router.message(Command('question'))
    async def cmd_question(message: Message, state: FSMContext):
        await state.clear()
        await _start_ticket_wizard(state)
        await message.answer(
            "📝 <b>Шаг 1/3 — тема</b>\n\n"
            f"Напиши коротко, о чём вопрос (до {tickets_utils.MAX_SUBJECT_LEN} символов).\n"
            "Отмена: /cancel", parse_mode='HTML')

    @router.message(Command('reply'))
    async def cmd_reply_private(message: Message):
        await _handle_quick_reply(message)

    @router.message(StateFilter(TicketStates.subject))
    async def ticket_subject(message: Message, state: FSMContext):
        text = (message.text or '').strip()
        if not text:
            await message.answer("❌ Тема не может быть пустой. Напиши текст.")
            return
        if len(text) > tickets_utils.MAX_SUBJECT_LEN:
            await message.answer(
                f"❌ Тема слишком длинная (максимум {tickets_utils.MAX_SUBJECT_LEN} символов)."
            )
            return

        await state.update_data(subject=text, description=None)
        await state.set_state(TicketStates.description)
        await message.answer(
            "📄 <b>Шаг 2/3 — описание</b>\n\n"
            f"Опиши вопрос подробнее (до {tickets_utils.MAX_DESCRIPTION_LEN} символов).\n"
            "Отмена: /cancel", parse_mode='HTML')

    @router.message(StateFilter(TicketStates.description))
    async def ticket_description(message: Message, state: FSMContext):
        text = (message.text or '').strip()
        if not text:
            await message.answer("❌ Описание не может быть пустым. Напиши текст.")
            return
        if len(text) > tickets_utils.MAX_DESCRIPTION_LEN:
            await message.answer(
                f"❌ Описание слишком длинное (максимум "
                f"{tickets_utils.MAX_DESCRIPTION_LEN} символов)."
            )
            return

        await state.update_data(description=text)
        await state.set_state(TicketStates.confirm)

        data = await state.get_data()
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="✅ Создать", callback_data="ticket_create_confirm")],
                [InlineKeyboardButton(text="✏️ Заново", callback_data="ticket_restart")],
                [InlineKeyboardButton(text="❌ Отмена", callback_data="ticket_cancel")],
            ]
        )
        await message.answer(
            "🎫 <b>Шаг 3/3 — проверь тикет</b>\n\n"
            f"📌 <b>Тема:</b> {_esc(data.get('subject'))}\n\n"
            f"📄 <b>Описание:</b>\n{_esc(data.get('description'))}\n\n"
            "Создаём?",
            reply_markup=keyboard, parse_mode='HTML')

    @router.message(StateFilter(TicketStates.confirm))
    async def ticket_confirm_text(message: Message):
        await message.answer("Нажми кнопку под карточкой: ✅ Создать / ✏️ Заново / ❌ Отмена.")

    @router.message()
    async def forward_user_message(message: Message):
        await _forward_to_admins(message)

    return router


# ======================== РОУТЕР: АДМИН-ГРУППА ========================

def _build_admin_router() -> Router:
    router = Router(name='sedrikai_admin')
    router.message.filter(F.chat.id == SUPPORT_GROUP_ID)

    @router.message(Command('question'))
    async def cmd_question_admin(message: Message):
        if not await _is_admin(message.bot, message.from_user.id):
            await message.answer("⛔ Только администраторы.")
            return
        await _send_ticket_menu(message, 0)

    @router.message(Command('reply'))
    async def cmd_reply_admin(message: Message):
        await _handle_quick_reply(message)

    @router.message(StateFilter(ReplyStates.waiting_reply))
    async def reply_flow(message: Message, state: FSMContext):
        if not await _is_admin(message.bot, message.from_user.id):
            await state.clear()
            await message.answer("⛔ Только администраторы.")
            return

        data = await state.get_data()
        target_id = data.get('user_id')
        text = (message.text or '').strip()
        if not target_id:
            await state.clear()
            await message.answer("❌ Сессия ответа истекла. Нажми «↩️ Ответить» ещё раз.")
            return
        if not text:
            await message.answer("❌ Ответ не может быть пустым. Отправь текст.")
            return

        await state.clear()
        sent = await _safe_send(
            message.bot,
            int(target_id),
            f"💬 <b>Ответ поддержки:</b>\n\n{_esc(text)}",
        )
        if sent:
            await message.reply("✅ Ответ отправлен пользователю.")
        else:
            await message.reply("❌ Не удалось доставить ответ (юзер заблокировал бота?).")

    @router.message(StateFilter(TicketAnswerStates.waiting_answer))
    async def ticket_answer_flow(message: Message, state: FSMContext):
        if not await _is_admin(message.bot, message.from_user.id):
            await state.clear()
            await message.answer("⛔ Только администраторы.")
            return

        data = await state.get_data()
        ticket_id = data.get('ticket_id')
        text = (message.text or '').strip()
        if not ticket_id:
            await state.clear()
            await message.answer("❌ Сессия ответа истекла. Открой тикет заново.")
            return
        if not text:
            await message.answer("❌ Ответ не может быть пустым. Отправь текст.")
            return

        ok, payload = tickets_utils.answer_ticket(ticket_id, message.from_user.id, text)
        await state.clear()

        if not ok:
            await message.answer(f"❌ {payload}")
            return

        ticket = payload
        delivered = await _send_ticket_answer_to_user(message.bot, ticket)
        if delivered:
            await message.answer(f"✅ Ответ по тикету #{ticket['id']} отправлен.")
        else:
            await message.answer(
                f"⚠️ Ответ сохранён, но ЛС пользователю не доставлено "
                f"(ID: {ticket.get('user_id')})."
            )

    @router.message(F.reply_to_message)
    async def admin_reply_to_message(message: Message):
        if not await _is_admin(message.bot, message.from_user.id):
            return

        replied = message.reply_to_message
        if not replied:
            return

        target_id = _lookup_forward(replied.message_id)
        if not target_id:
            return

        text = (message.text or '').strip()
        if not text:
            await message.reply("❌ Передаю только текст. Напиши ответ сообщением.")
            return

        sent = await _safe_send(
            message.bot,
            int(target_id),
            f"💬 <b>Ответ поддержки:</b>\n\n{_esc(text)}",
        )
        if sent:
            await message.reply("✅ Ответ отправлен пользователю.")
        else:
            await message.reply("❌ Не удалось доставить ответ (юзер заблокировал бота?).")

    return router


# ======================== РОУТЕР: CALLBACK'И ========================

def _build_callback_router() -> Router:
    router = Router(name='sedrikai_callbacks')

    @router.callback_query()
    async def on_callback(callback: CallbackQuery, state: FSMContext):
        data = callback.data or ''
        try:
            await _dispatch_callback(callback, state, data)
        except Exception as e:
            logger.exception(f"🔥 Ошибка в callback '{data}': {e}")
            try:
                await callback.answer("⚠️ Внутренняя ошибка", show_alert=True)
            except Exception:
                pass

    return router


async def _handle_quick_reply(message: Message):
    """Быстрый ответ: /reply [user_id] [текст] — только админ."""
    if not await _is_admin(message.bot, message.from_user.id):
        await message.answer("⛔ Только администраторы.")
        return

    parts = (message.text or '').split(maxsplit=2)
    if len(parts) < 3 or not parts[1].isdigit():
        await message.answer(
            "❌ Формат: <code>/reply ID текст</code>\n"
            "ID — это Telegram ID пользователя (не тикета).",
            parse_mode='HTML',
        )
        return

    target_id = int(parts[1])
    text = parts[2].strip()
    if not text:
        await message.answer("❌ Текст ответа пустой.")
        return

    sent = await _safe_send(
        message.bot,
        target_id,
        f"💬 <b>Ответ поддержки:</b>\n\n{_esc(text)}",
    )
    if sent:
        await message.answer("✅ Ответ отправлен.")
    else:
        await message.answer("❌ Не удалось доставить ответ (юзер заблокировал бота?).")


async def _forward_to_admins(message: Message):
    user = message.from_user
    if not user or user.is_bot:
        return

    if not SUPPORT_GROUP_ID:
        logger.warning("⚠️ SUPPORT_GROUP_ID не задан — пересылка недоступна")
        await message.answer("⚠️ Поддержка временно недоступна. Попробуй позже.")
        return

    if not _support_ready:
        logger.warning(f"⚠️ Поддержка недоступна: {_support_reason or 'группа не проверена'}")
        await message.answer("⚠️ Поддержка временно недоступна. Попробуй позже.")
        return

    text = (message.text or message.caption or '').strip()
    if not text:
        await message.answer("📝 Пока я передаю только текст. Напиши сообщение текстом.")
        return
    if text.startswith('/'):
        await message.answer("Неизвестная команда. Справка: /help")
        return

    username = (user.username or '').strip()
    if username:
        author = f"@{username}"
    else:
        author = user.full_name or f"ID {user.id}"

    admin_text = (
        f"📨 Сообщение от {_esc(author)} (ID: {user.id})\n\n"
        f"{_esc(text)}"
    )
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[[
            InlineKeyboardButton(text="↩️ Ответить", callback_data=f"reply_{user.id}")
        ]]
    )

    sent = await _safe_send(message.bot, SUPPORT_GROUP_ID, admin_text, keyboard)
    if sent is None:
        await message.answer("❌ Не удалось передать сообщение. Попробуй позже.")
        return

    _remember_forward(sent.message_id, user.id)
    await message.answer("📨 Сообщение передано администраторам.")


async def _dispatch_callback(callback: CallbackQuery, state: FSMContext, data: str):
    user = callback.from_user
    message = callback.message
    if not message:
        await callback.answer()
        return

    chat_id = message.chat.id
    is_private = message.chat.type == 'private'
    is_admin_group = bool(SUPPORT_GROUP_ID) and chat_id == SUPPORT_GROUP_ID

    # ---------- кнопки приветствия ----------
    if data == 'support_start':
        await callback.answer()
        await message.answer("💬 Напиши сообщение одним текстом — передам администраторам.")
        return

    if data == 'question_new':
        if not is_private:
            await callback.answer("Тикеты создаются в ЛС с ботом.", show_alert=True)
            return
        await callback.answer()
        await state.clear()
        await _start_ticket_wizard(state)
        await message.answer(
            "📝 <b>Шаг 1/3 — тема</b>\n\n"
            f"Напиши коротко, о чём вопрос (до {tickets_utils.MAX_SUBJECT_LEN} символов).\n"
            "Отмена: /cancel", parse_mode='HTML')
        return

    # ---------- мастер тикета ----------
    if data == 'ticket_create_confirm':
        if not is_private:
            await callback.answer("Только в ЛС.", show_alert=True)
            return
        await _create_ticket_from_state(callback, state)
        return

    if data == 'ticket_restart':
        if not is_private:
            await callback.answer("Только в ЛС.", show_alert=True)
            return
        await callback.answer()
        await state.clear()
        await _start_ticket_wizard(state)
        await message.answer(
            "✏️ <b>Заново. Шаг 1/3 — тема</b>\n\n"
            f"Напиши тему (до {tickets_utils.MAX_SUBJECT_LEN} символов).\n"
            "Отмена: /cancel", parse_mode='HTML')
        return

    if data == 'ticket_cancel':
        await state.clear()
        await callback.answer("Отменено")
        await message.answer("❌ Создание тикета отменено.")
        return

    # ---------- пагинация меню ----------
    if data == 'tickets_page_noop':
        await callback.answer()
        return

    if data.startswith('tickets_page_'):
        if not is_admin_group:
            await callback.answer("Только в админ-группе.", show_alert=True)
            return
        if not await _is_admin(callback.bot, user.id):
            await callback.answer("⛔ Только администраторы.", show_alert=True)
            return
        try:
            page = int(data[len('tickets_page_'):])
        except ValueError:
            page = 0
        await callback.answer()
        await _send_ticket_menu(message, page, edit=True)
        return

    # ---------- карточка тикета ----------
    if data.startswith('ticket_open_'):
        ticket_id = _parse_id(data, 'ticket_open_')
        if ticket_id is None:
            await callback.answer("Некорректный ID", show_alert=True)
            return

        ticket = tickets_utils.get_ticket(ticket_id)
        if not ticket:
            await callback.answer("Тикет не найден (возможно, закрыт).", show_alert=True)
            return

        if is_admin_group:
            if not await _is_admin(callback.bot, user.id):
                await callback.answer("⛔ Только администраторы.", show_alert=True)
                return
            keyboard = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="💬 Ответить", callback_data=f"ticket_answer_{ticket_id}"
                        ),
                        InlineKeyboardButton(
                            text="🔒 Закрыть", callback_data=f"ticket_close_{ticket_id}"
                        ),
                    ]
                ]
            )
            await callback.answer()
            await message.answer(_ticket_card(ticket), parse_mode='HTML', reply_markup=keyboard)
            return

        if is_private:
            if ticket.get('user_id') != user.id:
                await callback.answer("⛔ Это не твой тикет.", show_alert=True)
                return
            await callback.answer()
            await message.answer(
                _ticket_card(ticket),
                parse_mode='HTML',
                reply_markup=_close_ticket_keyboard(ticket_id),
            )
            return

        await callback.answer()
        return

    # ---------- ответ на тикет ----------
    if data == 'ticket_answer_cancel':
        await state.clear()
        await callback.answer("Отменено")
        await message.answer("❌ Ответ отменён.")
        return

    if data.startswith('ticket_answer_'):
        ticket_id = _parse_id(data, 'ticket_answer_')
        if ticket_id is None:
            await callback.answer("Некорректный ID", show_alert=True)
            return
        if not is_admin_group:
            await callback.answer("Отвечать на тикеты может только админ.", show_alert=True)
            return
        if not await _is_admin(callback.bot, user.id):
            await callback.answer("⛔ Только администраторы.", show_alert=True)
            return
        if not tickets_utils.get_ticket(ticket_id):
            await callback.answer("Тикет не найден (возможно, закрыт).", show_alert=True)
            return

        await state.clear()
        await state.set_state(TicketAnswerStates.waiting_answer)
        await state.update_data(ticket_id=ticket_id)
        await callback.answer()
        await message.answer(
            f"💬 <b>Ответ на тикет #{ticket_id}</b>\n\n"
            "Отправь ответ одним сообщением — он уйдёт автору в ЛС.",
            reply_markup=_cancel_keyboard('ticket_answer_cancel'), parse_mode='HTML')
        return

    # ---------- закрытие тикета ----------
    if data.startswith('ticket_close_'):
        ticket_id = _parse_id(data, 'ticket_close_')
        if ticket_id is None:
            await callback.answer("Некорректный ID", show_alert=True)
            return
        await _close_ticket(callback, ticket_id, is_admin_group)
        return

    # ---------- reply-кнопка из админки ----------
    if data == 'reply_cancel':
        await state.clear()
        await callback.answer("Отменено")
        await message.answer("❌ Ответ отменён.")
        return

    if data.startswith('reply_'):
        target_raw = data[len('reply_'):]
        if not target_raw.isdigit():
            await callback.answer("Некорректный ID", show_alert=True)
            return
        if not is_admin_group:
            await callback.answer("Только в админ-группе.", show_alert=True)
            return
        if not await _is_admin(callback.bot, user.id):
            await callback.answer("⛔ Только администраторы.", show_alert=True)
            return

        target_id = int(target_raw)
        await state.clear()
        await state.set_state(ReplyStates.waiting_reply)
        await state.update_data(user_id=target_id)
        await callback.answer()
        await message.answer(
            f"✍️ Ответ пользователю ID {target_id}\n\n"
            "Отправь ответ одним сообщением.",
            reply_markup=_cancel_keyboard('reply_cancel'),
        )
        return

    await callback.answer()


def _parse_id(data: str, prefix: str):
    try:
        return int(data[len(prefix):])
    except (ValueError, TypeError):
        return None


async def _create_ticket_from_state(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    subject = (data.get('subject') or '').strip()
    description = (data.get('description') or '').strip()

    if not subject or not description:
        await state.clear()
        await callback.answer("Сессия истекла", show_alert=True)
        await callback.message.answer("❌ Сессия создания тикета истекла. Начни заново: /question")
        return

    user = callback.from_user
    ok, payload = tickets_utils.create_ticket(
        user.id, user.username or '', user.full_name or '', subject, description
    )
    await state.clear()

    if not ok:
        await callback.answer("Не удалось создать", show_alert=True)
        await callback.message.answer(f"❌ Не удалось создать тикет: {payload}")
        return

    ticket = payload
    await callback.answer("✅ Тикет создан")
    await callback.message.answer(
        f"✅ <b>Тикет #{ticket['id']} создан!</b>\n\n"
        "Администраторы получили уведомление. Ответ придёт сюда, в ЛС.",
        reply_markup=_close_ticket_keyboard(ticket['id']), parse_mode='HTML')
    await _notify_new_ticket(callback.bot, ticket)


async def _close_ticket(callback: CallbackQuery, ticket_id: int, is_admin_group: bool):
    user = callback.from_user
    ticket = tickets_utils.get_ticket(ticket_id)
    if not ticket:
        await callback.answer("Тикет не найден (возможно, уже закрыт).", show_alert=True)
        return

    is_admin = False
    if is_admin_group:
        is_admin = await _is_admin(callback.bot, user.id)
        if not is_admin:
            await callback.answer("⛔ Только администраторы.", show_alert=True)
            return
    else:
        if ticket.get('user_id') != user.id:
            await callback.answer("⛔ Это не твой тикет.", show_alert=True)
            return

    ok, payload = tickets_utils.close_ticket(ticket_id, user.id, is_admin)
    if not ok:
        await callback.answer(f"❌ {payload}", show_alert=True)
        return

    await callback.answer("🔒 Тикет закрыт")
    author_id = ticket.get('user_id')

    if is_admin_group:
        await callback.message.answer(f"🔒 Тикет #{ticket_id} закрыт.")
        if author_id:
            await _safe_send(
                callback.bot,
                author_id,
                f"🔒 Твой тикет #{ticket_id} закрыт администратором.",
            )
    else:
        await callback.message.answer(
            f"🔒 Тикет #{ticket_id} закрыт.",
        )
        await _notify_admin_group(
            callback.bot, f"🔒 Тикет #{ticket_id} закрыт автором."
        )


# ======================== ОШИБКИ / ЗАПУСК ========================

async def _on_error(event: ErrorEvent):
    logger.exception(f"🔥 Необработанная ошибка SedrikAI: {event.exception}")
    update = event.update
    try:
        if update.callback_query:
            await update.callback_query.answer(
                "⚠️ Внутренняя ошибка. Попробуй позже.", show_alert=True
            )
        elif update.message:
            await update.message.answer("⚠️ Внутренняя ошибка. Попробуй позже.")
    except Exception:
        pass


async def _check_support_group(bot) -> bool:
    """Самопроверка группы поддержки при старте (08.12.2026)."""
    global _support_ready, _support_reason, _owner_warned
    _support_ready = False
    _support_reason = ''

    if not SUPPORT_GROUP_ID:
        _support_reason = 'SUPPORT_GROUP_ID не задан'
        logger.warning(f"⚠️ {_support_reason}")
        await _warn_owner_once(bot, _support_reason)
        return False

    if SUPPORT_GROUP_ID > 0 or not str(SUPPORT_GROUP_ID).startswith('-100'):
        _support_reason = f'неверный формат SUPPORT_GROUP_ID={SUPPORT_GROUP_ID} (нужен -100...)'
        logger.warning(f"⚠️ {_support_reason}")
        await _warn_owner_once(bot, _support_reason)
        return False

    try:
        chat = await bot.get_chat(SUPPORT_GROUP_ID)
        logger.info(f"✅ Группа поддержки: {chat.title or chat.id}")
    except Exception as e:
        _support_reason = f'бот не в группе поддержки / группа не найдена: {type(e).__name__}: {e}'
        logger.exception(f"❌ {_support_reason}")
        await _warn_owner_once(bot, _support_reason)
        return False

    try:
        member = await bot.get_chat_member(SUPPORT_GROUP_ID, bot.id)
        status = getattr(member, 'status', 'unknown')
        can_send = getattr(member, 'can_send_messages', True)
        if status not in ('administrator', 'creator', 'member') or can_send is False:
            _support_reason = f'нет прав писать в группе (status={status}, can_send={can_send})'
            logger.warning(f"⚠️ {_support_reason}")
            await _warn_owner_once(bot, _support_reason)
            return False
    except Exception as e:
        _support_reason = f'не удалось проверить права бота: {type(e).__name__}: {e}'
        logger.exception(f"❌ {_support_reason}")
        await _warn_owner_once(bot, _support_reason)
        return False

    _support_ready = True
    logger.info("✅ Поддержка готова: бот в группе и может писать")
    return True


async def _warn_owner_once(bot, reason: str):
    """Одно ЛС владельцу за запуск, без спама."""
    global _owner_warned
    if _owner_warned or not OWNER_ID or bot is None:
        return
    _owner_warned = True
    try:
        await bot.send_message(
            OWNER_ID,
            f"⚠️ <b>SedrikAI: поддержка не работает</b>\n\n{_esc(reason)}\n\n"
            f"Добавь бота в группу поддержки (SUPPORT_GROUP_ID) и дай права писать.",
            parse_mode='HTML',
        )
    except Exception as e:
        logger.error(f"❌ Не удалось предупредить владельца: {e}")

def _create_bot(token: str) -> Bot:
    if USE_PROXY and PRIORITY_PROXY:
        logger.info("🌐 SedrikAI: подключение через прокси")
        session = AiohttpSession(proxy=PRIORITY_PROXY)
        return Bot(token=token, session=session)
    logger.info("ℹ️ SedrikAI: прямое подключение")
    return Bot(token=token)


def create_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(_build_user_router())
    dp.include_router(_build_admin_router())
    dp.include_router(_build_callback_router())
    dp.errors.register(_on_error)
    return dp


async def run_sedrikai_bot():
    """
    Бесконечный цикл polling'а второго бота.

    Нет токена → сразу None (основной бот продолжает работать).
    Любая ошибка → лог + реконнект через 10 секунд.
    """
    token = os.getenv('SEDRIKAI_BOT_TOKEN')
    if not token:
        logger.warning("⚠️ SEDRIKAI_BOT_TOKEN не задан — пересыльщик не запущен")
        return None

    logger.info("🚀 Запуск SedrikAI-пересыльщика")
    while True:
        bot = None
        try:
            bot = _create_bot(token)
            # 🆕 08.12.2026: проверяем группу поддержки и права до polling
            await _check_support_group(bot)
            dp = create_dispatcher()
            await dp.start_polling(bot, skip_updates=False)
            logger.warning("⚠️ SedrikAI polling завершился, перезапуск через 10 с")
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            logger.info("🛑 SedrikAI остановлен")
            raise
        except Exception as e:
            logger.error(f"❌ SedrikAI упал: {e}")
            await asyncio.sleep(10)
        finally:
            if bot:
                try:
                    await bot.session.close()
                except Exception:
                    pass
