"""
AI-модерация (З4, 02.12.2026): только оповещение админов, без санкций.

Ключи из .env: DEEPSEEK_API_KEY (основной), DEEPSEEK_API_KEY_BACKUP (запасной).
URL: DEEPSEEK_BASE_URL (по умолчанию https://api.deepseek.com/v1).
Если основной не ответил — пробуем бэкап; оба упали → (False, "both_keys_failed").
"""

import json
import logging
import os
import re
import time

import aiohttp

from config import ADMIN_GROUP_ID, PRIORITY_PROXY, USE_PROXY
from utils.settings_utils import get_setting

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
MODEL = "deepseek-chat"
REQUEST_TIMEOUT = 8

PROMPT = (
    'Проверь текст на токсичность и спам/флуд. '
    'Ответь строго в формате JSON: {"is_bad": true/false, "reason": "string"}'
)

COOLDOWN_SECONDS = 10
_last_call = {}
_missing_keys_logged = False


# ============================================================
# НАСТРОЙКИ / КЛЮЧИ
# ============================================================

def is_enabled() -> bool:
    return bool(get_setting('ai_moderation_enabled', False))


def _api_keys() -> list:
    keys = [
        os.getenv('DEEPSEEK_API_KEY'),
        os.getenv('DEEPSEEK_API_KEY_BACKUP'),
    ]
    return [k.strip() for k in keys if k and k.strip()]


def _base_url() -> str:
    return os.getenv('DEEPSEEK_BASE_URL', DEFAULT_BASE_URL).rstrip('/')


def _cooldown_ok(user_id) -> bool:
    now = time.monotonic()
    last = _last_call.get(user_id, 0.0)
    if now - last < COOLDOWN_SECONDS:
        return False
    _last_call[user_id] = now
    return True


# ============================================================
# ЗАПРОС
# ============================================================

def _parse_content(raw: str):
    """Достаёт {"is_bad":..,"reason":..} из ответа модели. Возвращает (is_bad, reason)."""
    if not raw:
        return False, "empty"

    text = raw.strip()
    if text.startswith('```'):
        text = re.sub(r'^```[a-zA-Z]*\s*', '', text)
        text = re.sub(r'\s*```$', '', text)

    # если модель наболтала вокруг JSON — вырезаем первый объект
    start = text.find('{')
    end = text.rfind('}')
    if start == -1 or end == -1 or end <= start:
        return False, "no_json"

    try:
        data = json.loads(text[start:end + 1])
    except (json.JSONDecodeError, TypeError):
        return False, "parse_error"

    if not isinstance(data, dict):
        return False, "not_dict"

    is_bad = bool(data.get('is_bad', False))
    reason = str(data.get('reason') or '').strip()[:300]
    return is_bad, reason


async def _ask_one_key(key: str, text: str):
    """Один запрос с одним ключом. Возвращает (ok, is_bad, reason)."""
    url = _base_url() + "/chat/completions"
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": PROMPT},
            {"role": "user", "content": text[:2000]},
        ],
        "temperature": 0,
        "max_tokens": 100,
        "response_format": {"type": "json_object"},
    }
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }

    proxy = PRIORITY_PROXY if (USE_PROXY and PRIORITY_PROXY) else None
    timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, json=payload, headers=headers, proxy=proxy) as resp:
                body = await resp.text()
                if resp.status != 200:
                    logger.warning(f"AI-модерация: HTTP {resp.status} ({body[:120]})")
                    return False, False, f"http_{resp.status}"
    except Exception as e:
        logger.warning(f"AI-модерация: сетевая ошибка {type(e).__name__}: {e}")
        return False, False, "network"

    try:
        data = json.loads(body)
        content = data["choices"][0]["message"]["content"]
    except (json.JSONDecodeError, KeyError, IndexError, TypeError):
        return False, False, "bad_response"

    is_bad, reason = _parse_content(content)
    return True, is_bad, reason


async def check_text(text: str):
    """
    Возвращает (is_bad: bool, reason: str).
    reason: 'disabled' | 'no_key' | 'both_keys_failed' | причина от модели.
    """
    global _missing_keys_logged

    if not is_enabled():
        return False, "disabled"

    keys = _api_keys()
    if not keys:
        if not _missing_keys_logged:
            logger.warning("⚠️ AI-модерация включена, но DEEPSEEK_API_KEY(_BACKUP) не заданы")
            _missing_keys_logged = True
        return False, "no_key"

    for index, key in enumerate(keys):
        ok, is_bad, reason = await _ask_one_key(key, text)
        if ok:
            if index > 0:
                logger.info("AI-модерация: сработал резервный ключ")
            return is_bad, reason

    logger.warning("⚠️ AI-модерация: оба ключа не ответили")
    return False, "both_keys_failed"


# ============================================================
# УВЕДОМЛЕНИЕ АДМИНАМ
# ============================================================

def build_message_link(chat_id: int, message_id: int) -> str:
    """t.me/c/<id без -100>/<msg_id>."""
    raw = str(chat_id)
    if raw.startswith('-100'):
        raw = raw[4:]
    elif raw.startswith('-'):
        raw = raw[1:]
    return f"https://t.me/c/{raw}/{message_id}"


async def notify_admins(bot, message, reason: str):
    if not ADMIN_GROUP_ID:
        logger.warning("ADMIN_GROUP_ID не задан — AI-уведомление пропущено")
        return

    user = message.from_user
    username = f"@{user.username}" if (user and user.username) else "без юзернейма"
    user_id = user.id if user else "?"
    link = build_message_link(message.chat.id, message.message_id)

    text = (
        "⚠️ <b>chedrikai нашёл подозрительное сообщение!</b>\n\n"
        f"👤 Юзер: {username} (ID: <code>{user_id}</code>)\n"
        f"📝 Причина: {reason or 'не указана'}\n"
        f"🔗 <a href='{link}'>Открыть сообщение</a>"
    )
    try:
        await bot.send_message(ADMIN_GROUP_ID, text, parse_mode="HTML")
    except Exception as e:
        logger.error(f"❌ AI-модерация: не удалось уведомить админов: {e}")


async def moderate_message(bot, message):
    """Полный цикл: проверить (если включено) и уведомить. Никогда не бросает."""
    try:
        user_id = message.from_user.id if message.from_user else None
        if not _cooldown_ok(user_id):
            return
        text = message.text or message.caption or ""
        if len(text) < 3:
            return
        is_bad, reason = await check_text(text)
        if is_bad:
            await notify_admins(bot, message, reason)
    except Exception as e:
        logger.error(f"❌ AI-модерация (moderate_message): {e}")
