# ============================================================
# ⚠️ ВАЖНОЕ ПРАВИЛО ДЛЯ КОМАНД ВО ФЛУДЕ
# ============================================================
# 
# Во флуд-чате (GENERAL_CHAT_ID) РАЗРЕШЕНЫ ТОЛЬКО:
# - /members (только количество)
# - /roles (только список, БЕЗ КНОПОК)
# - /call, /callfal, /callstaff (для админов)
# - /hide, /menu (управление клавиатурой)
# - /stats (только админам, краткая версия)
# 
# ВСЕ ОСТАЛЬНЫЕ КОМАНДЫ — ЗАПРЕЩЕНЫ!
# ============================================================

import os
import html
import time
import datetime
import logging
import matplotlib
matplotlib.use('Agg') # Обязательно для работы без графического интерфейса
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator
import numpy as np
from aiogram import Router, F, types
from aiogram.filters import Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, ReplyKeyboardRemove, FSInputFile, InputMediaPhoto
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import WebAppInfo
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from aiogram.filters import CommandStart

from config import GENERAL_CHAT_ID, DATA_DIR, PRIVACY_POLICY_URL, TERMS_OF_USE_URL
from utils.admin_utils import get_admin_rank, is_admin, load_admins
from utils.user_utils import (
    load_users, get_users_count, get_user_by_id, get_role_stats,
    set_birthday, get_birthday, set_notify_norm, get_notify_norm,
    get_changes_count, add_user, set_agreed_to_privacy, set_consent
)
from utils.requests_utils import get_request_by_user_id, get_pending_count
from utils.role_utils import (
    get_taken_roles, count_taken_roles,
    get_user_role as get_user_role_from_roles,
    get_all_seasons, get_roles_by_season, load_roles_status,
    format_role_display, get_user_role_key
)
from utils.counters import (
    get_message_count, get_week_daily_counts, get_last_7_days_count
)
from utils.user_history import load_user_history
from utils.settings_utils import get_messages_norm, get_messages_norm_low
from .keyboards import get_main_keyboard
from utils.norm_utils import get_user_category, get_emoji
from utils.text_utils import esc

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

MEMBERS_PER_PAGE = 25

# ============================================================
# 🛡️ БЕЗОПАСНЫЙ ОТВЕТ НА CALLBACK (от query is too old)
# ============================================================

async def _safe_answer(callback: CallbackQuery, text: str = None, show_alert: bool = False):
    try:
        await callback.answer(text=text, show_alert=show_alert)
    except TelegramBadRequest as e:
        if "query is too old" not in str(e):
            logger.warning(f"Ошибка callback.answer: {e}")
    except Exception as e:
        logger.warning(f"Неизвестная ошибка callback.answer: {e}")

# ============================================================
# ⚠️ FSM для /setbirthday
# ============================================================

class SetBirthdayStates(StatesGroup):
    choosing_day = State()
    choosing_month = State()

MONTHS_RU = [
    'январь', 'февраль', 'март', 'апрель', 'май', 'июнь',
    'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь'
]

def _build_days_keyboard() -> InlineKeyboardMarkup:
    buttons = []
    row = []
    for day in range(1, 32):
        row.append(InlineKeyboardButton(
            text=str(day),
            callback_data=f"bday_day_{day}"
        ))
        if len(row) == 7:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    buttons.append([InlineKeyboardButton(text="⏭️ Пропустить (00.00)", callback_data="bday_skip")])
    buttons.append([InlineKeyboardButton(text="❌ Отмена", callback_data="bday_cancel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def _build_months_keyboard() -> InlineKeyboardMarkup:
    buttons = []
    for i in range(0, 12, 3):
        row = []
        for j in range(3):
            if i + j < 12:
                row.append(InlineKeyboardButton(
                    text=MONTHS_RU[i + j].capitalize(),
                    callback_data=f"bday_month_{i + j + 1}"
                ))
        buttons.append(row)
    buttons.append([InlineKeyboardButton(text="⏭️ Пропустить (00.00)", callback_data="bday_skip")])
    buttons.append([InlineKeyboardButton(text="❌ Отмена", callback_data="bday_cancel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# ============================================================
# 🆕 /start и Согласие с Политикой (152-ФЗ)
# ============================================================

@router.message(Command('start', 'старт'))
async def cmd_start(message: Message):
    user_id = message.from_user.id if message.from_user else None
    if user_id is None:
        await message.answer("❌ Не удалось определить пользователя.")
        return

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer("⛔ Эта команда недоступна во флуд-чате.")
        return

    user = get_user_by_id(user_id)

    try:
        from config import PRIVACY_URL as _PRIVACY_URL
    except Exception:
        _PRIVACY_URL = PRIVACY_POLICY_URL

    # ⚠️ ЮРИДИЧЕСКАЯ ПРОВЕРКА (20.12.2026): данные — только после явного согласия (Закон РБ №99-З)
    if not user or not user.get('agreed_to_privacy', False):
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📄 Политика конфиденциальности", url=_PRIVACY_URL)],
            [InlineKeyboardButton(text="📜 Правила пользования", url=TERMS_OF_USE_URL)],
            [InlineKeyboardButton(text="✅ Я согласен с условиями", callback_data="agree_privacy")]
        ])

        await message.answer(
            "👋 <b>Добро пожаловать!</b>\n\n"
            "Перед началом работы, пожалуйста, ознакомьтесь с:\n"
            "• Политикой конфиденциальности\n"
            "• Правилами пользования\n\n"
            "<i>Нажимая «✅ Я согласен», вы даёте своё согласие на обработку персональных данных "
            "в соответствии с Политикой конфиденциальности и Законом Республики Беларусь №99-З "
            "«О защите персональных данных».</i>\n\n"
            f"🔗 Подробнее: {_PRIVACY_URL}",
            parse_mode="HTML",
            reply_markup=keyboard
        )
        return

    # 🆕 20.12.2026: уведомление об обновлении политики (версия < 2.0)
    try:
        if str(user.get('consent_version') or '') < '2.0':
            await message.answer(
                "⚠️ <b>Политика конфиденциальности обновлена.</b>\n\n"
                "Продолжая использование, вы соглашаетесь с новой версией.\n"
                f"Подробнее: {_PRIVACY_URL}\n\n"
                "Для отзыва согласия используйте /deletedata",
                parse_mode="HTML",
            )
            set_consent(user_id, "2.0", agreed=True, notice=True)
    except Exception as e:
        logger.error(f"policy notice: {e}")

    # Если согласился — показываем стандартное приветствие
    history = load_user_history(user_id)
    is_returning = bool(history)

    request = get_request_by_user_id(user_id)
    status_text = ""
    if request:
        if request.get('status') == 'pending':
            status_text = "\n\n📌 Ваша заявка рассматривается администрацией."
        elif request.get('status') == 'approved':
            status_text = "\n\n✅ Ваша заявка одобрена!"
        elif request.get('status') == 'rejected':
            status_text = "\n\n❌ Ваша заявка отклонена. Попробуйте подать новую."

    safe_name = esc(message.from_user.full_name)
    
    if is_returning:
        greeting = f"👋 <b>С возвращением, {safe_name}!</b>\n\n"
    else:
        greeting = f"👋 Добро пожаловать, <b>{safe_name}</b>!\n\n"

    text = (
        greeting +
        f"Я бот для управления ролями и заявками.\n"
        f"Если у вас есть вопросы — напишите <b>@Sedrikai_bot</b> (бот-пересыльщик), "
        f"и ближайший освободившийся администратор ответит вам, как только сможет.\n\n"
        f"📌 Используйте /help для списка команд.{status_text}"
    )

    # 🚀 КНОПКА ДЛЯ WEBAPP С РАБОЧЕЙ ССЫЛКОЙ TAILSCALE
    webapp_url = "https://desktop-59ivett.taile71e4d.ts.net/webapp"
    
    webapp_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚀 Открыть WebApp", web_app=WebAppInfo(url=webapp_url))]
    ])

    await message.answer(
        text, 
        parse_mode="HTML", 
        reply_markup=webapp_keyboard
    )


@router.callback_query(F.data == "agree_privacy")
async def agree_privacy_callback(callback: CallbackQuery):
    await _safe_answer(callback)
    user_id = callback.from_user.id
    
    # Если юзера нет — создаём его
    user = get_user_by_id(user_id)
    if not user:
        add_user(
            user_id,
            callback.from_user.username or '',
            callback.from_user.full_name or '',
            role='0'
        )
    
    # Ставим флаг согласия и версию (Закон РБ №99-З)
    set_consent(user_id, "2.0", agreed=True, notice=True)
    
    try:
        await callback.message.delete()
    except Exception:
        pass
    
    # СРАЗУ ПОКАЗЫВАЕМ МЕНЮ, чтобы не заставлять писать /start
    safe_name = esc(callback.from_user.full_name)
    text = (
        f"✅ <b>Спасибо! Вы приняли условия.</b>\n\n"
        f"👋 Добро пожаловать, <b>{safe_name}</b>!\n\n"
        f"Я бот для управления ролями и заявками.\n"
        f"Если у вас есть вопросы — напишите <b>@Sedrikai_bot</b>.\n\n"
        f"📌 Используйте /help для списка команд."
    )
    await callback.message.answer(text, parse_mode="HTML", reply_markup=get_main_keyboard(user_id, callback.message.chat.id))
    logger.info(f"👤 {user_id} согласился с политикой конфиденциальности")

# ============================================================
# 📚 /help
# ============================================================

@router.message(Command('help', 'помощь', 'хелп'))
async def cmd_help(message: Message):
    user_id = message.from_user.id if message.from_user else None
    if user_id is None:
        await message.answer("❌ Не удалось определить пользователя.")
        return

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer("⛔ Эта команда недоступна во флуд-чате.")
        return

    is_admin_user = is_admin(user_id)
    rank = get_admin_rank(user_id)
    user_data = get_user_by_id(user_id)
    is_registered = user_data is not None

    if not is_registered:
        buttons = [
            [InlineKeyboardButton(text="👤 Основное", callback_data="help_group_main")]
        ]
        text = (
            "📚 <b>Справка</b>\n\n"
            "⚠️ Вы ещё не зарегистрированы в системе.\n"
            "Чтобы получить доступ ко всем командам — подайте заявку через /apply.\n\n"
            "Нажмите на группу чтобы посмотреть команды:"
        )
        await message.answer(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
        return

    buttons = [
        [InlineKeyboardButton(text="👤 Для всех", callback_data="help_group_main")],
        [InlineKeyboardButton(text="📝 Заявки", callback_data="help_group_apply")],
        [InlineKeyboardButton(text="⏳ Ресты", callback_data="help_group_rest")],
        [InlineKeyboardButton(text="📢 Калы", callback_data="help_group_calls")],
        [InlineKeyboardButton(text="🪙 Экономика", callback_data="help_group_economy")],
        [InlineKeyboardButton(text="🩺 Диагностика", callback_data="help_group_diag")],
        [InlineKeyboardButton(text="🇷🇺 Русские алиасы", callback_data="help_group_aliases")],
    ]

    if is_admin_user:
        buttons.append([InlineKeyboardButton(text="🔐 Административные", callback_data="help_group_admin")])

    if rank == 1:
        buttons.append([InlineKeyboardButton(text="👑 Владелец", callback_data="help_group_owner")])

    text = (
        "📚 <b>Справка</b>\n\n"
        "Нажмите на группу чтобы посмотреть команды.\n\n"
        f"⭐ Ваш ранг: <b>{'Владелец' if rank == 1 else 'Админ' if rank == 2 else 'Модератор' if rank == 3 else 'Участник'}</b>"
    )

    await message.answer(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))

HELP_GROUPS = {
    "main": {
        "title": "👤 Основное",
        "text": (
            "👤 <b>Основные команды</b>\n\n"
            "/start — приветствие и согласие 152-ФЗ\n"
            "/help — эта справка\n"
            "/about — инфо о флуд-чате\n"
            "/aboutme — твои данные\n"
            "/update — проверить статус регистрации\n"
            "/members — участники (в ЛС — список)\n"
            "/roles — роли по сезонам\n"
            "/setbirthday — установить ДР\n"
            "/subnorm /unsubnorm — подписка на норму\n"
            "/mynorm — график активности за неделю\n"
            "/history — история (админ: /history ID)\n"
            "/hide /menu — скрыть/показать клавиатуру\n\n"
            "🗳️ <b>Петиции:</b>\n"
            "/petition_create [goal|suggestion] [текст] [голоса]\n"
            "/petition_vote [ID] — проголосовать\n"
            "/petition_list — активные\n"
            "/petition_cancel [ID] — отменить свою"
        )
    },
    "economy": {
        "title": "🪙 Экономика",
        "text": (
            "🪙 <b>Экономика и рейтинг</b>\n\n"
            "/rating — твой рейтинг, место и топ-10\n"
            "/shop — магазин титулов\n"
            "/buy [титул] — купить титул\n\n"
            "Титулы:\n"
            "🔥 Огонь — 100 монет (анимация в WebApp)\n"
            "🌟 Легенда — 500 монет\n"
            "👑 Бог флуда — 1000 монет\n\n"
            "<i>Рейтинг: +0.1 за сообщение, +1 за норму, "
            "+0.5 за неделю без варнов, +7 за месяц. Варн −17, бан −50.</i>\n"
            "Монеты: вдвое больше, за варны/баны не снимаются."
        )
    },
    "apply": {
        "title": "📝 Заявки",
        "text": (
            "📝 <b>Заявки и роли</b>\n\n"
            "/apply — подать заявку на роль\n"
            "/free — освободить свою роль\n"
            "/cancel_request — отменить заявку\n\n"
            "📌 Для админов:\n"
            "/requests — список заявок\n"
            "/approve [ID] — одобрить\n"
            "/reject [ID] — отклонить"
        )
    },
    "rest": {
        "title": "⏳ Ресты",
        "text": (
            "⏳ <b>Ресты</b>\n\n"
            "/rest — подать заявку на рест\n\n"
            "📌 Для админов:\n"
            "/restlist — список активных рестов\n"
            "/unrest — снять рест\n"
            "/restextend — продлить рест\n"
            "/setrest — поставить рест\n"
            "/giverest [ID] [дней] — отправить в рест за юзера"
        )
    },
    "calls": {
        "title": "📢 Калы",
        "text": (
            "📢 <b>Калы</b>\n\n"
            "/regc — подписаться на калы\n"
            "/unregc — отписаться от калов\n\n"
            "📌 Для админов:\n"
            "/call — обычный кал\n"
            "/callfal — непропускаемый кал\n"
            "/callstaff — кал только для администрации"
        )
    },
    "admin": {
        "title": "🔐 Админ",
        "text": (
            "🔐 <b>Административные команды</b>\n\n"
            "/admins — список администраторов\n"
            "/users — полный список участников\n"
            "/adduser [ID] — добавить участника\n"
            "/removeuser [ID] — удалить участника\n"
            "/resetuser [ID] — сбросить пользователя\n"
            "/refresh — обновить список\n"
            "/find [ID] /finduser [@username] /findrole [запрос]\n"
            "/userstats [ID] — статистика пользователя\n"
            "/stats — статистика бота\n"
            "/checknorm — проверка нормы (в окне чистки)\n"
            "/sync_norm [дни] [сообщений] — начислить норму\n"
            "/check_chats — диагностика чатов\n"
            "/promote /demote /setrank — управление рангами"
        )
    },
    "diag": {
        "title": "🩺 Диагностика",
        "text": (
            "🩺 <b>Диагностика и сервис</b>\n\n"
            "/diag — отчёт, действия, self-check (владелец)\n"
            "/ping — задержка Telegram API\n"
            "/logs — последние строки errors.txt\n"
            "/warns [ID] — активные варны\n"
            "/check_chats — где бот админ\n"
            "/clearme — удалить свои данные\n"
            "/test_tts [голос] — тест озвучки"
        )
    },
    "owner": {
        "title": "👑 Владелец",
        "text": (
            "👑 <b>Команды владельца</b>\n\n"
            "/settings — меню настроек (чистка, AI-модерация, TTS…)\n"
            "/diag — полная диагностика\n"
            "/setrank [ID] [ранг] — назначить ранг\n"
            "/close /open — закрыть/открыть набор\n"
            "/message_all — рассылка всем юзерам"
        )
    },
    "aliases": {
        "title": "🇷🇺 Русские алиасы",
        "text": (
            "🇷🇺 <b>Русские алиасы</b>\n\n"
            "Английские команды работают как раньше.\n\n"
            "👤 /старт /помощь /хелп /о_боте /инфо /обо_мне /я\n"
            "📊 /обновить /история /др /день_рождения /установить_др\n"
            "🔔 /подписка_норма /отписка_норма /скрыть /меню\n"
            "🪙 /рейтинг /магазин /купить\n"
            "🗳️ /создать_петицию /голос /петиции /отменить_петицию\n"
            "📝 /участники /состав /роли /заявка /подать_заявку\n"
            "   /освободить /свободная_роль /отменить_заявку\n"
            "   /заявки /одобрить /отклонить /найти_роль\n"
            "⏳ /рест /отдых /список_рестов /снять_рест /продлить_рест\n"
            "   /поставить_рест /выдать_рест\n"
            "📢 /кал /созыв /кал_фал /созыв_фал /кал_стафф /созыв_стафф\n"
            "   /подписка_кал /отписка_кал\n"
            "📈 /майнорм /моя_норма /норма /чекнорм /проверка_нормы /чистка\n"
            "   /стата /статистика /стата_юзера /начислить_норму\n"
            "🔐 /админы /администрация /юзеры /пользователи\n"
            "   /добавить_юзера /удалить_юзера /сбросить_юзера\n"
            "   /обновить_список /найти /найти_юзера\n"
            "   /повысить /понизить /установить_ранг /рассылка\n"
            "   /настройки /диагностика /диаг /проверка_чатов\n"
            "   /закрыть_набор /открыть_набор /очистить_меня /логи /пинг /варны"
        )
    },
}

@router.callback_query(F.data.startswith("help_group_"))
async def help_group_callback(callback: CallbackQuery):
    await _safe_answer(callback)

    if callback.message.chat.id == GENERAL_CHAT_ID:
        await _safe_answer(callback, "⛔ Во флуд-чате недоступно.", show_alert=True)
        return

    group_key = callback.data.replace("help_group_", "")
    group = HELP_GROUPS.get(group_key)

    if not group:
        await _safe_answer(callback, "❌ Группа не найдена.", show_alert=True)
        return

    buttons = [
        [InlineKeyboardButton(text="🔙 Назад", callback_data="help_back")]
    ]

    try:
        await callback.message.edit_text(
            group["text"],
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            logger.error(f"Ошибка редактирования help_group: {e}")

@router.callback_query(F.data == "help_back")
async def help_back_callback(callback: CallbackQuery):
    await _safe_answer(callback)

    if callback.message.chat.id == GENERAL_CHAT_ID:
        await _safe_answer(callback, "⛔ Недоступно.", show_alert=True)
        return

    user_id = callback.from_user.id
    is_admin_user = is_admin(user_id)
    rank = get_admin_rank(user_id)
    user_data = get_user_by_id(user_id)
    is_registered = user_data is not None

    if not is_registered:
        buttons = [
            [InlineKeyboardButton(text="👤 Основное", callback_data="help_group_main")]
        ]
        text = (
            "📚 <b>Справка</b>\n\n"
            "⚠️ Вы ещё не зарегистрированы в системе.\n"
            "Чтобы получить доступ ко всем командам — подайте заявку через /apply.\n\n"
            "Нажмите на группу чтобы посмотреть команды:"
        )
        try:
            await callback.message.edit_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
        except TelegramBadRequest:
            pass
        return

    buttons = [
        [InlineKeyboardButton(text="👤 Для всех", callback_data="help_group_main")],
        [InlineKeyboardButton(text="📝 Заявки", callback_data="help_group_apply")],
        [InlineKeyboardButton(text="⏳ Ресты", callback_data="help_group_rest")],
        [InlineKeyboardButton(text="📢 Калы", callback_data="help_group_calls")],
        [InlineKeyboardButton(text="🪙 Экономика", callback_data="help_group_economy")],
        [InlineKeyboardButton(text="🩺 Диагностика", callback_data="help_group_diag")],
        [InlineKeyboardButton(text="🇷🇺 Русские алиасы", callback_data="help_group_aliases")],
    ]

    if is_admin_user:
        buttons.append([InlineKeyboardButton(text="🔐 Административные", callback_data="help_group_admin")])

    if rank == 1:
        buttons.append([InlineKeyboardButton(text="👑 Владелец", callback_data="help_group_owner")])

    text = (
        "📚 <b>Справка</b>\n\n"
        "Нажмите на группу чтобы посмотреть команды.\n\n"
        f"⭐ Ваш ранг: <b>{'Владелец' if rank == 1 else 'Админ' if rank == 2 else 'Модератор' if rank == 3 else 'Участник'}</b>"
    )

    try:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    except TelegramBadRequest:
        pass

# ============================================================
# 🎂 /setbirthday
# ============================================================

@router.message(Command('setbirthday', 'др', 'день_рождения', 'установить_др'))
async def cmd_setbirthday(message: Message, state: FSMContext):
    user_id = message.from_user.id

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer("⛔ Эта команда недоступна во флуд-чате.")
        return

    user_data = get_user_by_id(user_id)
    if not user_data:
        await message.answer(
            "⛔ Для установки ДР нужно сначала зарегистрироваться.\n"
            "Подайте заявку через /apply."
        )
        return

    current = get_birthday(user_id)
    current_text = f"\n\n📌 Текущая дата: <b>{current}</b>" if current else ""

    await state.set_state(SetBirthdayStates.choosing_day)
    await message.answer(
        f"🎂 <b>Установка даты рождения</b>{current_text}\n\n"
        f"Выберите <b>день</b>:",
        parse_mode="HTML",
        reply_markup=_build_days_keyboard()
    )

@router.callback_query(SetBirthdayStates.choosing_day, F.data.startswith("bday_day_"))
async def bday_day_chosen(callback: CallbackQuery, state: FSMContext):
    await _safe_answer(callback)
    try:
        day = int(callback.data.replace("bday_day_", ""))
    except ValueError:
        return

    await state.update_data(bday_day=day)
    await state.set_state(SetBirthdayStates.choosing_month)

    try:
        await callback.message.edit_text(
            f"🎂 <b>Установка даты рождения</b>\n\n"
            f"День: <b>{day}</b>\n\n"
            f"Теперь выберите <b>месяц</b>:",
            parse_mode="HTML",
            reply_markup=_build_months_keyboard()
        )
    except Exception:
        pass

@router.callback_query(SetBirthdayStates.choosing_month, F.data.startswith("bday_month_"))
async def bday_month_chosen(callback: CallbackQuery, state: FSMContext):
    await _safe_answer(callback)
    try:
        month = int(callback.data.replace("bday_month_", ""))
    except ValueError:
        return

    data = await state.get_data()
    day = data.get('bday_day')
    from_approval = data.get('from_approval', False) # 🆕 Флаг
    
    if not day:
        await callback.message.edit_text("❌ Ошибка: день потерян. Начните заново /setbirthday.")
        await state.clear()
        return

    user_id = callback.from_user.id
    birthday = f"{day:02d}.{month:02d}"

    set_birthday(user_id, birthday)

    try:
        from utils.user_history import set_birthday as hist_set_birthday
        hist_set_birthday(user_id, birthday)
    except Exception as e:
        logger.error(f"❌ Не удалось сохранить ДР в историю: {e}")

    await state.clear()

    text = (
        f"✅ <b>Дата рождения сохранена!</b>\n\n"
        f"🎂 {birthday}\n\n"
        f"📌 Поздравления приходят 00:00 (лично) и 12:00 (в чат)."
    )

    kb = None
    # 🆕 Если пришли из одобрения заявки — добавляем ссылку и кнопку
    if from_approval:
        user = get_user_by_id(user_id)
        if user and user.get('invite_link'):
            invite_link = user['invite_link']
            text += f"\n\n🔗 <b>Ссылка на вход в чат (действует 2 дня, 1 вход):</b>\n{invite_link}"
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🚀 Перейти в чат", url=invite_link)]
            ])
        else:
            text += "\n\n⚠️ Ссылка не найдена. Напиши /start"

    await callback.message.edit_text(text, parse_mode="HTML", disable_web_page_preview=True, reply_markup=kb)
    logger.info(f"🎂 {user_id} установил ДР: {birthday}")


@router.callback_query(F.data == "bday_skip")
async def bday_skip(callback: CallbackQuery, state: FSMContext):
    await _safe_answer(callback)
    user_id = callback.from_user.id
    
    data = await state.get_data()
    from_approval = data.get('from_approval', False)
    
    set_birthday(user_id, "00.00")
    
    try:
        from utils.user_history import set_birthday as hist_set_birthday
        hist_set_birthday(user_id, "00.00")
    except Exception as e:
        logger.error(f"❌ Не удалось сохранить ДР в историю: {e}")
        
    await state.clear()

    text = "✅ <b>Дата рождения пропущена.</b>\n\nТеперь в профиле будет указано 00.00, и поздравления не будут приходить."
    
    kb = None
    if from_approval:
        user = get_user_by_id(user_id)
        if user and user.get('invite_link'):
            invite_link = user['invite_link']
            text += f"\n\n🔗 <b>Ссылка на вход в чат (действует 2 дня, 1 вход):</b>\n{invite_link}"
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🚀 Перейти в чат", url=invite_link)]
            ])
        else:
            text += "\n\n⚠️ Ссылка не найдена. Напиши /start"

    await callback.message.edit_text(text, parse_mode="HTML", disable_web_page_preview=True, reply_markup=kb)
    logger.info(f"🎂 {user_id} пропустил установку ДР")

@router.callback_query(F.data == "bday_cancel")
async def bday_cancel(callback: CallbackQuery, state: FSMContext):
    await _safe_answer(callback)
    await state.clear()
    try:
        await callback.message.edit_text("❌ Установка ДР отменена.")
    except Exception:
        pass

# ============================================================
# 🔔 /subnorm, /unsubnorm
# ============================================================

@router.message(Command('subnorm', 'подписка_норма'))
async def cmd_subnorm(message: Message):
    user_id = message.from_user.id

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer("⛔ Только в ЛС.")
        return

    user_data = get_user_by_id(user_id)
    if not user_data:
        await message.answer("⛔ Сначала зарегистрируйтесь (/apply).")
        return

    if get_notify_norm(user_id):
        await message.answer("ℹ️ Вы уже подписаны на уведомления о норме.")
        return

    set_notify_norm(user_id, True)
    await message.answer(
        "🔔 <b>Вы подписались на уведомления о норме!</b>\n\n"
        "Теперь бот напишет вам в ЛС, когда вы наберёте норму за неделю.",
        parse_mode="HTML"
    )
    logger.info(f"🔔 {user_id} подписался на уведомления о норме")

@router.message(Command('unsubnorm', 'отписка_норма'))
async def cmd_unsubnorm(message: Message):
    user_id = message.from_user.id

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer("⛔ Только в ЛС.")
        return

    user_data = get_user_by_id(user_id)
    if not user_data:
        await message.answer("⛔ Сначала зарегистрируйтесь (/apply).")
        return

    if not get_notify_norm(user_id):
        await message.answer("ℹ️ Вы уже отписаны от уведомлений о норме.")
        return

    set_notify_norm(user_id, False)
    await message.answer(
        "🔕 <b>Вы отписались от уведомлений о норме.</b>\n\n"
        "Чтобы подписаться обратно — /subnorm.",
        parse_mode="HTML"
    )
    logger.info(f"🔕 {user_id} отписался от уведомлений о норме")

# ============================================================
# ============================================================
# 🔐 /privacy — ссылка на политику (20.12.2026)
# ============================================================

@router.message(Command('privacy', 'политика', 'конфиденциальность'))
async def cmd_privacy(message: Message):
    try:
        from config import PRIVACY_URL as _PRIVACY_URL
    except Exception:
        _PRIVACY_URL = PRIVACY_POLICY_URL
    await message.answer(
        "🔐 <b>Политика конфиденциальности</b>\n\n"
        f"📄 {_PRIVACY_URL}\n\n"
        "Отозвать согласие и удалить данные: /deletedata",
        parse_mode="HTML",
    )


# 📖 /about
# ============================================================

@router.message(Command('about', 'о_боте', 'инфо'))
async def cmd_about(message: Message):
    user_id = message.from_user.id if message.from_user else None
    if user_id is None:
        await message.answer("❌ Не удалось определить пользователя.")
        return

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer("⛔ Эта команда недоступна во флуд-чате.")
        return

    users_count = count_taken_roles()
    pending_count = get_pending_count()
    try:
        from utils.settings_utils import get_setting
        flood_creation = datetime.date.fromisoformat(str(get_setting('flood_created_at', '2026-04-12')))
    except (ValueError, TypeError):
        flood_creation = datetime.date(2026, 4, 12)
    days = max(0, (datetime.date.today() - flood_creation).days)

    text = (
        f"💬 <b>Информация о флуде (чате)</b>\n\n"
        f"👥 Участников: {users_count}\n"
        f"📅 Чату: {days} дн. ({flood_creation})\n"
        f"📝 Заявок в ожидании: {pending_count}\n\n"
        f"🔗 <b>Ссылка для просмотра инфо:</b>\n"
        f"👉 <a href='https://t.me/Gos_iinfo'>Нажмите для просмотра</a>\n\n"
        f"📝 <b>Хотите вступить?</b>\n"
        f"Подайте заявку через /apply в личных сообщениях с ботом."
    )

    await message.answer(text, parse_mode="HTML", reply_markup=get_main_keyboard(user_id, message.chat.id), disable_web_page_preview=False)

# ============================================================
# 📖 /aboutme
# ============================================================

@router.message(Command('aboutme', 'обо_мне', 'я'))
async def cmd_aboutme(message: Message):
    user = message.from_user
    if user is None:
        await message.answer("❌ Не удалось определить пользователя.")
        return

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer("⛔ Эта команда недоступна во флуд-чате.")
        return

    rank = get_admin_rank(user.id)
    rank_name = {1: "👑 Владелец", 2: "🔐 Админ", 3: "🛡️ Модератор"}.get(rank, "👤 Нет")
    character = get_user_role_from_roles(user.id) or "Не указан"

    request = get_request_by_user_id(user.id)
    status_text = ""
    if request:
        status_map = {
            'pending': '⏳ Ожидает рассмотрения',
            'approved': '✅ Одобрена',
            'rejected': '❌ Отклонена'
        }
        status_text = f"\n📝 Статус заявки: {status_map.get(request.get('status'), 'Неизвестно')}"
        if request.get('status') == 'pending':
            status_text += f"\n📌 Роль: {request.get('role', 'Не указана')}"
            status_text += f"\n📌 Должность: {request.get('position_name', request.get('position', 'Не указана'))}"

    birthday = get_birthday(user.id)
    notify_norm = get_notify_norm(user.id)
    bday_text = f"\n🎂 ДР: <b>{birthday}</b>" if birthday and birthday != "00.00" else "\n🎂 ДР: <i>не указан</i> (/setbirthday)"
    notify_text = f"\n🔔 Уведомления о норме: {'✅ вкл' if notify_norm else '❌ выкл'}"

    user_data = get_user_by_id(user.id)
    rest_text = ""
    if user_data and user_data.get('rest'):
        rest_end = user_data.get('rest_end_date', '?')
        rest_text = f"\n⏳ <b>В ресте до:</b> {rest_end}"

    safe_name = esc(user.full_name)
    safe_username = esc(user.username if user.username else 'не указан')

    text = (
        f"📝 <b>Ваши данные</b>\n\n"
        f"👤 Имя: <b>{safe_name}</b>\n"
        f"🔖 Юзернейм: @{safe_username}\n"
        f"🆔 ID: <code>{user.id}</code>\n"
        f"⭐ Ранг: {rank_name}\n"
        f"🎭 Персонаж: {character}"
        f"{bday_text}"
        f"{notify_text}"
        f"{rest_text}"
        f"{status_text}"
    )

    await message.answer(text, parse_mode="HTML", reply_markup=get_main_keyboard(user.id, message.chat.id))

# ============================================================
# 📖 /update
# ============================================================

@router.message(Command('update', 'обновить'))
async def cmd_update(message: Message):
    user = message.from_user
    if user is None:
        await message.answer("❌ Не удалось определить пользователя.")
        return

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer("⛔ Эта команда недоступна во флуд-чате.")
        return

    user_id = user.id
    user_data = get_user_by_id(user_id)

    if user_data is None:
        await message.answer(
            "❌ Вы не зарегистрированы!\n\n"
            "📌 Чтобы зарегистрироваться, перейдите в бота:\n"
            f"👉 @REG_sf_BOT\n\n"
            "И подайте заявку через команду /apply в личных сообщениях с ботом."
        )
        return

    user_role = get_user_role_from_roles(user_id)

    if user_role:
        await message.answer(
            f"👤 <b>Ваши данные:</b>\n\n"
            f"📌 Имя: {esc(user_data['full_name'])}\n"
            f"🎭 Персонаж: {esc(user_role)}\n\n"
            f"✅ Вы зарегистрированы!\n"
            f"📌 Чтобы обновить данные, перейдите в бота:\n"
            f"👉 @REG_sf_BOT",
            parse_mode="HTML"
        )
    else:
        await message.answer(
            f"👤 Вы зарегистрированы, но у вас нет роли!\n\n"
            f"📌 Чтобы получить роль, перейдите в бота:\n"
            f"👉 @REG_sf_BOT\n\n"
            f"И подайте заявку через команду /apply в личных сообщениях с ботом.",
            parse_mode="HTML"
        )

# ============================================================
# ⌨️ УПРАВЛЕНИЕ КЛАВИАТУРОЙ
# ============================================================

@router.message(Command('hide', 'скрыть'))
async def cmd_hide(message: Message):
    user_id = message.from_user.id if message.from_user else None
    if user_id is None:
        await message.answer("❌ Не удалось определить пользователя.")
        return

    await message.answer(
        "🗑️ <b>Клавиатура скрыта!</b>\n\n"
        "Чтобы вернуть меню, отправьте /menu",
        parse_mode="HTML",
        reply_markup=ReplyKeyboardRemove()
    )
    logger.info(f"👤 Пользователь {user_id} скрыл клавиатуру")

@router.message(Command('menu', 'меню'))
async def cmd_menu(message: Message):
    user_id = message.from_user.id if message.from_user else None
    if user_id is None:
        await message.answer("❌ Не удалось определить пользователя.")
        return

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer("⛔ Во флуд-чате клавиатура недоступна.")
        return

    await message.answer(
        "⌨️ <b>Клавиатура восстановлена!</b>",
        parse_mode="HTML",
        reply_markup=get_main_keyboard(user_id, message.chat.id)
    )
    logger.info(f"👤 Пользователь {user_id} показал клавиатуру")

# ============================================================
# ✅ КОМАНДЫ, ДОСТУПНЫЕ ВО ФЛУДЕ
# ============================================================

def _build_members_keyboard(page: int) -> tuple[str, InlineKeyboardMarkup]:
    users = load_users()
    if not users:
        return "📭 В списке пока нет участников.", None

    total_pages = (len(users) + MEMBERS_PER_PAGE - 1) // MEMBERS_PER_PAGE
    page = max(0, min(page, total_pages - 1))
    start_idx = page * MEMBERS_PER_PAGE
    end_idx = start_idx + MEMBERS_PER_PAGE
    page_users = users[start_idx:end_idx]

    text = f"👥 <b>Список участников (стр. {page+1}/{total_pages})</b>\n"
    text += f"📅 {datetime.date.today().strftime('%d.%m.%Y')}\n"
    text += f"👥 Всего: {len(users)}\n\n"
    text += "Нажмите на кнопку, чтобы открыть карточку участника."

    buttons = []
    for u in page_users:
        uid = u['id']
        
        username = u.get('username')
        if username:
            name_part = f"@{username}"
        else:
            name_part = esc(u.get('full_name', '?'))[:15]

        role_key = get_user_role_key(uid)
        if role_key:
            role_short = format_role_display(role_key)[:15] 
        else:
            role_short = "Нет роли"

        # 🆕 З3: титул рядом с ником в списке участников
        try:
            from utils import economy
            badge = economy.get_title_badge(uid)
        except Exception:
            badge = ''

        btn_text = f"{name_part} | {role_short}" + (f" {badge}" if badge else "")
        btn_text = btn_text[:45]

        buttons.append([InlineKeyboardButton(
            text=btn_text,
            callback_data=f"member_view_{uid}_{page}"
        )])

    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="◀️ Назад", callback_data=f"members_page_{page-1}"))
    nav_row.append(InlineKeyboardButton(text=f"📄 {page+1}/{total_pages}", callback_data="members_ignore"))
    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton(text="Вперёд ▶️", callback_data=f"members_page_{page+1}"))

    if nav_row:
        buttons.append(nav_row)

    return text, InlineKeyboardMarkup(inline_keyboard=buttons)

@router.message(Command('members', 'участники', 'состав'))
async def cmd_members(message: Message):
    user_id = message.from_user.id if message.from_user else None
    if user_id is None:
        await message.answer("❌ Не удалось определить пользователя.")
        return

    users = load_users()
    if not users:
        await message.answer("📭 В списке пока нет участников.")
        return

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer(f"👥 Всего участников: {len(users)}")
        return

    is_admin_user = is_admin(user_id)
    if not is_admin_user:
        hint = ""
        try:
            from utils import privacy
            if not privacy.is_registered(user_id):
                hint = "\n\n🔒 Личные данные участников скрыты. Пройди /apply, чтобы видеть список."
        except Exception:
            pass
        await message.answer(f"👥 Всего участников: {len(users)}{hint}")
        return

    text, keyboard = _build_members_keyboard(0)
    if not keyboard:
        await message.answer(text, reply_markup=get_main_keyboard(user_id, message.chat.id))
        return

    await message.answer(text, parse_mode="HTML", reply_markup=keyboard)

@router.callback_query(F.data.startswith("members_page_"))
async def members_page_callback(callback: CallbackQuery):
    await _safe_answer(callback)

    if not is_admin(callback.from_user.id):
        await _safe_answer(callback, "⛔ Доступ запрещён.", show_alert=True)
        return

    page = int(callback.data.replace("members_page_", ""))
    text, keyboard = _build_members_keyboard(page)
    
    try:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            logger.error(f"Ошибка пагинации /members: {e}")

@router.callback_query(F.data == "members_ignore")
async def members_ignore_callback(callback: CallbackQuery):
    await _safe_answer(callback)

@router.callback_query(F.data.startswith("member_view_"))
async def member_view_callback(callback: CallbackQuery):
    await _safe_answer(callback)

    if not is_admin(callback.from_user.id):
        await _safe_answer(callback, "⛔ Доступ запрещён.", show_alert=True)
        return

    parts = callback.data.split("_")
    target_id = int(parts[2])
    page = int(parts[3])

    user_data = get_user_by_id(target_id)
    role = get_user_role_from_roles(target_id)
    changes = get_changes_count(target_id)
    birthday = get_birthday(target_id)

    rank = get_admin_rank(target_id)
    rank_name = {1: "👑 Владелец", 2: "🔐 Админ", 3: "🛡️ Модератор"}.get(rank, "Участник")

    text = f"👤 <b>Карточка участника</b>\n\n"
    text += f"🆔 ID: <code>{target_id}</code>\n"
    
    if user_data:
        text += f"👤 Имя: {esc(user_data.get('full_name', '?'))}\n"
        username = user_data.get('username')
        text += f"🔖 Юзернейм: @{username if username else 'не указан'}\n"
    else:
        text += f"👤 Не найден в users.json\n"

    text += f"⭐ Ранг: {rank_name}\n"
    text += f"🎭 Роль: {esc(role) if role else 'нет'}\n"

    # 🆕 З3: титул
    try:
        from utils import economy
        title_badge = economy.get_title_badge(target_id)
    except Exception:
        title_badge = ''
    if title_badge:
        text += f"🎖️ Титул: {esc(title_badge)}\n"

    text += f"🔄 Смен роли: <b>{changes}</b>\n"
    
    bday_display = birthday if birthday and birthday != "00.00" else "не указан"
    text += f"🎂 ДР: {bday_display}\n"

    buttons = [
        [InlineKeyboardButton(text="🔙 Назад к списку", callback_data=f"members_page_{page}")]
    ]

    try:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            logger.error(f"Ошибка просмотра карточки: {e}")

@router.message(Command('roles', 'роли'))
async def cmd_roles(message: Message):
    user_id = message.from_user.id if message.from_user else None
    if user_id is None:
        await message.answer("❌ Не удалось определить пользователя.")
        return

    seasons = get_all_seasons()
    if not seasons:
        await message.answer("📭 Сезоны не найдены.")
        return

    if message.chat.id == GENERAL_CHAT_ID:
        text = "📋 <b>Список ролей по сезонам</b>\n\n"
        is_truncated = False
        
        for season in sorted(seasons):
            roles = get_roles_by_season(season)
            season_text = f"📂 <b>{season}</b> ({len(roles)} ролей):\n"
            for role in roles:
                role_name = role.get('name', '?')
                status = role.get('status', 'свободна')
                if status == 'свободна':
                    status_text = "🟢 свободна"
                elif status == 'бронь':
                    status_text = "🟡 забронирована"
                elif status == 'рест':
                    extra = role.get('extra', '')
                    status_text = f"🔵 рест до {extra}" if extra else "🔵 рест"
                elif status == 'ожидает':
                    status_text = "⏳ ожидает"
                else:
                    status_text = "🔴 занята"
                season_text += f"  • {esc(role_name)} — {status_text}\n"
            season_text += "\n"

            if len(text) + len(season_text) > 3900:
                is_truncated = True
                break
            
            text += season_text

        if is_truncated:
            text += "\n⚠️ <i>Список обрезан. Полный список доступен в ЛС бота.</i>"
            
        await message.answer(text, parse_mode="HTML")
        return

    try:
        from utils import privacy
        if not privacy.is_registered(user_id):
            await message.answer("🔒 Владельцы ролей скрыты. Пройди /apply, чтобы видеть больше.")
    except Exception:
        pass

    buttons = []
    for season in sorted(seasons):
        roles = get_roles_by_season(season)
        buttons.append([InlineKeyboardButton(
            text=f"📂 {season} ({len(roles)})",
            callback_data=f"roles_season_{season}"
        )])
    buttons.append([InlineKeyboardButton(
        text="🔙 Назад в меню",
        callback_data="back_to_menu_from_roles"
    )])

    await message.answer(
        "📋 <b>Список ролей по сезонам</b>\n\n"
        "Выберите сезон для просмотра.\n\n"
        "🟢 свободна | 🟡 забронирована | 🔴 занята | 🔵 рест | ⏳ ожидает",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )

@router.message(Command('stats', 'стата', 'статистика'))
async def cmd_stats(message: Message):
    user_id = message.from_user.id if message.from_user else None
    if user_id is None:
        await message.answer("❌ Не удалось определить пользователя.")
        return

    if not is_admin(user_id):
        await message.answer("⛔ Доступ запрещён. Только для администраторов.")
        return

    from .admin_stats import cmd_stats as admin_stats
    await admin_stats(message)

@router.callback_query(F.data == "back_to_menu_from_roles")
async def back_to_menu_from_roles(callback: CallbackQuery):
    await _safe_answer(callback)
    if callback.message.chat.id == GENERAL_CHAT_ID:
        await callback.message.delete()
        await callback.message.answer("🔙 Вы вернулись.")
        return

    user_id = callback.from_user.id
    await callback.message.delete()
    await callback.message.answer(
        "🔙 Вы вернулись в главное меню.",
        reply_markup=get_main_keyboard(user_id, callback.message.chat.id)
    )

@router.callback_query(F.data.startswith("roles_season_"))
async def show_roles_by_season(callback: CallbackQuery):
    await _safe_answer(callback)
    if callback.message.chat.id == GENERAL_CHAT_ID:
        await _safe_answer(callback, "⛔ Во флуд-чате недоступно.", show_alert=True)
        return

    season = callback.data.replace("roles_season_", "")
    roles = get_roles_by_season(season)

    if not roles:
        await callback.message.edit_text(f"📭 В сезоне '{esc(season)}' нет ролей.")
        return

    text = f"📂 <b>{esc(season)}</b>\n\n"
    for role in roles:
        role_name = role.get('name', '?')
        status = role.get('status', 'свободна')
        if status == 'свободна':
            status_text = "🟢 свободна"
        elif status == 'бронь':
            status_text = "🟡 забронирована"
        elif status == 'рест':
            extra = role.get('extra', '')
            status_text = f"🔵 рест до {extra}" if extra else "🔵 рест"
        elif status == 'ожидает':
            status_text = "⏳ ожидает"
        else:
            status_text = "🔴 занята"
        text += f"  • {esc(role_name)} — {status_text}\n"

    buttons = [
        [InlineKeyboardButton(text="🔙 Назад к сезонам", callback_data="back_to_seasons_list")],
        [InlineKeyboardButton(text="🔙 В меню", callback_data="back_to_menu_from_roles")]
    ]

    try:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            logger.error(f"Ошибка редактирования ролей: {e}")

@router.callback_query(F.data == "back_to_seasons_list")
async def back_to_seasons_list(callback: CallbackQuery):
    await _safe_answer(callback)
    if callback.message.chat.id == GENERAL_CHAT_ID:
        await _safe_answer(callback, "⛔ Недоступно.", show_alert=True)
        return

    seasons = get_all_seasons()
    buttons = []
    for season in sorted(seasons):
        roles = get_roles_by_season(season)
        buttons.append([InlineKeyboardButton(
            text=f"📂 {season} ({len(roles)})",
            callback_data=f"roles_season_{season}"
        )])
    buttons.append([InlineKeyboardButton(text="🔙 В меню", callback_data="back_to_menu_from_roles")])

    try:
        await callback.message.edit_text(
            "📋 <b>Список ролей по сезонам</b>\n\n"
            "Выберите сезон:",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            logger.error(f"Ошибка возврата к сезонам: {e}")

# ============================================================
# 📈 /mynorm (График активности: столбики по дням + остаток до нормы)
# ============================================================

def _cleanup_graph(filepath: str):
    """Удаляет временный png, не падая если файла уже нет."""
    try:
        if os.path.exists(filepath):
            os.remove(filepath)
    except OSError:
        pass


def _mynorm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Обновить", callback_data="mynorm_refresh")]
    ])


_mynorm_last_render: dict = {}
MYNORM_COOLDOWN = 3.0  # сек, чтобы не спамили кнопкой


def _render_mynorm_chart(user_id: int) -> tuple:
    """Рисует график активности и возвращает (путь к png, подпись)."""
    current_count = get_message_count(user_id)
    norm = get_messages_norm()
    npndb = get_messages_norm_low()
    week_days = get_week_daily_counts(user_id)

    days = np.arange(1, len(week_days) + 1)
    y_values = np.array([int(d.get("count", 0)) for d in week_days], dtype=int)
    x_labels = [d.get("date", "") for d in week_days]
    week_sum = int(y_values.sum())
    start_label = x_labels[0] if x_labels else "—"

    # Линии = сколько ЕЩЁ нужно набрать (ползут вниз по мере набора)
    left_norm = max(0, norm - current_count)
    left_npndb = max(0, npndb - current_count)

    bars_max = int(y_values.max()) if len(y_values) else 0
    top = max(bars_max, left_norm, left_npndb, 1)

    plt.figure(figsize=(10, 6))
    plt.bar(days, y_values, color='#2563eb', width=0.6, zorder=3)

    for x, y in zip(days, y_values):
        plt.text(x, y, str(int(y)), ha='center', va='bottom', fontsize=11, color='#1e3a8a',
                 bbox=dict(facecolor='white', alpha=0.85, edgecolor='none', pad=1))

    if left_norm > 0:
        plt.axhline(y=left_norm, color='#16a34a', linestyle='--', linewidth=3, zorder=2,
                    label=f'осталось {left_norm} до нормы ({norm})')
    if left_npndb > 0:
        plt.axhline(y=left_npndb, color='#dc2626', linestyle='--', linewidth=3, zorder=2,
                    label=f'осталось {left_npndb} до НПНДБ ({npndb})')

    plt.ylim(0, top * 1.15)
    plt.xlim(0.3, len(days) + 0.7)

    plt.title(f"{week_sum} сообщений с {start_label}", fontsize=20, pad=15)
    plt.xlabel("Дни", fontsize=14)
    plt.ylabel("Сообщения / остаток до цели", fontsize=14)

    plt.xticks(days, x_labels, fontsize=12)
    plt.yticks(fontsize=12)
    plt.gca().yaxis.set_major_locator(MaxNLocator(integer=True))

    plt.gca().spines['top'].set_visible(False)
    plt.gca().spines['right'].set_visible(False)
    plt.grid(axis='y', linestyle='--', alpha=0.6, zorder=0)

    if left_norm > 0 or left_npndb > 0:
        plt.legend(loc='upper right', fontsize=12, framealpha=0.9)

    filepath = os.path.join(DATA_DIR, f"temp_graph_{user_id}.png")
    plt.savefig(filepath, bbox_inches='tight')

    norm_text = "🏁 норма набрана" if left_norm == 0 else f"осталось <b>{left_norm}</b>"
    npndb_text = "🏁 НПНДБ набран" if left_npndb == 0 else f"осталось <b>{left_npndb}</b>"

    caption = (
        f"📊 <b>Ваша активность с {start_label}</b>\n\n"
        f"📅 По дням: <b>{week_sum}</b>\n"
        f"✅ Счётчик недели (с сб 21:00): <b>{current_count}</b>\n"
        f"🎯 До нормы ({norm}): {norm_text}\n"
        f"⚠️ До НПНДБ ({npndb}): {npndb_text}\n\n"
        f"<i>Линии на графике — сколько ещё нужно набрать. Неделя стартует в субботу 21:00 МСК, "
        f"столбик субботы — весь день.</i>"
    )

    return filepath, caption


@router.message(Command('mynorm', 'майнорм', 'моя_норма', 'норма'))
async def cmd_mynorm(message: Message):
    user_id = message.from_user.id if message.from_user else None
    if not user_id:
        return

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer("⛔ Эта команда недоступна во флуд-чате. Напишите в ЛС.")
        return

    user = get_user_by_id(user_id)
    if not user:
        await message.answer("⛔ Вы не зарегистрированы. Подайте заявку через /apply.")
        return

    msg = await message.answer("⏳ Строю ваш график...")
    filepath = os.path.join(DATA_DIR, f"temp_graph_{user_id}.png")

    try:
        filepath, caption = _render_mynorm_chart(user_id)
        await message.answer_photo(
            FSInputFile(filepath),
            caption=caption,
            parse_mode="HTML",
            reply_markup=_mynorm_keyboard()
        )
        await msg.delete()

    except Exception as e:
        logger.error(f"❌ Ошибка графика для {user_id}: {e}")
        await msg.edit_text(f"❌ Произошла ошибка при построении графика: {e}")

    finally:
        plt.close()
        _cleanup_graph(filepath)


@router.callback_query(F.data == "mynorm_refresh")
async def mynorm_refresh(callback: CallbackQuery):
    user_id = callback.from_user.id

    if callback.message.chat.id == GENERAL_CHAT_ID:
        await _safe_answer(callback, "⛔ Во флуд-чате недоступно.", show_alert=True)
        return

    if not get_user_by_id(user_id):
        await _safe_answer(callback, "⛔ Вы не зарегистрированы. Подайте заявку через /apply.", show_alert=True)
        return

    now = time.monotonic()
    if now - _mynorm_last_render.get(user_id, 0.0) < MYNORM_COOLDOWN:
        await _safe_answer(callback, "⏳ Подожди пару секунд.")
        return
    _mynorm_last_render[user_id] = now

    filepath = os.path.join(DATA_DIR, f"temp_graph_{user_id}.png")

    try:
        filepath, caption = _render_mynorm_chart(user_id)
        await _safe_answer(callback)  # гасим спиннер перед edit_media
        media = InputMediaPhoto(media=FSInputFile(filepath), caption=caption, parse_mode="HTML")
        await callback.message.edit_media(media=media, reply_markup=_mynorm_keyboard())

    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            logger.warning(f"⚠️ edit_media /mynorm упал ({e}), шлю новым сообщением")
            try:
                filepath, caption = _render_mynorm_chart(user_id)
                await callback.message.answer_photo(
                    FSInputFile(filepath),
                    caption=caption,
                    parse_mode="HTML",
                    reply_markup=_mynorm_keyboard()
                )
            except Exception as inner:
                logger.error(f"❌ Повторная отправка /mynorm: {inner}")

    except Exception as e:
        logger.error(f"❌ Ошибка обновления графика для {user_id}: {e}")
        await _safe_answer(callback, "❌ Не удалось обновить график.", show_alert=True)

    finally:
        plt.close()
        _cleanup_graph(filepath)

# ============================================================
# 📜 /history (История)
# ============================================================

@router.message(Command('history', 'история'))
async def cmd_history(message: Message):
    user_id = message.from_user.id if message.from_user else None
    if not user_id:
        return

    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer("⛔ Эта команда недоступна во флуд-чате.")
        return

    parts = message.text.split(maxsplit=1)
    target_id = user_id
    
    if len(parts) > 1:
        if not is_admin(user_id):
            await message.answer("⛔ Просматривать чужую историю могут только админы.")
            return
        try:
            target_id = int(parts[1])
        except ValueError:
            await message.answer("❌ Неверный формат ID.")
            return

    history = load_user_history(target_id)
    user_data = get_user_by_id(target_id)

    if not history and not user_data:
        await message.answer(f"📭 История для <code>{target_id}</code> не найдена.")
        return

    text = f"📜 <b>История пользователя</b>\n"
    text += f"🆔 ID: <code>{target_id}</code>\n\n"
    
    if user_data:
        text += f"👤 Имя: {esc(user_data.get('full_name', '—'))}\n"
        text += f"🔖 Юзернейм: @{user_data.get('username', '—')}\n"
    
    text += "<b>Данные из истории:</b>\n"
    if history.get('role_key'):
        text += f"🎭 Роль: {esc(history.get('role_key'))} (ID: {history.get('role_id', '?')})\n"
    if history.get('birthday'):
        text += f"🎂 ДР: {history.get('birthday')}\n"
    if history.get('last_message_at'):
        text += f"💬 Последнее сообщение: {history.get('last_message_at')[:16].replace('T', ' ')}\n"
    if history.get('last_left'):
        text += f"🚪 Последний выход: {history.get('last_left')} (Причина: {history.get('left_reason', '?')})\n"

    await message.answer(text, parse_mode="HTML")


@router.message(Command('test_mynorm'))
async def cmd_test_mynorm(message: Message):
    user_id = message.from_user.id
    if message.chat.id == GENERAL_CHAT_ID:
        await message.answer("⛔ Только в ЛС.")
        return

    count = get_last_7_days_count(user_id)
    await message.answer(
        f"📊 <b>Тестовый счетчик</b>\n\n"
        f"Сообщений за последние 7 дней: <b>{count}</b>",
        parse_mode="HTML"
    )