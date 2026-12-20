"""
Manager — третий (встроенный) бот-менеджер настройки флудов.

Работает параллельно с основным ботом отдельным Dispatcher'ом.
ВАЖНО: этот модуль НЕ трогает data/ напрямую — только HTTP к FastAPI
(WEBAPP_API_URL). Файлы флуда (папки + system_settings.json) создаёт
основной бот через handlers/flood_onboarding.py (или сам FastAPI).

Токен: MANAGER_BOT_TOKEN. Нет токена → run_manager_bot() возвращает None,
основной бот продолжает жить.

Лог: data/logs/manager_bot.log
"""

import asyncio
import html
import json
import logging
import os
from typing import Any, Optional

import aiohttp
from aiogram import Bot, Dispatcher, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.filters import CommandStart
from aiogram.types import (
    CallbackQuery,
    ErrorEvent,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

from config import (
    DATA_DIR,
    MANAGER_BOT_TOKEN,
    PRIORITY_PROXY,
    USE_PROXY,
    WEBAPP_API_URL,
)

# ======================== ЛОГИРОВАНИЕ ========================

LOG_PATH = os.path.join(DATA_DIR, 'logs', 'manager_bot.log')
os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)

logger = logging.getLogger('manager_bot')
logger.setLevel(logging.INFO)
logger.propagate = False

if not any(
    isinstance(h, logging.FileHandler)
    and getattr(h, 'baseFilename', '') == os.path.abspath(LOG_PATH)
    for h in logger.handlers
):
    _file_handler = logging.FileHandler(LOG_PATH, encoding='utf-8')
    _file_handler.setFormatter(
        logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
    )
    logger.addHandler(_file_handler)

# ======================== КОНСТАНТЫ ========================

API_TIMEOUT = 10
RECONNECT_DELAY = 10


class ApiError(RuntimeError):
    """Ошибка FastAPI: код + тело (для честных сообщений юзеру)."""

    def __init__(self, status: int, body: str):
        self.status = status
        self.body = body
        super().__init__(f"HTTP {status}: {body[:200]}")


def _manager_token() -> str:
    """🆕 12.12.2026: убираем кавычки/пробелы из .env, логируем fingerprint."""
    raw = (MANAGER_BOT_TOKEN or '')
    token = raw.strip().strip('"').strip("'").strip()
    if token != raw:
        logger.warning("⚠️ MANAGER_BOT_TOKEN содержал пробелы/кавычки — нормализован")
    return token


def _token_fingerprint(token: str) -> str:
    if not token:
        return 'empty'
    import hashlib
    return f"len={len(token)}, sha8={hashlib.sha256(token.encode()).hexdigest()[:8]}"
DAY_NAMES = ('Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс')

router = Router(name='manager_bot')


# ======================== API (только HTTP) ========================

def _api_url(path: str) -> str:
    base = (WEBAPP_API_URL or '').rstrip('/')
    return f"{base}{path}"


async def _api_request(method: str, path: str,
                       params: Optional[dict] = None,
                       data: Optional[dict] = None,
                       strict: bool = False) -> Optional[dict]:
    """Запрос к FastAPI. strict=True → любая ошибка бросает ApiError."""
    url = _api_url(path)
    token = _manager_token()
    headers = {'Authorization': f'Bearer {token}'}
    logger.info(f"→ API {method} {path} params={params} token[{_token_fingerprint(token)}]")
    timeout = aiohttp.ClientTimeout(total=API_TIMEOUT)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.request(method, url, params=params, json=data,
                                       headers=headers) as resp:
                text = await resp.text()
                logger.info(f"← API {method} {path} HTTP {resp.status}: {text[:300]!r}")
                if resp.status != 200:
                    if strict:
                        raise ApiError(resp.status, text[:300])
                    return None
                try:
                    payload = json.loads(text)
                except (json.JSONDecodeError, ValueError) as parse_error:
                    logger.error(f"❌ API {method} {path}: не JSON ({parse_error}): {text[:300]}")
                    if strict:
                        raise ApiError(resp.status, f"не JSON: {text[:200]}")
                    return None
                return payload if isinstance(payload, dict) else {'data': payload}
    except ApiError:
        raise
    except asyncio.TimeoutError:
        logger.error(f"❌ API {method} {path}: таймаут {API_TIMEOUT} с")
        if strict:
            raise ApiError(0, f"таймаут {API_TIMEOUT} c")
        return None
    except aiohttp.ClientError as e:
        logger.error(f"❌ API {method} {path}: сетевая ошибка: {type(e).__name__}: {e}")
        if strict:
            raise ApiError(0, f"сеть: {type(e).__name__}: {e}")
        return None
    except Exception as e:
        logger.exception(f"❌ API {method} {path}: неожиданная ошибка: {e}")
        if strict:
            raise ApiError(0, f"{type(e).__name__}: {e}")
        return None


async def _api_get(path: str, params: Optional[dict] = None,
                   strict: bool = False) -> Optional[dict]:
    return await _api_request('GET', path, params=params, strict=strict)


async def _api_post(path: str, data: Optional[dict] = None,
                    strict: bool = False) -> Optional[dict]:
    return await _api_request('POST', path, data=data, strict=strict)


# ======================== ХЕЛПЕРЫ ========================

def _esc(value) -> str:
    return html.escape(str(value if value is not None else ''), quote=True)


def _extract_chat_id(payload: str) -> Optional[int]:
    """
    Достаёт chat_id из deep-link payload: 'chat_-1001234567890' → -1001234567890.
    Возвращает None, если payload не наш / chat_id не похож на чат.
    """
    if not payload:
        return None
    payload = payload.strip()
    if not payload.startswith('chat_'):
        return None
    raw = payload[len('chat_'):].strip()
    if not raw:
        return None
    try:
        chat_id = int(raw)
    except (TypeError, ValueError):
        return None
    if chat_id >= 0:
        return None
    return chat_id


async def _is_creator(bot: Bot, chat_id: int, user_id: int) -> bool:
    """True, только если юзер — создатель чата. Любые ошибки Telegram → False."""
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except Exception as e:
        logger.warning(f"⚠️ get_chat_member({chat_id}, {user_id}) не удался: {type(e).__name__}: {e}")
        return False
    return getattr(member, 'status', None) == 'creator'


def _normalize_floods(data: Optional[dict]) -> list[dict]:
    """Приводит ответ /api/manager/floods к списку словарей."""
    if not data:
        return []
    items: Any = data.get('floods')
    if items is None:
        items = data.get('items')
    if items is None and isinstance(data.get('data'), list):
        items = data['data']
    if not isinstance(items, list):
        return []

    floods = []
    for item in items:
        if isinstance(item, dict):
            floods.append(dict(item))
        elif isinstance(item, int):
            floods.append({'chat_id': item})
    return floods


def _extract_settings(data: Optional[dict]) -> Optional[dict]:
    """Достаёт настройки из ответа get_settings (settings | data | плоский dict)."""
    if not isinstance(data, dict):
        return None
    settings = data.get('settings')
    if isinstance(settings, dict):
        return settings
    if isinstance(data.get('data'), dict):
        return data['data']
    return {k: v for k, v in data.items() if k not in ('ok', 'status', 'chat_id')}


def _bool_label(value) -> str:
    return '✅ вкл' if bool(value) else '❌ выкл'


def _int_or_none(value) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def format_settings_card(chat_id: int, settings: Optional[dict]) -> str:
    """Карточка настроек флуда (HTML)."""
    if not settings:
        return (
            "⚠️ <b>Не удалось загрузить настройки</b>\n\n"
            f"🆔 Чат: <code>{chat_id}</code>\n"
            "FastAPI не ответил — попробуй ещё раз чуть позже."
        )

    day = _int_or_none(settings.get('cleanup_day'))
    hour = _int_or_none(settings.get('cleanup_hour'))
    norm = _int_or_none(settings.get('messages_norm'))
    norm_low = _int_or_none(settings.get('messages_norm_low'))

    day_text = DAY_NAMES[day] if day is not None and 0 <= day <= 6 else '—'
    hour_text = f"{hour:02d}:00" if hour is not None and 0 <= hour <= 23 else '—'
    norm_text = str(norm) if norm is not None else '—'
    low_text = str(norm_low) if norm_low is not None else '—'
    created = settings.get('flood_created_at') or '—'

    return (
        "⚙️ <b>Настройки флуда</b>\n"
        f"🆔 <code>{chat_id}</code>\n\n"
        f"🗓 Чистка: <b>{day_text}, {hour_text}</b> (МСК)\n"
        f"💬 Норма: <b>{norm_text}</b> сообщений (минималка: {low_text})\n"
        f"🤖 AI-модерация: <b>{_bool_label(settings.get('ai_moderation_enabled', False))}</b>\n"
        f"🎮 Читы: <b>{_bool_label(settings.get('cheats_enabled', False))}</b>\n"
        f"📅 Создан: <b>{_esc(created)}</b>"
    )


def build_webapp_url(chat_id: int) -> str:
    return f"{_api_url('/manager')}?chat_id={chat_id}"


def build_settings_keyboard(chat_id: int, as_url: bool = False) -> InlineKeyboardMarkup:
    """WebApp-кнопка; as_url=True — обычная ссылка (фоллбэк, если Telegram не принял web_app)."""
    if as_url:
        button = InlineKeyboardButton(text='🛠 Открыть настройки',
                                      url=build_webapp_url(chat_id))
    else:
        button = InlineKeyboardButton(
            text='🛠 Открыть настройки',
            web_app=WebAppInfo(url=build_webapp_url(chat_id)),
        )
    return InlineKeyboardMarkup(inline_keyboard=[[button]])


def build_floods_keyboard(floods: list[dict]) -> InlineKeyboardMarkup:
    rows = []
    for flood in floods:
        chat_id = _int_or_none(flood.get('chat_id'))
        if chat_id is None:
            continue
        title = str(flood.get('title') or flood.get('name') or chat_id)[:48]
        rows.append([InlineKeyboardButton(text=title, callback_data=f"mgr:{chat_id}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _load_owned_floods(bot: Bot, user_id: int) -> list[dict]:
    """🆕 12.12.2026: GET floods (strict) + fallback-скан creator/бота с логами."""
    data = await _api_get('/api/manager/floods', strict=True)
    floods = _normalize_floods(data)
    logger.info(f"manager: API floods → {len(floods)} чат(ов)")

    owned = []
    for flood in floods:
        chat_id = _int_or_none(flood.get('chat_id'))
        if chat_id is None or chat_id >= 0:
            continue
        try:
            user_member = await bot.get_chat_member(chat_id, user_id)
            user_status = getattr(user_member, 'status', 'unknown')
        except Exception as e:
            logger.warning(f"manager: get_chat_member({chat_id}, user={user_id}) fail: {type(e).__name__}: {e}")
            user_status = 'error'
        try:
            bot_member = await bot.get_chat_member(chat_id, bot.id)
            bot_status = getattr(bot_member, 'status', 'unknown')
        except Exception as e:
            logger.warning(f"manager: get_chat_member({chat_id}, bot={bot.id}) fail: {type(e).__name__}: {e}")
            bot_status = 'error'

        logger.info(f"manager: chat {chat_id}: user={user_status}, bot={bot_status}")
        if user_status != 'creator':
            logger.info(f"manager: {chat_id} пропущен — юзер не creator ({user_status})")
            continue
        if bot_status not in ('administrator', 'creator', 'member'):
            logger.info(f"manager: {chat_id} пропущен — бот не в чате ({bot_status})")
            continue
        flood['chat_id'] = chat_id
        owned.append(flood)
    return owned


async def _send_settings_card(bot: Bot, chat_id: int, user_id: int,
                              target: Optional[Message] = None) -> None:
    """Карточка уходит В ЛС юзеру (в группу бот её не шлёт)."""
    data = await _api_get('/api/manager/get_settings', {'chat_id': chat_id})
    settings = _extract_settings(data)
    text = format_settings_card(chat_id, settings)
    keyboard = build_settings_keyboard(chat_id)

    try:
        if target is not None:
            await target.edit_text(text, parse_mode='HTML', reply_markup=keyboard)
        else:
            await bot.send_message(user_id, text, parse_mode='HTML',
                                   reply_markup=keyboard)
    except Exception as e:
        logger.error(f"❌ Не удалось отправить карточку настроек ({chat_id}): {e}")
        # Фоллбэк: Telegram мог не принять http-URL для web_app — шлём обычную ссылку
        try:
            fallback = build_settings_keyboard(chat_id, as_url=True)
            if target is not None:
                await target.edit_text(text, parse_mode='HTML', reply_markup=fallback)
            else:
                await bot.send_message(user_id, text, parse_mode='HTML',
                                       reply_markup=fallback)
        except Exception as e2:
            logger.error(f"❌ Фоллбэк карточки настроек тоже упал ({chat_id}): {e2}")


# ======================== ХЕНДЛЕРЫ ========================

@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    """Deep-link chat_<id> → карточка; без payload → список моих флудов."""
    if message.chat.type != 'private' or not message.from_user:
        return

    user_id = message.from_user.id
    # CommandStart кладёт payload в message.text после '/start '
    parts = (message.text or '').split(maxsplit=1)
    payload = parts[1].strip() if len(parts) > 1 else ''

    chat_id = _extract_chat_id(payload)
    if payload and chat_id is None:
        await message.answer(
            "⚠️ Неверная ссылка. Открой настройки через меню ниже."
        )
        return

    if chat_id is not None:
        try:
            bot_member = await message.bot.get_chat_member(chat_id, message.bot.id)
            bot_status = getattr(bot_member, 'status', 'unknown')
        except Exception as e:
            logger.warning(f"manager: deep-link бот не в чате {chat_id}: {type(e).__name__}: {e}")
            bot_status = 'error'
        if bot_status not in ('administrator', 'creator', 'member'):
            await message.answer(
                "⚠️ Меня нет в этом чате (или я кикнут). Добавь меня заново."
            )
            return
        if not await _is_creator(message.bot, chat_id, user_id):
            await message.answer("🔒 Ты не владелец этого чата.")
            return
        await _send_settings_card(message.bot, chat_id, user_id)
        return

    try:
        owned = await _load_owned_floods(message.bot, user_id)
    except ApiError as e:
        logger.error(f"manager: floods API error: {e.status} {e.body}")
        await message.answer(
            "⚠️ <b>Не могу получить список чатов</b>\n\n"
            f"FastAPI ответил: HTTP {e.status}\n"
            "Проверь WEBAPP_API_URL, MANAGER_BOT_TOKEN (в обоих процессах) и логи "
            "manager_bot.log.",
            parse_mode='HTML',
        )
        return

    if not owned:
        await message.answer(
            "👋 Я — менеджер настроек флудов.\n\n"
            "Пока не вижу чатов, где ты владелец.\n\n"
            "👉 <b>Добавь меня в свой чат</b> и дай права администратора — "
            "я пришлю кнопку настройки.\n\n"
            "<i>Если чат уже есть — проверь, что ты creator и бот не кикнут.</i>",
            parse_mode='HTML',
        )
        return

    await message.answer(
        "👋 Выбери чат, который хочешь настроить:",
        reply_markup=build_floods_keyboard(owned),
    )


@router.callback_query(lambda c: (c.data or '').startswith('mgr:'))
async def cb_open_settings(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.data:
        return

    chat_id = _int_or_none(callback.data.split(':', 1)[1])
    if chat_id is None:
        await callback.answer('⚠️ Некорректный чат', show_alert=True)
        return

    if not await _is_creator(callback.bot, chat_id, callback.from_user.id):
        await callback.answer('⛔ Только владелец чата', show_alert=True)
        return

    await callback.answer()
    await _send_settings_card(callback.bot, chat_id, callback.from_user.id,
                              target=callback.message)


# ======================== ОШИБКИ / ЗАПУСК ========================

async def _on_error(event: ErrorEvent) -> None:
    logger.exception(f"🔥 Ошибка в manager_bot: {event.exception}")
    update = event.update
    try:
        if update.message:
            await update.message.answer("⚠️ Ошибка. Попробуй позже.")
        elif update.callback_query:
            await update.callback_query.answer("⚠️ Ошибка. Попробуй позже.",
                                               show_alert=True)
    except Exception:
        pass


def _create_bot(token: str) -> Bot:
    if USE_PROXY and PRIORITY_PROXY:
        logger.info("🌐 Manager: подключение через прокси")
        return Bot(token=token, session=AiohttpSession(proxy=PRIORITY_PROXY))
    logger.info("ℹ️ Manager: прямое подключение")
    return Bot(token=token)


def create_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(router)

    # 🆕 12.12.2026: онбординг живёт на ОСНОВНОМ боте (handlers/flood_onboarding.py)

    dp.errors.register(_on_error)
    return dp


async def run_manager_bot() -> None:
    """
    Бесконечный цикл polling'а третьего бота.

    Нет токена → сразу None (основной бот продолжает работать).
    Любая ошибка → лог + реконнект через RECONNECT_DELAY секунд.
    """
    if not MANAGER_BOT_TOKEN:
        logger.warning("⚠️ MANAGER_BOT_TOKEN не задан — менеджер не запущен")
        return None

    logger.info("🚀 Запуск бота-менеджера настроек")
    while True:
        bot = None
        try:
            bot = _create_bot(MANAGER_BOT_TOKEN)
            dp = create_dispatcher()
            await dp.start_polling(bot, skip_updates=True)
            logger.warning("⚠️ Manager polling завершился, перезапуск через 10 с")
            await asyncio.sleep(RECONNECT_DELAY)
        except asyncio.CancelledError:
            logger.info("🛑 Менеджер остановлен")
            raise
        except Exception as e:
            logger.error(f"❌ Менеджер упал: {type(e).__name__}: {e}")
            await asyncio.sleep(RECONNECT_DELAY)
        finally:
            if bot:
                try:
                    await bot.session.close()
                except Exception:
                    pass


__all__ = [
    'router',
    'run_manager_bot',
    'create_dispatcher',
    'format_settings_card',
    'build_webapp_url',
    'build_settings_keyboard',
    'build_floods_keyboard',
    '_extract_chat_id',
    '_is_creator',
    '_api_get',
    '_api_post',
    'ApiError',
]
