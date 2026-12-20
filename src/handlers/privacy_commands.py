"""
Команда /deletedata — отзыв согласия и удаление данных (Закон РБ №99-З, 20.12.2026).

- Незарегистрированный: сразу сканируем и удаляем остатки, без заявки.
- Зарегистрированный: заявка в requests.json (kind="deletion"), уведомление админам,
  одобрение/отклонение (rank 1–2), таймаут 7 дней (expire в background).
"""

import datetime
import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from config import ADMIN_GROUP_ID, OWNER_ID
from utils import privacy, privacy_utils
from utils.requests_utils import load_requests, save_requests
from utils.text_utils import esc

logger = logging.getLogger(__name__)
router = Router(name="privacy_commands")

DELETION_KIND = "deletion"
DELETION_TTL_DAYS = 7


def _rank(user_id) -> int:
    try:
        from utils.admin_utils import get_admin_rank
        return int(get_admin_rank(user_id))
    except Exception:
        return 0


def _is_staff(user_id) -> bool:
    return _rank(user_id) in (1, 2)


def _pending_deletion_for(user_id):
    requests = load_requests()
    for req_id, req in requests.items():
        if (
            isinstance(req, dict)
            and req.get("kind") == DELETION_KIND
            and req.get("status") == "pending"
            and req.get("user_id") == user_id
        ):
            return req_id, req
    return None, None


def _admin_targets():
    """Куда слать заявку: админ-группа, иначе ЛС админов rank 2+ (и владельцу)."""
    if ADMIN_GROUP_ID:
        return [ADMIN_GROUP_ID], True
    try:
        from utils.admin_utils import load_admins
        ids = []
        for admin in load_admins():
            if admin.get("rank") in (1, 2):
                ids.append(int(admin["id"]))
        if OWNER_ID and int(OWNER_ID) not in ids:
            ids.append(int(OWNER_ID))
        return ids, False
    except Exception as e:
        logger.error(f"deletedata: load_admins: {e}")
        return ([int(OWNER_ID)] if OWNER_ID else []), False


def _deletion_keyboard(req_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Одобрить", callback_data=f"delreq_approve_{req_id}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"delreq_reject_{req_id}"),
    ]])


async def _notify_admins_deletion(bot, req_id: str, req: dict):
    text = (
        "🗑 <b>Заявка на удаление данных</b>\n\n"
        f"👤 {esc(req.get('full_name') or '?')}\n"
        f"🔖 @{esc(req.get('username') or 'нет')}\n"
        f"🆔 <code>{req.get('user_id')}</code>\n"
        f"📅 Создана: {str(req.get('created_at') or '')[:16].replace('T', ' ')}\n"
        f"⏳ Истекает: {str(req.get('expires_at') or '')[:16].replace('T', ' ')}\n\n"
        "Одобрение удалит ВСЕ данные пользователя (JSON, SQLite, TTS)."
    )
    targets, _is_group = _admin_targets()
    keyboard = _deletion_keyboard(req_id)
    for target in targets:
        try:
            await bot.send_message(target, text, parse_mode="HTML", reply_markup=keyboard)
        except Exception as e:
            logger.error(f"deletedata: не удалось уведомить {target}: {e}")


@router.message(Command("deletedata", "удалить_данные"))
async def cmd_deletedata(message: Message):
    if not message.from_user:
        return
    user_id = message.from_user.id
    uid_str = str(user_id)

    # Уже есть заявка на удаление?
    req_id, _req = _pending_deletion_for(user_id)
    if req_id is not None:
        await message.answer("⏳ Заявка на удаление уже на рассмотрении у администрации.")
        return

    # 🆕 20.12.2026: даже незарегистрированного сканируем и чистим остатки
    registered = privacy.is_registered(user_id)
    if not registered:
        report = privacy_utils.delete_user_data(user_id)
        found = bool(report.get("deleted_from") or report.get("released_roles"))
        if found:
            await message.answer(
                "✅ <b>Данные удалены.</b>\n\n"
                f"🧹 Очищено: {len(report.get('deleted_from') or [])} мест"
                f"{', роли освобождены' if report.get('released_roles') else ''}\n"
                "Для возврата нажмите /start",
                parse_mode="HTML",
            )
        else:
            await message.answer("У вас нет данных в боте")
        return

    # Зарегистрированный → заявка админам
    requests = load_requests()
    ids = [int(k) for k in requests.keys() if str(k).isdigit()]
    req_id = str(max(ids, default=0) + 1)
    now = datetime.datetime.now()
    requests[req_id] = {
        "kind": DELETION_KIND,
        "user_id": user_id,
        "username": message.from_user.username or "",
        "full_name": message.from_user.full_name or "",
        "role": "Удаление данных",
        "role_key": "__deletion__",
        "role_id": None,
        "status": "pending",
        "created_at": now.isoformat(timespec="seconds"),
        "updated_at": now.isoformat(timespec="seconds"),
        "expires_at": (now + datetime.timedelta(days=DELETION_TTL_DAYS)).isoformat(timespec="seconds"),
    }
    if not save_requests(requests):
        await message.answer("❌ Не удалось создать заявку. Попробуйте позже.")
        return

    await message.answer(
        "🗑 <b>Заявка на удаление данных отправлена администрации.</b>\n\n"
        f"⏳ Срок рассмотрения: {DELETION_TTL_DAYS} дней.\n"
        "После одобрения все ваши данные будут удалены.",
        parse_mode="HTML",
    )
    await _notify_admins_deletion(message.bot, req_id, requests[req_id])


async def _handle_decision(callback: CallbackQuery, approve: bool):
    await callback.answer()
    if not callback.from_user or not _is_staff(callback.from_user.id):
        try:
            await callback.answer("⛔ Только администрация (rank 1-2)", show_alert=True)
        except Exception:
            pass
        return

    prefix = "delreq_approve_" if approve else "delreq_reject_"
    req_id = (callback.data or "").replace(prefix, "").strip()
    requests = load_requests()
    req = requests.get(req_id)
    if not isinstance(req, dict) or req.get("kind") != DELETION_KIND or req.get("status") != "pending":
        try:
            await callback.answer("Заявка уже обработана", show_alert=True)
        except Exception:
            pass
        try:
            await callback.message.edit_text("❌ Заявка уже обработана.")
        except Exception:
            pass
        return

    user_id = int(req.get("user_id"))
    actor = callback.from_user.id

    if approve:
        report = privacy_utils.delete_user_data(user_id)
        requests.pop(req_id, None)
        save_requests(requests)
        logger.warning(
            f"🗑 delete_user_data({user_id}) approved by {actor}: "
            f"deleted={len(report.get('deleted_from') or [])}, "
            f"errors={len(report.get('errors') or [])}, "
            f"remaining={len(report.get('remaining') or [])}"
        )
        try:
            await callback.message.edit_text(
                f"✅ Заявка #{req_id} одобрена.\n"
                f"Удалено мест: {len(report.get('deleted_from') or [])}, "
                f"ошибок: {len(report.get('errors') or [])}, "
                f"осталось: {len(report.get('remaining') or [])}"
            )
        except Exception:
            pass
        try:
            await callback.bot.send_message(
                user_id,
                "✅ <b>Данные удалены.</b>\n\nДля возврата нажмите /start",
                parse_mode="HTML",
            )
        except Exception as e:
            logger.warning(f"deletedata: не удалось уведомить {user_id}: {e}")
        return

    # reject
    requests[req_id]["status"] = "rejected"
    requests[req_id]["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    requests[req_id]["processed_by"] = actor
    save_requests(requests)
    try:
        await callback.message.edit_text(f"❌ Заявка #{req_id} отклонена.")
    except Exception:
        pass
    try:
        await callback.bot.send_message(user_id, "❌ Заявка на удаление данных отклонена.")
    except Exception as e:
        logger.warning(f"deletedata: не удалось уведомить {user_id}: {e}")


@router.callback_query(F.data.startswith("delreq_approve_"))
async def delreq_approve(callback: CallbackQuery):
    await _handle_decision(callback, approve=True)


@router.callback_query(F.data.startswith("delreq_reject_"))
async def delreq_reject(callback: CallbackQuery):
    await _handle_decision(callback, approve=False)


@router.callback_query(F.data.startswith("delreq_view_"))
async def delreq_view(callback: CallbackQuery):
    await callback.answer()
    if not callback.from_user or not _is_staff(callback.from_user.id):
        return
    req_id = (callback.data or "").replace("delreq_view_", "").strip()
    req = load_requests().get(req_id)
    if not isinstance(req, dict) or req.get("kind") != DELETION_KIND:
        await callback.answer("Заявка не найдена", show_alert=True)
        return
    text = (
        f"🗑 <b>Заявка на удаление #{req_id}</b>\n\n"
        f"👤 {esc(req.get('full_name') or '?')}\n"
        f"🔖 @{esc(req.get('username') or 'нет')}\n"
        f"🆔 <code>{req.get('user_id')}</code>\n"
        f"📊 Статус: {esc(req.get('status'))}"
    )
    try:
        await callback.message.answer(text, parse_mode="HTML", reply_markup=_deletion_keyboard(req_id))
    except Exception:
        pass
