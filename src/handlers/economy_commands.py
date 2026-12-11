"""
Команды рейтинга и магазина (З3, обновлено 12.12.2026).

/rating — рейтинг, место, топ-10
/shop   — витрина титулов + расходники (если читы включены в этом флуде)
/buy    — покупка титула или расходника
Английские + русские алиасы в ОДНОМ Command(), иначе AND-ловушка aiogram.
"""

import logging

from aiogram import Router, types
from aiogram.filters import Command

from utils import economy
from utils.settings_utils import get_setting
from utils.text_utils import esc

logger = logging.getLogger(__name__)
router = Router()

MEDALS = {1: '🥇', 2: '🥈', 3: '🥉'}


def _title_suffix(balance: dict) -> str:
    if not balance or not balance.get('title_name'):
        return ''
    return f" {balance['title_emoji']} <i>{esc(balance['title_name'])}</i>"


def _cheats_enabled() -> bool:
    return bool(get_setting('cheats_enabled', False))


@router.message(Command('rating', 'рейтинг'))
async def cmd_rating(message: types.Message):
    user = message.from_user
    if not user:
        return

    balance = economy.get_balance(user.id)
    if balance is None:
        await message.answer("⛔ Профиль не найден. Сначала /start.")
        return

    top = economy.top_by_rating(limit=10)
    place = next((i + 1 for i, row in enumerate(top) if row['id'] == user.id), None)

    text = (
        f"🏆 <b>Рейтинг</b>{_title_suffix(balance)}\n\n"
        f"⭐ Очки: <b>{balance['rating']:.2f}</b>\n"
        f"🪙 Монеты: <b>{balance['coins']:.2f}</b>\n"
        f"📊 Место в топе: <b>{place if place else 'вне топ-10'}</b>\n\n"
        f"<b>Топ-10 флуда:</b>\n"
    )

    if not top:
        text += "Пока пусто."
    else:
        for i, row in enumerate(top, 1):
            medal = MEDALS.get(i, f"{i}.")
            suffix = f" {row['title_emoji']}" if row.get('title_emoji') else ''
            me = " ← ты" if row['id'] == user.id else ""
            text += f"{medal} {esc(row['name'])}{suffix} — <b>{row['rating']:.2f}</b>{me}\n"

    text += "\n🛒 Магазин: /shop"
    await message.answer(text, parse_mode="HTML")


@router.message(Command('shop', 'магазин'))
async def cmd_shop(message: types.Message):
    user = message.from_user
    balance = economy.get_balance(user.id) if user else None

    text = "🛒 <b>Магазин</b>\n\n<b>🎖️ Титулы</b>\n\n"
    for title in economy.titles_for_shop(user.id if user else None):
        owned = " ✅ куплено" if title['owned'] else ""
        text += (
            f"{title['emoji']} <b>{esc(title['name'])}</b> — {title['price']:.0f} 🪙{owned}\n"
            f"   <i>{esc(title['desc'])}</i>\n"
            f"   Купить: <code>/buy {title['key']}</code>\n\n"
        )

    text += "<b>🛡️ Расходники</b>\n\n"
    if _cheats_enabled():
        for item in economy.items_for_shop(user.id if user else None):
            text += (
                f"{item['emoji']} <b>{esc(item['name'])}</b> — {item['price']:.0f} 🪙\n"
                f"   <i>{esc(item['desc'])}</i>\n"
                f"   В инвентаре: <b>{item['owned_count']}</b>\n"
                f"   Купить: <code>/buy {item['key']}</code>\n\n"
            )
    else:
        text += "🔒 Читы в этом флуде запрещены\n\n"

    if balance is not None:
        text += f"💰 У тебя: <b>{balance['coins']:.2f}</b> монет"
    else:
        text += "⛔ Профиль не найден — сначала /start."

    await message.answer(text, parse_mode="HTML")


@router.message(Command('buy', 'купить'))
async def cmd_buy(message: types.Message):
    user = message.from_user
    if not user:
        return

    parts = (message.text or '').split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        available = ", ".join(
            f"<code>{t['key']}</code> ({esc(t['name'])})"
            for t in economy.titles_for_shop()
        )
        text = (
            "❌ Формат: <code>/buy fire</code>\n"
            f"Титулы: {available}.\n"
        )
        if _cheats_enabled():
            items_available = ", ".join(
                f"<code>{i['key']}</code> ({esc(i['name'])})"
                for i in economy.items_for_shop()
            )
            text += f"Расходники: {items_available}.\n"
        text += "Витрина: /shop"
        await message.answer(text, parse_mode="HTML")
        return

    key = parts[1].strip()
    item_key = economy.resolve_item_key(key)

    if item_key:
        if not _cheats_enabled():
            await message.answer("⛔ В этом флуде читы запрещены")
            return

        ok, payload = economy.buy_item(user.id, item_key)
        if not ok:
            await message.answer(f"❌ {payload}")
            return

        await message.answer(
            f"✅ Куплено: {payload['emoji']} <b>{esc(payload['name'])}</b>\n"
            f"🪙 Остаток: <b>{payload['coins_left']:.2f}</b>\n"
            f"📦 В инвентаре: <b>{payload['owned_count']}</b>\n\n"
            f"Товар применится автоматически, когда понадобится.",
            parse_mode="HTML"
        )
        return

    ok, payload = economy.buy_title(user.id, key)
    if not ok:
        await message.answer(f"❌ {payload}")
        return

    await message.answer(
        f"✅ Куплено: {payload['emoji']} <b>{esc(payload['name'])}</b>\n"
        f"🪙 Остаток: <b>{payload['coins_left']:.2f}</b>\n\n"
        f"Титул теперь виден в профиле и /members, а «Огонь» ещё и красиво горит в WebApp 🔥",
        parse_mode="HTML"
    )
