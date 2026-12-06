import os
import json
import re
import asyncio
import logging
from utils.time_utils import parse_msk, now_msk, days_ago_msk
import datetime
import html
from aiogram import Router, types
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import Command
from aiogram.types import ChatMemberUpdated

from config import GENERAL_CHAT_ID, DATA_DIR
from utils.admin_utils import is_owner, is_admin, get_admin_rank
from utils.user_utils import (
    get_user_by_id, get_notify_norm, load_users,
)
from utils.counters import (
    increment_message_count, get_message_count as get_stored_count,
    set_joined_at, get_joined_at, is_new_user,
    update_last_message_at, mark_norm_notified, is_norm_notified,
    increment_daily_count, # 🆕 Импортируем функцию дней
)
from utils.warns_utils import add_warn
from utils.settings_utils import get_messages_norm, get_setting
from utils.text_utils import esc
from utils import parsers
from utils.time_utils import now_msk

logger = logging.getLogger(__name__)
router = Router()

message_counter = {}
_notified_norm_users = set()
_last_profile_warn_sent = {}
_privacy_warn_sent = {}

ALIASES_FILE = os.path.join(DATA_DIR, 'users', 'aliases.json')


def _load_aliases() -> dict:
    if not os.path.exists(ALIASES_FILE):
        return {}
    try:
        with open(ALIASES_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_aliases(data: dict):
    try:
        os.makedirs(os.path.dirname(ALIASES_FILE), exist_ok=True)
        with open(ALIASES_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"❌ Ошибка сохранения aliases.json: {e}")


def _update_aliases(user_id: int, username: str, full_name: str):
    aliases = _load_aliases()
    uid_str = str(user_id)

    if uid_str not in aliases:
        aliases[uid_str] = {'usernames': [], 'full_names': []}

    user_aliases = aliases[uid_str]

    if username and username not in user_aliases['usernames']:
        if user_aliases['usernames']:
            logger.info(f"🏷️ Юзер {user_id} сменил юзернейм: добавлен старый @{user_aliases['usernames'][-1]}")
        user_aliases['usernames'].append(username)

    if full_name and full_name not in user_aliases['full_names']:
        if user_aliases['full_names']:
            logger.info(f"📝 Юзер {user_id} сменил имя: добавлено старое '{user_aliases['full_names'][-1]}'")
        user_aliases['full_names'].append(full_name)

    _save_aliases(aliases)


WARN_PATTERN = re.compile(
    r'^(варн|бан)\s+@?(\S+)'
    r'(?:\s+(\d+)\s*'
    r'(минут[аы]?|мин|м|час[аов]*|ч|день|дня|дней|д|недел[яиь]*|нед|н|месяц[аев]*|мес|год[ау]?|лет|г)'
    r')?'
    r'(?:\s+(.+))?$',
    re.IGNORECASE
)

_UNIT_TO_MINUTES = {
    'мин': 1, 'минута': 1, 'минуты': 1, 'минут': 1, 'м': 1,
    'ч': 60, 'час': 60, 'часа': 60, 'часов': 60,
    'д': 1440, 'день': 1440, 'дня': 1440, 'дней': 1440,
    'н': 10080, 'нед': 10080, 'неделя': 10080, 'недели': 10080, 'недель': 10080,
    'мес': 43200, 'месяц': 43200, 'месяца': 43200, 'месяцев': 43200,
    'г': 525600, 'год': 525600, 'года': 525600, 'лет': 525600,
}

DEFAULT_WARN_MINUTES = 7 * 24 * 60


def get_message_count(user_id: int) -> int:
    return message_counter.get(user_id, 0)


def set_message_count(user_id: int, count: int):
    message_counter[user_id] = count


def check_user_registration(user_id: int) -> bool:
    try:
        user = get_user_by_id(user_id)
        if user:
            logger.info(f"✅ Пользователь {user_id} найден в users.json")
            return True
        logger.info(f"❌ Пользователь {user_id} НЕ найден в users.json")
        return False
    except Exception as e:
        logger.error(f"Ошибка при проверке пользователя {user_id}: {e}")
        return False


def _is_user_in_rest(user_id: int) -> bool:
    try:
        from utils.role_utils import load_roles_status
        data = load_roles_status()
        for role_key, info in data.items():
            if isinstance(info, dict) and info.get('owner_id') == user_id:
                return info.get('status') == 'рест'
        return False
    except Exception:
        return False


def _parse_duration_to_minutes(num_str: str, unit: str) -> int:
    try:
        num = int(num_str)
    except (ValueError, TypeError):
        return DEFAULT_WARN_MINUTES

    unit_lower = (unit or '').lower().strip()
    multiplier = _UNIT_TO_MINUTES.get(unit_lower, 1440)
    return num * multiplier


async def _try_parse_warn_command(message: types.Message) -> bool:
    text = (message.text or '').strip()
    if not text:
        return False
    if message.chat.id != GENERAL_CHAT_ID:
        return False
    user_id = message.from_user.id if message.from_user else None
    if not user_id:
        return False
    if not is_admin(user_id):
        return False

    match = WARN_PATTERN.match(text)
    if not match:
        return False

    action = match.group(1).lower()
    target_str = match.group(2).lstrip('@')
    duration_num = match.group(3)
    duration_unit = match.group(4)
    reason = (match.group(5) or '').strip()

    target_id = None
    if target_str.isdigit():
        target_id = int(target_str)
    else:
        try:
            for u in load_users():
                if u.get('username') and u['username'].lower() == target_str.lower():
                    target_id = u['id']
                    break
        except Exception:
            pass

    if not target_id:
        return False

    if not get_user_by_id(target_id):
        logger.warning(f"⚠️ Варн/бан для {target_id}, но его нет в users.json")
        return False

    if action == 'бан':
        logger.info(f"🚫 Пойман БАН @{target_str} (ID {target_id}) от {user_id}. Причина: {reason}")
        # 🆕 З3: −50 рейтинга. Выход/кик юзера сюда НЕ попадает — только ручной бан.
        try:
            from utils import economy
            economy.penalize_ban(target_id)
        except Exception as eco_err:
            logger.error(f"❌ economy(ban): {eco_err}")
        return True

    if action == 'варн':
        if duration_num and duration_unit:
            minutes = _parse_duration_to_minutes(duration_num, duration_unit)
        else:
            minutes = DEFAULT_WARN_MINUTES

        add_warn(target_id, minutes=minutes, issued_by=user_id,
                 reason=reason or "Нарушение")

        # 🆕 З3: штраф рейтинга за варн (монеты не трогаем)
        try:
            from utils import economy
            economy.penalize_warn(target_id)
        except Exception as eco_err:
            logger.error(f"❌ economy(warn): {eco_err}")
        logger.info(f"⚠️ ВАРН @{target_str} (ID {target_id}) на {minutes} мин от {user_id}. Причина: {reason}")
        return True

    return False


async def _maybe_notify_norm(bot, user_id: int):
    try:
        global_enabled = get_setting('norm_auto_message_enabled', True)
        if not global_enabled:
            return
        if not get_notify_norm(user_id):
            return
        if user_id in _notified_norm_users:
            return
        if is_norm_notified(user_id):
            _notified_norm_users.add(user_id)
            return
        norm = get_messages_norm()
        count = get_stored_count(user_id)
        if count < norm:
            return

        _notified_norm_users.add(user_id)
        mark_norm_notified(user_id)

        # 🆕 З3: награда за норму
        try:
            from utils import economy
            economy.award_norm(user_id)
        except Exception as eco_err:
            logger.error(f"❌ economy(norm): {eco_err}")

        try:
            await bot.send_message(
                user_id,
                "🎉 <b>Поздравляю! Ты набрал норму за эту неделю!</b>",
                parse_mode="HTML"
            )
            logger.info(f"📩 Уведомление о норме отправлено {user_id} ({count}/{norm})")
        except Exception as send_error:
            logger.error(f"❌ Не удалось отправить уведомление {user_id}: {send_error}")
    except Exception as e:
        logger.error(f"❌ Ошибка уведомления о норме для {user_id}: {e}")


async def _remind_privacy_policy(message: types.Message, user_id: int):
    """Раз в 12 часов напоминает юзеру, что он не согласился с ПК."""
    now = now_msk()
    last_sent = _privacy_warn_sent.get(user_id)

    if last_sent and (now - last_sent).total_seconds() < 12 * 3600:
        return

    try:
        bot_info = await message.bot.get_me()
        deep_link = f"https://t.me/{bot_info.username}?start=start"

        keyboard = types.InlineKeyboardMarkup(inline_keyboard=[
            [types.InlineKeyboardButton(text="✅ Согласиться с правилами", url=deep_link)]
        ])

        await message.reply(
            "⚠️ <b>Вы находитесь под модерацией.</b>\n\n"
            "Чтобы открыть полный функционал, пожалуйста, согласитесь с политикой конфиденциальности "
            "и завершите регистрацию, нажав на кнопку ниже.",
            parse_mode="HTML",
            reply_markup=keyboard,
            disable_notification=True
        )
        _privacy_warn_sent[user_id] = now
        logger.info(f"📨 Напоминание о ПК отправлено {user_id}")
    except Exception as e:
        logger.error(f"Ошибка отправки напоминания о ПК: {e}")


async def _check_profile_completeness(message: types.Message, user_id: int):
    if not get_setting('require_profile_completeness', True):
        return
    try:
        user = get_user_by_id(user_id)
        if not user:
            return

        if not user.get('agreed_to_privacy', False):
            return

        missing = []
        if not user.get('birthday'):
            missing.append('дата рождения (/setbirthday)')
        if not user.get('role') or str(user.get('role')) == '0':
            missing.append('роль (подать заявку через /apply)')

        if not missing:
            return

        is_new = not user.get('role') or str(user.get('role')) == '0'
        cooldown_hours = 1 if is_new else 12

        now = now_msk()
        last_sent = _last_profile_warn_sent.get(user_id)
        if last_sent and (now - last_sent).total_seconds() < cooldown_hours * 3600:
            return

        bot_info = await message.bot.get_me()
        deep_link = f"https://t.me/{bot_info.username}?start=fill_profile"

        keyboard = types.InlineKeyboardMarkup(inline_keyboard=[
            [types.InlineKeyboardButton(text="📝 Заполнить профиль", url=deep_link)]
        ])

        await message.reply(
            f"⚠️ <b>{esc(message.from_user.full_name)}</b>, у нас недостаточно информации о вас!\n"
            f"Пожалуйста, заполните:\n<b>{'\n'.join(f'• {m}' for m in missing)}</b>\n\n"
            f"<i>(Это сообщение появляется раз в {cooldown_hours} ч. и только если профиль не заполнен)</i>",
            parse_mode="HTML",
            reply_markup=keyboard
        )
        _last_profile_warn_sent[user_id] = now
        logger.info(f"⚠️ Профиль {user_id} неполный. Отправлено предупреждение.")
    except Exception as e:
        logger.error(f"❌ Ошибка проверки профиля {user_id}: {e}")


@router.message()
async def handle_message(message: types.Message):
    if not message.from_user or message.from_user.is_bot:
        return

    if message.text and message.text.startswith('/'):
        # ⚠️ НЕ `return`: это остановит propagation, и роутеры ПОСЛЕ chat_member
        # (петиции и любые будущие) не увидят команду. SkipHandler передаёт дальше.
        raise SkipHandler()

    if message.chat.type in ['group', 'supergroup']:
        if message.chat.id != GENERAL_CHAT_ID:
            return
    else:
        return

    user_id = message.from_user.id

    try:
        if await _try_parse_warn_command(message):
            return
    except Exception as e:
        logger.error(f"❌ Ошибка парсера варнов: {e}")

    user = get_user_by_id(user_id)

    if user and not user.get('agreed_to_privacy', False):
        await _remind_privacy_policy(message, user_id)
        return
    if user:
        await _check_profile_completeness(message, user_id)
        _update_aliases(user_id, message.from_user.username or '', message.from_user.full_name or '')

        if not get_joined_at(user_id):
            set_joined_at(user_id)
            logger.info(f"📅 Установлен joined_at для {user_id}")

        # Считаем сообщения всем, кто зареган
        increment_message_count(user_id)
        increment_daily_count(user_id) # 🆕 СЧИТАЕМ ПО ДНЯМ

        # 🆕 З3: экономика за сообщение + бонусы периода (не ломает обработку)
        try:
            from utils import economy
            economy.award_message(user_id)
            economy.apply_period_bonuses(user_id)
        except Exception as eco_err:
            logger.error(f"❌ economy(message): {eco_err}")

        # 🆕 З3: бэкфилл joined_at для старых юзеров (активность >= 2 дней назад)
        try:
            from utils.counters import get_joined_at as _get_joined, set_joined_at as _set_joined
            from utils.counters import daily_counts_file as _daily_file
            if not _get_joined(user_id):
                daily = parsers.load_json(_daily_file(), default={})
                today = now_msk().date()
                old_enough = False
                if isinstance(daily, dict):
                    for day_key, day_data in daily.items():
                        if not isinstance(day_data, dict) or str(user_id) not in day_data:
                            continue
                        try:
                            day = datetime.date.fromisoformat(day_key)
                        except (ValueError, TypeError):
                            continue
                        if (today - day).days >= 2:
                            old_enough = True
                            break
                if old_enough:
                    _set_joined(user_id, (now_msk() - datetime.timedelta(days=14)).isoformat())
                    logger.info(f"📅 joined_at бэкфилл: {user_id} = now-14d")
        except Exception as join_err:
            logger.error(f"❌ joined_at бэкфилл: {join_err}")

        await _maybe_notify_norm(message.bot, user_id)

        # 🆕 З4: AI-модерация — ТОЛЬКО во флуде (GENERAL), ЛС не трогаем
        if message.chat.id == GENERAL_CHAT_ID:
            try:
                from utils.ai_moderation import is_enabled as ai_enabled, moderate_message
                if ai_enabled():
                    asyncio.create_task(moderate_message(message.bot, message))
            except Exception as ai_err:
                logger.error(f"❌ AI-модерация: {ai_err}")

        if user_id in message_counter:
            message_counter[user_id] = 0
        return

    count = get_message_count(user_id) + 1
    set_message_count(user_id, count)

    if count % 5 == 0:
        try:
            await message.reply(
                "👤 Я не вижу вас в системе, вы не зарегистрированы или ваши данные не обновлены!\n\n"
                "📌 Пожалуйста, обновите свои данные через бота и команду /update:\n"
                "👉 @REG_sf_BOT\n\n"
                "Или зарегистрируйтесь через команду /apply в личных сообщениях с ботом.",
                disable_notification=True
            )
            logger.info(f"📨 Напоминание отправлено {user_id} (#{count})")
        except Exception as e:
            logger.error(f"Ошибка отправки напоминания: {e}")


@router.chat_member()
async def on_user_join(update: ChatMemberUpdated):
    if update.chat.id != GENERAL_CHAT_ID:
        return

    if update.new_chat_member.status not in ['member', 'administrator', 'creator']:
        return
    if update.old_chat_member.status in ['member', 'administrator', 'creator']:
        return

    user = update.new_chat_member.user
    user_id = user.id

    try:
        from utils.user_history import set_last_message_at
        set_last_message_at(user_id)
    except Exception as e:
        logger.error(f"❌ Не удалось обновить last_message_at: {e}")

    if not check_user_registration(user_id):
        try:
            bot_info = await update.bot.get_me()

            await update.bot.send_message(
                chat_id=update.chat.id,
                text=f"👋 Привет, {esc(user.first_name)}!\n\n"
                     f"❗ Для полного доступа зарегистрируйтесь:\n"
                     f"1. Напишите @{bot_info.username} в личку\n"
                     f"2. Используйте команду /start и согласитесь с правилами.",
                disable_notification=True
            )
            logger.info(f"📨 Приветствие отправлено {user_id}")
        except Exception as e:
            logger.error(f"Ошибка приветствия: {e}")


@router.message(Command("reset_counter"))
async def reset_counter_command(message: types.Message):
    if not is_owner(message.from_user.id):
        await message.reply("⛔ У вас нет прав для использования этой команды.")
        return

    parts = message.text.split()
    try:
        user_id = int(parts[1]) if len(parts) > 1 else message.from_user.id
    except ValueError:
        await message.reply("❌ Неверный формат ID.")
        return

    if user_id in message_counter:
        message_counter[user_id] = 0
        await message.reply(f"✅ Счётчик для {user_id} сброшен.")
    else:
        await message.reply(f"⚠️ Пользователь {user_id} не найден в счётчике.")


__all__ = ['router']