import sys
import io
import asyncio
import logging
import os
import json
import datetime
import re
import html
from aiogram import Bot, Dispatcher, BaseMiddleware
from aiogram.types import BotCommand, FSInputFile, Update
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramNetworkError
from aiogram.types import ErrorEvent
from typing import Any, Awaitable, Callable, Dict

try:
    from winotify import Notification, audio
except ImportError:
    Notification = None
    audio = None

from config import (
    BOT_TOKEN, USE_PROXY, PROXY_DIR,
    DATA_DIR, LOG_FILE_PATH, LOG_LEVEL, LOG_FORMAT,
    ensure_directories, LEFTOVER_FILE, GENERAL_CHAT_ID, ADMIN_GROUP_ID, OWNER_ID
)
from handlers import routers
from proxy_manager import proxy_manager
from middlewares import RegistrationCheckMiddleware
from utils import status as bot_status
from utils import stats_tracker
from utils.backup_utils import create_backup
# 🚀 Импортируем TTS и новые настройки
from utils.tts_utils import generate_tts, DEFAULT_VOICE
from utils.settings_utils import get_tts_mode, get_tts_voice

class ProxySSLException(Exception):
    pass

if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

ensure_directories()

# ======================== ЛОГИРОВАНИЕ ========================
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL.upper(), logging.INFO),
    format=LOG_FORMAT,
    handlers=[
        logging.FileHandler(LOG_FILE_PATH, encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

error_log_path = os.path.join(DATA_DIR, 'logs', 'errors.txt')
os.makedirs(os.path.dirname(error_log_path), exist_ok=True)
error_logger = logging.getLogger('errors')
error_logger.setLevel(logging.ERROR)
error_logger.propagate = False
error_handler = logging.FileHandler(error_log_path, encoding='utf-8')
error_handler.setFormatter(logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s\n%(exc_info)s'))
error_logger.addHandler(error_handler)

bot = None
RESTART_DELAY = 5
_background_tasks = []

# ======================== ⚠️ МАСКИРОВКА ПАРОЛЕЙ В ЛОГАХ ========================
def _mask_proxy(proxy_url: str) -> str:
    if not proxy_url:
        return proxy_url
    return re.sub(r'://[^:]+:[^@]+@', '://***:***@', proxy_url)

# ======================== Мидлварь для трекинга Last Update ID ========================
class UpdateTrackerMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[Update, Dict[str, Any]], Awaitable[Any]],
        event: Update,
        data: Dict[str, Any]
    ) -> Any:
        if event.update_id:
            bot_status.update_last_update_id(event.update_id)
        return await handler(event, data)

# ======================== leftdata.json ========================
def _save_leftdata(user_id: int, full_name: str, role: str, reason: str = "left"):
    try:
        if os.path.exists(LEFTOVER_FILE):
            with open(LEFTOVER_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if not isinstance(data, dict):
                data = {}
        else:
            data = {}

        data[str(user_id)] = {
            'full_name': full_name or f"ID {user_id}",
            'role': role or '',
            'left_at': datetime.datetime.now().isoformat(),
            'reason': reason,
        }

        os.makedirs(os.path.dirname(LEFTOVER_FILE), exist_ok=True)
        with open(LEFTOVER_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.info(f"📝 {user_id} добавлен в leftdata.json ({reason})")
    except Exception as e:
        logger.error(f"❌ Ошибка leftdata.json для {user_id}: {e}")

async def create_bot_with_proxy() -> Bot:
    from config import PRIORITY_PROXY, PRIORITY_PROXY_FALSE_PROTOCOL, PRIORITY_PROXY_FALSE_PROTOCOL_2

    if not USE_PROXY:
        proxies = []
        if PRIORITY_PROXY_FALSE_PROTOCOL:
            proxies.append(PRIORITY_PROXY_FALSE_PROTOCOL)
        if PRIORITY_PROXY_FALSE_PROTOCOL_2:
            proxies.append(PRIORITY_PROXY_FALSE_PROTOCOL_2)

        if not proxies:
            logger.info("ℹ️ Прокси отключены — прямое подключение")
            return Bot(token=BOT_TOKEN)

        for proxy_url in proxies:
            logger.info(f"🌐 Пробуем прокси: {_mask_proxy(proxy_url)}")
            try:
                session = AiohttpSession(proxy=proxy_url)
                test_bot = Bot(token=BOT_TOKEN, session=session)
                await test_bot.get_me()
                logger.info(f"✅ Прокси работает: {_mask_proxy(proxy_url)}")
                return test_bot
            except Exception as e:
                logger.warning(f"⚠️ Прокси {_mask_proxy(proxy_url)} не работает: {e}")
                try:
                    await test_bot.session.close()
                except Exception:
                    pass

        logger.warning("⚠️ Все прокси не работают — прямое подключение")
        return Bot(token=BOT_TOKEN)

    proxy_manager.proxy_dir = PROXY_DIR
    if PRIORITY_PROXY:
        proxy_manager.priority_proxy = PRIORITY_PROXY
        logger.info(f"⭐ Приоритетный прокси: {_mask_proxy(PRIORITY_PROXY)}")
    else:
        logger.info("ℹ️ Приоритетный прокси не задан — пингование всех")

    count = proxy_manager.load_proxies()
    if count == 0:
        logger.warning("⚠️ Нет доступных прокси, работаем без прокси")
        return Bot(token=BOT_TOKEN)

    fastest_proxy = await proxy_manager.get_fastest_proxy()
    if not fastest_proxy:
        logger.warning("⚠️ Не удалось найти рабочий прокси, работаем без прокси")
        return Bot(token=BOT_TOKEN)

    proxy_url = proxy_manager.format_proxy(fastest_proxy)
    ping = proxy_manager.proxy_pings.get(fastest_proxy, 0)
    logger.info(f"🌐 Используется прокси: {_mask_proxy(proxy_url)} (пинг: {ping:.3f}с)")

    session = AiohttpSession(proxy=proxy_url)
    return Bot(token=BOT_TOKEN, session=session)

async def switch_to_next_proxy():
    global bot
    if not USE_PROXY:
        return False

    current = proxy_manager.get_current_proxy()
    if current:
        proxy_manager.mark_proxy_used(current)
        proxy_manager.mark_proxy_bad(current)
        logger.info(f"❌ Прокси {_mask_proxy(current)} помечен как нерабочий")

    next_proxy = proxy_manager.get_next_fastest_proxy()
    if not next_proxy:
        logger.warning("⚠️ Нет доступных прокси, работаем без прокси")
        bot = Bot(token=BOT_TOKEN)
        return False

    try:
        if bot and bot.session:
            await bot.session.close()

        proxy_url = proxy_manager.format_proxy(next_proxy)
        ping = proxy_manager.proxy_pings.get(next_proxy, 0)
        logger.info(f"🔄 Переключение на прокси: {_mask_proxy(proxy_url)} (пинг: {ping:.3f}с)")

        session = AiohttpSession(proxy=proxy_url)
        bot = Bot(token=BOT_TOKEN, session=session)
        logger.info(f"✅ Переключено на прокси: {_mask_proxy(next_proxy)}")
        return True
    except Exception as e:
        logger.error(f"❌ Ошибка переключения: {e}")
        return False

async def set_bot_commands():
    commands = [
        BotCommand(command="start", description="Приветствие"),
        BotCommand(command="help", description="Справка"),
        BotCommand(command="about", description="Информация о флуд-чате"),
        BotCommand(command="aboutme", description="Ваши данные"),
        BotCommand(command="members", description="Список участников"),
        BotCommand(command="roles", description="Список ролей"),
        BotCommand(command="apply", description="Подать заявку (ТОЛЬКО В ЛС)"),
        BotCommand(command="free", description="Освободить роль (ТОЛЬКО В ЛС)"),
        BotCommand(command="rest", description="Подать заявку на рест (ТОЛЬКО В ЛС)"),
        BotCommand(command="cancel_request", description="Отменить заявку (ТОЛЬКО В ЛС)"),
        BotCommand(command="regc", description="Подписаться на калы"),
        BotCommand(command="unregc", description="Отписаться от калов"),
        BotCommand(command="update", description="Обновить данные / зарегистрироваться"),
        BotCommand(command="userstats", description="Статистика пользователя (админ)"),
        BotCommand(command="findrole", description="Поиск роли (админ)"),
        BotCommand(command="setbirthday", description="Установить дату рождения"),
        BotCommand(command="subnorm", description="Подписаться на уведомления о норме"),
        BotCommand(command="unsubnorm", description="Отписаться от уведомлений о норме"),
    ]
    try:
        await bot.set_my_commands(commands)
        logger.info("📋 Команды бота установлены")
    except Exception as e:
        error_str = str(e).lower()
        is_ssl_error = ('ssl' in error_str or 'certificate' in error_str or 'certificate_verify_failed' in error_str or 'clientoserror' in error_str)
        if is_ssl_error:
            logger.warning(f"⚠️ SSL-ошибка при установке команд: {e}")
            raise ProxySSLException(f"SSL error: {e}")
        elif "400" in str(e):
            logger.info("📋 Команды уже установлены (пропускаем)")
        else:
            logger.warning(f"⚠️ Не удалось установить команды бота: {e}")

# ======================== ФОНОВЫЕ ЗАДАЧИ ========================
# Циклы удалены 06.12.2026 и перенесены в очередь:
# src/background/jobs.py + src/utils/task_queue.py (единый worker, последовательно).
# Расписания — background/schedule.py (интервалы 1:1 как у циклов).

async def on_error(event: ErrorEvent):
    exception = event.exception
    logger.exception(f"🔥 Необработанная ошибка в событии: {exception}")
    error_logger.exception(f"🔥 Ошибка: {exception}")
    if Notification and sys.platform == 'win32':
        try:
            toast = Notification(app_id="LoEzF_Bot", title="🔥 Ошибка в боте!", msg=f"{type(exception).__name__}: {str(exception)[:100]}...", duration="short")
            toast.set_audio(audio.Default, loop=False)
            toast.show()
        except Exception as e:
            logger.error(f"❌ Не удалось показать уведомление Windows: {e}")
    update = event.update
    if update.message:
        try:
            await update.message.answer("⚠️ Произошла внутренняя ошибка. Попробуйте позже.")
        except Exception:
            pass
    elif update.callback_query:
        try:
            await update.callback_query.answer("⚠️ Произошла внутренняя ошибка.", show_alert=True)
        except Exception:
            pass

async def on_shutdown(bot: Bot):
    logger.info("🛑 Получен сигнал завершения. Останавливаю polling...")
    for task in _background_tasks:
        task.cancel()
    await bot.session.close()
    logger.info("✅ Бот успешно остановлен.")

async def check_bot_in_chats(bot: Bot):
    chats_to_check = [(GENERAL_CHAT_ID, "Флуд-чат"), (ADMIN_GROUP_ID, "Админ-группа")]
    for chat_id, name in chats_to_check:
        if chat_id == 0 or chat_id is None:
            continue
        try:
            member = await bot.get_chat_member(chat_id, bot.id)
            status = member.status
            if status in ['creator', 'administrator']:
                logger.info(f"✅ Бот является админом в чате '{name}' ({chat_id})")
            else:
                logger.warning(f"⚠️ Бот НЕ админ в чате '{name}' ({chat_id}). Статус: {status}")
        except Exception as e:
            logger.error(f"❌ Ошибка проверки чата '{name}' ({chat_id}): {e}")

async def run_bot():
    global bot
    dp = Dispatcher()
    dp.message.middleware(RegistrationCheckMiddleware())
    dp.update.middleware(UpdateTrackerMiddleware())
    logger.info("✅ Middleware стартового режима и трекинга апдейтов подключены")
    
    for router in routers:
        dp.include_router(router)
    logger.info(f"✅ Зарегистрировано {len(routers)} роутеров")
    # 🆕 11.12.2026: двухполосная очередь (fast — сразу, slow — в SQLite)
    from utils.update_queue import QueueMiddleware
    dp.update.outer_middleware(QueueMiddleware())
    dp.errors.register(on_error)
    dp.shutdown.register(on_shutdown)
    if os.getenv('SEDRIKAI_BOT_TOKEN'):
        try:
            from sedrikai_bot import run_sedrikai_bot
            asyncio.create_task(run_sedrikai_bot(), name="sedrikai_bot")
            logger.info("📨 Пересыльщик SedrikAI запущен")
        except Exception as e:
            logger.error(f"❌ Не удалось запустить пересыльщика: {e}")
    if os.getenv('MANAGER_BOT_TOKEN'):
        try:
            from manager_bot import run_manager_bot
            asyncio.create_task(run_manager_bot(), name="manager_bot")
            logger.info("⚙️ Менеджер-бот запущен")
        except Exception as e:
            logger.error(f"❌ Не удалось запустить менеджер-бота: {e}")

    while True:
        try:
            if bot is None:
                bot = await create_bot_with_proxy()
            await on_startup()
            # 🆕 11.12.2026: воркеры очереди (шардирование по chat_id)
            from utils.update_queue import start_workers as start_update_workers
            _background_tasks.extend(start_update_workers(dp, bot, 2))
            try:
                await dp.start_polling(bot, skip_updates=False)
            except ProxySSLException as ssl_error:
                logger.error(f"❌ SSL: {ssl_error}")
                try:
                    from proxy_manager import clear_pings_cache
                    clear_pings_cache()
                except Exception:
                    pass
                if await switch_to_next_proxy():
                    await asyncio.sleep(2)
                    continue
                else:
                    await asyncio.sleep(RESTART_DELAY)
                    bot = None
                    continue
            except Exception as e:
                logger.error(f"❌ Критическая ошибка: {e}")
                error_msg = str(e).lower()
                if ("connection" in error_msg or "timeout" in error_msg or "proxy" in error_msg) and USE_PROXY:
                    if await switch_to_next_proxy():
                        continue
                raise
            finally:
                if bot and bot.session:
                    await bot.session.close()
            break
        except ProxySSLException as ssl_error:
            logger.error(f"❌ SSL: {ssl_error}")
            try:
                from proxy_manager import clear_pings_cache
                clear_pings_cache()
            except Exception:
                pass
            if await switch_to_next_proxy():
                await asyncio.sleep(2)
                continue
            else:
                await asyncio.sleep(RESTART_DELAY)
                bot = None
                continue
        except Exception as e:
            logger.error(f"❌ Ошибка: {e}")
            await asyncio.sleep(RESTART_DELAY)
            bot = None
            continue

async def on_startup():
    global _background_tasks
    logger.info("🚀 Запуск...")
    if bot:
        await check_bot_in_chats(bot)

    restart_flag_file = os.path.join(DATA_DIR, 'system', 'restart_notify.json')
    last_run_file = os.path.join(DATA_DIR, 'system', 'last_run.json')
    
    if os.path.exists(last_run_file):
        try:
            with open(last_run_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                last_time = datetime.datetime.fromisoformat(data['last_run'])
                delta_sec = (datetime.datetime.now() - last_time).total_seconds()
                if delta_sec > 0:
                    stats_tracker.add_time(downtime=delta_sec)
        except Exception as e:
            logger.error(f"Ошибка расчета downtime: {e}")

    if os.path.exists(restart_flag_file):
        try:
            with open(restart_flag_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            owner_id = data.get('owner_id')
            if owner_id and bot:
                await bot.send_message(
                    owner_id, 
                    "✅ <b>RESTART SUCCESSFUL!</b>\n\n"
                    "Бот успешно поднялся, все системы в норме. Погнали работать! 🚀",
                    parse_mode="HTML"
                )
            os.remove(restart_flag_file)
        except Exception as e:
            logger.error(f"Ошибка обработки restart_notify.json: {e}")

    try:
        from utils.role_utils import sync_roles_from_files
        result = sync_roles_from_files()
        logger.info(f"🔄 Синхронизация ролей: {result}")
    except Exception as e:
        logger.error(f"❌ Ошибка синхронизации: {e}")

    if not _background_tasks:
        from utils import task_queue
        from background.schedule import register_all

        register_all()
        _background_tasks.append(task_queue.start_worker(bot))
        logger.info("🧵 Очередь фоновых задач запущена (единый worker)")

    await set_bot_commands()
    logger.info("✅ Бот запущен!")

async def main():
    global bot
    try:
        await run_bot()
    except KeyboardInterrupt:
        logger.info("🛑 Остановлен")
    except Exception as e:
        logger.error(f"❌ Ошибка: {e}")
        raise

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("🛑 Остановлен")
    except Exception as e:
        logger.error(f"❌ Ошибка: {e}")
        raise