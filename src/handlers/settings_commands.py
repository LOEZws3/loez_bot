import os
import json
import logging
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

from config import GENERAL_CHAT_ID, DATA_DIR
from utils.admin_utils import is_owner
from utils.role_utils import get_closed_mode, set_closed_mode
from utils.settings_utils import (
    load_settings, save_settings, reset_settings,
    DEFAULT_SETTINGS,
)

logger = logging.getLogger(__name__)
router = Router()


_DAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]


def _fmt_hour(hour) -> str:
    hour = int(hour) % 24
    suffix = "AM" if hour < 12 else "PM"
    h12 = hour % 12 or 12
    return f"{hour:02d}:00 ({h12} {suffix})"


def _cleanup_day_keyboard(settings) -> InlineKeyboardMarkup:
    current = int(settings.get('cleanup_day', 5)) % 7
    rows, row = [], []
    for i, name in enumerate(_DAYS_RU):
        mark = "✅ " if i == current else ""
        row.append(InlineKeyboardButton(text=f"{mark}{name}", callback_data=f"settings_cleanup_day_set_{i}"))
        if len(row) == 4:
            rows.append(row); row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(text="🔙 Назад", callback_data=f"settings_cleanup_day_set_{current}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _cleanup_hour_keyboard(settings) -> InlineKeyboardMarkup:
    current = int(settings.get('cleanup_hour', 20)) % 24
    rows, row = [], []
    for h in range(24):
        mark = "✅ " if h == current else ""
        row.append(InlineKeyboardButton(text=f"{mark}{h:02d}", callback_data=f"settings_cleanup_hour_set_{h}"))
        if len(row) == 6:
            rows.append(row); row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(text="🔙 Назад", callback_data=f"settings_cleanup_hour_set_{current}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


class WaitingForSetting(StatesGroup):
    value = State()

def _get_tts_label(mode):
    if mode == 'text':
        return "📝 Только текст"
    elif mode == 'voice':
        return "🎙️ Только голос"
    else:
        return "🔥 Текст + Голос"

def _build_settings_keyboard(settings):
    tts_mode = settings.get('tts_mode', 'both')
    tts_label = _get_tts_label(tts_mode)
    tts_voice = settings.get('tts_voice', 'adam').capitalize()
    
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{'✅' if not settings.get('closed_mode', False) else '❌'} Набор ролей", callback_data="settings_toggle_closed")],
        [InlineKeyboardButton(text=f"{'✅' if settings.get('reminder_enabled', True) else '❌'} Напоминалка", callback_data="settings_toggle_reminder")],
        [InlineKeyboardButton(text=f"{'✅' if settings.get('welcome_enabled', True) else '❌'} Приветствие", callback_data="settings_toggle_welcome")],
        [InlineKeyboardButton(text=f"{'✅' if settings.get('auto_rest_removal', True) else '❌'} Авто-снятие реста", callback_data="settings_toggle_auto_rest")],
        [InlineKeyboardButton(text=f"⏱️ Кулдаун кала: {settings.get('call_cooldown', 20)}с", callback_data="settings_call_cooldown")],
        [InlineKeyboardButton(text=f"⏱️ Кулдаун кал-фал: {settings.get('callfal_cooldown', 30)}с", callback_data="settings_callfal_cooldown")],
        [InlineKeyboardButton(text=f"📅 Макс. рест: {settings.get('max_rest_days', 14)} дн.", callback_data="settings_max_rest")],
        [InlineKeyboardButton(text=f"🔄 Макс. смен роли: {settings.get('max_role_changes', 1)}", callback_data="settings_max_role_changes")],
        [InlineKeyboardButton(text=f"📊 Норма сообщений: {settings.get('messages_norm', 70)}", callback_data="settings_messages_norm")],
        [InlineKeyboardButton(text=f"📉 НПНДБ: {settings.get('messages_norm_low', 10)}", callback_data="settings_messages_norm_low")],
        [InlineKeyboardButton(text=f"{'✅' if settings.get('warns_accumulate', False) else '❌'} Накопление варнов", callback_data="settings_toggle_warns_accumulate")],
        [InlineKeyboardButton(text=f"🔢 Варнов до бана: {settings.get('warns_to_ban', 3)}", callback_data="settings_warns_to_ban")],
        [InlineKeyboardButton(text=f"{'✅' if settings.get('warn_notify_admin', True) else '❌'} Уведомлять о 3-м варне", callback_data="settings_toggle_warn_notify")],
        [InlineKeyboardButton(text=f"{'✅' if settings.get('checknorm_time_window_enabled', True) else '❌'} Окно чистки", callback_data="settings_toggle_checknorm_window")],
        [InlineKeyboardButton(text=f"🗓 День чистки: {_DAYS_RU[int(settings.get('cleanup_day', 5)) % 7]}", callback_data="settings_cleanup_day")],
        [InlineKeyboardButton(text=f"🕐 Время чистки: {_fmt_hour(settings.get('cleanup_hour', 20))} (1 ч, фикс)", callback_data="settings_cleanup_hour")],
        [InlineKeyboardButton(text=f"{'✅' if settings.get('cheats_enabled', False) else '❌'} Читы (товары)", callback_data="settings_toggle_cheats")],
        [InlineKeyboardButton(text=f"📅 Дата создания флуда: {settings.get('flood_created_at', '2026-04-12')}", callback_data="settings_flood_date")],
        [InlineKeyboardButton(text=f"{'✅' if settings.get('ai_moderation_enabled', False) else '❌'} AI-модерация", callback_data="settings_toggle_ai_moderation")],
        [InlineKeyboardButton(text=f"{'✅' if settings.get('require_profile_completeness', True) else '❌'} Проверка профиля", callback_data="settings_toggle_profile_check")],
        [InlineKeyboardButton(text=f"🗣️ Режим TTS: {tts_label}", callback_data="settings_toggle_tts")],
        [InlineKeyboardButton(text=f"🎤 Голос TTS: {tts_voice}", callback_data="settings_toggle_voice")], # 🚀 НОВАЯ КНОПКА
        [InlineKeyboardButton(text="📊 Показать все настройки", callback_data="settings_show_all")],
        [InlineKeyboardButton(text="🧹 Сбросить кэш", callback_data="settings_clear_cache")],
        [
            InlineKeyboardButton(text="🔄 Сбросить настройки", callback_data="settings_reset"),
            InlineKeyboardButton(text="🔙 Закрыть", callback_data="settings_close")
        ],
    ])

@router.message(Command('settings', 'настройки'))
async def cmd_settings(message: Message):
    user_id = message.from_user.id
    if not is_owner(user_id):
        await message.answer("⛔ Доступ запрещён. Только для владельца.")
        return

    settings = load_settings()
    await message.answer(
        "⚙️ <b>Главное меню настроек</b>\n\n"
        "Нажмите на кнопку для изменения параметра.\n"
        "✅ — включено | ❌ — выключено",
        parse_mode="HTML",
        reply_markup=_build_settings_keyboard(settings)
    )

@router.callback_query(F.data.startswith("settings_"))
async def settings_callback(callback: CallbackQuery, state: FSMContext):
    try:
        await callback.answer()
    except Exception:
        pass

    user_id = callback.from_user.id
    if not is_owner(user_id):
        await callback.answer("⛔ Доступ запрещён!", show_alert=True)
        return

    settings = load_settings()
    action = callback.data.replace("settings_", "")

    if action == "toggle_closed":
        settings['closed_mode'] = not settings.get('closed_mode', False)
        save_settings(settings)
        set_closed_mode(settings['closed_mode'])
        await callback.answer(f"✅ Настройка изменена: Набор ролей — {'открыт' if not settings['closed_mode'] else 'закрыт'}")
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return
    elif action == "toggle_reminder":
        settings['reminder_enabled'] = not settings.get('reminder_enabled', True)
        save_settings(settings)
        await callback.answer(f"✅ Настройка изменена: Напоминалка — {'включена' if settings['reminder_enabled'] else 'выключена'}")
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return
    elif action == "toggle_welcome":
        settings['welcome_enabled'] = not settings.get('welcome_enabled', True)
        save_settings(settings)
        await callback.answer(f"✅ Настройка изменена: Приветствие — {'включено' if settings['welcome_enabled'] else 'выключено'}")
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return
    elif action == "toggle_auto_rest":
        settings['auto_rest_removal'] = not settings.get('auto_rest_removal', True)
        save_settings(settings)
        await callback.answer(f"✅ Настройка изменена: Авто-снятие реста — {'включено' if settings['auto_rest_removal'] else 'выключено'}")
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return
    elif action == "toggle_warns_accumulate":
        settings['warns_accumulate'] = not settings.get('warns_accumulate', False)
        save_settings(settings)
        await callback.answer(f"✅ Настройка изменена: Накопление варнов — {'включено' if settings['warns_accumulate'] else 'выключено'}")
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return
    elif action == "toggle_warn_notify":
        settings['warn_notify_admin'] = not settings.get('warn_notify_admin', True)
        save_settings(settings)
        await callback.answer(f"✅ Настройка изменена: Уведомлять о 3-м варне — {'вкл' if settings['warn_notify_admin'] else 'выкл'}")
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return
    elif action == "toggle_checknorm_window":
        settings['checknorm_time_window_enabled'] = not settings.get('checknorm_time_window_enabled', True)
        save_settings(settings)
        await callback.answer(f"✅ Настройка изменена: Окно чистки — {'вкл' if settings['checknorm_time_window_enabled'] else 'выкл'}")
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return
    elif action == "cleanup_day":
        await callback.message.edit_reply_markup(reply_markup=_cleanup_day_keyboard(settings))
        await callback.answer("Выбери день чистки")
        return
    elif action.startswith("cleanup_day_set_"):
        day = int(action.replace("cleanup_day_set_", "")) % 7
        settings['cleanup_day'] = day
        save_settings(settings)
        await callback.answer(f"✅ День чистки: {_DAYS_RU[day]}")
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return
    elif action == "cleanup_hour":
        await callback.message.edit_reply_markup(reply_markup=_cleanup_hour_keyboard(settings))
        await callback.answer("Выбери час начала (МСК)")
        return
    elif action.startswith("cleanup_hour_set_"):
        hour = int(action.replace("cleanup_hour_set_", "")) % 24
        settings['cleanup_hour'] = hour
        save_settings(settings)
        await callback.answer(f"✅ Время чистки: {_fmt_hour(hour)}")
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return
    elif action == "toggle_cheats":
        settings['cheats_enabled'] = not settings.get('cheats_enabled', False)
        save_settings(settings)
        await callback.answer(
            f"✅ Читы: {'разрешены' if settings['cheats_enabled'] else 'запрещены'}"
        )
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return
    elif action == "flood_date":
        from utils.calendar_kb import build_calendar
        import datetime as _dt
        try:
            selected = _dt.date.fromisoformat(settings.get('flood_created_at', '2026-04-12'))
        except (ValueError, TypeError):
            selected = _dt.date(2026, 4, 12)
        await callback.message.edit_reply_markup(
            reply_markup=build_calendar(selected.year, selected.month, selected))
        await callback.answer("Выбери дату создания флуда")
        return
    elif action.startswith("fldate_nav_"):
        from utils.calendar_kb import build_calendar
        raw = action.replace("fldate_nav_", "")
        try:
            year, month = [int(x) for x in raw.split("-")]
        except (ValueError, TypeError):
            await callback.answer("Некорректная дата")
            return
        await callback.message.edit_reply_markup(reply_markup=build_calendar(year, month))
        return
    elif action == "fldate_noop":
        await callback.answer()
        return
    elif action.startswith("fldate_"):
        from utils.calendar_kb import build_calendar
        import datetime as _dt
        raw = action.replace("fldate_", "")
        try:
            value = _dt.date.fromisoformat(raw)
        except (ValueError, TypeError):
            await callback.answer("Некорректная дата", show_alert=True)
            return
        settings['flood_created_at'] = value.isoformat()
        save_settings(settings)
        await callback.answer(f"✅ Дата флуда: {value.isoformat()}")
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return
    elif action == "back_main":
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return
    elif action == "toggle_ai_moderation":
        settings['ai_moderation_enabled'] = not settings.get('ai_moderation_enabled', False)
        save_settings(settings)
        state = 'включена' if settings['ai_moderation_enabled'] else 'выключена'
        await callback.answer(f"✅ Настройка изменена: AI-модерация — {state}")
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return
    elif action == "toggle_profile_check":
        settings['require_profile_completeness'] = not settings.get('require_profile_completeness', True)
        save_settings(settings)
        await callback.answer(f"✅ Настройка изменена: Проверка профиля — {'вкл' if settings['require_profile_completeness'] else 'выкл'}")
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return

    elif action == "toggle_tts":
        current = settings.get('tts_mode', 'both')
        if current == 'both':
            settings['tts_mode'] = 'text'
            msg = "📝 Только текст"
        elif current == 'text':
            settings['tts_mode'] = 'voice'
            msg = "🎙️ Только голос"
        else:
            settings['tts_mode'] = 'both'
            msg = "🔥 Текст + Голос"
            
        save_settings(settings)
        await callback.answer(f"✅ Режим уведомлений: {msg}")
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return

    # 🚀 ОБРАБОТЧИК ВЫБОРА ГОЛОСА
    elif action == "toggle_voice":
        current = settings.get('tts_voice', 'adam')
        voices = ['adam', 'bella', 'callum']
        next_voice = voices[(voices.index(current) + 1) % len(voices)]
        settings['tts_voice'] = next_voice
        save_settings(settings)
        await callback.answer(f"✅ Голос изменен на: {next_voice.capitalize()}")
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return

    elif action == "call_cooldown":
        await state.set_state(WaitingForSetting.value)
        await state.update_data(setting_name='call_cooldown')
        await callback.message.answer("⏱️ <b>Изменить кулдаун кала</b>\n\nВведите новое значение в секундах (от 5 до 120):", parse_mode="HTML")
        await callback.message.delete()
        return
    elif action == "callfal_cooldown":
        await state.set_state(WaitingForSetting.value)
        await state.update_data(setting_name='callfal_cooldown')
        await callback.message.answer("⏱️ <b>Изменить кулдаун кал-фал</b>\n\nВведите новое значение в секундах (от 10 до 300):", parse_mode="HTML")
        await callback.message.delete()
        return
    elif action == "max_rest":
        await state.set_state(WaitingForSetting.value)
        await state.update_data(setting_name='max_rest_days')
        await callback.message.answer("📅 <b>Изменить максимальную длительность реста</b>\n\nВведите новое значение в днях (от 1 до 30):", parse_mode="HTML")
        await callback.message.delete()
        return
    elif action == "max_role_changes":
        await state.set_state(WaitingForSetting.value)
        await state.update_data(setting_name='max_role_changes')
        await callback.message.answer("🔄 <b>Изменить максимальное количество смен роли</b>\n\nВведите новое значение (от 0 до 20):\n0 — смены роли запрещены", parse_mode="HTML")
        await callback.message.delete()
        return
    elif action == "messages_norm":
        await state.set_state(WaitingForSetting.value)
        await state.update_data(setting_name='messages_norm')
        await callback.message.answer("📊 <b>Изменить норму сообщений в неделю</b>\n\nВведите новое значение (от 1 до 1000):", parse_mode="HTML")
        await callback.message.delete()
        return
    elif action == "messages_norm_low":
        await state.set_state(WaitingForSetting.value)
        await state.update_data(setting_name='messages_norm_low')
        await callback.message.answer("📉 <b>Изменить НПНДБ</b>\n\nНижний порог для бана.\nВведите новое значение (от 1 до 1000):", parse_mode="HTML")
        await callback.message.delete()
        return
    elif action == "warns_to_ban":
        await state.set_state(WaitingForSetting.value)
        await state.update_data(setting_name='warns_to_ban')
        await callback.message.answer("🔢 <b>Изменить количество варнов до бана</b>\n\nВведите новое значение (от 1 до 10):", parse_mode="HTML")
        await callback.message.delete()
        return
    elif action == "show_all":
        tts_mode = settings.get('tts_mode', 'both')
        tts_label = _get_tts_label(tts_mode)
        tts_voice = settings.get('tts_voice', 'adam').capitalize()
        
        text = (
            "📊 <b>Текущие настройки</b>\n\n"
            f"🔒 Набор ролей: {'✅ Открыт' if not settings.get('closed_mode', False) else '❌ Закрыт'}\n"
            f"📢 Напоминалка: {'✅ Включена' if settings.get('reminder_enabled', True) else '❌ Выключена'}\n"
            f"👋 Приветствие: {'✅ Включено' if settings.get('welcome_enabled', True) else '❌ Выключено'}\n"
            f"⏳ Авто-снятие реста: {'✅ Включено' if settings.get('auto_rest_removal', True) else '❌ Выключено'}\n"
            f"⏱️ Кулдаун кала: {settings.get('call_cooldown', 20)} сек\n"
            f"⏱️ Кулдаун кал-фал: {settings.get('callfal_cooldown', 30)} сек\n"
            f"📅 Макс. рест: {settings.get('max_rest_days', 14)} дн.\n"
            f"🔄 Макс. смен роли: {settings.get('max_role_changes', 1)}\n\n"
            f"📊 <b>НОРМА И ЧИСТКА:</b>\n"
            f"📊 Норма сообщений: {settings.get('messages_norm', 70)}\n"
            f"📉 НПНДБ: {settings.get('messages_norm_low', 10)}\n"
            f"{'✅' if settings.get('warns_accumulate', False) else '❌'} Накопление варнов\n"
            f"🔢 Варнов до бана: {settings.get('warns_to_ban', 3)}\n"
            f"{'✅' if settings.get('warn_notify_admin', True) else '❌'} Уведомлять о 3-м варне\n"
            f"{'✅' if settings.get('checknorm_time_window_enabled', True) else '❌'} Окно чистки (20:00–21:00 МСК)\n"
            f"{'✅' if settings.get('require_profile_completeness', True) else '❌'} Проверка профиля\n\n"
            f"🗣️ <b>Режим TTS:</b> {tts_label}\n"
            f"🎤 <b>Голос TTS:</b> {tts_voice}"
        )
        await callback.message.answer(text, parse_mode="HTML")
        return
    elif action == "reset":
        reset_settings()
        set_closed_mode(False)
        await callback.answer("✅ Настройки сброшены!")
        settings = load_settings()
        await callback.message.edit_reply_markup(reply_markup=_build_settings_keyboard(settings))
        return
    elif action == "close":
        await state.clear()
        await callback.message.delete()
        await callback.message.answer("🔙 Настройки закрыты.")
        return
    elif action == "clear_cache":
        from utils.parsers import clear_cache
        clear_cache()
        await callback.answer("✅ Кэш сброшен! Бот перечитает файлы.")
        return

@router.message(WaitingForSetting.value, F.text.regexp(r'^\d+$'))
async def settings_value_input(message: Message, state: FSMContext):
    user_id = message.from_user.id
    if not is_owner(user_id):
        await state.clear()
        return

    data = await state.get_data()
    setting_name = data.get('setting_name')
    if not setting_name:
        await state.clear()
        return

    value = int(message.text)
    settings = load_settings()

    if setting_name == 'call_cooldown':
        if 5 <= value <= 120:
            settings['call_cooldown'] = value
            save_settings(settings)
            await message.answer(f"✅ Настройка изменена: Кулдаун кала — {value} сек.")
        else:
            await message.answer("❌ Значение вне диапазона (5-120).")
    elif setting_name == 'callfal_cooldown':
        if 10 <= value <= 300:
            settings['callfal_cooldown'] = value
            save_settings(settings)
            await message.answer(f"✅ Настройка изменена: Кулдаун кал-фал — {value} сек.")
        else:
            await message.answer("❌ Значение вне диапазона (10-300).")
    elif setting_name == 'max_rest_days':
        if 1 <= value <= 30:
            settings['max_rest_days'] = value
            save_settings(settings)
            await message.answer(f"✅ Настройка изменена: Макс. рест — {value} дн.")
        else:
            await message.answer("❌ Значение вне диапазона (1-30).")
    elif setting_name == 'max_role_changes':
        if 0 <= value <= 20:
            settings['max_role_changes'] = value
            save_settings(settings)
            await message.answer(f"✅ Настройка изменена: Макс. смен роли — {value}.")
        else:
            await message.answer("❌ Значение вне диапазона (0-20).")
    elif setting_name == 'messages_norm':
        if 1 <= value <= 1000:
            settings['messages_norm'] = value
            save_settings(settings)
            await message.answer(f"✅ Настройка изменена: Норма сообщений — {value}.")
        else:
            await message.answer("❌ Значение вне диапазона (1-1000).")
    elif setting_name == 'messages_norm_low':
        if 1 <= value <= 1000:
            settings['messages_norm_low'] = value
            save_settings(settings)
            await message.answer(f"✅ Настройка изменена: НПНДБ — {value}.")
        else:
            await message.answer("❌ Значение вне диапазона (1-1000).")
    elif setting_name == 'warns_to_ban':
        if 1 <= value <= 10:
            settings['warns_to_ban'] = value
            save_settings(settings)
            await message.answer(f"✅ Настройка изменена: Варнов до бана — {value}.")
        else:
            await message.answer("❌ Значение вне диапазона (1-10).")

    await state.clear()

@router.message(WaitingForSetting.value, Command('cancel'))
async def cancel_setting(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Ввод настройки отменён.")