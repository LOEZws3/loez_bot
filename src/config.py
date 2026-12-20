import os
from pathlib import Path
from dotenv import load_dotenv

from flood_context import get_current_flood

# Загружаем переменные из .env
load_dotenv()

# --- Базовые пути (АБСОЛЮТНЫЕ) ---
BASE_DIR = Path(__file__).parent.parent.resolve()
SRC_PATH = Path(__file__).parent.resolve()
DATA_DIR = str(BASE_DIR / 'data')
DATA_PATH = DATA_DIR

# --- Токены и ID (из .env) ---
BOT_TOKEN = os.getenv('BOT_TOKEN')
OWNER_ID = int(os.getenv('OWNER_ID', 0))
GENERAL_CHAT_ID = int(os.getenv('GENERAL_CHAT_ID', 0))

# --- 🆕 11.12.2026: третий бот-менеджер настройки флудов ---
MANAGER_BOT_TOKEN = os.getenv('MANAGER_BOT_TOKEN', '')          # токен третьего бота
WEBAPP_API_URL = os.getenv('WEBAPP_API_URL', 'http://127.0.0.1:8000')  # FastAPI основного бота

# --- ID чатов и ссылки ---
ADMIN_GROUP_ID = int(os.getenv('ADMIN_GROUP_ID', 0))
# 🆕 08.12.2026: отдельная группа поддержки для SedrikAI-пересыльщика
SUPPORT_GROUP_ID = int(os.getenv('SUPPORT_GROUP_ID', 0))
CHAT_INVITE_LINK = os.getenv('CHAT_INVITE_LINK', 'https://t.me/joinchat/your_chat_link')
MODERATOR_LINK = os.getenv('MODERATOR_LINK', 'https://t.me/mod')
ADMIN_LINK = os.getenv('ADMIN_LINK', 'https://t.me/admin')
ROLES_PER_PAGE = int(os.getenv('ROLES_PER_PAGE', 5))

# --- Настройки прокси ---
USE_PROXY = os.getenv('USE_PROXY', 'true').lower() == 'true' # По дефолту True, чтобы не забыть
PROXY_DIR = os.getenv('PROXY_DIR', str(SRC_PATH / 'proxies'))
PROXY_ENABLED = USE_PROXY

# 🚀 Фикс: Умный парсинг прокси для tts_utils (чтобы не скармливать socks5 в обычный aiohttp)
PRIORITY_PROXY = os.getenv('PRIORITY_PROXY', '')
PRIORITY_PROXY_FALSE_PROTOCOL = os.getenv('PRIORITY_PROXY_False_protocol', '')
PRIORITY_PROXY_FALSE_PROTOCOL_2 = os.getenv('PRIORITY_PROXY_False_protocol_2', '')

# Если основной PRIORITY_PROXY пустой или содержит socks5 (который обычный aiohttp не ест),
# берем HTTP-прокси из False_protocol (там у нас Incy 10808)
if not PRIORITY_PROXY or 'socks5' in PRIORITY_PROXY:
    if PRIORITY_PROXY_FALSE_PROTOCOL:
        PRIORITY_PROXY = PRIORITY_PROXY_FALSE_PROTOCOL
    else:
        PRIORITY_PROXY = 'http://127.0.0.1:10808' # Жесткий фоллбэк на Incy

# --- Логирование ---
LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO')
LOG_FILE_PATH = os.getenv('LOG_FILE_PATH', str(Path(DATA_DIR) / 'logs' / 'bot.log'))
LOG_FORMAT = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'

# --- База данных ---
DATABASE_PATH = os.getenv('DATABASE_PATH', str(SRC_PATH / 'bot.db'))

# ============================================================
# 🆕 ЭТАП 3: МУЛЬТИФЛУД-СТРУКТУРА
# ============================================================
# data/
# ├── system/                 ← ДВИЖОК (глобально, main.py/proxy_manager.py)
# ├── general_flood_info/     ← ЮЗЕР (общее для всех флудов)
# └── flood_personal/{chat_id} ← ФЛУД (уникальное для каждого чата)

GENERAL_FLOOD_INFO_DIR = os.path.join(DATA_DIR, 'general_flood_info')
FLOOD_PERSONAL_DIR = os.path.join(DATA_DIR, 'flood_personal')
FLOODS_REGISTRY_FILE = os.path.join(DATA_DIR, 'system', 'floods.json')

# --- Глобальные (общие для всех флудов) файлы ---
USERS_GLOBAL_FILE = os.path.join(GENERAL_FLOOD_INFO_DIR, 'users_global.json')
ADMINS_GLOBAL_FILE = os.path.join(GENERAL_FLOOD_INFO_DIR, 'admins_global.json')
SYSTEM_SETTINGS_GLOBAL_FILE = os.path.join(GENERAL_FLOOD_INFO_DIR, 'system_settings.json')
ALIASES_GLOBAL_FILE = os.path.join(GENERAL_FLOOD_INFO_DIR, 'aliases.json')
UNSUBSCRIBED_GLOBAL_FILE = os.path.join(GENERAL_FLOOD_INFO_DIR, 'unsubscribed_calls.json')
USERS_HISTORY_GLOBAL_DIR = os.path.join(GENERAL_FLOOD_INFO_DIR, 'users_history')

# --- Движковые папки (main.py / proxy_manager.py — не трогаем пути) ---
ENGINE_TTS_DIR = os.path.join(DATA_DIR, 'system', 'tts')


def resolve_chat_id(chat_id=None):
    """
    Определяет chat_id флуда:
      1. явно переданный chat_id;
      2. текущий флуд из контекста (middleware);
      3. GENERAL_CHAT_ID.
    """
    if chat_id is not None:
        return chat_id
    ctx = get_current_flood()
    if ctx is not None:
        return ctx
    return GENERAL_CHAT_ID


def get_flood_dir(chat_id: int = None) -> str:
    """
    Путь к папке конкретного флуда: data/flood_personal/{chat_id}/
    Если chat_id не передан — берётся контекст (middleware) или GENERAL_CHAT_ID.
    """
    flood_id = resolve_chat_id(chat_id)
    return os.path.join(FLOOD_PERSONAL_DIR, str(flood_id))


def get_flood_system_dir(chat_id: int = None) -> str:
    """Путь к системной подпапке флуда: data/flood_personal/{chat_id}/system/"""
    return os.path.join(get_flood_dir(chat_id), 'system')


def ensure_flood_dirs(chat_id: int = None) -> str:
    """
    Создаёт папки флуда (если их ещё нет) и возвращает путь к папке флуда.
    Идемпотентно: повторный вызов ничего не ломает.
    """
    flood_dir = get_flood_dir(chat_id)
    os.makedirs(flood_dir, exist_ok=True)
    os.makedirs(os.path.join(flood_dir, 'system'), exist_ok=True)
    return flood_dir


# ============================================================
# ⚠️ DEPRECATED: старые плоские пути (до ЭТАПА 3)
# ============================================================
# Пока оставлены и смотрят на СТАРЫЕ пути, чтобы бот не сломался
# между этапами A и C. parsers.py и утилиты будут переведены
# на новые константы в этапах C/D. После миграции — удалить.

# --- Пути к файлам данных (JSON) ---
USERS_FILE_JSON = os.path.join(DATA_DIR, 'users', 'users.json')          # DEPRECATED
ADMINS_FILE_JSON = os.path.join(DATA_DIR, 'admins', 'admins.json')       # DEPRECATED

# --- Бэкапы (старые .txt) ---
ADMINS_FILE = os.path.join(DATA_DIR, 'admins', 'admins.txt')
USERS_FILE = os.path.join(DATA_DIR, 'users', 'users.txt')

# --- Системные файлы (движок) ---
CREATION_FILE = os.path.join(DATA_DIR, 'system', 'creation_date.txt')
FORWARD_FILE = os.path.join(DATA_DIR, 'system', 'forward_map.json')
REQUESTS_FILE = os.path.join(DATA_DIR, 'system', 'requests.json')        # DEPRECATED
SYSTEM_SETTINGS_FILE = os.path.join(DATA_DIR, 'system', 'system_settings.json')  # DEPRECATED
ELEVENLABS_API_KEY = os.getenv("ELEVENLABS_API_KEY")

# --- ⚠️ НОВОЕ (05.10.2026): ушедшие юзеры ---
LEFTOVER_FILE = os.path.join(DATA_DIR, 'system', 'leftdata.json')        # DEPRECATED

# --- Роли (старые источники сезонов остаются на месте) ---
ROLES_STATUS_FILE = os.path.join(DATA_DIR, 'roles', 'roles_status.json') # DEPRECATED
ROLES_DIR = os.path.join(DATA_DIR, 'roles')
USERS_HISTORY_DIR = os.path.join(DATA_DIR, 'users_history')              # DEPRECATED

# ============================================================
# --- Политика конфиденциальности ---
PRIVACY_POLICY_URL = os.getenv('PRIVACY_POLICY_URL', 'https://telegra.ph/')
# 🆕 20.12.2026: ссылка из .env (Закон РБ №99-З); fallback на старую переменную
PRIVACY_URL = (os.getenv('PRIVACY_URL') or PRIVACY_POLICY_URL).strip()
TERMS_OF_USE_URL = os.getenv('TERMS_OF_USE_URL', 'https://telegra.ph/')

# --- Стартовый режим ---
STARTER_MODE_ALLOWED_COMMANDS = {
    '/start',
    '/help',
    '/about',
    '/aboutme',
    '/apply',
    '/setbirthday',
    '/update',
}

# --- Проверка обязательных переменных ---
if not BOT_TOKEN:
    raise ValueError("❌ BOT_TOKEN не найден в .env файле!")

if not GENERAL_CHAT_ID:
    print("⚠️ ВНИМАНИЕ: GENERAL_CHAT_ID не задан в .env файле!")

# --- Создание папок ---
def _safe_print(text: str):
    """
    Печать без падения на консолях с cp1251/ascii:
    эмодзи в Windows-консоли могут вызвать UnicodeEncodeError при импорте config.
    """
    try:
        print(text)
    except UnicodeEncodeError:
        try:
            print(text.encode('ascii', 'replace').decode('ascii'))
        except Exception:
            pass


def ensure_directories():
    directories = [
        # --- Старые папки (до миграции) ---
        DATA_DIR,
        os.path.join(DATA_DIR, 'users'),
        os.path.join(DATA_DIR, 'admins'),
        os.path.join(DATA_DIR, 'roles'),
        os.path.join(DATA_DIR, 'system'),
        os.path.join(DATA_DIR, 'users_history'),
        os.path.join(DATA_DIR, 'logs'),
        PROXY_DIR,
        # --- 🆕 ЭТАП 3 ---
        GENERAL_FLOOD_INFO_DIR,
        USERS_HISTORY_GLOBAL_DIR,
        FLOOD_PERSONAL_DIR,
        get_flood_dir(),
        get_flood_system_dir(),
        ENGINE_TTS_DIR,
    ]

    for directory in directories:
        if not os.path.exists(directory):
            os.makedirs(directory)
            _safe_print(f"📁 Создана папка: {directory}")

ensure_directories()

# --- Экспорт для других модулей ---
__all__ = [
    'BOT_TOKEN', 'OWNER_ID', 'GENERAL_CHAT_ID',
    'MANAGER_BOT_TOKEN', 'WEBAPP_API_URL',
    'ADMIN_GROUP_ID', 'SUPPORT_GROUP_ID', 'CHAT_INVITE_LINK', 'MODERATOR_LINK', 'ADMIN_LINK', 'ROLES_PER_PAGE',
    'USE_PROXY', 'PROXY_DIR', 'PROXY_ENABLED', 'PRIORITY_PROXY',
    'DATA_DIR', 'DATA_PATH', 'SRC_PATH', 'DATABASE_PATH',
    'LOG_LEVEL', 'LOG_FILE_PATH', 'LOG_FORMAT',
    # 🆕 ЭТАП 3
    'GENERAL_FLOOD_INFO_DIR', 'FLOOD_PERSONAL_DIR', 'FLOODS_REGISTRY_FILE',
    'USERS_GLOBAL_FILE', 'ADMINS_GLOBAL_FILE', 'SYSTEM_SETTINGS_GLOBAL_FILE',
    'ALIASES_GLOBAL_FILE', 'UNSUBSCRIBED_GLOBAL_FILE', 'USERS_HISTORY_GLOBAL_DIR',
    'ENGINE_TTS_DIR',
    'get_flood_dir', 'get_flood_system_dir', 'ensure_flood_dirs', 'resolve_chat_id',
    # ⚠️ DEPRECATED
    'USERS_FILE_JSON', 'ADMINS_FILE_JSON',
    'ADMINS_FILE', 'USERS_FILE',
    'CREATION_FILE', 'FORWARD_FILE',
    'REQUESTS_FILE', 'SYSTEM_SETTINGS_FILE',
    'LEFTOVER_FILE',
    'ROLES_STATUS_FILE', 'ROLES_DIR', 'USERS_HISTORY_DIR',
    'STARTER_MODE_ALLOWED_COMMANDS',
    'ensure_directories',
]
