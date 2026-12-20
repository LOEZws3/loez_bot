"""
Авто-онбординг флуда: бота добавили в чат → готовим папки/настройки флуда
и присылаем кнопку «Настроить» (deep-link в бота-менеджера).

Роутер подключается и в основного бота (handlers/__init__.py), и в manager_bot.
Срабатывает только для event'ов от МЕНЕДЖЕР-бота (MANAGER_BOT_TOKEN):
именно он получает my_chat_member, когда его добавляют в чат.

Ничего не удаляет при выходе/кике — только пишет в лог.
"""

import datetime
import logging
import os

from aiogram import Bot, Router
from aiogram.types import (
    ChatMemberUpdated,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from config import MANAGER_BOT_TOKEN, ensure_flood_dirs, get_flood_system_dir
from utils import parsers
from utils.settings_utils import DEFAULT_SETTINGS

logger = logging.getLogger(__name__)
router = Router(name='flood_onboarding')

SETTINGS_FILENAME = 'system_settings.json'
ONBOARD_STATUSES = ('member', 'administrator')
ACTIVE_STATUSES = ('member', 'administrator', 'creator')
INACTIVE_STATUSES = ('left', 'kicked')

# Кэш username менеджер-бота (get_me дёргаем один раз за запуск)
_manager_username: str | None = None


def get_flood_settings_path(chat_id: int) -> str:
    """Путь к настройкам флуда: data/flood_personal/<chat_id>/system/system_settings.json"""
    return os.path.join(get_flood_system_dir(chat_id), SETTINGS_FILENAME)


def ensure_flood_settings(chat_id: int) -> bool:
    """
    Создаёт папки флуда + system_settings.json с дефолтами.
    Существующий файл НЕ перезаписывает. True — если файл создан сейчас.
    """
    ensure_flood_dirs(chat_id)

    path = get_flood_settings_path(chat_id)
    if os.path.exists(path):
        logger.info(f"ℹ️ Онбординг {chat_id}: настройки уже есть — не трогаю")
        return False

    settings = dict(DEFAULT_SETTINGS)
    settings['flood_created_at'] = datetime.date.today().isoformat()
    settings.setdefault('cheats_enabled', False)

    if parsers.save_json(path, settings):
        logger.info(f"✅ Онбординг {chat_id}: создан {path}")
        return True

    logger.error(f"❌ Онбординг {chat_id}: не удалось создать {path}")
    return False


def build_manager_deep_link(username: str, chat_id: int) -> str:
    """Ссылка на менеджер-бота с payload chat_<id>."""
    return f"https://t.me/{username}?start=chat_{chat_id}"


async def _get_manager_username(bot: Bot) -> str | None:
    """
    Username менеджер-бота (кэш). 🆕 12.12.2026: если событие пришло основному
    боту — резолвим username через отдельный Bot(MANAGER_BOT_TOKEN).get_me().
    """
    global _manager_username
    if _manager_username:
        return _manager_username

    if getattr(bot, 'token', '') == MANAGER_BOT_TOKEN:
        try:
            me = await bot.get_me()
        except Exception as e:
            logger.error(f"❌ Онбординг: get_me не удался: {type(e).__name__}: {e}")
            return None
        if getattr(me, 'username', None):
            _manager_username = me.username
        return _manager_username

    if not MANAGER_BOT_TOKEN:
        logger.warning("⚠️ Онбординг: MANAGER_BOT_TOKEN не задан — username менеджера неизвестен")
        return None

    temp_bot = None
    try:
        from aiogram import Bot as _Bot
        from aiogram.client.session.aiohttp import AiohttpSession
        from config import PRIORITY_PROXY, USE_PROXY

        session = AiohttpSession(proxy=PRIORITY_PROXY) if (USE_PROXY and PRIORITY_PROXY) else None
        temp_bot = _Bot(token=MANAGER_BOT_TOKEN, session=session)
        me = await temp_bot.get_me()
        if getattr(me, 'username', None):
            _manager_username = me.username
    except Exception as e:
        logger.error(f"❌ Онбординг: не удалось получить username менеджера: {type(e).__name__}: {e}")
    finally:
        if temp_bot is not None:
            try:
                await temp_bot.session.close()
            except Exception:
                pass
    return _manager_username


async def send_onboarding_message(bot: Bot, chat_id: int) -> None:
    """Сообщение «Я подключён!» + кнопка-ссылка в менеджера."""
    if not MANAGER_BOT_TOKEN:
        logger.warning("⚠️ Онбординг: MANAGER_BOT_TOKEN не задан — сообщение не шлю")
        return

    username = await _get_manager_username(bot)
    if not username:
        return

    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text='⚙️ Настроить',
            url=build_manager_deep_link(username, chat_id),
        )
    ]])

    try:
        await bot.send_message(
            chat_id,
            "⚙️ <b>Я подключён! Настрой меня</b>\n\n"
            "Чистка, нормы сообщений, читы и AI-модерация — "
            "всё в меню настроек.",
            parse_mode='HTML',
            reply_markup=keyboard,
        )
        logger.info(f"📨 Онбординг {chat_id}: сообщение отправлено")
    except Exception as e:
        logger.error(f"❌ Онбординг {chat_id}: не удалось отправить сообщение: {e}")


@router.my_chat_member()
async def on_my_chat_member(update: ChatMemberUpdated, bot: Bot) -> None:
    chat = update.chat

    if chat.type not in ('group', 'supergroup'):
        return

    new_status = update.new_chat_member.status
    old_status = update.old_chat_member.status

    if new_status in INACTIVE_STATUSES:
        logger.info(
            f"👋 Бот ушёл из чата {chat.id} ({getattr(chat, 'title', '') or 'без названия'}): "
            f"{old_status} → {new_status}. Данные не трогаю."
        )
        return

    if new_status not in ONBOARD_STATUSES:
        return

    # Повышение/понижение внутри чата — не онбординг
    if old_status in ACTIVE_STATUSES:
        return

    logger.info(
        f"🆕 Бот добавлен в чат {chat.id} ({getattr(chat, 'title', '') or 'без названия'}): "
        f"{old_status} → {new_status}"
    )

    try:
        ensure_flood_settings(chat.id)
    except Exception as e:
        logger.exception(f"❌ Онбординг {chat.id}: ошибка подготовки данных: {e}")

    await send_onboarding_message(bot, chat.id)


__all__ = [
    'router',
    'ensure_flood_settings',
    'get_flood_settings_path',
    'build_manager_deep_link',
    'send_onboarding_message',
]
