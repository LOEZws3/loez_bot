import os
import json
import html
import logging
from datetime import datetime, timedelta

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.exceptions import TelegramBadRequest

from config import (
    GENERAL_CHAT_ID, CHAT_INVITE_LINK, ADMIN_LINK, MODERATOR_LINK,
    DATA_DIR, OWNER_ID
)
from utils.admin_utils import is_admin, add_admin, get_admin_rank
from utils.user_utils import (
    add_user, increment_changes_count, get_changes_count,
    get_user_by_id, update_user_role, set_grace_period, set_fully_registered,
    set_invite_link,
)
from utils.role_utils import (
    load_roles_status, save_roles_status,
    get_role_by_name, update_role_status,
    update_role_status_by_id, get_user_role as get_user_role_name,
    get_user_role_key,
)
from utils.requests_utils import load_requests, save_requests, get_pending_requests
from utils.activity_logger import log_activity # 🆕 ЛОГГЕР
from utils.text_utils import esc

logger = logging.getLogger(__name__)
router = Router()

POSITION_RANK = {'admin': 2, 'moder': 3, 'owner_restore': 1}
POSITION_NAMES = {'admin': 'Администратор', 'moder': 'Модератор', 'member': 'Участник'}

# Защита от двойного клика (in-memory)
_processing_requests = set()

class RejectReason(StatesGroup):
    waiting_for_reason = State()

async def _safe_answer(callback: CallbackQuery, text: str = None, show_alert: bool = False):
    try:
        await callback.answer(text=text, show_alert=show_alert)
    except TelegramBadRequest as e:
        if "query is too old" not in str(e):
            logger.warning(f"Ошибка callback.answer: {e}")
    except Exception as e:
        logger.warning(f"Неизвестная ошибка callback.answer: {e}")

def _get_max_role_changes() -> int:
    try:
        from utils.settings_utils import get_max_role_changes
        return get_max_role_changes()
    except Exception as e:
        logger.error(f"Ошибка чтения лимита смен роли: {e}")
        return 1

# ======================== ВСПОМОГАТЕЛЬНЫЕ: ЗАНЯТЬ/ОСВОБОДИТЬ РОЛЬ ========================

def _occupy_role(role_id: int, user_id: int, username: str) -> bool:
    status_data = load_roles_status()
    for role_key, role_info in status_data.items():
        if isinstance(role_info, dict) and role_info.get('id') == role_id:
            role_info['status'] = 'занята'
            role_info['owner_id'] = user_id
            role_info['username'] = username
            save_roles_status(status_data)
            logger.info(f"✅ Роль '{role_key}' (ID {role_id}) занята юзером {user_id}")
            return True
    logger.warning(f"⚠️ Роль с ID {role_id} не найдена")
    return False

def _free_role_by_id(role_id: int) -> bool:
    status_data = load_roles_status()
    for role_key, role_info in status_data.items():
        if isinstance(role_info, dict) and role_info.get('id') == role_id:
            role_info['status'] = 'свободна'
            role_info['owner_id'] = None
            role_info['username'] = None
            save_roles_status(status_data)
            logger.info(f"✅ Роль '{role_key}' (ID {role_id}) освобождена")
            return True
    return False

# ======================== ИРИС ========================

async def _send_to_iris(bot, user_id: int, rank: int, position_name: str):
    logger.info(f"🔔 [ИРИС-ЗАГЛУШКА] Повысить {user_id} до ранга {rank} ({position_name})")

# ======================== КОМАНДЫ ========================

def _deletion_requests():
    """🆕 20.12.2026: pending-заявки на удаление (не роль)."""
    try:
        return [
            (rid, req) for rid, req in load_requests().items()
            if isinstance(req, dict) and req.get('kind') == 'deletion' and req.get('status') == 'pending'
        ]
    except Exception:
        return []


@router.message(Command('requests', 'заявки'))
async def cmd_requests(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Доступ запрещён.")
        return

    deletion_reqs = _deletion_requests()
    pending = [(rid, req) for rid, req in get_pending_requests() if req.get('kind') != 'deletion']
    if not pending and not deletion_reqs:
        await message.answer("📭 Нет заявок в ожидании.")
        return

    buttons = []
    for req_id, req in pending:
        safe_name = esc(req.get('full_name', 'без имени'))
        safe_role = esc(req.get('role', '?'))
        buttons.append([InlineKeyboardButton(
            text=f"{safe_name} — {safe_role}",
            callback_data=f"view_req_{req_id}"
        )])
    for rid, req in deletion_reqs:
        safe_name = esc(req.get('full_name', 'без имени'))
        buttons.append([InlineKeyboardButton(
            text=f"🗑 Удаление — {safe_name}",
            callback_data=f"delreq_view_{rid}"
        )])
    buttons.append([InlineKeyboardButton(text="🔄 Обновить", callback_data="refresh_requests")])

    await message.answer(
        f"📝 <b>Заявки в ожидании ({len(pending) + len(deletion_reqs)})</b>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )

@router.message(Command('approve', 'одобрить'))
async def cmd_approve(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Доступ запрещён.")
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("❌ Используйте: /approve [ID заявки]")
        return

    request_id = parts[1].strip()
    requests = load_requests()
    if request_id not in requests:
        await message.answer(f"❌ Заявка #{request_id} не найдена.")
        return

    if requests[request_id].get('status') != 'pending':
        await message.answer(f"❌ Заявка #{request_id} уже обработана.")
        return

    await message.answer(
        f"ℹ️ Используйте /requests → выберите заявку → «Одобрить»."
    )

@router.message(Command('reject', 'отклонить'))
async def cmd_reject(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Доступ запрещён.")
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("❌ Используйте: /reject [ID заявки]")
        return

    request_id = parts[1].strip()
    requests = load_requests()
    if request_id not in requests:
        await message.answer(f"❌ Заявка #{request_id} не найдена.")
        return

    if requests[request_id].get('status') != 'pending':
        await message.answer(f"❌ Заявка #{request_id} уже обработана.")
        return

    await state.update_data(request_id=request_id)
    await state.set_state(RejectReason.waiting_for_reason)
    await message.answer("📝 Напишите причину отклонения заявки:")

@router.message(RejectReason.waiting_for_reason)
async def reject_with_reason(message: Message, state: FSMContext):
    reason = (message.text or "")[:500]
    data = await state.get_data()
    request_id = data.get('request_id')

    if not request_id:
        await message.answer("❌ ID заявки потерян. Попробуйте снова /reject.")
        await state.clear()
        return

    requests = load_requests()
    if request_id in requests and requests[request_id].get('status') == 'pending':
        requests[request_id]['status'] = 'rejected'
        requests[request_id]['reason'] = reason
        requests[request_id]['updated_at'] = datetime.now().isoformat()
        save_requests(requests)

        role_id = requests[request_id].get('role_id')
        if role_id:
            _free_role_by_id(role_id)

        user_id = requests[request_id].get('user_id')
        if user_id:
            try:
                await message.bot.send_message(
                    user_id,
                    f"❌ <b>Ваша заявка отклонена.</b>\n\n"
                    f"📌 Причина: {esc(reason)}",
                    parse_mode="HTML"
                )
            except Exception as e:
                logger.error(f"Не удалось отправить причину {user_id}: {e}")

        # 🆕 ЛОГИРОВАНИЕ
        log_activity("apply_rejected", f"Отклонена заявка #{request_id} по причине '{reason}'")

        await message.answer(f"✅ Заявка #{request_id} отклонена.\nПричина: {esc(reason)}")
    else:
        await message.answer(f"❌ Заявка #{request_id} уже обработана.")

    await state.clear()

# ======================== INLINE-ОБРАБОТЧИКИ ========================

@router.callback_query(F.data == "refresh_requests")
async def refresh_requests(callback: CallbackQuery):
    await _safe_answer(callback)
    if not is_admin(callback.from_user.id):
        await callback.message.edit_text("⛔ Доступ запрещён.")
        return

    deletion_reqs = _deletion_requests()
    pending = [(rid, req) for rid, req in get_pending_requests() if req.get('kind') != 'deletion']
    if not pending and not deletion_reqs:
        await callback.message.edit_text("📭 Нет заявок в ожидании.")
        return

    buttons = []
    for req_id, req in pending:
        safe_name = esc(req.get('full_name', 'без имени'))
        safe_role = esc(req.get('role', '?'))
        buttons.append([InlineKeyboardButton(
            text=f"{safe_name} — {safe_role}",
            callback_data=f"view_req_{req_id}"
        )])
    for rid, req in deletion_reqs:
        safe_name = esc(req.get('full_name', 'без имени'))
        buttons.append([InlineKeyboardButton(
            text=f"🗑 Удаление — {safe_name}",
            callback_data=f"delreq_view_{rid}"
        )])
    buttons.append([InlineKeyboardButton(text="🔄 Обновить", callback_data="refresh_requests")])

    try:
        await callback.message.edit_text(
            f"📝 <b>Заявки в ожидании ({len(pending) + len(deletion_reqs)})</b>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
    except TelegramBadRequest:
        pass

@router.callback_query(F.data.startswith("view_req_"))
async def view_request(callback: CallbackQuery):
    await _safe_answer(callback)
    if not is_admin(callback.from_user.id):
        await _safe_answer(callback, "⛔ Доступ запрещён.", show_alert=True)
        return

    request_id = callback.data.replace("view_req_", "")
    requests = load_requests()
    request = requests.get(request_id)

    if not request or request.get('status') != 'pending':
        await callback.message.edit_text(
            "❌ Заявка уже обработана.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_requests")]
            ])
        )
        return

    safe_name = esc(request.get('full_name', '?'))
    safe_role = esc(request.get('role', '?'))
    safe_position = esc(request.get('position_name', request.get('position', '?')))

    user_id = request.get('user_id')
    old_role = None
    try:
        old_role = get_user_role_name(user_id)
    except Exception:
        pass

    text = (
        f"📝 <b>Заявка #{request_id}</b>\n\n"
        f"👤 {safe_name}\n"
        f"🔖 @{request.get('username') or 'нет'}\n"
        f"🆔 <code>{user_id}</code>\n"
        f"📌 Роль: {safe_role}\n"
        f"🏷️ Должность: {safe_position}"
    )

    if old_role:
        text += f"\n\n⚠️ У юзера уже есть роль: <b>{esc(old_role)}</b> (будет освобождена)"

    try:
        changes = get_changes_count(user_id)
        max_changes = _get_max_role_changes()
        text += f"\n🔄 Смен роли: {changes} / {max_changes}"
    except Exception:
        pass

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✅ Одобрить", callback_data=f"approve_req_{request_id}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"reject_req_{request_id}")
        ],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_requests")]
    ])

    try:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except TelegramBadRequest:
        pass

@router.callback_query(F.data.startswith("approve_req_"))
async def approve_request_callback(callback: CallbackQuery):
    await _safe_answer(callback)
    admin_id = callback.from_user.id

    if not is_admin(admin_id):
        await _safe_answer(callback, "⛔ Доступ запрещён.", show_alert=True)
        return

    admin_rank = get_admin_rank(admin_id)
    if admin_rank > 2:
        await _safe_answer(callback, "⛔ Только админ или владелец могут одобрять заявки.", show_alert=True)
        return

    request_id = callback.data.replace("approve_req_", "")

    if request_id in _processing_requests:
        await _safe_answer(callback, "⏳ Заявка уже обрабатывается...", show_alert=True)
        return
    _processing_requests.add(request_id)

    try:
        requests = load_requests()
        request = requests.get(request_id)

        if not request or request.get('status') != 'pending':
            await callback.message.edit_text("❌ Заявка уже обработана.")
            return

        role_name = request.get('role')
        role_key = request.get('role_key')
        role_id = request.get('role_id')
        season = request.get('season')
        user_id = request.get('user_id')
        username = request.get('username', '')
        full_name = request.get('full_name', '')
        position = request.get('position', 'member')
        position_name = request.get('position_name', POSITION_NAMES.get(position, 'Участник'))

        if user_id == admin_id:
            await callback.message.edit_text("⛔ Нельзя одобрить собственную заявку.")
            return

        if not role_name or not season or not role_id:
            await callback.message.edit_text(
                f"❌ Ошибка: в заявке нет role_id. Удалите заявку и подайте заново."
            )
            logger.error(f"Заявка #{request_id} без role_id: {request}")
            return

        # Освобождаем старую роль
        old_role_key = None
        try:
            old_role_key = get_user_role_key(user_id)
        except Exception:
            pass

        if old_role_key:
            status_data = load_roles_status()
            old_role_id = None
            for rk, rv in status_data.items():
                if rk == old_role_key and isinstance(rv, dict):
                    old_role_id = rv.get('id')
                    break

            if old_role_id and old_role_id != role_id:
                _free_role_by_id(old_role_id)
                increment_changes_count(user_id)
                logger.info(f"🔄 Освобождена старая роль '{old_role_key}' у {user_id}")

        # Занимаем новую роль
        occupied = _occupy_role(role_id, user_id, username)
        if not occupied:
            await callback.message.edit_text(
                f"❌ Не удалось занять роль (ID {role_id}). Возможно, роль удалена."
            )
            return

        # Обновляем заявку
        requests[request_id]['status'] = 'approved'
        requests[request_id]['updated_at'] = datetime.now().isoformat()
        save_requests(requests)

        # Обновляем пользователя
        existing_user = get_user_by_id(user_id)
        if existing_user:
            update_user_role(user_id, role_name)
            logger.info(f"✅ {user_id} обновлён в users.json (новая роль {role_name})")
        else:
            added_to_users = add_user(user_id, username, full_name, role=role_name)
            if added_to_users:
                logger.info(f"✅ {user_id} → users.json (роль {role_name})")
            else:
                logger.warning(f"⚠️ {user_id} уже в users.json или ошибка добавления")

        # Льготный период и флаг регистрации
        set_grace_period(user_id, days=2)
        set_fully_registered(user_id, True)
        logger.info(f"⏳ Установлен льготный период (2 дня) для {user_id}")

        # Ранг
        rank = POSITION_RANK.get(position)
        if rank:
            if position == 'owner_restore':
                if user_id != OWNER_ID:
                    logger.warning(f"⚠️ Попытка восстановить права владельца не для OWNER_ID: {user_id}")
                else:
                    from utils.admin_utils import load_admins, save_admins
                    admins = load_admins()
                    found = False
                    for a in admins:
                        if a['id'] == user_id:
                            a['rank'] = 1
                            found = True
                            break
                    if not found:
                        admins.append({
                            'id': user_id,
                            'username': username,
                            'full_name': full_name,
                            'rank': 1
                        })
                    save_admins(admins)
                    logger.info(f"👑 Восстановлены права владельца для {user_id}")
            else:
                added_to_admins = add_admin(user_id, username, full_name, rank=rank)
                if added_to_admins:
                    logger.info(f"✅ {user_id} → admins.json (ранг {rank})")
                else:
                    logger.warning(f"⚠️ {user_id} уже в admins.json или ошибка")
                await _send_to_iris(callback.bot, user_id, rank, position_name)

        # Персональная ссылка (кэширование)
        invite_link = None

        if existing_user:
            cached_link = existing_user.get('invite_link')
            cached_expire = existing_user.get('invite_expire')

            if cached_link and cached_expire:
                try:
                    expire_dt = datetime.fromisoformat(cached_expire)
                    if datetime.now() < expire_dt:
                        invite_link = cached_link
                        logger.info(f"♻️ Используем кэшированную ссылку для {user_id}")
                except Exception:
                    pass

        if not invite_link:
            try:
                expire_dt = datetime.now() + timedelta(days=2)
                expire_ts = int(expire_dt.timestamp())

                # Имя ссылки не должно превышать 32 символа
                link_name = f"Для {full_name[:15]} (ID: {user_id})"

                new_link_obj = await callback.bot.create_chat_invite_link(
                    chat_id=GENERAL_CHAT_ID,
                    name=link_name,
                    member_limit=1,
                    expire_date=expire_ts
                )
                invite_link = new_link_obj.invite_link

                set_invite_link(user_id, invite_link, expire_dt.isoformat())

                logger.info(f"🔗 Создана новая ссылка для {user_id}: {invite_link} (до {expire_dt})")
            except Exception as e:
                logger.error(f"❌ Не удалось создать ссылку для {user_id}: {e}")
                invite_link = CHAT_INVITE_LINK

        # 🆕 ЛОГИРОВАНИЕ
        log_activity("apply_approved", f"Одобрена заявка #{request_id} на роль '{role_name}' для {full_name}")

        # Уведомление
        invite_text = f"\n\n🔗 <b>Ссылка на вступление в чат (действует 2 дня, 1 вход):</b>\n{invite_link}"

        if rank in [1, 2]:
            invite_text += f"\n\n👑 <b>Ссылка для администрации:</b>\n{ADMIN_LINK}"
        elif rank == 3:
            invite_text += f"\n\n🛡️ <b>Ссылка для модераторов:</b>\n{MODERATOR_LINK}"

        # 🆕 НОВОЕ УВЕДОМЛЕНИЕ С КНОПКАМИ
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📝 Заполнить профиль", callback_data="post_approve_fill")],
            [InlineKeyboardButton(text="⏭️ Пропустить", callback_data="post_approve_skip")]
        ])
        
        try:
            await callback.bot.send_message(
                user_id,
                f"🎉 <b>Твоя заявка одобрена!</b>\n\n"
                f"🎭 Роль: <b>{esc(role_name)}</b>\n"
                f"🏷️ Должность: <b>{esc(position_name)}</b>\n\n"
                f"Для получения ссылки на чат, пожалуйста, заполни профиль (дату рождения). Это займет 10 секунд.",
                parse_mode="HTML",
                reply_markup=kb,
                disable_web_page_preview=True
            )
        except Exception as e:
            logger.error(f"Уведомление {user_id}: {e}")

        try:
            await callback.message.edit_text(
                f"✅ <b>Заявка #{request_id} одобрена!</b>\n\n"
                f"👤 {esc(full_name)}\n"
                f"📌 {esc(role_name)}\n"
                f"🏷️ {esc(position_name)}"
                + (f"\n⭐ Ранг: {rank}" if rank else ""),
                parse_mode="HTML"
            )
        except TelegramBadRequest:
            pass

        logger.info(f"Админ {admin_id} одобрил заявку #{request_id}")

    finally:
        _processing_requests.discard(request_id)

@router.callback_query(F.data.startswith("reject_req_"))
async def reject_request_callback(callback: CallbackQuery):
    await _safe_answer(callback)
    admin_id = callback.from_user.id

    if not is_admin(admin_id):
        await _safe_answer(callback, "⛔ Доступ запрещён.", show_alert=True)
        return

    request_id = callback.data.replace("reject_req_", "")

    if request_id in _processing_requests:
        await _safe_answer(callback, "⏳ Заявка уже обрабатывается...", show_alert=True)
        return
    _processing_requests.add(request_id)

    try:
        requests = load_requests()
        request = requests.get(request_id)

        if not request or request.get('status') != 'pending':
            await callback.message.edit_text("❌ Заявка уже обработана.")
            return

        requests[request_id]['status'] = 'rejected'
        requests[request_id]['updated_at'] = datetime.now().isoformat()
        save_requests(requests)

        role_id = request.get('role_id')
        if role_id:
            _free_role_by_id(role_id)

        user_id = request.get('user_id')
        role_name = request.get('role', '?')
        if user_id:
            try:
                await callback.bot.send_message(
                    user_id,
                    f"❌ <b>Ваша заявка на роль '{esc(role_name)}' отклонена.</b>",
                    parse_mode="HTML"
                )
            except Exception as e:
                logger.error(f"Уведомление {user_id}: {e}")

        # 🆕 ЛОГИРОВАНИЕ
        log_activity("apply_rejected", f"Отклонена заявка #{request_id} на роль '{role_name}' от {request.get('full_name')}")

        try:
            await callback.message.edit_text(
                f"❌ <b>Заявка #{request_id} отклонена.</b>",
                parse_mode="HTML"
            )
        except TelegramBadRequest:
            pass

        logger.info(f"Админ {admin_id} отклонил заявку #{request_id}")

    finally:
        _processing_requests.discard(request_id)

@router.callback_query(F.data == "back_to_requests")
async def back_to_requests(callback: CallbackQuery):
    await _safe_answer(callback)
    if not is_admin(callback.from_user.id):
        await callback.message.edit_text("⛔ Доступ запрещён.")
        return

    pending = get_pending_requests()
    if not pending:
        await callback.message.edit_text("📭 Нет заявок.")
        return

    buttons = []
    for req_id, req in pending:
        safe_name = esc(req.get('full_name', 'без имени'))
        safe_role = esc(req.get('role', '?'))
        buttons.append([InlineKeyboardButton(
            text=f"{safe_name} — {safe_role}",
            callback_data=f"view_req_{req_id}"
        )])
    buttons.append([InlineKeyboardButton(text="🔄 Обновить", callback_data="refresh_requests")])

    try:
        await callback.message.edit_text(
            f"📝 <b>Заявки в ожидании ({len(pending)})</b>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
    except TelegramBadRequest:
        pass

# 🆕 ОБРАБОТЧИКИ ДЛЯ НОВОГО УВЕДОМЛЕНИЯ
@router.callback_query(F.data == "post_approve_skip")
async def post_approve_skip(callback: CallbackQuery):
    await _safe_answer(callback)
    user_id = callback.from_user.id
    user = get_user_by_id(user_id)
    
    if user and user.get('invite_link'):
        invite_link = user['invite_link']
        await callback.message.edit_text(
            f"✅ Ок! Ссылка на вход в чат (действует 2 дня, 1 вход):\n{invite_link}",
            parse_mode="HTML",
            disable_web_page_preview=True
        )
    else:
        await callback.message.edit_text("❌ Ошибка: ссылка не найдена. Напиши /start")

@router.callback_query(F.data == "post_approve_fill")
async def post_approve_fill(callback: CallbackQuery, state: FSMContext):
    await _safe_answer(callback)
    
    from .base_commands import SetBirthdayStates, _build_days_keyboard
    
    await state.set_state(SetBirthdayStates.choosing_day)
    await state.update_data(from_approval=True)
    
    await callback.message.edit_text(
        "🎂 <b>Установка даты рождения</b>\n\nВыберите <b>день</b>:",
        parse_mode="HTML",
        reply_markup=_build_days_keyboard()
    )