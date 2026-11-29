"""
Хендлеры петиций (P4).

/petition_create [тип] [текст] [кол-во_голосов]  (+ /создать_петицию)
/petition_vote [ID]                              (+ /голос)
/petition_list                                   (+ /петиции)
/petition_cancel [ID]                            (+ /отменить_петицию)
"""

import html
import logging

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from config import ADMIN_GROUP_ID
from utils.petitions_utils import (
    TYPE_GOAL, TYPE_SUGGESTION, DEFAULT_TARGET_VOTES,
    create_petition, vote, cancel_petition, list_active, get_petition,
)
from utils.user_utils import get_user_by_id

logger = logging.getLogger(__name__)
router = Router()


def _petition_card(petition: dict) -> str:
    ptype = "🎯 Цель" if petition.get('type') == TYPE_GOAL else "📝 Предложение"
    votes = petition.get('current_votes', 0)
    target = petition.get('target_votes', 0)

    if petition.get('type') == TYPE_GOAL:
        progress = f"{votes}/{target}"
    else:
        progress = f"{votes} голосов"

    return (
        f"{ptype} <b>#{petition.get('id')}</b>\n"
        f"👤 Автор: {html.escape(str(petition.get('author_name') or '—'))}\n\n"
        f"{html.escape(str(petition.get('text') or ''))}\n\n"
        f"🗳️ Голоса: <b>{progress}</b>\n"
        f"📌 Голосовать: <code>/petition_vote {petition.get('id')}</code>"
    )


async def _notify_admins(message: Message, text: str):
    if not ADMIN_GROUP_ID:
        logger.warning("ADMIN_GROUP_ID не задан — уведомление по петиции пропущено")
        return
    try:
        await message.bot.send_message(ADMIN_GROUP_ID, text, parse_mode="HTML")
    except Exception as e:
        logger.error(f"❌ Не удалось уведомить админов о петиции: {e}")


@router.message(Command('petition_create'), Command('создать_петицию'))
async def cmd_petition_create(message: Message):
    user = message.from_user
    if not user:
        return

    user_data = get_user_by_id(user.id)
    if not user_data:
        await message.answer("⛔ Сначала зарегистрируйся (/apply).")
        return
    if not user_data.get('is_fully_registered'):
        await message.answer("⛔ Петиции доступны только полностью зарегистрированным. "
                             "Заполни профиль через /update.")
        return

    parts = (message.text or '').split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer(
            "📝 <b>Как создать петицию</b>\n\n"
            "<code>/petition_create goal Текст цели 15</code>\n"
            "<code>/petition_create suggestion Мое предложение</code>\n\n"
            "Типы: <b>goal</b> (цель, завершается по голосам) или "
            "<b>suggestion</b> (предложение админам).\n"
            "Число в конце — сколько голосов нужно (для goal).",
            parse_mode="HTML"
        )
        return

    tokens = parts[1].split()
    if not tokens:
        return

    ptype = tokens[0]
    rest = tokens[1:]

    target_votes = DEFAULT_TARGET_VOTES
    if rest and rest[-1].isdigit():
        target_votes = int(rest.pop())

    text = ' '.join(rest).strip()
    if not text:
        await message.answer("❌ Текст петиции не найден. Пример: "
                             "<code>/petition_create goal Поднять норму 15</code>",
                             parse_mode="HTML")
        return

    ok, payload = create_petition(
        author_id=user.id,
        author_name=user.full_name,
        text=text,
        ptype=ptype,
        target_votes=target_votes,
        chat_id=message.chat.id,
    )

    if not ok:
        await message.answer(f"❌ Не получилось: {payload}")
        return

    petition = payload
    await message.answer(
        "✅ <b>Петиция создана!</b>\n"
        f"ID: <b>{petition['id']}</b>\n\n" + _petition_card(petition),
        parse_mode="HTML"
    )

    # Предложение админам — сразу в админ-группу
    if petition.get('type') == TYPE_SUGGESTION:
        await _notify_admins(
            message,
            "📝 <b>Новое предложение админам</b>\n\n"
            f"👤 {html.escape(petition.get('author_name') or '')} (ID {petition['author_id']})\n\n"
            f"{html.escape(petition['text'])}\n\n"
            f"ID: <b>#{petition['id']}</b>"
        )


@router.message(Command('petition_vote'), Command('голос'))
async def cmd_petition_vote(message: Message):
    user = message.from_user
    if not user:
        return

    parts = (message.text or '').split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("❌ Формат: <code>/petition_vote ID</code>\n"
                             "Список: /petition_list", parse_mode="HTML")
        return

    petition_id = int(parts[1])
    ok, payload = vote(petition_id, user.id, message.chat.id)

    if not ok:
        await message.answer(f"❌ {payload}")
        return

    petition = payload
    if petition.get('status') == 'completed':
        await message.answer(
            f"✅ Голос учтён! 🎯 <b>Петиция #{petition_id} набрала цель!</b>",
            parse_mode="HTML"
        )
        await _notify_admins(
            message,
            f"🎯 <b>Петиция #{petition_id} выполнена!</b>\n\n"
            f"👤 Автор: {html.escape(str(petition.get('author_name') or '—'))}\n"
            f"🗳️ Голосов: {petition.get('current_votes')}/{petition.get('target_votes')}\n\n"
            f"Текст: {html.escape(str(petition.get('text') or ''))}"
        )
        return

    await message.answer(
        f"✅ Голос учтён! {petition.get('current_votes')}/{petition.get('target_votes')}",
    )


@router.message(Command('petition_list'), Command('петиции'))
async def cmd_petition_list(message: Message):
    petitions = list_active(message.chat.id)
    if not petitions:
        await message.answer("📭 Активных петиций нет.\nСоздать: /petition_create")
        return

    text = f"🗳️ <b>Активные петиции ({len(petitions)})</b>\n\n"
    for p in petitions[:10]:
        ptype = "🎯" if p.get('type') == TYPE_GOAL else "📝"
        votes = f"{p.get('current_votes')}/{p.get('target_votes')}" \
            if p.get('type') == TYPE_GOAL else f"{p.get('current_votes')} гол."
        preview = html.escape(str(p.get('text') or ''))
        if len(preview) > 60:
            preview = preview[:57] + "..."
        text += f"{ptype} <b>#{p['id']}</b> [{votes}] — {preview}\n"
        text += f"   👤 {html.escape(str(p.get('author_name') or '—'))}\n\n"

    if len(petitions) > 10:
        text += f"... и ещё {len(petitions) - 10}\n"

    text += "Голосовать: <code>/petition_vote ID</code>"
    await message.answer(text, parse_mode="HTML")


@router.message(Command('petition_cancel'), Command('отменить_петицию'))
async def cmd_petition_cancel(message: Message):
    user = message.from_user
    if not user:
        return

    parts = (message.text or '').split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("❌ Формат: <code>/petition_cancel ID</code>", parse_mode="HTML")
        return

    petition_id = int(parts[1])
    ok, payload = cancel_petition(petition_id, user.id, message.chat.id)
    if not ok:
        await message.answer(f"❌ {payload}")
        return

    await message.answer(f"🗑️ Петиция #{petition_id} отменена.")
