import os
import sys
import logging
import platform
import datetime
import json
import asyncio
import time
import psutil
import html
import subprocess # 🆕 Для перезапуска API
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, FSInputFile
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.exceptions import TelegramBadRequest
from config import (
    BOT_TOKEN, GENERAL_CHAT_ID, ADMIN_GROUP_ID, DATA_DIR,
    ROLES_STATUS_FILE, SYSTEM_SETTINGS_FILE, BASE_DIR, # Добавил BASE_DIR
    CHAT_INVITE_LINK, ADMIN_LINK, MODERATOR_LINK
)
from utils.admin_utils import is_owner
from utils import status as bot_status
from utils import stats_tracker
from utils.backup_utils import create_backup
from utils.text_utils import esc

logger = logging.getLogger(__name__)
router = Router()

START_TIME = datetime.datetime.now()
LAST_RUN_FILE = os.path.join(DATA_DIR, 'system', 'last_run.json')
RESTART_FLAG_FILE = os.path.join(DATA_DIR, 'system', 'restart_notify.json')

class StatsStates(StatesGroup):
    waiting_for_days = State()

async def _safe_answer(callback: CallbackQuery, text: str = None, show_alert: bool = False):
    try:
        await callback.answer(text=text, show_alert=show_alert)
    except TelegramBadRequest as e:
        if "query is too old" not in str(e):
            logger.warning(f"Ошибка callback.answer: {e}")
    except Exception as e:
        logger.warning(f"Неизвестная ошибка callback.answer: {e}")

def _get_downtime_str() -> str:
    if not os.path.exists(LAST_RUN_FILE):
        return "нет данных"
    try:
        with open(LAST_RUN_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
            last_time = datetime.datetime.fromisoformat(data['last_run'])
            delta = START_TIME - last_time
            if delta.total_seconds() < 0:
                return "только что"
            
            total_seconds = int(delta.total_seconds())
            hours, remainder = divmod(total_seconds, 3600)
            minutes, seconds = divmod(remainder, 60)
            
            if hours >= 24:
                days = hours // 24
                base_str = f"{days} д. {hours % 24} ч. {minutes} мин."
            else:
                base_str = f"{hours} ч. {minutes} мин."
            
            if total_seconds >= 86400:
                return f"{base_str} ⚠️ (данные за этот период могли быть потеряны)"
            
            return base_str
    except Exception:
        return "ошибка"

def _update_last_run():
    try:
        os.makedirs(os.path.dirname(LAST_RUN_FILE), exist_ok=True)
        with open(LAST_RUN_FILE, 'w', encoding='utf-8') as f:
            json.dump({'last_run': datetime.datetime.now().isoformat()}, f)
    except Exception as e:
        logger.error(f"Ошибка обновления last_run.json: {e}")

def _get_uptime_str() -> str:
    delta = datetime.datetime.now() - START_TIME
    hours, remainder = divmod(int(delta.total_seconds()), 3600)
    minutes, seconds = divmod(remainder, 60)
    days = hours // 24
    if days > 0:
        return f"{days} д. {hours % 24} ч. {minutes} мин."
    return f"{hours} ч. {minutes} мин."

def _get_last_error() -> str:
    path = os.path.join(DATA_DIR, 'logs', 'errors.txt')
    if not os.path.exists(path):
        return "Файл errors.txt не найден"
    try:
        with open(path, 'r', encoding='utf-8') as f:
            lines = f.readlines()
            if not lines:
                return "Ошибок нет"
            for line in reversed(lines):
                if "Ошибка" in line or "Error" in line:
                    return line.strip()[:80] + "..."
            return lines[-1].strip()[:80] + "..."
    except Exception as e:
        return f"Ошибка чтения: {e}"

def _check_tasks() -> str:
    expected_tasks = [
        "check_rests_loop", "sync_roles_loop", "expire_warns_loop", 
        "norm_reminder_loop", "norm_reset_loop", "check_kicked_loop",
        "birthday_personal_loop", "birthday_group_loop", "network_monitor_loop",
        "stats_collector_loop", "auto_backup_loop"
    ]
    running = []
    for task in asyncio.all_tasks():
        if task.get_name() in expected_tasks:
            running.append(task.get_name())
            
    if len(running) == len(expected_tasks):
        return f"✅ Все живы ({len(running)}/{len(expected_tasks)})"
    else:
        missing = set(expected_tasks) - set(running)
        return f"⚠️ Упали: {', '.join(missing)}"

def _check_integrity(users: list, roles: dict) -> str:
    issues = []
    for r_name, r_info in roles.items():
        if isinstance(r_info, dict):
            owner_id = r_info.get('owner_id')
            if owner_id and not any(u['id'] == owner_id for u in users):
                issues.append(f"Юзер {owner_id} держит '{r_name}', но удалён из базы.")
    if not issues:
        return "✅ Связи в порядке"
    return "⚠️ " + " | ".join(issues[:3]) + (" (и др.)" if len(issues) > 3 else "")

def _check_duplicates() -> str:
    from utils.user_utils import load_users
    users = load_users()
    seen = set()
    duplicates = []
    for u in users:
        uid = u.get('id')
        if uid in seen:
            duplicates.append(uid)
        else:
            seen.add(uid)
    
    if not duplicates:
        return "✅ Нет дубликатов"
    
    dup_str = ", ".join(map(str, duplicates[:5]))
    if len(duplicates) > 5:
        dup_str += f" и ещё {len(duplicates) - 5}"
    return f"⚠️ Найдены дубли: {dup_str}"

def _get_system_load() -> str:
    try:
        process = psutil.Process(os.getpid())
        mem = process.memory_info().rss / 1024 / 1024
        cpu = process.cpu_percent(interval=None)
        return f"RAM: {mem:.1f} MB | CPU: {cpu}%"
    except Exception:
        return "psutil не установлен"

def _build_stats_graph(days: int) -> str:
    data = stats_tracker.get_stats(days)
    
    total_uptime = sum(d[1].get("uptime", 0) for d in data)
    total_bugtime = sum(d[1].get("bugtime", 0) for d in data)
    total_downtime = sum(d[1].get("downtime", 0) for d in data)
    
    up_h = total_uptime / 3600
    bug_h = total_bugtime / 3600
    down_h = total_downtime / 3600
    
    total_h = up_h + bug_h + down_h
    
    plt.style.use('default')
    fig, ax = plt.subplots(figsize=(8, 7))
    
    if total_h == 0:
        ax.pie([1], colors=['#16a34a'], labels=['Uptime\n(0 ч.)'], startangle=90, textprops={'fontsize': 12, 'weight': 'bold'})
    elif down_h == 0 and bug_h == 0:
        ax.pie([1], colors=['#16a34a'], labels=[f'Uptime\n100%\n({up_h:.1f} ч.)'], startangle=90, textprops={'fontsize': 12, 'weight': 'bold'})
    else:
        sizes = []
        colors = []
        labels = []
        
        if up_h > 0:
            sizes.append(up_h)
            colors.append('#16a34a')
            labels.append(f'Uptime\n{(up_h/total_h)*100:.1f}%\n({up_h:.1f} ч.)')
        if bug_h > 0:
            sizes.append(bug_h)
            colors.append('#eab308')
            labels.append(f'Bugtime\n{(bug_h/total_h)*100:.1f}%\n({bug_h:.1f} ч.)')
        if down_h > 0:
            sizes.append(down_h)
            colors.append('#dc2626')
            labels.append(f'Downtime\n{(down_h/total_h)*100:.1f}%\n({down_h:.1f} ч.)')
            
        ax.pie(sizes, colors=colors, labels=labels, autopct='', startangle=90, textprops={'fontsize': 11, 'weight': 'bold'})
    
    ax.axis('equal')
    
    active_h = up_h + bug_h
    plt.figtext(0.5, 0.05, 
                f"Всего активно: {active_h:.1f} ч.  |  Всего на мониторинге: {days} дн.", 
                ha="center", fontsize=12, fontweight='bold', 
                bbox={"facecolor":"#f1f5f9", "alpha":0.9, "pad":6, "edgecolor":"#cbd5e1"})
    
    plt.title(f"Статистика работы бота за {days} дн.", fontsize=15, pad=20, fontweight='bold')
    
    filepath = os.path.join(DATA_DIR, f"temp_stats_{days}.png")
    plt.savefig(filepath, bbox_inches='tight')
    plt.close()
    return filepath

# 🆕 ФУНКЦИЯ ПЕРЕЗАПУСКА WEBAPP API
def _restart_webapp_process() -> bool:
    """Убивает старый процесс webapp_api.py и запускает новый."""
    killed = False
    # 1. Ищем и убиваем старый процесс
    for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
        try:
            cmdline = proc.info['cmdline']
            if cmdline and any('webapp_api.py' in str(arg) for arg in cmdline):
                if proc.pid != os.getpid(): # Защита от случайного суицида
                    proc.terminate()
                    proc.wait(timeout=3)
                    killed = True
                    logger.info(f"🌐 Завершен процесс webapp_api.py (PID: {proc.pid})")
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            pass

    # 2. Запускаем новый процесс в фоне (в новом окне на Windows)
    try:
        api_path = os.path.join(BASE_DIR, 'webapp_api.py')
        subprocess.Popen(
            [sys.executable, api_path],
            cwd=BASE_DIR,
            creationflags=subprocess.CREATE_NEW_CONSOLE if os.name == 'nt' else 0
        )
        logger.info("🌐 Запущен новый процесс webapp_api.py")
        return True
    except Exception as e:
        logger.error(f"❌ Ошибка запуска webapp_api.py: {e}")
        return False

def _build_diag_report(user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    now_str = datetime.datetime.now().strftime("%H:%M:%S")
    
    report = f"📋 <b>Диагностика системы</b>\n"
    report += f"🕒 <i>Обновлено: {now_str}</i>\n\n"
    
    report += f"💻 ОС: <code>{platform.system()} {platform.release()}</code> | 🐍 Python: <code>{platform.python_version()}</code>\n"
    report += f"⏱️ Uptime: <b>{_get_uptime_str()}</b> | ⏸️ Downtime: <b>{_get_downtime_str()}</b>\n"
    report += f"🐛 Bugtime: <b>{bot_status.get_bugtime_str()}</b>\n"
    report += f"⚙️ Нагрузка: {_get_system_load()}\n\n"

    from utils.user_utils import load_users
    from utils.role_utils import load_roles_status
    from utils.requests_utils import get_pending_count
    
    users = load_users()
    roles = load_roles_status()
    pending = get_pending_count()
    taken_roles = sum(1 for r in roles.values() if isinstance(r, dict) and r.get('status') == 'занята')
    
    report += f"👥 <b>Данные:</b> Юзеров: {len(users)} | Занято ролей: {taken_roles} | Заявок: {pending}\n"
    report += f"🔗 <b>Целостность:</b> {_check_integrity(users, roles)}\n"
    report += f"🔍 <b>Дубликаты в users.json:</b> {_check_duplicates()}\n"
    report += f"🆔 <b>Last Update ID:</b> <code>{bot_status.get_last_update_id()}</code>\n\n"
    
    report += f"⚙️ <b>Фоновые циклы:</b> {_check_tasks()}\n"
    report += f"🔥 <b>Последняя ошибка:</b> <code>{_get_last_error()}</code>\n\n"

    try:
        from config import USE_PROXY
        from proxy_manager import proxy_manager
        if USE_PROXY:
            current = proxy_manager.get_current_proxy()
            pings = proxy_manager.get_proxy_pings()
            ping_val = pings.get(current, 0) if current else 0
            bad_count = len(proxy_manager.bad_proxies_until)
            report += f"🌐 <b>Прокси:</b> {current or 'не выбран'} ({ping_val:.3f}с) | В блэклисте: {bad_count}\n"
        else:
            report += f"🌐 <b>Прокси:</b> ❌ Отключён (работает каскад)\n"
    except Exception as e:
        report += f"🌐 <b>Прокси:</b> ⚠️ Ошибка: {e}\n"

    from utils.counters import _counters_cache
    cache_size = len(_counters_cache) if _counters_cache else 0
    report += f"🧠 <b>Кэш счётчиков:</b> {cache_size} записей\n"

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Подробнее о Downtime", callback_data="diag_stats_menu")],
        [InlineKeyboardButton(text="🔄 Перезапустить бота", callback_data="diag_restart")],
        [InlineKeyboardButton(text="🌐 Перезапустить WebApp API", callback_data="diag_restart_api")], # 🆕 Кнопка
        [InlineKeyboardButton(text="🛑 Экстренное отключение", callback_data="diag_shutdown")],
        [InlineKeyboardButton(text="💾 Сохранить всё в JSON", callback_data="diag_save_all")],
        [InlineKeyboardButton(text="📦 Сделать БЭКАП (ZIP)", callback_data="diag_backup")],
        [InlineKeyboardButton(text="🧹 Очистить кэш", callback_data="diag_clear_cache")],
        [InlineKeyboardButton(text="🛠️ Починить связи", callback_data="diag_fix_integrity")],
        [InlineKeyboardButton(text="🔍 Self-Check", callback_data="diag_selfcheck")],
        [InlineKeyboardButton(text="🔄 Обновить отчёт", callback_data="diag_refresh")]
    ])
    return report, keyboard

@router.message(Command('diag', 'диагностика', 'диаг'))
async def cmd_diag(message: Message):
    if not is_owner(message.from_user.id):
        await message.answer("⛔ Доступ запрещён. Только для владельца.")
        return

    text, keyboard = _build_diag_report(message.from_user.id)
    await message.answer(text, parse_mode="HTML", reply_markup=keyboard)

# ======================== 🎤 TTS ТЕСТ ========================

@router.message(Command('test_tts'))
async def cmd_test_tts(message: Message):
    """Тестовая команда для проверки синтеза речи ElevenLabs."""
    if not is_owner(message.from_user.id):
        await message.answer("⛔ Доступ запрещён. Только для владельца.")
        return
    
    parts = message.text.split()
    voice_key = parts[1].lower() if len(parts) > 1 else 'adam'
    
    from utils.tts_utils import VOICES, generate_tts
    
    if voice_key not in VOICES:
        voices_list = ", ".join([f"`{k}`" for k in VOICES.keys()])
        await message.answer(
            f"❌ Неверный голос.\n\n"
            f"Доступные варианты:\n{voices_list}\n\n"
            f"💡 Пример: `/test_tts adam` или `/test_tts bella`", 
            parse_mode="Markdown"
        )
        return
    
    test_text = f"Привет! Это тестовое голосовое сообщение. Ты слушаешь голос {voice_key}. Если звучит чётко и как живой человек — значит мы победили!"
    
    msg = await message.answer(f"🎤 Генерирую голосовое сообщение (голос: {voice_key})...")
    
    try:
        filepath = await generate_tts(test_text, voice_key, f'test_tts_{voice_key}.mp3')
        
        voice_file = FSInputFile(filepath)
        await message.answer_voice(
            voice_file,
            caption=f"🎤 <b>TTS Тест</b>\nГолос: <code>{voice_key}</code>",
            parse_mode="HTML"
        )
        await msg.delete()
        
    except Exception as e:
        logger.error(f"❌ Ошибка TTS: {e}")
        await msg.edit_text(f"❌ Ошибка генерации голоса: {e}\n\nПроверь:\n1. Правильно ли указан ELEVENLABS_API_KEY\n2. Работает ли прокси")

@router.message(Command('ping', 'пинг'))
async def cmd_ping(message: Message):
    if not is_owner(message.from_user.id):
        return
    start = time.time()
    msg = await message.answer("⏳ Пингую Telegram...")
    end = time.time()
    latency = int((end - start) * 1000)
    await msg.edit_text(f"🏓 <b>Pong!</b>\nЗадержка API: <b>{latency} мс</b>", parse_mode="HTML")

@router.message(Command('logs', 'логи'))
async def cmd_logs(message: Message):
    if not is_owner(message.from_user.id):
        return
    path = os.path.join(DATA_DIR, 'logs', 'errors.txt')
    if not os.path.exists(path):
        await message.answer("📭 Файл ошибок пуст или не найден.")
        return
    try:
        with open(path, 'r', encoding='utf-8') as f:
            lines = f.readlines()
        last_lines = lines[-50:]
        if not last_lines:
            await message.answer("📭 Ошибок нет.")
            return
            
        escaped_text = esc("".join(last_lines))
        
        text = "🔥 <b>Последние 50 строк ошибок:</b>\n\n<pre>"
        text += escaped_text
        text += "</pre>"
        
        if len(text) > 4096:
            await message.answer("⚠️ Слишком много текста. Отправляю файлом.")
            await message.answer_document(FSInputFile(path))
        else:
            await message.answer(text, parse_mode="HTML")
    except Exception as e:
        await message.answer(f"❌ Ошибка чтения логов: {e}")

@router.message(Command('warns', 'варны'))
async def cmd_warns(message: Message):
    if not is_owner(message.from_user.id):
        return
    parts = message.text.split()
    if len(parts) < 2:
        await message.answer("❌ Используй: /warns [ID]")
        return
    try:
        target_id = int(parts[1])
    except ValueError:
        await message.answer("❌ Неверный ID.")
        return
        
    from utils.warns_utils import load_warns
    warns = load_warns()
    user_warns = warns.get(str(target_id), [])
    
    if not user_warns:
        await message.answer(f"✅ У юзера <code>{target_id}</code> нет активных варнов.", parse_mode="HTML")
        return
        
    text = f"⚠️ <b>Варны юзера <code>{target_id}</code>:</b>\n\n"
    for w in user_warns:
        text += f"• ID: {w.get('id')} | До: {w.get('expire_at')[:16]}\n"
        text += f"  Выдал: {w.get('issued_by')} | Причина: {esc(w.get('reason', 'Не указана'))}\n\n"
        
    await message.answer(text, parse_mode="HTML")

@router.callback_query(F.data == "diag_clear_cache")
async def diag_clear_cache(callback: CallbackQuery):
    await _safe_answer(callback, "🧹 Очищаю кэш...")
    if not is_owner(callback.from_user.id):
        return
    try:
        from utils.counters import clear_counters_cache
        from utils.parsers import clear_cache
        clear_counters_cache()
        clear_cache()
        text, keyboard = _build_diag_report(callback.from_user.id)
        text += "\n\n✅ <b>Кэш успешно сброшен!</b>"
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except Exception as e:
        await _safe_answer(callback, f"❌ Ошибка: {e}", show_alert=True)

@router.callback_query(F.data == "diag_backup")
async def diag_backup(callback: CallbackQuery):
    await _safe_answer(callback, "📦 Создаю бэкап...")
    if not is_owner(callback.from_user.id):
        return
    try:
        filepath = create_backup()
        text, keyboard = _build_diag_report(callback.from_user.id)
        text += f"\n\n✅ <b>Бэкап создан!</b>\n📁 <code>{os.path.basename(filepath)}</code>"
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except Exception as e:
        await _safe_answer(callback, f"❌ Ошибка бэкапа: {e}", show_alert=True)

@router.callback_query(F.data == "diag_refresh")
async def diag_refresh(callback: CallbackQuery):
    await _safe_answer(callback, "🔄 Обновляю...")
    if not is_owner(callback.from_user.id):
        return
    text, keyboard = _build_diag_report(callback.from_user.id)
    try:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except TelegramBadRequest as e:
        if "there is no text in the message to edit" in str(e):
            await callback.message.delete()
            await callback.message.answer(text, parse_mode="HTML", reply_markup=keyboard)

@router.callback_query(F.data == "diag_selfcheck")
async def diag_selfcheck(callback: CallbackQuery):
    """P3: тотальный Self-Check по кнопке."""
    await _safe_answer(callback, "🔍 Проверяю...")
    if not is_owner(callback.from_user.id):
        return

    from utils.self_check_utils import run_self_check, format_report

    text = "🔍 <b>SELF-CHECK</b>\n\n⏳ Собираю данные..."
    try:
        msg = await callback.message.edit_text(text, parse_mode="HTML")
    except TelegramBadRequest:
        msg = await callback.message.answer(text, parse_mode="HTML")

    try:
        result = await run_self_check()
        report = format_report(result)
        back_kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔄 Прогнать ещё", callback_data="diag_selfcheck")],
            [InlineKeyboardButton(text="🔙 Назад в /diag", callback_data="diag_refresh")],
        ])
        await msg.edit_text(report, parse_mode="HTML", reply_markup=back_kb)
    except Exception as e:
        logger.error(f"❌ Self-check по кнопке: {e}")
        await msg.edit_text(f"❌ Ошибка Self-Check: {e}")


@router.callback_query(F.data == "diag_save_all")
async def diag_save_all(callback: CallbackQuery):
    await _safe_answer(callback, "💾 Сохраняю...")
    if not is_owner(callback.from_user.id):
        return
    try:
        from utils.user_utils import load_users, save_users
        from utils.role_utils import load_roles_status, save_roles_status
        from utils.counters import load_counters, save_counters
        from utils.admin_utils import load_admins, save_admins
        from utils.requests_utils import load_requests, save_requests
        
        save_users(load_users())
        save_roles_status(load_roles_status())
        save_counters(load_counters())
        save_admins(load_admins())
        save_requests(load_requests())
        
        text, keyboard = _build_diag_report(callback.from_user.id)
        text += "\n\n✅ <b>Все данные успешно сохранены на диск!</b>"
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except Exception as e:
        await _safe_answer(callback, f"❌ Ошибка: {e}", show_alert=True)

@router.callback_query(F.data == "diag_fix_integrity")
async def diag_fix_integrity(callback: CallbackQuery):
    await _safe_answer(callback, "🛠️ Исправляю...")
    if not is_owner(callback.from_user.id):
        return
    try:
        from utils.user_utils import load_users
        from utils.role_utils import load_roles_status, save_roles_status
        
        users = load_users()
        user_ids = {u['id'] for u in users}
        roles = load_roles_status()
        
        fixed = 0
        for r_name, r_info in roles.items():
            if isinstance(r_info, dict):
                owner_id = r_info.get('owner_id')
                if owner_id and owner_id not in user_ids:
                    r_info['status'] = 'свободна'
                    r_info['owner_id'] = None
                    r_info['username'] = None
                    fixed += 1
                    logger.info(f"🛠️ Освобождена роль '{r_name}' (юзер {owner_id} удалён)")
        
        if fixed > 0:
            save_roles_status(roles)
            
        text, keyboard = _build_diag_report(callback.from_user.id)
        if fixed > 0:
            text += f"\n\n✅ <b>Исправлено связей: {fixed}</b>"
        else:
            text += "\n\nℹ️ <b>Связи уже в порядке.</b>"
            
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except Exception as e:
        await _safe_answer(callback, f"❌ Ошибка: {e}", show_alert=True)

@router.callback_query(F.data == "diag_restart")
async def diag_restart(callback: CallbackQuery):
    await _safe_answer(callback, "🔄 Перезапускаю бота...", show_alert=True)
    if not is_owner(callback.from_user.id):
        return
    actor = callback.from_user
    logger.warning(f"🔄⚠️ ADMIN {actor.id} (@{actor.username or 'no_username'}) INITIATED BOT RESTART!")
    
    _update_last_run()
    try:
        os.makedirs(os.path.dirname(RESTART_FLAG_FILE), exist_ok=True)
        with open(RESTART_FLAG_FILE, 'w', encoding='utf-8') as f:
            json.dump({'owner_id': actor.id}, f)
    except Exception as e:
        logger.error(f"Ошибка записи restart_notify.json: {e}")
    
    banner = (
        "╔══════════════════════════════════════╗\n"
        "║     🔄 REBOOT SYSTEM INITIATED       ║\n"
        "╚══════════════════════════════════════╝\n\n"
        "Бот ушел на перезагрузку. Планировщики и кэши будут подняты заново.\n"
        "Подожди пару секунд, броо! ⏳"
    )
    try:
        await callback.message.edit_text(f"<pre>{banner}</pre>", parse_mode="HTML")
    except Exception:
        pass
    # 🆕 12.12.2026: не os.execl (на Windows OSError 12), а команда для watcher'а
    try:
        from utils.bot_command_watcher import submit, _free_space_bytes, MIN_FREE_BYTES

        free = _free_space_bytes()
        if free is not None and free < MIN_FREE_BYTES:
            await callback.message.edit_text(
                "<pre>⚠️ МАЛО МЕСТА НА ДИСКЕ\n"
                f"Свободно: {free / 1024 / 1024:.0f} МБ (нужно ≥ 500 МБ)\n"
                "Перезапуск может не сработать.</pre>",
                parse_mode="HTML",
            )
        submit("restart_bot", actor.id)
        logger.info("🔄 Команда restart_bot отправлена watcher'у")
        try:
            await callback.message.edit_text(
                "🔄 <b>Бот перезапускается...</b>\n\nWatcher выполнит перезапуск за пару секунд.",
                parse_mode="HTML",
            )
        except Exception:
            pass
    except Exception as e:
        logger.error(f"❌ Не удалось поставить restart_bot: {e}")
        await _safe_answer(callback, f"❌ Ошибка: {e}", show_alert=True)

# 🆕 ОБРАБОТЧИК ПЕРЕЗАПУСКА WEBAPP API
@router.callback_query(F.data == "diag_restart_api")
async def diag_restart_api(callback: CallbackQuery):
    await _safe_answer(callback, "🌐 Перезапускаю API...")
    if not is_owner(callback.from_user.id):
        return
        
    success = _restart_webapp_process()
    
    text, keyboard = _build_diag_report(callback.from_user.id)
    if success:
        text += "\n\n✅ <b>WebApp API успешно перезапущен!</b>\n<i>Проверь открывшееся окно консоли.</i>"
    else:
        text += "\n\n❌ <b>Ошибка перезапуска WebApp API.</b> Проверь логи в консоли."
        
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)

@router.callback_query(F.data == "diag_shutdown")
async def diag_shutdown(callback: CallbackQuery):
    await _safe_answer(callback, "🛑 Отключаю...", show_alert=True)
    if not is_owner(callback.from_user.id):
        return
    actor = callback.from_user
    logger.warning(f"🛑⚠️ ADMIN {actor.id} (@{actor.username or 'no_username'}) INITIATED BOT SHUTDOWN!")
    
    _update_last_run()
    banner = (
        "╔══════════════════════════════════════╗\n"
        "║     🛑 SYSTEM HALT / OFFLINE         ║\n"
        "╚══════════════════════════════════════╝\n\n"
        "Бот полностью остановлен. Процесс убит.\n"
        "Чтобы поднять его снова, тебе придется запустить start.bat вручную. 💤"
    )
    try:
        await callback.message.edit_text(f"<pre>{banner}</pre>", parse_mode="HTML")
    except Exception:
        pass
    await asyncio.sleep(1.5)
    os._exit(0)

@router.callback_query(F.data == "diag_stats_menu")
async def diag_stats_menu(callback: CallbackQuery):
    await _safe_answer(callback)
    if not is_owner(callback.from_user.id):
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📅 День (1)", callback_data="diag_stats_1")],
        [InlineKeyboardButton(text="📅 Неделя (7)", callback_data="diag_stats_7")],
        [InlineKeyboardButton(text="📅 Месяц (30)", callback_data="diag_stats_30")],
        [InlineKeyboardButton(text="📅 Год (365)", callback_data="diag_stats_365")],
        [InlineKeyboardButton(text="✏️ Свой период", callback_data="diag_stats_custom")],
        [InlineKeyboardButton(text="🔙 Назад в /diag", callback_data="diag_refresh")]
    ])
    text = (
        "📊 <b>Статистика за период</b>\n\n"
        "Выбери, за сколько дней построить график.\n"
        "На графике будет видно:\n"
        "🟢 Uptime (сколько бот работал)\n"
        "🟡 Bugtime (сетевые лаги)\n"
        "🔴 Downtime (сколько лежал)"
    )
    try:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except TelegramBadRequest as e:
        if "there is no text in the message to edit" in str(e):
            await callback.message.delete()
            await callback.message.answer(text, parse_mode="HTML", reply_markup=keyboard)

@router.callback_query(F.data.startswith("diag_stats_") & ~F.data.in_({"diag_stats_menu", "diag_stats_custom"}))
async def diag_stats_period(callback: CallbackQuery):
    await _safe_answer(callback, "📊 Строю график...")
    if not is_owner(callback.from_user.id):
        return
    days = int(callback.data.replace("diag_stats_", ""))
    try:
        filepath = _build_stats_graph(days)
        await callback.message.delete()
        photo = FSInputFile(filepath)
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 Назад к выбору", callback_data="diag_stats_menu")]
        ])
        await callback.message.answer_photo(
            photo, 
            caption=f"📊 <b>Статистика за {days} дн.</b>\nЗелёный — Uptime, Жёлтый — Bugtime, Красный — Downtime.",
            parse_mode="HTML",
            reply_markup=keyboard
        )
        os.remove(filepath)
    except Exception as e:
        logger.error(f"Ошибка графика: {e}")
        await callback.message.answer(f"❌ Ошибка при построении графика: {e}")

@router.callback_query(F.data == "diag_stats_custom")
async def diag_stats_custom(callback: CallbackQuery, state: FSMContext):
    await _safe_answer(callback)
    if not is_owner(callback.from_user.id):
        return
    await callback.message.edit_text("✏️ Введи количество дней для графика (от 1 до 365):")
    await state.set_state(StatsStates.waiting_for_days)

@router.message(StatsStates.waiting_for_days)
async def process_stats_custom(message: Message, state: FSMContext):
    try:
        days = int(message.text.strip())
        if days < 1 or days > 365:
            raise ValueError
    except ValueError:
        await message.answer("❌ Неверное число. Введи от 1 до 365.")
        return
    await state.clear()
    msg = await message.answer("📊 Строю график...")
    try:
        filepath = _build_stats_graph(days)
        photo = FSInputFile(filepath)
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 Назад к выбору", callback_data="diag_stats_menu")]
        ])
        await message.answer_photo(
            photo, 
            caption=f"📊 <b>Статистика за {days} дн.</b>\nЗелёный — Uptime, Жёлтый — Bugtime, Красный — Downtime.",
            parse_mode="HTML",
            reply_markup=keyboard
        )
        await msg.delete()
        os.remove(filepath)
    except Exception as e:
        logger.error(f"Ошибка графика: {e}")
        await msg.edit_text(f"❌ Ошибка при построении графика: {e}")

@router.message(Command('check_chats', 'проверка_чатов'))
async def cmd_check_chats(message: Message):
    user_id = message.from_user.id
    if not is_owner(user_id):
        await message.answer("⛔ Доступ запрещён. Только для владельца.")
        return
    if message.chat.id != GENERAL_CHAT_ID:
        await message.answer("🔍 Проверка чатов доступна только во флуд-чате для владельца.")
        return

    await message.answer("🔍 Проверяю чаты, где есть бот...")
    try:
        result = "📋 <b>Статус бота в чатах:</b>\n\n"
        try:
            chat = await message.bot.get_chat(GENERAL_CHAT_ID)
            member = await message.bot.get_chat_member(GENERAL_CHAT_ID, message.bot.id)
            status = member.status
            status_emoji = {'creator': '👑', 'administrator': '🔐', 'member': '👤',
                            'restricted': '⛔', 'left': '❌', 'kicked': '🚫'}.get(status, '❓')
            result += f"{status_emoji} <b>Флуд-чат:</b>\n   • ID: <code>{GENERAL_CHAT_ID}</code>\n   • Название: {chat.title}\n   • Статус: <b>{status}</b>\n"
        except Exception as e:
            result += f"❌ <b>Флуд-чат:</b> Ошибка — {e}\n"
        try:
            chat = await message.bot.get_chat(ADMIN_GROUP_ID)
            member = await message.bot.get_chat_member(ADMIN_GROUP_ID, message.bot.id)
            status = member.status
            status_emoji = {'creator': '👑', 'administrator': '🔐', 'member': '👤',
                            'restricted': '⛔', 'left': '❌', 'kicked': '🚫'}.get(status, '❓')
            result += f"\n{status_emoji} <b>Админ-группа:</b>\n   • ID: <code>{ADMIN_GROUP_ID}</code>\n   • Название: {chat.title}\n   • Статус: <b>{status}</b>\n"
        except Exception as e:
            result += f"\n❌ <b>Админ-группа:</b> Ошибка — {e}\n"
        await message.answer(result, parse_mode="HTML")
    except Exception as e:
        await message.answer(f"❌ Ошибка диагностики: {e}")