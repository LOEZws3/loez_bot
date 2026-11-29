"""
Тотальный Self-Check (P3).

Проверяет целостность данных, размеры файлов, расхождения users/roles,
бэкапы, прокси, зависшие заявки, ресты и т.д. Возвращает структурированный
результат: {'critical': [...], 'warnings': [...], 'ok': [...], 'stats': {...}}.

Запуск:
  • вручную из /diag (кнопка «🔍 Self-Check»);
  • раз в час фоновым циклом (запускается из middleware при первом update).
"""

import asyncio
import datetime
import glob
import logging
import os

from config import (
    DATA_DIR, GENERAL_CHAT_ID, GENERAL_FLOOD_INFO_DIR, FLOODS_REGISTRY_FILE,
    get_flood_dir, get_flood_system_dir,
)
from utils import parsers

logger = logging.getLogger(__name__)

BACKUP_DIR = r"C:\Users\olika\PyCharmMiscProject\backup"
SELF_CHECK_INTERVAL_SECONDS = 60 * 60

CRITICAL = 'critical'
WARNING = 'warning'
OK = 'ok'


# ============================================================
# ВСПОМОГАТЕЛЬНОЕ
# ============================================================

def _flood_ids() -> list:
    """GENERAL + все флуды из реестра."""
    ids = {str(GENERAL_CHAT_ID)}
    try:
        data = parsers.load_json(FLOODS_REGISTRY_FILE, default={})
        if isinstance(data, dict):
            ids.update(str(v) for v in data.values())
    except Exception as e:
        logger.warning(f"Self-check: не прочитал реестр флудов: {e}")
    result = []
    for chat_id in sorted(ids):
        try:
            result.append(int(chat_id))
        except (ValueError, TypeError):
            continue
    return result


def _read(path: str):
    """Возвращает (data, error)."""
    try:
        return parsers.load_json(path, default=None), None
    except Exception as e:
        return None, str(e)


def _add(result: dict, level: str, message: str):
    result[level].append(message)


# ============================================================
# ПРОВЕРКИ
# ============================================================

def _check_json_integrity(result: dict):
    """1. Все JSON читаются, нет битых."""
    files = [
        os.path.join(GENERAL_FLOOD_INFO_DIR, 'users_global.json'),
        os.path.join(GENERAL_FLOOD_INFO_DIR, 'admins_global.json'),
        os.path.join(GENERAL_FLOOD_INFO_DIR, 'system_settings.json'),
        FLOODS_REGISTRY_FILE,
    ]
    for chat_id in _flood_ids():
        flood_dir = get_flood_dir(chat_id)
        flood_sys = get_flood_system_dir(chat_id)
        files += [
            os.path.join(flood_dir, 'users.json'),
            os.path.join(flood_dir, 'admins.json'),
            os.path.join(flood_dir, 'roles_status.json'),
            os.path.join(flood_dir, 'message_counts.json'),
            os.path.join(flood_dir, 'daily_counts.json'),
            os.path.join(flood_sys, 'requests.json'),
            os.path.join(flood_sys, 'warns.json'),
            os.path.join(flood_sys, 'norm_history.json'),
            os.path.join(flood_sys, 'free_role_ids.json'),
            os.path.join(flood_sys, 'leftdata.json'),
        ]

    bad = []
    for path in files:
        if not os.path.exists(path):
            continue
        try:
            with open(path, 'r', encoding='utf-8') as f:
                import json as _json
                _json.load(f)
        except Exception as e:
            bad.append(f"{os.path.relpath(path, DATA_DIR)}: {e}")

    if bad:
        _add(result, CRITICAL, "Битые JSON: " + "; ".join(bad))
    else:
        _add(result, OK, "Все JSON читаются")
    result['stats']['json_files'] = len([p for p in files if os.path.exists(p)])


def _check_file_sizes(result: dict):
    """2. Размеры счётчиков."""
    for chat_id in _flood_ids():
        checks = [
            (os.path.join(get_flood_dir(chat_id), 'message_counts.json'), 1024 * 1024, "message_counts"),
            (os.path.join(get_flood_dir(chat_id), 'daily_counts.json'), 500 * 1024, "daily_counts"),
        ]
        for path, limit, name in checks:
            if not os.path.exists(path):
                continue
            size = os.path.getsize(path)
            if size > limit:
                _add(result, WARNING,
                     f"{name}.json ({chat_id}) раздулся: {size / 1024:.0f} КБ (лимит {limit // 1024} КБ)")


def _check_users_vs_roles(result: dict):
    """3. Юзер с ролью без записи в roles_status, и наоборот."""
    for chat_id in _flood_ids():
        users = parsers.load_users(chat_id)
        roles = parsers.load_roles_status(chat_id)
        if not users and not roles:
            continue

        owners = {}
        for role_key, info in roles.items():
            if isinstance(info, dict) and info.get('owner_id'):
                owners[int(info['owner_id'])] = role_key

        problems = []
        for uid_str, user in users.items():
            role = (user or {}).get('role')
            if not role or str(role) == '0':
                continue
            if str(uid_str) not in {str(k) for k in owners}:
                # роли в users хранятся названием — сверяем «мягко»
                problems.append(f"user {uid_str}: role='{role}' без owner-записи")

        if problems:
            _add(result, WARNING, f"[{chat_id}] Расхождения users/roles: {len(problems)} "
                                  f"(напр. {problems[0]})")


def _check_backups(result: dict):
    """4. Последний бэкап старше 24 часов."""
    try:
        files = glob.glob(os.path.join(BACKUP_DIR, 'loez_backup_*.zip'))
    except Exception:
        files = []

    if not files:
        _add(result, WARNING, "Бэкапов не найдено")
        result['stats']['backup_age_hours'] = None
        return

    newest = max(files, key=os.path.getmtime)
    age_h = (datetime.datetime.now().timestamp() - os.path.getmtime(newest)) / 3600
    result['stats']['backup_age_hours'] = round(age_h, 1)
    if age_h > 24:
        _add(result, WARNING, f"Последний бэкап {age_h:.1f} ч назад (>24 ч)")
    else:
        _add(result, OK, f"Бэкап свежий ({age_h:.1f} ч)")


async def _check_proxy(result: dict):
    """5. Пинг прокси (если прокси включён)."""
    from config import PROXY_ENABLED, PRIORITY_PROXY
    if not PROXY_ENABLED or not PRIORITY_PROXY:
        _add(result, OK, "Прокси выключен — проверка пропущена")
        return

    try:
        import aiohttp
        timeout = aiohttp.ClientTimeout(total=8)
        started = datetime.datetime.now()
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get("https://api.telegram.org", proxy=PRIORITY_PROXY) as resp:
                await resp.read()
        ping_ms = (datetime.datetime.now() - started).total_seconds() * 1000
        result['stats']['proxy_ping_ms'] = round(ping_ms)
        _add(result, OK, f"Прокси отвечает ({ping_ms:.0f} мс)")
    except Exception as e:
        _add(result, WARNING, f"Прокси не отвечает: {type(e).__name__}")


def _check_stuck_requests(result: dict):
    """6. Pending-заявки (если есть created_at — считаем возраст)."""
    for chat_id in _flood_ids():
        requests = parsers.load_requests(chat_id)
        if not isinstance(requests, dict):
            continue
        pending = [r for r in requests.values() if isinstance(r, dict) and r.get('status') == 'pending']
        if not pending:
            continue

        now = datetime.datetime.now()
        old = []
        no_ts = 0
        for req in pending:
            created = req.get('created_at')
            if not created:
                no_ts += 1
                continue
            try:
                if (now - datetime.datetime.fromisoformat(created)).days > 7:
                    old.append(req.get('user_id'))
            except (ValueError, TypeError):
                no_ts += 1

        if old:
            _add(result, WARNING, f"[{chat_id}] Зависших заявок (>7 дней): {len(old)}")
        if no_ts:
            _add(result, WARNING, f"[{chat_id}] Pending без created_at: {no_ts} — возраст не проверить")


def _check_joined_at(result: dict):
    """7. Юзеры без joined_at."""
    from utils.counters import get_joined_at

    for chat_id in _flood_ids():
        users = parsers.load_users(chat_id)
        if not users:
            continue
        without = [uid for uid in users if not get_joined_at(uid, chat_id)]
        if without:
            _add(result, WARNING, f"[{chat_id}] Юзеров без joined_at: {len(without)}")
        else:
            _add(result, OK, f"[{chat_id}] joined_at у всех")


def _check_admins(result: dict):
    """8. Дубли/конфликты админов (global vs personal)."""
    global_admins = parsers.load_json(
        os.path.join(GENERAL_FLOOD_INFO_DIR, 'admins_global.json'), default={}) or {}
    if not isinstance(global_admins, dict):
        global_admins = {}

    for chat_id in _flood_ids():
        personal = parsers.load_json(os.path.join(get_flood_dir(chat_id), 'admins.json'), default={}) or {}
        if not isinstance(personal, dict):
            continue
        conflicts = []
        for uid, info in personal.items():
            g = global_admins.get(uid)
            if isinstance(g, dict) and int(g.get('rank', 2)) != int(info.get('rank', 2)):
                conflicts.append(f"{uid}: global {g.get('rank')} vs personal {info.get('rank')}")
        if conflicts:
            _add(result, WARNING, f"[{chat_id}] Конфликты рангов админов: {len(conflicts)} "
                                  f"(эффективный = min)")


def _check_broken_roles(result: dict):
    """9. status='занята', но owner_id пустой."""
    for chat_id in _flood_ids():
        roles = parsers.load_roles_status(chat_id)
        broken = [
            key for key, info in roles.items()
            if isinstance(info, dict) and info.get('status') == 'занята' and not info.get('owner_id')
        ]
        if broken:
            _add(result, CRITICAL, f"[{chat_id}] Занятых ролей без владельца: {len(broken)} "
                                   f"(напр. {broken[0]})")


def _check_expired_rests(result: dict):
    """10. Рест с прошедшей датой окончания."""
    today = datetime.date.today().isoformat()
    for chat_id in _flood_ids():
        users = parsers.load_users(chat_id)
        expired = []
        for uid, user in users.items():
            if not (user or {}).get('rest'):
                continue
            end = user.get('rest_end_date')
            if end and str(end) < today:
                expired.append(uid)
        if expired:
            _add(result, WARNING, f"[{chat_id}] Рестов с истёкшей датой: {len(expired)} "
                                  f"(должны были сняться)")


# ============================================================
# ПУБЛИЧНЫЙ API
# ============================================================

async def run_self_check() -> dict:
    """Полный прогон. Никогда не бросает исключений наружу."""
    result = {CRITICAL: [], WARNING: [], OK: [], 'stats': {}}
    try:
        _check_json_integrity(result)
        _check_file_sizes(result)
        _check_users_vs_roles(result)
        _check_backups(result)
        await _check_proxy(result)
        _check_stuck_requests(result)
        _check_joined_at(result)
        _check_admins(result)
        _check_broken_roles(result)
        _check_expired_rests(result)
    except Exception as e:
        logger.error(f"❌ Self-check упал: {e}")
        _add(result, CRITICAL, f"Self-check упал: {e}")
    return result


def format_report(result: dict) -> str:
    """Текст отчёта: ❌ критично / ⚠️ предупреждения / ✅ ок."""
    lines = ["🔍 <b>SELF-CHECK</b>", ""]

    if result.get(CRITICAL):
        lines.append(f"❌ <b>Критично ({len(result[CRITICAL])}):</b>")
        lines += [f"• {m}" for m in result[CRITICAL]]
        lines.append("")

    if result.get(WARNING):
        lines.append(f"⚠️ <b>Предупреждения ({len(result[WARNING])}):</b>")
        lines += [f"• {m}" for m in result[WARNING]]
        lines.append("")

    if result.get(OK):
        lines.append(f"✅ <b>Ок ({len(result[OK])}):</b>")
        lines += [f"• {m}" for m in result[OK]]
        lines.append("")

    stats = result.get('stats') or {}
    if stats:
        parts = [f"{k}={v}" for k, v in stats.items()]
        lines.append("<i>" + " · ".join(parts) + "</i>")

    text = "\n".join(lines).strip()
    return text[:3900]


async def self_check_loop(bot):
    """Раз в час: прогон и отчёт владельцу в ЛС (если есть проблемы)."""
    from config import OWNER_ID
    while True:
        try:
            result = await run_self_check()
            has_problems = bool(result.get(CRITICAL) or result.get(WARNING))
            if bot and OWNER_ID and has_problems:
                await bot.send_message(OWNER_ID, format_report(result), parse_mode="HTML")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"❌ self_check_loop: {e}")
        await asyncio.sleep(SELF_CHECK_INTERVAL_SECONDS)
