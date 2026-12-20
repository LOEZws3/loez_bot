import os
from dotenv import load_dotenv
load_dotenv()
import json
import logging
import uvicorn
import hmac
import hashlib
import datetime
import tempfile
import shutil
import asyncio
import time
import psutil
from urllib.parse import parse_qsl
from pydantic import BaseModel
from fastapi import FastAPI, HTTPException, Depends, Request, Header, Response, BackgroundTasks, Query, Body
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from pathlib import Path
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.client.session.aiohttp import AiohttpSession

logging.basicConfig(level=logging.INFO, format='%(asctime)s - API - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).parent.resolve()
DATA_DIR = BASE_DIR / 'data'

# ============================================================
# 🆕 ЭТАП 3: WebApp работает с GENERAL_CHAT_ID
# ============================================================
import sys as _sys
_SRC_DIR = str(BASE_DIR / 'src')
if _SRC_DIR not in _sys.path:
    _sys.path.insert(0, _SRC_DIR)

from config import (
    GENERAL_CHAT_ID as WEBAPP_CHAT_ID,
    ADMINS_GLOBAL_FILE,
    get_flood_dir as _get_flood_dir,
    get_flood_system_dir as _get_flood_system_dir,
)
from utils.parsers import load_users as _load_users, save_users as _save_users, save_json as parsers_save_json

_WEBAPP_FLOOD_DIR = Path(_get_flood_dir(WEBAPP_CHAT_ID))
_WEBAPP_FLOOD_SYS = Path(_get_flood_system_dir(WEBAPP_CHAT_ID))

ROLES_FILE = _WEBAPP_FLOOD_DIR / 'roles_status.json'
USERS_FILE = _WEBAPP_FLOOD_DIR / 'users.json'   # DEPRECATED: используй read_users()/write_users()
REQUESTS_FILE = _WEBAPP_FLOOD_SYS / 'requests.json'
ADMINS_FILE = Path(ADMINS_GLOBAL_FILE)
NORM_HISTORY_FILE = _WEBAPP_FLOOD_SYS / 'norm_history.json'
MESSAGE_COUNTS_FILE = _WEBAPP_FLOOD_DIR / 'message_counts.json'
DAILY_COUNTS_FILE = _WEBAPP_FLOOD_DIR / 'daily_counts.json'
ACTIVITY_FILE = DATA_DIR / 'system' / 'activity_feed.json'
ERRORS_FILE = DATA_DIR / 'logs' / 'errors.txt'


def read_users() -> dict:
    """Участники GENERAL-флуда с профилями (merge global + personal)."""
    return _load_users(WEBAPP_CHAT_ID)


def write_users(users: dict) -> bool:
    """Split-запись: глобальные поля → users_global, поля флуда → flood_personal."""
    return _save_users(users, WEBAPP_CHAT_ID)

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_GROUP_ID = os.getenv("ADMIN_GROUP_ID")
PRIORITY_PROXY = os.getenv("PRIORITY_PROXY")
OWNER_ID = os.getenv("OWNER_ID")

if not BOT_TOKEN:
    logger.warning("⚠️ BOT_TOKEN не задан.")
else:
    BOT_TOKEN = BOT_TOKEN.strip()

app = FastAPI(title="LoEzF WebApp API")
API_START_TIME = time.time()

@app.middleware("http")
async def filter_scanners(request: Request, call_next):
    path = request.url.path.lower()
    bad_patterns = ['.env', '.git', '.svn', 'phpinfo', 'wp-login', 'xmlrpc', 'admin_', '.hg', 'backup', '.php']
    if any(pattern in path for pattern in bad_patterns):
        return Response(status_code=404)
    return await call_next(request)

limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], 
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class ApplyRequest(BaseModel):
    role_name: str
    role_id: int | str
    season: str

class AdminActionRequest(BaseModel):
    req_id: str

class UpdateProfileRequest(BaseModel):
    theme: str = None
    avatar_emoji: str = None
    birthday: str = None
    custom_nickname: str = None
    # 🆕 Отключение анимации огня (глобальное поле профиля)
    fire_anim_disabled: bool = None

class DiagActionRequest(BaseModel):
    action: str

def read_json(filepath: Path):
    if not filepath.exists():
        return {} if filepath.name != 'activity_feed.json' else []
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Ошибка чтения {filepath}: {e}")
        return {} if filepath.name != 'activity_feed.json' else []

def save_json(filepath: Path, data):
    try:
        temp_fd, temp_path = tempfile.mkstemp(dir=filepath.parent, text=True)
        with os.fdopen(temp_fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        if filepath.exists():
            shutil.copy2(filepath, str(filepath) + '.bak')
        os.replace(temp_path, filepath)
    except Exception as e:
        logger.error(f"Ошибка сохранения {filepath}: {e}")
        raise

def log_activity_webapp(event_type: str, text: str):
    try:
        data = read_json(ACTIVITY_FILE)
        if not isinstance(data, list): data = []
        data.insert(0, {"time": datetime.datetime.now().strftime("%d.%m %H:%M"), "type": event_type, "text": text})
        if len(data) > 250: data = data[:250]
        save_json(ACTIVITY_FILE, data)
    except Exception as e:
        logger.error(f"Ошибка лога: {e}")

def validate_telegram_data(init_data: str, token: str) -> bool:
    try:
        parsed_data = dict(parse_qsl(init_data, keep_blank_values=True))
        if 'hash' not in parsed_data: return False
        received_hash = parsed_data.pop('hash')
        data_check_string = '\n'.join(f"{k}={v}" for k, v in sorted(parsed_data.items()))
        secret_key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        calculated_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
        return calculated_hash == received_hash
    except Exception: return False

async def verify_telegram_user(x_telegram_init_data: str = Header(None)):
    if not BOT_TOKEN: return {"id": 0, "username": "dev_mode"}
    if not x_telegram_init_data: raise HTTPException(status_code=403, detail="Отсутствует initData")
    if not validate_telegram_data(x_telegram_init_data, BOT_TOKEN): raise HTTPException(status_code=403, detail="Неверная подпись initData")
    parsed_data = dict(parse_qsl(x_telegram_init_data, keep_blank_values=True))
    if 'user' not in parsed_data: raise HTTPException(status_code=403, detail="Нет поля user в initData")
    return json.loads(parsed_data['user'])

def check_is_admin(user_id: int) -> bool:
    if str(user_id) == str(OWNER_ID): return True
    admins = read_json(ADMINS_FILE)
    return str(user_id) in admins

async def bg_notify_admin_new_request(user_id: int, full_name: str, username: str, role_name: str, req_id: str):
    if not BOT_TOKEN or not ADMIN_GROUP_ID: return
    try:
        session = AiohttpSession(proxy=PRIORITY_PROXY) if PRIORITY_PROXY else None
        bot = Bot(token=BOT_TOKEN, session=session)
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Одобрить", callback_data=f"approve_req_{req_id}")],
            [InlineKeyboardButton(text="❌ Отклонить", callback_data=f"reject_req_{req_id}")]
        ])
        text = f"🆕 <b>Новая заявка из WebApp!</b>\n\n👤 {full_name} (@{username})\n🎭 Роль: {role_name}\n📝 ID: <b>#{req_id}</b>"
        await asyncio.wait_for(bot.send_message(chat_id=ADMIN_GROUP_ID, text=text, parse_mode="HTML", reply_markup=kb), timeout=15.0)
        await bot.session.close()
    except Exception as e: logger.error(f"❌ Ошибка отправки админу: {e}")

async def bg_notify_user_status(user_id: int, text: str, reply_markup=None):
    if not BOT_TOKEN: return
    try:
        session = AiohttpSession(proxy=PRIORITY_PROXY) if PRIORITY_PROXY else None
        bot = Bot(token=BOT_TOKEN, session=session)
        await asyncio.wait_for(bot.send_message(chat_id=user_id, text=text, parse_mode="HTML", reply_markup=reply_markup), timeout=10.0)
        await bot.session.close()
    except Exception as e: logger.error(f"❌ Не удалось отправить юзеру {user_id}: {e}")

@app.get("/webapp")
async def serve_webapp():
    return FileResponse(BASE_DIR / "webapp.html")

@app.get("/api/profile")
@limiter.limit("30/minute")
async def get_profile(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    user_id = str(tg_user.get('id', 0))
    users = read_users()
    is_admin = check_is_admin(user_id)
    
    if user_id not in users:
        return {"status": "not_registered", "is_admin": is_admin, "user": {"id": user_id, "full_name": tg_user.get('first_name', 'Гость'), "role": "Нет", "rating": 0, "rest": False, "theme": "default", "avatar_emoji": "", "birthday": "", "custom_nickname": "", "fire_anim_disabled": False, "inventory": {}}}
        
    user_info = users[user_id]
    return {
        "status": "ok", "is_admin": is_admin,
        "registered": _viewer_registered(tg_user.get("id")),
        "user": {
            "registered": _viewer_registered(tg_user.get("id")),
            "id": user_id, "full_name": user_info.get("full_name", "Неизвестный"),
            "role": user_info.get("role", "0"),
            "rating": float(user_info.get("rating") or 0.0),
            "coins": float(user_info.get("coins") or 0.0),
            "purchased_title": user_info.get("purchased_title"),
            "title": _title_payload(user_info.get("purchased_title")),
            "rest": user_info.get("rest", False), "theme": user_info.get("theme", "default"),
            "avatar_emoji": user_info.get("avatar_emoji", ""), "birthday": user_info.get("birthday", ""),
            "custom_nickname": user_info.get("custom_nickname", ""),
            # 🆕 анимация огня (по умолчанию включена)
            "fire_anim_disabled": bool(user_info.get("fire_anim_disabled", False)),
            # 🆕 12.12.2026: инвентарь расходников (warn_immunity, cleanup_pass)
            "inventory": _inventory_payload(user_id)
        }
    }

@app.post("/api/update_profile")
@limiter.limit("10/minute")
async def update_profile(request: Request, data: UpdateProfileRequest, tg_user: dict = Depends(verify_telegram_user)):
    user_id = str(tg_user.get('id', 0))
    users = read_users()
    if user_id not in users: raise HTTPException(status_code=404, detail="Не найден")

    if data.theme is not None: users[user_id]['theme'] = data.theme
    if data.avatar_emoji is not None: users[user_id]['avatar_emoji'] = data.avatar_emoji
    # 🆕 глобальный флаг «отключить огонь»
    if data.fire_anim_disabled is not None:
        users[user_id]['fire_anim_disabled'] = bool(data.fire_anim_disabled)
    
    if data.custom_nickname is not None:
        nick = data.custom_nickname.strip()
        if len(nick) > 20: raise HTTPException(status_code=400, detail="Никнейм слишком длинный (макс 20)")
        users[user_id]['custom_nickname'] = nick

    if data.birthday is not None:
        if len(data.birthday) == 10: 
            try:
                y, m, d = data.birthday.split('-')
                users[user_id]['birthday'] = f"{d}.{m}"
            except: users[user_id]['birthday'] = data.birthday
        else: users[user_id]['birthday'] = data.birthday

    write_users(users)
    return {"status": "ok", "message": "Профиль обновлен"}

# 🆕 ЭНДПОИНТ ТОП-10
@app.get("/api/top_users")
@limiter.limit("20/minute")
async def get_top_users(request: Request, period: str = Query("week"), tg_user: dict = Depends(verify_telegram_user)):
    users_data = read_users()
    counts = {}
    
    if period == "week":
        message_counts = read_json(MESSAGE_COUNTS_FILE)
        for uid, data in message_counts.items():
            if isinstance(data, dict):
                counts[uid] = data.get('count', 0)
    elif period == "month":
        daily_counts = read_json(DAILY_COUNTS_FILE)
        today = datetime.datetime.now()
        for i in range(30):
            date_str = (today - datetime.timedelta(days=i)).strftime("%Y-%m-%d")
            day_data = daily_counts.get(date_str, {})
            for uid, cnt in day_data.items():
                counts[uid] = counts.get(uid, 0) + int(cnt)

    sorted_users = sorted(counts.items(), key=lambda x: x[1], reverse=True)[:10]
    
    result = []
    for uid, count in sorted_users:
        if count == 0: continue
        user_info = users_data.get(uid, {})
        name = user_info.get('custom_nickname') or user_info.get('full_name', f'User {uid}')
        result.append({"id": uid, "name": name, "username": user_info.get('username', ''), "count": count})

    # 🆕 08.12.2026: незарегистрированный видит только обезличенные числа
    try:
        from utils import privacy
        result = [privacy.mask_top_row(row, tg_user.get('id')) for row in result]
    except Exception as e:
        logger.error(f"top_users privacy: {e}")

    return {"status": "ok", "top": result}

@app.get("/api/my_stats")
@limiter.limit("20/minute")
async def get_my_stats(request: Request, mode: str = Query("weekly"), tg_user: dict = Depends(verify_telegram_user)):
    user_id = str(tg_user.get('id', 0))
    
    if mode == "weekly":
        norm_history = read_json(NORM_HISTORY_FILE)
        message_counts = read_json(MESSAGE_COUNTS_FILE)
        weekly_stats = []
        for week_start, data in sorted(norm_history.items())[-6:]: 
            if user_id in data:
                try:
                    start_dt = datetime.datetime.strptime(week_start, "%Y-%m-%d")
                    end_dt = start_dt + datetime.timedelta(days=6)
                    label = f"{start_dt.strftime('%d.%m')} - {end_dt.strftime('%d.%m')}"
                except Exception: label = week_start
                weekly_stats.append({"date": label, "count": data[user_id]})
        if user_id in message_counts:
            current_count = message_counts[user_id].get('count', 0)
            current_week_str = message_counts[user_id].get('week_start', '')
            if current_week_str and "-" in current_week_str:
                try:
                    start_dt = datetime.datetime.strptime(current_week_str, "%Y-%m-%d")
                    end_dt = start_dt + datetime.timedelta(days=6)
                    label = f"{start_dt.strftime('%d.%m')} - {end_dt.strftime('%d.%m')}"
                except Exception: label = "Текущая"
            else: label = "Текущая"
            weekly_stats.append({"date": label, "count": current_count})
        else:
            today = datetime.datetime.now()
            days_since_saturday = (today.weekday() - 5) % 7
            if days_since_saturday == 0 and today.hour < 21: days_since_saturday = 7
            saturday = today - datetime.timedelta(days=days_since_saturday)
            end_dt = saturday + datetime.timedelta(days=6)
            label = f"{saturday.strftime('%d.%m')} - {end_dt.strftime('%d.%m')}"
            weekly_stats.append({"date": label, "count": 0})
        return {"status": "ok", "stats": weekly_stats}

    elif mode == "daily":
        daily_data = read_json(DAILY_COUNTS_FILE)
        daily_stats = []
        today = datetime.datetime.now()
        for i in range(6, -1, -1):
            date_obj = today - datetime.timedelta(days=i)
            date_str = date_obj.strftime("%Y-%m-%d")
            display_date = date_obj.strftime("%d.%m")
            count = daily_data.get(date_str, {}).get(user_id, 0)
            daily_stats.append({"date": display_date, "count": count})
        return {"status": "ok", "stats": daily_stats}

@app.get("/api/roles")
@limiter.limit("30/minute")
async def get_roles(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    try:
        roles = read_json(ROLES_FILE)
        role_list = []
        for role_name, info in roles.items():
            if isinstance(info, dict):
                role_list.append({
                    "name": role_name, "id": info.get("id", 0), "status": info.get("status", "свободна"),
                    "owner_id": info.get("owner_id"), "season": info.get("season", "Без сезона"), "extra": info.get("extra", "")
                })
        # 🆕 08.12.2026: владелец роли и extra — только зарегистрированным/админам
        try:
            from utils import privacy
            role_list = [privacy.mask_role(role, tg_user.get('id')) for role in role_list]
        except Exception as e:
            logger.error(f"roles privacy: {e}")
        return {"status": "ok", "roles": role_list}
    except HTTPException:
        raise
    except Exception as e: raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/my_applications")
@limiter.limit("30/minute")
async def get_my_applications(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    user_id = str(tg_user.get('id', 0))
    requests_data = read_json(REQUESTS_FILE)
    my_apps = []
    for req_id, req in requests_data.items():
        if isinstance(req, dict) and str(req.get('user_id')) == user_id:
            my_apps.append({
                "id": req_id, "role_name": req.get("role_key"), "season": req.get("season"),
                "status": req.get("status"), "created_at": (req.get("created_at") or "")[:16].replace("T", " ")
            })
    my_apps = sorted(my_apps, key=lambda x: int(x['id']), reverse=True)
    return {"status": "ok", "applications": my_apps}

@app.post("/api/cancel_application")
@limiter.limit("5/minute")
async def cancel_my_application(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    user_id = str(tg_user.get('id', 0))
    requests_data = read_json(REQUESTS_FILE)
    req_to_delete = None
    for req_id, req in requests_data.items():
        if isinstance(req, dict) and str(req.get('user_id')) == user_id and req.get('status') == 'pending':
            req_to_delete = req_id
            break
    if req_to_delete:
        del requests_data[req_to_delete]
        save_json(REQUESTS_FILE, requests_data)
        log_activity_webapp("apply_rejected", f"Юзер отменил заявку #{req_to_delete}")
        return {"status": "ok", "message": "Заявка отменена"}
    raise HTTPException(status_code=404, detail="Активная заявка не найдена")

last_apply_time = {}

@app.post("/api/apply")
@limiter.limit("5/minute")
async def apply_for_role(request: Request, data: ApplyRequest, background_tasks: BackgroundTasks, tg_user: dict = Depends(verify_telegram_user)):
    try:
        user_id = str(tg_user.get('id', 0))
        now = time.time()
        if user_id in last_apply_time and now - last_apply_time[user_id] < 10:
            raise HTTPException(status_code=429, detail="Не так быстро! Подожди 10 секунд.")
        last_apply_time[user_id] = now

        username = tg_user.get('username', '')
        full_name = tg_user.get('first_name', '') + ' ' + tg_user.get('last_name', '')
        
        requests_data = read_json(REQUESTS_FILE)
        for req_id, req in requests_data.items():
            if isinstance(req, dict) and str(req.get('user_id')) == user_id and req.get('status') == 'pending':
                raise HTTPException(status_code=400, detail="У тебя уже есть висящая заявка.")

        roles_data = read_json(ROLES_FILE)
        if data.role_name not in roles_data: raise HTTPException(status_code=404, detail="Роль не найдена")
        
        role_info = roles_data[data.role_name]
        if role_info.get('status') != 'свободна':
            raise HTTPException(status_code=400, detail="Эту роль только что заняли! Выбери другую.")

        new_id = str(max([int(k) for k in requests_data.keys() if k.isdigit()] or [0]) + 1)
        new_request = {
            "user_id": int(user_id), "username": username, "full_name": full_name.strip(),
            "role_id": data.role_id, "role_key": data.role_name, "role": data.role_name, "role_name": data.role_name,
            "season": data.season, "position": "Участник", "status": "pending",
            "created_at": datetime.datetime.now().isoformat(), "closed_mode": False
        }
        requests_data[new_id] = new_request
        save_json(REQUESTS_FILE, requests_data)
        
        log_activity_webapp("apply_sent", f"Заявка на '{data.role_name}' от {full_name}")
        background_tasks.add_task(bg_notify_admin_new_request, user_id, full_name.strip(), username, data.role_name, new_id)
        
        return {"status": "ok", "message": "Заявка успешно подана!", "request_id": new_id}
    except HTTPException: raise
    except Exception as e: raise HTTPException(status_code=500, detail=f"Ошибка: {str(e)}")

@app.get("/api/admin/activity")
@limiter.limit("20/minute")
async def get_admin_activity(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    if not check_is_admin(tg_user.get('id')): raise HTTPException(status_code=403, detail="Доступ запрещен")
    data = read_json(ACTIVITY_FILE)
    if not isinstance(data, list): data = []
    return {"status": "ok", "activity": data[:250]}

@app.get("/api/admin/stats")
@limiter.limit("20/minute")
async def get_admin_stats(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    if not check_is_admin(tg_user.get('id')): raise HTTPException(status_code=403, detail="Доступ запрещен")
    users_data = read_users(); roles_data = read_json(ROLES_FILE); requests_data = read_json(REQUESTS_FILE); daily_counts = read_json(DAILY_COUNTS_FILE)
    total_users = len(users_data); rest_users = sum(1 for u in users_data.values() if isinstance(u, dict) and u.get('rest'))
    total_roles = len(roles_data); occupied_roles = sum(1 for r in roles_data.values() if isinstance(r, dict) and r.get('status') == 'занята'); free_roles = sum(1 for r in roles_data.values() if isinstance(r, dict) and r.get('status') == 'свободна')
    pending_requests = sum(1 for r in requests_data.values() if isinstance(r, dict) and r.get('status') == 'pending')
    chart_stats = []
    today = datetime.datetime.now()
    for i in range(6, -1, -1):
        date_obj = today - datetime.timedelta(days=i); date_str = date_obj.strftime("%Y-%m-%d"); display_date = date_obj.strftime("%d.%m")
        day_data = daily_counts.get(date_str, {}); total_msgs = sum(int(c) for c in day_data.values()) if isinstance(day_data, dict) else 0
        chart_stats.append({"date": display_date, "count": total_msgs})
    return {"status": "ok", "summary": {"total_users": total_users, "rest_users": rest_users, "total_roles": total_roles, "occupied_roles": occupied_roles, "free_roles": free_roles, "pending_requests": pending_requests}, "chart_stats": chart_stats}

@app.get("/api/admin/diag")
@limiter.limit("20/minute")
async def get_admin_diag(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    if not check_is_admin(tg_user.get('id')): raise HTTPException(status_code=403, detail="Доступ запрещен")

    api_uptime_sec = time.time() - API_START_TIME
    api_up = str(datetime.timedelta(seconds=int(api_uptime_sec)))

    bot_up = "Неизвестно"
    try:
        for proc in psutil.process_iter(['name', 'cmdline', 'create_time']):
            if proc.info['name'] in ['python.exe', 'python3.exe', 'pythonw.exe']:
                cmdline = proc.info['cmdline']
                if cmdline and any('main.py' in arg for arg in cmdline):
                    create_time = proc.info['create_time']
                    uptime_sec = time.time() - create_time
                    bot_up = str(datetime.timedelta(seconds=int(uptime_sec)))
                    break
    except Exception as e:
        logger.error(f"Ошибка поиска процесса бота: {e}")

    cpu = psutil.cpu_percent(interval=None)
    ram = psutil.virtual_memory().percent

    last_error = "Нет ошибок"
    if ERRORS_FILE.exists():
        try:
            with open(ERRORS_FILE, 'r', encoding='utf-8') as f:
                lines = f.readlines()
                if lines: last_error = lines[-1].strip()[:100]
        except: pass

    proxy_status = "✅ Задан" if PRIORITY_PROXY else "❌ Не задан"

    # 🆕 Реальные суммы за сутки (а не заглушка): stats_tracker хранит секунды по дням
    total_uptime = 0; total_bugtime = 0; total_downtime = 0
    try:
        from utils.stats_tracker import get_stats as _get_stats
        for _day, _vals in _get_stats(1):
            if isinstance(_vals, dict):
                total_uptime += int(_vals.get('uptime') or 0)
                total_bugtime += int(_vals.get('bugtime') or 0)
                total_downtime += int(_vals.get('downtime') or 0)
    except Exception as e:
        logger.warning(f"diag: stats_tracker недоступен: {e}")

    # 🆕 Фоновые задачи (очередь) + heartbeat бота
    background = {
        "queue": {"size": 0, "dropped": 0, "by_type": {}},
        "tasks": [],
        "heartbeat": None,
        "age_seconds": None,
    }
    try:
        from utils import task_queue as _task_queue
        background["queue"] = _task_queue.summary()
        background["tasks"] = [
            {"type": t.get("type"), "next_run_at": t.get("next_run_at")}
            for t in _task_queue.list_tasks(20)
        ]
    except Exception as e:
        logger.warning(f"diag: task_queue недоступен: {e}")

    try:
        from utils.console_feed import snapshot as _feed_snapshot
        _feed = _feed_snapshot() or {}
        background["heartbeat"] = _feed.get("heartbeat")
        background["age_seconds"] = _age_seconds(background["heartbeat"])
    except Exception as e:
        logger.warning(f"diag: console_feed недоступен: {e}")

    # 🆕 Лёгкая проверка целостности (без тяжёлого self-check)
    integrity = {"broken_json": 0, "roles_without_owner": 0, "pending_requests": 0}
    try:
        from config import USERS_GLOBAL_FILE as _USERS_GLOBAL_FILE
        _integrity_files = [
            str(_USERS_GLOBAL_FILE), str(ADMINS_FILE), str(USERS_FILE),
            str(ROLES_FILE), str(REQUESTS_FILE), str(MESSAGE_COUNTS_FILE),
        ]
        for _path in _integrity_files:
            if not os.path.exists(_path):
                continue
            try:
                with open(_path, 'r', encoding='utf-8') as _f:
                    json.load(_f)
            except Exception:
                integrity["broken_json"] += 1
    except Exception as e:
        logger.warning(f"diag: integrity-json: {e}")

    try:
        _roles = read_json(ROLES_FILE)
        if isinstance(_roles, dict):
            integrity["roles_without_owner"] = sum(
                1 for _info in _roles.values()
                if isinstance(_info, dict) and _info.get('status') == 'занята' and not _info.get('owner_id')
            )
    except Exception as e:
        logger.warning(f"diag: integrity-roles: {e}")

    try:
        _requests = read_json(REQUESTS_FILE)
        if isinstance(_requests, dict):
            integrity["pending_requests"] = sum(
                1 for _req in _requests.values()
                if isinstance(_req, dict) and _req.get('status') == 'pending'
            )
    except Exception as e:
        logger.warning(f"diag: integrity-requests: {e}")

    # 🆕 Пинг через прокси (короткий таймаут, чтобы не вешать дашборд)
    proxy_ping_ms = None
    proxy_error = None
    try:
        from config import PROXY_ENABLED as _PROXY_ENABLED, PRIORITY_PROXY as _PRIORITY_PROXY
        if _PROXY_ENABLED and _PRIORITY_PROXY:
            import aiohttp
            _started = time.time()
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4)) as _sess:
                async with _sess.get("https://api.telegram.org", proxy=_PRIORITY_PROXY) as _resp:
                    await _resp.read()
            proxy_ping_ms = int((time.time() - _started) * 1000)
    except Exception as e:
        proxy_ping_ms = None
        proxy_error = type(e).__name__
        logger.warning(f"diag: proxy ping: {proxy_error}")

    return {
        "status": "ok",
        "diag": {
            "bot_uptime": bot_up, "api_uptime": api_up, "cpu": cpu, "ram": ram,
            "last_error": last_error, "proxy": proxy_status,
            "uptime_stats": {"uptime": total_uptime, "bugtime": total_bugtime, "downtime": total_downtime},
            "background": background,
            "integrity": integrity,
            "proxy_ping_ms": proxy_ping_ms,
            "proxy_error": proxy_error,
        }
    }


# ============================================================
# 🆕 ДИАГ-ГРАФИК: день / неделя / месяц
# ============================================================

def _to_int(value) -> int:
    """Мягкое приведение к int (данные в JSON бывают строками/None)."""
    try:
        return int(float(value))
    except (ValueError, TypeError):
        return 0


def _parse_date_key(value):
    """YYYY-MM-DD → date (или None, если ключ мусорный)."""
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return None


@app.get("/api/admin/diag/uptime_chart")
@limiter.limit("30/minute")
async def get_admin_uptime_chart(request: Request, period: str = Query("day"),
                                 tg_user: dict = Depends(verify_telegram_user)):
    """🆕 08.12.2026: график Uptime/Downtime/Bugtime (не сообщений)."""
    if not check_is_admin(tg_user.get('id')): raise HTTPException(status_code=403, detail="Доступ запрещен")
    if period not in ("day", "week", "month"):
        raise HTTPException(status_code=400, detail="period должен быть day|week|month")

    from utils import stats_tracker

    if period == "day":
        rows = stats_tracker.get_hourly_stats(24)
        labels = [key[11:16] for key, _ in rows]
    else:
        days = 7 if period == "week" else 30
        rows = stats_tracker.get_daily_stats(days)
        labels = []
        for key, _ in rows:
            try:
                labels.append(datetime.date.fromisoformat(key).strftime("%d.%m"))
            except (ValueError, TypeError):
                labels.append(str(key))

    series = {"uptime": [], "downtime": [], "bugtime": []}
    for _, day in rows:
        for name in series:
            series[name].append(round(float(day.get(name, 0)) / 60.0, 1))

    return {"status": "ok", "period": period, "unit": "minutes",
            "labels": labels, "series": series}


# ============================================================
# 🆕 ДИАГ-ДЕЙСТВИЯ (только rank 1)
# ============================================================

def _require_owner_rank(tg_user: dict) -> int:
    """Действия диагностики — только владелец (rank 1)."""
    try:
        from utils.parsers import get_admin_rank
        user_id = int(tg_user.get("id", 0))
        rank = get_admin_rank(user_id, WEBAPP_CHAT_ID)
    except Exception as e:
        logger.error(f"diag action: rank check failed: {e}")
        rank = 0
    if rank != 1:
        raise HTTPException(status_code=403, detail="Действия доступны только владельцу (rank 1)")
    return int(tg_user.get("id", 0))


# ============================================================
# 🆕 12.12.2026: РЕДАКТОР ЭКОНОМИКИ (только rank 1)
# ============================================================

@app.get("/api/admin/economy")
@limiter.limit("60/minute")
async def admin_economy_get(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    _require_owner_rank(tg_user)
    try:
        from utils import economy_config
        return {"status": "ok", "config": economy_config.load_config()}
    except Exception as e:
        logger.error(f"admin_economy_get: {e}")
        raise HTTPException(status_code=500, detail="Не удалось прочитать конфиг экономики")


@app.put("/api/admin/economy")
@limiter.limit("10/minute")
async def admin_economy_put(request: Request, payload: dict = Body(...),
                            tg_user: dict = Depends(verify_telegram_user)):
    _require_owner_rank(tg_user)
    try:
        from utils import economy_config
        raw = payload.get("config") if isinstance(payload.get("config"), dict) else payload
        if not isinstance(raw, dict):
            raise HTTPException(status_code=400, detail="Конфиг должен быть объектом JSON")
        try:
            economy_config.save_config(raw)
        except (ValueError, TypeError) as e:
            raise HTTPException(status_code=400, detail=str(e))
        return {"status": "ok", "config": economy_config.load_config()}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"admin_economy_put: {e}")
        raise HTTPException(status_code=500, detail="Не удалось сохранить конфиг экономики")


@app.post("/api/admin/diag/action")
@limiter.limit("10/minute")
async def admin_diag_action(request: Request, data: DiagActionRequest,
                            tg_user: dict = Depends(verify_telegram_user)):
    """🆕 08.12.2026: действия бота выполняет отдельный watcher (2 c), здесь только постановка."""
    uid = _require_owner_rank(tg_user)
    action = (data.action or "").strip().lower()

    if action == "restart_api":
        try:
            from handlers.diagnostic_commands import _restart_webapp_process
        except Exception as e:
            return {"status": "error", "action": action,
                    "error": f"импорт: {type(e).__name__}: {e}"}
        try:
            ok = _restart_webapp_process()
        except Exception as e:
            logger.error(f"diag action restart_api: {e}")
            return {"status": "error", "action": action,
                    "error": f"{type(e).__name__}: {e}"}
        return {"status": "ok", "action": action, "restarted": bool(ok)}

    from utils.bot_command_watcher import ACTIONS, submit

    if action not in ACTIONS:
        raise HTTPException(status_code=400, detail=f"Неизвестное действие: {action}")

    try:
        queued = submit(action, uid)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"diag action submit: {e}")
        raise HTTPException(status_code=500, detail=f"Не удалось поставить команду: {e}")

    return {"status": "queued", **queued}


@app.get("/api/admin/diag/action/status")
@limiter.limit("120/minute")
async def admin_diag_action_status(request: Request, id: str = Query(...),
                                   tg_user: dict = Depends(verify_telegram_user)):
    """Статус выполнения команды. WebApp опрашивает до 15 c."""
    _require_owner_rank(tg_user)

    from utils.bot_command_watcher import get_result

    result = get_result(id)
    if not result:
        return {"status": "pending", "id": id}
    return result


# ============================================================
# 🆕 11.12.2026: МЕНЕДЖЕР-БОТ (третий бот) — только через API
# ============================================================

_MANAGER_FIELDS = {
    'cleanup_day': (int, 0, 6), 'cleanup_hour': (int, 0, 23),
    'cleanup_duration_hours': (int, 1, 24),
    'messages_norm': (int, 0, 10000), 'messages_norm_low': (int, 0, 10000),
    'ai_moderation_enabled': (bool, None, None),
    'cheats_enabled': (bool, None, None),
    'norm_auto_message_enabled': (bool, None, None),
    'checknorm_time_window_enabled': (bool, None, None),
    'flood_created_at': (str, None, None),
}
_manager_bot_instance = None


def _manager_token() -> str:
    """🆕 12.12.2026: нормализуем кавычки/пробелы из .env."""
    raw = os.getenv('MANAGER_BOT_TOKEN', '') or ''
    token = raw.strip().strip('"').strip("'").strip()
    if token != raw:
        logger.warning("manager: MANAGER_BOT_TOKEN содержал пробелы/кавычки — нормализован")
    return token


def _token_fingerprint(token: str) -> str:
    if not token:
        return 'empty'
    return f"len={len(token)}, sha8={hashlib.sha256(token.encode()).hexdigest()[:8]}"


def _flood_settings_path(chat_id: int) -> Path:
    return Path(_get_flood_system_dir(chat_id)) / 'system_settings.json'


def _manager_settings(chat_id: int) -> dict:
    from utils.settings_utils import DEFAULT_SETTINGS
    path = _flood_settings_path(chat_id)
    data = read_json(path)
    merged = dict(DEFAULT_SETTINGS)
    if isinstance(data, dict):
        merged.update(data)
    merged.setdefault('flood_created_at', datetime.date.today().isoformat())
    return merged


def _validate_manager_settings(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="settings должен быть объектом")
    clean = {}
    for key, value in payload.items():
        if key not in _MANAGER_FIELDS:
            continue
        typ, lo, hi = _MANAGER_FIELDS[key]
        if typ is bool:
            if not isinstance(value, bool):
                raise HTTPException(status_code=400, detail=f"{key}: нужно true/false")
            clean[key] = value
        elif typ is int:
            try:
                num = int(value)
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail=f"{key}: нужно число")
            if (lo is not None and num < lo) or (hi is not None and num > hi):
                raise HTTPException(status_code=400, detail=f"{key}: допустимо {lo}..{hi}")
            clean[key] = num
        else:
            try:
                datetime.date.fromisoformat(str(value))
            except (ValueError, TypeError):
                raise HTTPException(status_code=400, detail=f"{key}: нужен YYYY-MM-DD")
            clean[key] = str(value)
    return clean


async def _manager_bot():
    global _manager_bot_instance
    token = _manager_token()
    if not token:
        return None
    if _manager_bot_instance is None:
        session = AiohttpSession(proxy=PRIORITY_PROXY) if PRIORITY_PROXY else None
        _manager_bot_instance = Bot(token=token, session=session)
    return _manager_bot_instance


async def _manager_auth(authorization: str = Header(None), init_data: str = Header(None, alias="X-Telegram-Init-Data"),
                        init_data_q: str = Query(None, alias="init_data")):
    """Bearer (бот) или initData (WebApp, подпись токеном менеджера)."""
    token = _manager_token()
    if not token:
        raise HTTPException(status_code=503, detail="MANAGER_BOT_TOKEN не задан")
    if authorization and authorization.lower().startswith("bearer "):
        provided = authorization.split(" ", 1)[1]
        if not hmac.compare_digest(provided, token):
            logger.warning(
                f"manager auth: неверный Bearer (expected[{_token_fingerprint(token)}], "
                f"got[{_token_fingerprint(provided)}])"
            )
            raise HTTPException(status_code=401, detail="Неверный токен менеджера (сверь MANAGER_BOT_TOKEN в .env)")
        return {"mode": "bot", "user": None}
    raw = init_data or init_data_q
    if not raw:
        raise HTTPException(status_code=401, detail="Нужен Bearer или X-Telegram-Init-Data")
    if not validate_telegram_data(raw, token):
        raise HTTPException(status_code=403, detail="Неверная подпись initData")
    parsed = dict(parse_qsl(raw, keep_blank_values=True))
    try:
        user = json.loads(parsed.get("user") or "{}")
    except json.JSONDecodeError:
        raise HTTPException(status_code=403, detail="Некорректный user в initData")
    return {"mode": "webapp", "user": user}


async def _require_creator(chat_id: int, user_id: int) -> None:
    bot = await _manager_bot()
    if bot is None:
        raise HTTPException(status_code=503, detail="Менеджер-бот не настроен")
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except Exception as e:
        logger.warning(f"manager: get_chat_member {chat_id}/{user_id}: {e}")
        raise HTTPException(status_code=403, detail="Не удалось проверить владельца чата")
    if getattr(member, "status", None) != "creator":
        raise HTTPException(status_code=403, detail="Только владелец чата")


@app.get("/manager")
async def serve_manager_webapp():
    return FileResponse(BASE_DIR / "src" / "manager_webapp.html")


@app.get("/api/manager/floods")
@limiter.limit("30/minute")
async def manager_floods(request: Request, auth: dict = Depends(_manager_auth)):
    """🆕 12.12.2026: dirs основного бота + реестр, дедуп; не зависим от my_chat_member."""
    found = {}

    base = DATA_DIR / "flood_personal"
    dirs_count = 0
    if base.exists():
        for item in sorted(base.iterdir()):
            if item.is_dir() and item.name.lstrip("-").isdigit():
                try:
                    chat_id = int(item.name)
                except ValueError:
                    continue
                if chat_id >= 0:
                    continue
                found[chat_id] = {"chat_id": chat_id, "title": f"Флуд {chat_id}"}
                dirs_count += 1

    registry_count = 0
    registry_file = DATA_DIR / "system" / "floods_registry.json"
    registry = read_json(registry_file)
    if isinstance(registry, dict):
        for raw_id, info in registry.items():
            try:
                chat_id = int(raw_id)
            except (TypeError, ValueError):
                continue
            if chat_id >= 0:
                continue
            title = None
            if isinstance(info, dict):
                title = info.get("title") or info.get("name")
            found.setdefault(chat_id, {"chat_id": chat_id, "title": title or f"Флуд {chat_id}"})
            if isinstance(info, dict) and info.get("title"):
                found[chat_id]["title"] = info["title"]
            registry_count += 1

    floods = [found[key] for key in sorted(found)]
    logger.info(
        f"manager floods: dirs={dirs_count}, registry={registry_count}, total={len(floods)}"
    )
    return {"floods": floods}


@app.get("/api/manager/get_settings")
@limiter.limit("60/minute")
async def manager_get_settings(request: Request, chat_id: int = Query(...), auth: dict = Depends(_manager_auth)):
    if chat_id >= 0:
        raise HTTPException(status_code=400, detail="chat_id должен быть отрицательным")
    if auth["mode"] == "webapp":
        await _require_creator(chat_id, int(auth["user"].get("id", 0)))
    return {"ok": True, "chat_id": chat_id, "settings": _manager_settings(chat_id)}


@app.post("/api/manager/update_settings")
@limiter.limit("30/minute")
async def manager_update_settings(request: Request, payload: dict = Body(...), auth: dict = Depends(_manager_auth)):
    chat_id = payload.get("chat_id")
    try:
        chat_id = int(chat_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="chat_id обязателен")
    if chat_id >= 0:
        raise HTTPException(status_code=400, detail="chat_id должен быть отрицательным")
    if auth["mode"] == "webapp":
        await _require_creator(chat_id, int(auth["user"].get("id", 0)))

    updates = _validate_manager_settings(payload.get("settings") or {})
    current = _manager_settings(chat_id)
    current.update(updates)
    if not parsers_save_json(_flood_settings_path(chat_id), current):
        raise HTTPException(status_code=500, detail="Не удалось сохранить настройки")
    return {"ok": True, "chat_id": chat_id, "settings": current}


@app.get("/api/admin/logs", response_class=PlainTextResponse)
@limiter.limit("10/minute")
async def get_admin_logs(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    if not check_is_admin(tg_user.get('id')): raise HTTPException(status_code=403, detail="Доступ запрещен")
    if not ERRORS_FILE.exists(): return "Файл ошибок пуст."
    try:
        with open(ERRORS_FILE, 'r', encoding='utf-8') as f:
            lines = f.readlines()
        return "".join(lines[-50:])
    except: return "Ошибка чтения лога."

@app.get("/api/admin/requests")
@limiter.limit("30/minute")
async def get_admin_requests(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    if not check_is_admin(tg_user.get('id')): raise HTTPException(status_code=403, detail="Доступ запрещен")
    requests_data = read_json(REQUESTS_FILE); pending = []
    for req_id, req in requests_data.items():
        if isinstance(req, dict) and req.get('status') == 'pending':
            pending.append({"id": req_id, "full_name": req.get('full_name'), "username": req.get('username'), "role_name": req.get('role_key'), "season": req.get('season'), "created_at": req.get('created_at')[:16].replace("T", " ")})
    return {"status": "ok", "requests": pending}

@app.post("/api/admin/approve")
@limiter.limit("10/minute")
async def admin_approve(request: Request, data: AdminActionRequest, background_tasks: BackgroundTasks, tg_user: dict = Depends(verify_telegram_user)):
    if not check_is_admin(tg_user.get('id')): raise HTTPException(status_code=403, detail="Доступ запрещен")
    requests_data = read_json(REQUESTS_FILE); roles_data = read_json(ROLES_FILE); users_data = read_users()
    req_id = data.req_id
    if req_id not in requests_data or requests_data[req_id].get('status') != 'pending': raise HTTPException(status_code=400, detail="Заявка не найдена")
    req = requests_data[req_id]; role_name = req.get('role_key'); user_id = str(req.get('user_id'))
    if role_name not in roles_data: raise HTTPException(status_code=404, detail="Роль не найдена")
    roles_data[role_name]['status'] = 'занята'; roles_data[role_name]['owner_id'] = int(user_id); roles_data[role_name]['username'] = req.get('username'); save_json(ROLES_FILE, roles_data)
    if user_id in users_data: users_data[user_id]['role'] = role_name; write_users(users_data)
    requests_data[req_id]['status'] = 'approved'; save_json(REQUESTS_FILE, requests_data)
    log_activity_webapp("apply_approved", f"Одобрена заявка #{req_id} на '{role_name}' для {req.get('full_name')}")
    
    # 🆕 Новое уведомление с кнопками
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📝 Заполнить профиль", callback_data="post_approve_fill")],
        [InlineKeyboardButton(text="⏭️ Пропустить", callback_data="post_approve_skip")]
    ])
    text = (
        f"🎉 <b>Твоя заявка одобрена!</b>\n\n"
        f"🎭 Роль: <b>{role_name}</b>\n"
        f"🔖 Юзернейм: @{req.get('username')}\n\n"
        f"Для получения ссылки на чат, пожалуйста, заполни профиль (дату рождения). Это займет 10 секунд."
    )
    background_tasks.add_task(bg_notify_user_status, int(user_id), text, kb)
    return {"status": "ok", "message": "Заявка одобрена"}

@app.post("/api/admin/reject")
@limiter.limit("10/minute")
async def admin_reject(request: Request, data: AdminActionRequest, background_tasks: BackgroundTasks, tg_user: dict = Depends(verify_telegram_user)):
    if not check_is_admin(tg_user.get('id')): raise HTTPException(status_code=403, detail="Доступ запрещен")
    requests_data = read_json(REQUESTS_FILE); req_id = data.req_id
    if req_id not in requests_data or requests_data[req_id].get('status') != 'pending': raise HTTPException(status_code=400, detail="Заявка не найдена")
    req = requests_data[req_id]; role_name = req.get('role_key'); user_id = str(req.get('user_id'))
    requests_data[req_id]['status'] = 'rejected'; save_json(REQUESTS_FILE, requests_data)
    log_activity_webapp("apply_rejected", f"Отклонена заявка #{req_id} на '{role_name}' от {req.get('full_name')}")
    text = f"❌ <b>Ваша заявка на роль \"{role_name}\" отклонена.</b>"
    background_tasks.add_task(bg_notify_user_status, int(user_id), text)
    return {"status": "ok", "message": "Заявка отклонена"}

# ============================================================
# 🏆 З3: РЕЙТИНГ И МАГАЗИН ТИТУЛОВ
# ============================================================

class BuyTitleRequest(BaseModel):
    title: str = ""
    key: str = ""


def _viewer_registered(user_id) -> bool:
    """🆕 08.12.2026: зарегистрирован = есть роль."""
    try:
        from utils import privacy
        return privacy.is_registered(user_id)
    except Exception:
        return False


def _title_payload(title_key):
    if not title_key:
        return None
    try:
        from utils import economy
        t = economy.get_title_by_key(title_key)
        if not t:
            return None
        return {"key": title_key, "name": t["name"], "emoji": t["emoji"], "css": t["css"]}
    except Exception:
        return None


def _inventory_payload(user_id):
    """🆕 12.12.2026: инвентарь расходников для /api/profile."""
    try:
        from utils import economy
        return economy.get_inventory(int(user_id))
    except Exception as e:
        logger.warning(f"profile inventory: {e}")
        return {}


@app.get("/api/rating/top")
@limiter.limit("60/minute")
async def rating_top(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    try:
        from utils import economy
        top = economy.top_by_rating(limit=10)
    except Exception as e:
        logger.error(f"rating_top: {e}")
        top = []

    me = str(tg_user.get("id", 0))
    place = next((i + 1 for i, row in enumerate(top) if str(row["id"]) == me), None)
    my = next((row for row in top if str(row["id"]) == me), None)

    # 🆕 08.12.2026: чужие ники/монеты/титулы скрываем от незарегистрированных
    try:
        from utils import privacy
        top = [privacy.mask_top_row(row, tg_user.get("id")) for row in top]
    except Exception as e:
        logger.error(f"rating privacy: {e}")

    return {
        "status": "ok",
        "top": top,
        "my_place": place,
        "me": my,
        "coins": (my or {}).get("coins", 0.0),
    }


@app.get("/api/shop/titles")
@limiter.limit("60/minute")
async def shop_titles(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    try:
        from utils import economy
        from utils.settings_utils import get_setting
        uid = int(tg_user.get("id", 0))
        titles = economy.titles_for_shop(uid)
        balance = economy.get_balance(uid)
        cheats_enabled = bool(get_setting('cheats_enabled', False))
        items = economy.items_for_shop(uid) if cheats_enabled else []
    except Exception as e:
        logger.error(f"shop_titles: {e}")
        titles, items, balance = [], [], None
        cheats_enabled = False

    return {
        "status": "ok",
        "titles": titles,
        "items": items,
        "cheats_enabled": cheats_enabled,
        "coins": (balance or {}).get("coins", 0.0),
        "owned": (balance or {}).get("purchased_title"),
    }


@app.post("/api/shop/buy")
@limiter.limit("10/minute")
async def shop_buy(request: Request, data: BuyTitleRequest,
                   tg_user: dict = Depends(verify_telegram_user)):
    key = (data.key or data.title or "").strip()
    uid = int(tg_user.get("id", 0))

    try:
        from utils import economy
        from utils.settings_utils import get_setting
        item_key = economy.resolve_item_key(key)
    except Exception as e:
        logger.error(f"shop_buy: {e}")
        raise HTTPException(status_code=500, detail="Ошибка покупки")

    if item_key:
        if not bool(get_setting('cheats_enabled', False)):
            raise HTTPException(status_code=400, detail="В этом флуде читы запрещены")
        try:
            ok, payload = economy.buy_item(uid, item_key)
        except Exception as e:
            logger.error(f"shop_buy(item): {e}")
            raise HTTPException(status_code=500, detail="Ошибка покупки")
    else:
        try:
            ok, payload = economy.buy_title(uid, key)
        except Exception as e:
            logger.error(f"shop_buy: {e}")
            raise HTTPException(status_code=500, detail="Ошибка покупки")

    if not ok:
        raise HTTPException(status_code=400, detail=str(payload))
    return {"status": "ok", "purchase": payload}


# ============================================================
# 🖥️ P5: КОНСОЛЬ НАБЛЮДЕНИЯ (только rank 1-2)
# ============================================================

def _require_console_admin(tg_user: dict) -> int:
    try:
        from utils.parsers import get_admin_rank
        rank = get_admin_rank(int(tg_user.get("id", 0)), WEBAPP_CHAT_ID)
    except Exception as e:
        logger.error(f"console: rank check failed: {e}")
        rank = 0
    if rank not in (1, 2):
        raise HTTPException(status_code=403, detail="Консоль доступна только владельцу/админу (rank 1-2)")
    return rank


def _console_feed_snapshot() -> dict:
    try:
        from utils.console_feed import snapshot
        return snapshot()
    except Exception as e:
        logger.error(f"console: feed read failed: {e}")
        return {"recent_messages": [], "fsm": {}, "heartbeat": None}


@app.get("/api/console/status")
@limiter.limit("60/minute")
async def console_status(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    _require_console_admin(tg_user)

    feed = _console_feed_snapshot()
    heartbeat = feed.get("heartbeat")

    from config import PROXY_ENABLED as _PROXY_ENABLED
    PROXY_ENABLED = _PROXY_ENABLED

    uptime_seconds = 0
    try:
        from utils.stats_tracker import get_stats
        today = get_stats(1)
        if today and today[-1][1]:
            uptime_seconds = int(today[-1][1].get("uptime", 0))
    except Exception as e:
        logger.warning(f"console/status stats: {e}")

    proxy = {"enabled": bool(PROXY_ENABLED), "url": PRIORITY_PROXY, "ping_ms": None}
    if PROXY_ENABLED and PRIORITY_PROXY:
        try:
            import aiohttp
            started = time.time()
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4)) as s:
                async with s.get("https://api.telegram.org", proxy=PRIORITY_PROXY) as r:
                    await r.read()
            proxy["ping_ms"] = int((time.time() - started) * 1000)
        except Exception as e:
            proxy["ping_ms"] = None
            proxy["error"] = type(e).__name__

    return {
        "status": "ok",
        "uptime_seconds": uptime_seconds,
        "heartbeat": heartbeat,
        "heartbeat_age_seconds": _age_seconds(heartbeat),
        "proxy": proxy,
        "fsm_active": len(feed.get("fsm") or {}),
        "pid": os.getpid(),
        "bot_time": datetime.datetime.now().strftime("%H:%M:%S"),
    }


def _age_seconds(iso_ts):
    if not iso_ts:
        return None
    try:
        dt = datetime.datetime.fromisoformat(str(iso_ts))
        return int((datetime.datetime.now() - dt).total_seconds())
    except Exception:
        return None


@app.get("/api/console/errors")
@limiter.limit("60/minute")
async def console_errors(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    _require_console_admin(tg_user)
    lines = []
    try:
        with open(ERRORS_FILE, "r", encoding="utf-8", errors="replace") as f:
            raw = [ln.rstrip() for ln in f.readlines() if ln.strip()]
        lines = raw[-10:]
    except FileNotFoundError:
        lines = []
    except Exception as e:
        logger.error(f"console/errors: {e}")
    return {"status": "ok", "errors": lines}


@app.get("/api/console/fsm_sessions")
@limiter.limit("60/minute")
async def console_fsm_sessions(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    _require_console_admin(tg_user)
    feed = _console_feed_snapshot()
    now = time.time()
    sessions = []
    for uid, info in (feed.get("fsm") or {}).items():
        if not isinstance(info, dict):
            continue
        sessions.append({
            "user_id": uid,
            "state": info.get("state"),
            "chat_id": info.get("chat_id"),
            "age_seconds": int(now - float(info.get("ts", now))),
        })
    sessions.sort(key=lambda s: s["age_seconds"])
    return {"status": "ok", "sessions": sessions[:20]}


@app.get("/api/console/requests_queue")
@limiter.limit("60/minute")
async def console_requests_queue(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    _require_console_admin(tg_user)
    pending = []
    try:
        data = read_json(REQUESTS_FILE)
        for req_id, req in (data or {}).items():
            if isinstance(req, dict) and req.get("status") == "pending":
                pending.append({
                    "id": req_id,
                    "username": req.get("username"),
                    "full_name": req.get("full_name"),
                    "role": req.get("role_key") or req.get("role"),
                })
    except Exception as e:
        logger.error(f"console/requests_queue: {e}")
    return {"status": "ok", "count": len(pending), "requests": pending[:15]}


@app.get("/api/console/system_load")
@limiter.limit("60/minute")
async def console_system_load(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    _require_console_admin(tg_user)
    try:
        cpu = psutil.cpu_percent(interval=None)
        mem = psutil.virtual_memory()
        proc = psutil.Process(os.getpid())
        load = {
            "cpu_percent": cpu,
            "ram_percent": mem.percent,
            "ram_used_mb": round(mem.used / 1024 / 1024),
            "ram_total_mb": round(mem.total / 1024 / 1024),
            "process_ram_mb": round(proc.memory_info().rss / 1024 / 1024, 1),
            "threads": proc.num_threads(),
        }
    except Exception as e:
        logger.error(f"console/system_load: {e}")
        load = {"error": str(e)}
    return {"status": "ok", "load": load}


@app.get("/api/console/recent_messages")
@limiter.limit("60/minute")
async def console_recent_messages(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    _require_console_admin(tg_user)
    feed = _console_feed_snapshot()
    return {"status": "ok", "messages": (feed.get("recent_messages") or [])[:5]}


@app.get("/api/console/background_tasks")
@limiter.limit("60/minute")
async def console_background_tasks(request: Request, tg_user: dict = Depends(verify_telegram_user)):
    _require_console_admin(tg_user)
    feed = _console_feed_snapshot()
    age = _age_seconds(feed.get("heartbeat"))

    # ⚠️ main.py-циклы живут в другом процессе/не пишут heartbeat.
    # Показываем честно то, что видно: бот жив, если heartbeat свежий.
    tasks = [
        {
            "name": "bot (обработка update)",
            "status": "alive" if age is not None and age < 300 else "unknown",
            "last_seen_seconds": age,
        },
        {
            "name": "self-check (раз в час)",
            "status": "alive" if age is not None and age < 3600 else "unknown",
            "last_seen_seconds": age,
        },
        {
            "name": "фоновые циклы main.py",
            "status": "not_observable",
            "last_seen_seconds": None,
        },
    ]
    return {"status": "ok", "tasks": tasks}


if __name__ == "__main__":
    logger.info("🚀 Запуск FastAPI на http://127.0.0.1:25000")
    uvicorn.run(app, host="127.0.0.1", port=8080)