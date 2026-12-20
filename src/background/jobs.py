"""
Фоновые задачи (перенесены из main.py, 06.12.2026).

Каждая функция — ОДИН прогон без while/sleep-циклов: расписанием занимается
utils/task_queue.py. Bot приходит через ctx['bot'].
"""

import asyncio
import datetime
import html
import json
import logging
import os

from aiogram.types import FSInputFile

from config import ADMIN_GROUP_ID, GENERAL_CHAT_ID, get_flood_system_dir
from utils import parsers
from utils import status as bot_status
from utils import stats_tracker
from utils.backup_utils import create_backup
from utils.settings_utils import (
    get_setting, get_tts_mode, get_tts_voice, load_settings, save_settings,
)
from utils import cleanup_reminders as cr
from utils.time_utils import now_msk

logger = logging.getLogger(__name__)


def _bot(ctx):
    return (ctx or {}).get("bot")


def _leftdata_file() -> str:
    return os.path.join(get_flood_system_dir(GENERAL_CHAT_ID), "leftdata.json")


def _save_leftdata(user_id: int, full_name: str, role: str, reason: str = "left"):
    try:
        path = _leftdata_file()
        data = parsers.load_json(path, default={})
        if not isinstance(data, dict):
            data = {}
        data[str(user_id)] = {
            "full_name": full_name or f"ID {user_id}",
            "role": role or "",
            "left_at": now_msk().isoformat(),
            "reason": reason,
        }
        parsers.save_json(path, data)
        logger.info(f"📝 {user_id} добавлен в leftdata.json ({reason})")
    except Exception as e:
        logger.error(f"❌ Ошибка leftdata.json для {user_id}: {e}")


async def _send_birthday_messages(mode: str, bot):
    if not bot:
        return
    try:
        now = now_msk()
        from utils.user_utils import get_users_with_birthday

        users = get_users_with_birthday(now.day, now.month)
        if not users:
            return
        logger.info(f"🎂 ДР сегодня у {len(users)}: {[u['id'] for u in users]}")

        if mode == "personal":
            for u in users:
                try:
                    await bot.send_message(
                        u["id"],
                        f"🎂 <b>Поздравляю вас с вашим днём рождения, {html.escape(u['full_name'])}!</b>\n\n"
                        f"Желаем удачи!\n\n— LOeZ team",
                        parse_mode="HTML",
                    )
                except Exception as e:
                    logger.error(f"❌ ЛС {u['id']}: {e}")
            return

        lines, names_for_tts = [], []
        for u in users:
            role = u.get("role") or ""
            names_for_tts.append(u["full_name"])
            if role and role != "0":
                lines.append(f"• {html.escape(u['full_name'])} ({html.escape(role)})")
            else:
                lines.append(f"• {html.escape(u['full_name'])}")

        text = "🎂 <b>Сегодня день рождения у:</b>\n\n" + "\n".join(lines) + "\n\n🎉 Поздравляем!"
        tts_mode = get_tts_mode()

        if tts_mode in ("text", "both"):
            try:
                await bot.send_message(GENERAL_CHAT_ID, text, parse_mode="HTML")
            except Exception as e:
                logger.error(f"❌ Поздравление во флуд: {e}")

        if tts_mode in ("voice", "both"):
            try:
                from utils.tts_utils import generate_tts

                tts_names = ", ".join(names_for_tts)
                if len(tts_names) > 150:
                    tts_names = tts_names[:147] + "..."
                tts_text = (
                    f"Поздравляем с днём рождения {tts_names}! "
                    f"Желаем удачи и всего самого наилучшего от команды Лоез тим!"
                )
                audio_path = await generate_tts(
                    tts_text, voice_key=get_tts_voice(), filename="birthday_group.mp3"
                )
                await bot.send_voice(GENERAL_CHAT_ID, FSInputFile(audio_path),
                                     caption="🎙️ Голосовое поздравление!")
                logger.info("🎙️ TTS-поздравление во флуд отправлено")
            except Exception as e:
                logger.error(f"❌ TTS ошибка в ДР (группа): {e}")
    except Exception as e:
        logger.error(f"❌ Ошибка ДР ({mode}): {e}")


# ============================================================
# ЗАДАЧИ
# ============================================================

async def auto_backup(payload, ctx):
    """Раз в сутки: ZIP-бэкап владельцу в ЛС."""
    from config import OWNER_ID

    bot = _bot(ctx)
    if not (bot and OWNER_ID):
        return
    try:
        filepath = create_backup()
        await bot.send_document(
            OWNER_ID, FSInputFile(filepath),
            caption=f"📦 <b>Ежедневный авто-бэкап</b>\n📅 {now_msk().strftime('%d.%m.%Y')}",
            parse_mode="HTML",
        )
        logger.info(f"📦 Авто-бэкап отправлен: {os.path.basename(filepath)}")
    except Exception as e:
        logger.error(f"❌ Ошибка авто-бэкапа: {e}")


async def tts_cleanup(payload, ctx):
    """Раз в сутки чистит TTS-файлы старше 24 ч."""
    try:
        from utils.tts_utils import cleanup_old_tts

        cleanup_old_tts(max_age_hours=24)
        logger.info("✅ Очистка старых TTS файлов завершена")
    except Exception as e:
        logger.error(f"❌ Ошибка очистки TTS: {e}")


async def stats_collector(payload, ctx):
    if bot_status.BUGTIME_START is not None:
        stats_tracker.add_time(uptime=0, bugtime=60)
    else:
        stats_tracker.add_time(uptime=60)


async def network_monitor(payload, ctx):
    bot = _bot(ctx)
    if not bot:
        return
    try:
        await asyncio.wait_for(bot.get_me(), timeout=8.0)
        bot_status.mark_bug_end()
    except Exception:
        bot_status.mark_bug_start()


async def check_rests(payload, ctx):
    from utils.role_utils import format_role_display, load_roles_status, save_roles_status
    from utils.user_utils import load_users, set_rest_status

    bot = _bot(ctx)
    try:
        today = now_msk().date().isoformat()
        expired = [
            u.get("id") for u in load_users()
            if u.get("id") and u.get("rest") and u.get("rest_end_date") and u["rest_end_date"] <= today
        ]
        if not expired:
            return

        for uid in expired:
            set_rest_status(uid, False)
            logger.info(f"🔔 Рест снят у юзера {uid} (истекла дата)")

        status_data = load_roles_status()
        changed = False
        for role_key, role_info in status_data.items():
            if isinstance(role_info, dict):
                if role_info.get("owner_id") in expired and role_info.get("status") == "рест":
                    role_info["status"] = "занята"
                    role_info["extra"] = ""
                    changed = True
        if changed:
            save_roles_status(status_data)

        if not bot:
            return
        tts_mode, voice = get_tts_mode(), get_tts_voice()
        for uid in expired:
            try:
                role_name = "ваша роль"
                for role_key, role_info in status_data.items():
                    if isinstance(role_info, dict) and role_info.get("owner_id") == uid:
                        role_name = format_role_display(role_key)
                        break

                if tts_mode in ("text", "both"):
                    await bot.send_message(
                        uid,
                        f"🔔 <b>Ваш рест закончился!</b>\n\n"
                        f"🎭 Роль: <b>{html.escape(role_name)}</b>\nТеперь вы снова активны.",
                        parse_mode="HTML",
                    )
                if tts_mode in ("voice", "both"):
                    try:
                        from utils.tts_utils import generate_tts

                        audio_path = await generate_tts(
                            f"Привет! Твой рест закончился. Роль {role_name} снова активна. Погнали в чат!",
                            voice_key=voice, filename=f"rest_{uid}.mp3",
                        )
                        await bot.send_voice(uid, FSInputFile(audio_path),
                                             caption="🎙️ С возвращением из реста!")
                    except Exception as tts_e:
                        logger.error(f"❌ TTS ошибка для {uid}: {tts_e}")
            except Exception as e:
                logger.error(f"❌ Не удалось уведомить {uid}: {e}")
    except Exception as e:
        logger.error(f"❌ Ошибка в планировщике рестов: {e}")


async def sync_roles(payload, ctx):
    try:
        from utils.role_utils import sync_roles_from_files

        result = sync_roles_from_files()
        logger.info(f"✅ Синхронизация ролей: {result}")
    except Exception as e:
        logger.error(f"❌ Ошибка в синхронизации ролей: {e}")


async def expire_warns(payload, ctx):
    try:
        from utils.warns_utils import expire_old_warns

        removed = expire_old_warns()
        if removed > 0:
            logger.info(f"🕐 Удалено истёкших варнов: {removed}")
    except Exception as e:
        logger.error(f"❌ Ошибка в планировщике варнов: {e}")


async def norm_reminder(payload, ctx):
    bot = _bot(ctx)
    text = "🕖 <b>19:00 — время чистки!</b>\n\nЗапустите /checknorm чтобы проверить норму."
    if not bot:
        return
    if ADMIN_GROUP_ID:
        try:
            await bot.send_message(ADMIN_GROUP_ID, text, parse_mode="HTML")
            return
        except Exception as e:
            logger.error(f"❌ Не удалось отправить в группу: {e}")

    from utils.admin_utils import load_admins

    for admin in load_admins():
        if admin.get("rank") not in (1, 2):
            continue
        try:
            await bot.send_message(admin["id"], text, parse_mode="HTML")
        except Exception as e:
            logger.error(f"❌ Не удалось уведомить {admin['id']}: {e}")


async def norm_reminder_low(payload, ctx):
    bot = _bot(ctx)
    if not bot:
        return
    try:
        from utils.counters import get_message_count
        from utils.norm_utils import CATEGORY_BAN, CATEGORY_WARN, get_user_category
        from utils.settings_utils import get_messages_norm
        from utils.user_utils import load_users

        norm = get_messages_norm()
        sent = 0
        for u in load_users():
            uid = u.get("id")
            if not uid or not u.get("agreed_to_privacy") or not u.get("apply_sent") or u.get("rest"):
                continue
            try:
                cat = get_user_category(uid)
            except Exception:
                continue
            if cat not in (CATEGORY_WARN, CATEGORY_BAN):
                continue
            count = get_message_count(uid)
            try:
                await bot.send_message(
                    uid,
                    f"📊 <b>Напоминание о норме</b>\n\n"
                    f"Привет! Ты набрал <b>{count}</b> из <b>{norm}</b> сообщений за неделю.\n"
                    f"Завтра (в субботу) ты можешь получить варн или бан!\n\n"
                    f"Успей набрать норму! Каждое сообщение в чате — это шаг к цели. 💪",
                    parse_mode="HTML",
                )
                sent += 1
            except Exception as e:
                logger.error(f"❌ Не удалось отправить напоминание {uid}: {e}")
            await asyncio.sleep(0.05)
        logger.info(f"📊 Напоминание о норме отправлено {sent} юзерам")
    except Exception as e:
        logger.error(f"❌ Ошибка в norm_reminder_low: {e}")


async def norm_reset(payload, ctx):
    try:
        from handlers.checknorm_commands import _has_active_sessions
        from utils.counters import reset_all_counters, save_weekly_norm_history

        waited = 0
        while _has_active_sessions() and waited < 900:
            logger.info("⏳ Активная чистка — ждём...")
            await asyncio.sleep(60)
            waited += 60

        save_weekly_norm_history()
        reset_all_counters()
        logger.info("✅ Счётчики сброшены, история нормы сохранена (21:00 МСК)")
    except Exception as e:
        logger.error(f"❌ Ошибка в сбросе счётчиков: {e}")


async def check_kicked(payload, ctx):
    bot = _bot(ctx)
    if not bot:
        return
    try:
        from utils.admin_utils import load_admins, save_admins
        from utils.role_utils import load_roles_status, save_roles_status
        from utils.user_utils import load_users, remove_user

        users = load_users()
        if not users:
            return

        kicked = []
        now = now_msk()
        for u in users:
            uid = u.get("id")
            if not uid or not u.get("apply_sent"):
                continue
            grace_until = u.get("grace_until")
            if grace_until:
                try:
                    grace_dt = parsers and datetime.datetime.fromisoformat(grace_until)
                    if grace_dt.tzinfo is None:
                        grace_dt = grace_dt.replace(tzinfo=now.tzinfo)
                    if now < grace_dt:
                        continue
                except (ValueError, TypeError):
                    pass
            try:
                member = await bot.get_chat_member(GENERAL_CHAT_ID, uid)
                if member.status in ("left", "kicked"):
                    kicked.append((uid, u.get("full_name", ""), u.get("role", ""), member.status))
            except Exception:
                pass
            await asyncio.sleep(0.05)

        if not kicked:
            return

        for uid, full_name, role, reason in kicked:
            _save_leftdata(uid, full_name, role, reason)
            try:
                from utils.user_history import set_left

                set_left(uid, reason)
            except Exception as e:
                logger.error(f"❌ set_left для {uid}: {e}")
            remove_user(uid)

        kicked_ids = [k[0] for k in kicked]
        admins = load_admins()
        new_admins = [a for a in admins if a["id"] not in kicked_ids]
        if len(new_admins) != len(admins):
            save_admins(new_admins)

        status_data = load_roles_status()
        changed = False
        for role_key, role_info in status_data.items():
            if isinstance(role_info, dict) and role_info.get("owner_id") in kicked_ids:
                role_info["status"] = "свободна"
                role_info["owner_id"] = None
                role_info["username"] = None
                changed = True
        if changed:
            save_roles_status(status_data)
        logger.info(f"🧹 Кикнуты/ушли (после льготного периода): {kicked_ids}")
    except Exception as e:
        logger.error(f"❌ Ошибка проверки кикнутых: {e}")


async def birthday_personal(payload, ctx):
    await _send_birthday_messages("personal", _bot(ctx))


async def birthday_group(payload, ctx):
    await _send_birthday_messages("group", _bot(ctx))


async def cleanup_tick(payload, ctx):
    """🆕 12.12.2026: строго 3 напоминания за окно (start/mid/final) + «Скип»."""
    bot = _bot(ctx)
    if not bot:
        return
    try:
        # 🆕 20.12.2026: просроченные заявки на удаление (7 дней)
        try:
            from utils.privacy_utils import expire_deletion_requests
            await expire_deletion_requests(bot)
        except Exception as exp_err:
            logger.error(f"expire deletion requests: {exp_err}")

        if not get_setting("checknorm_time_window_enabled", True):
            return

        day = int(get_setting("cleanup_day", 5))
        hour = int(get_setting("cleanup_hour", 20))
        now = now_msk()

        settings = load_settings()
        state = cr.get_state(settings)

        if not cr.is_in_window(now, day, hour):
            if state.get("window_start") is not None:
                cr.apply_reset(settings)
                save_settings(settings)
                logger.debug("cleanup reminder: reset (вне окна)")
            return

        window_start = cr.window_start_for(now, hour).isoformat()
        if state.get("window_start") != window_start:
            state = cr.start_window(settings, hour, now)
            save_settings(settings)
            logger.info(f"🧹 cleanup reminder: new window {window_start}")

        if state.get("skipped"):
            logger.debug("cleanup reminder: skipped")
            return

        elapsed = cr.elapsed_minutes(now, hour)
        stage = cr.stage_for(elapsed)
        if stage is None:
            return

        flags = {
            "start": "notified_start",
            "mid": "notified_mid",
            "final": "notified_final",
        }
        flag = flags[stage]
        if state.get(flag):
            return

        sent = await _send_cleanup_stage(bot, stage, hour)
        if sent <= 0:
            logger.warning(f"⚠️ cleanup reminder stage={stage}: не отправлено")
            return

        state[flag] = True
        settings[cr.REMINDER_KEY] = state
        save_settings(settings)
        logger.info(
            f"🧹 cleanup reminder stage={stage} sent "
            f"(window={window_start}, elapsed={elapsed}m, targets={sent})"
        )
    except Exception as e:
        logger.exception(f"❌ Ошибка cleanup_tick: {e}")


def _cleanup_targets():
    """Куда шлём: админ-группа, иначе ЛС админам rank 1-2."""
    if ADMIN_GROUP_ID:
        return [(ADMIN_GROUP_ID, True)]
    try:
        from utils.admin_utils import load_admins
        return [(int(a['id']), False) for a in load_admins() if a.get('rank') in (1, 2)]
    except Exception:
        return []


def _cleanup_text(stage: str, hour: int) -> str:
    if stage == "start":
        return (
            f"🧹 <b>Началось окно чистки ({hour:02d}:00–{(hour + 1) % 24:02d}:00 МСК)!</b>\n\n"
            "Запустите /checknorm."
        )
    if stage == "mid":
        return (
            "⏳ <b>Середина чистки</b>\n\n"
            "Половина окна прошла. Успейте запустить /checknorm."
        )
    return (
        "⏰ <b>Осталось 15 минут до конца чистки!</b>\n\n"
        "Последний шанс запустить /checknorm."
    )


async def _send_cleanup_stage(bot, stage: str, hour: int) -> int:
    text = _cleanup_text(stage, hour)
    sent = 0
    for target, is_group in _cleanup_targets():
        keyboard = None
        if stage == "mid":
            from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
            keyboard = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="⏭ Скип", callback_data=f"cleanup_skip_{target}")
            ]])
        try:
            await bot.send_message(target, text, parse_mode="HTML", reply_markup=keyboard)
            sent += 1
        except Exception as e:
            logger.error(f"❌ cleanup reminder {stage}: {target}: {e}")
    return sent
