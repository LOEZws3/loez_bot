"""
Удаление персональных данных пользователя (закон РБ №99-З, 20.12.2026).

delete_user_data(user_id) -> отчёт:
    {
      "deleted_from": [...],       # файлы/таблицы, где данные реально удалены
      "errors": [...],             # ошибки
      "released_roles": [...],     # освобождённые роли
      "remaining": [...],          # что не удалось/ручной разбор
      "backups_with_id": [...]     # backup-zip, где встречается ID (не трогаем)
    }

Правила:
- JSON под data/ (кроме logs/): удаляем ключ str(uid), элементы списков == uid,
  объекты с id/user_id/owner_id/voter_id/from_id/author_id/target_id == uid.
- roles_status.json: роль юзера освобождается (статус «свободна»).
- SQLite: queue.db (updates.user_id), tasks.db (payload LIKE).
- TTS/voice: файлы с uid в имени удаляются; JSON-очереди чистятся общим правилом.
- Файлы .bak изменённых JSON перезаписываются очищенной версией.
- Логи privacy не удаляем; backup-zip только перечисляем.
"""

import datetime
import json
import logging
import os
import shutil
import sqlite3
import zipfile

from config import DATA_DIR

logger = logging.getLogger(__name__)

AUDIT_LOG = os.path.join(str(DATA_DIR), "logs", "privacy_deletions.log")
ID_FIELDS = (
    "id", "user_id", "owner_id", "voter_id", "from_id", "author_id",
    "target_id", "admin_id", "creator_id", "invited_by",
)
SKIP_DIRS = {"logs"}
TTS_MARKERS = ("tts", "voice", "audio")


def _is_uid(value, uid: str) -> bool:
    try:
        return str(value) == uid
    except Exception:
        return False


def _has_uid_field(obj: dict, uid: str) -> bool:
    for field in ID_FIELDS:
        if field in obj and _is_uid(obj.get(field), uid):
            return True
    return False


def _clean(obj, uid: str, path="$", dropped=None):
    """
    Рекурсивно чистит структуру. Возвращает (new_obj, changed, dropped_info).
    Удаляет ключи == uid, элементы списков == uid и объекты с *_id == uid.
    """
    changed = False
    if isinstance(obj, dict):
        new = {}
        for key, value in obj.items():
            if _is_uid(key, uid):
                changed = True
                if dropped is not None:
                    dropped.append(f"{path}.{key}")
                continue
            if isinstance(value, dict) and _has_uid_field(value, uid):
                changed = True
                if dropped is not None:
                    dropped.append(f"{path}.{key}<obj>")
                continue
            if not isinstance(value, (dict, list)) and _is_uid(value, uid):
                changed = True
                if dropped is not None:
                    dropped.append(f"{path}.{key}=uid")
                continue
            cleaned, sub_changed = _clean(value, uid, f"{path}.{key}", dropped)
            new[key] = cleaned
            changed = changed or sub_changed
        return new, changed
    if isinstance(obj, list):
        new_list = []
        for idx, value in enumerate(obj):
            if _is_uid(value, uid):
                changed = True
                if dropped is not None:
                    dropped.append(f"{path}[{idx}]")
                continue
            if isinstance(value, dict) and _has_uid_field(value, uid):
                changed = True
                if dropped is not None:
                    dropped.append(f"{path}[{idx}]<obj>")
                continue
            cleaned, sub_changed = _clean(value, uid, f"{path}[{idx}]", dropped)
            new_list.append(cleaned)
            changed = changed or sub_changed
        return new_list, changed
    return obj, False


def _free_roles(obj, uid: str, dropped: list):
    """roles_status.json: снимаем владельца с ролей юзера."""
    if not isinstance(obj, dict):
        return obj, False
    changed = False
    for role_key, info in obj.items():
        if not isinstance(info, dict):
            continue
        if _is_uid(info.get("owner_id"), uid) or _is_uid(info.get("username"), uid):
            info["status"] = "свободна"
            info["owner_id"] = None
            info["username"] = None
            info["extra"] = ""
            dropped.append(f"role:{role_key}")
            changed = True
    return obj, changed


def _save_cleaned(path: str, data, report: dict):
    """Атомарная запись + очищенный .bak (через parsers.save_json)."""
    from utils import parsers

    if parsers.save_json(path, data):
        bak = path + ".bak"
        try:
            shutil.copyfile(path, bak)
        except OSError as e:
            report["errors"].append(f"{path}.bak: {e}")
        return True
    report["errors"].append(f"{path}: не сохранено")
    return False


def _audit(message: str):
    try:
        os.makedirs(os.path.dirname(AUDIT_LOG), exist_ok=True)
        with open(AUDIT_LOG, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now().isoformat(timespec='seconds')} {message}\n")
    except Exception as e:
        logger.warning(f"privacy audit log: {e}")


def _clean_sqlite(uid: str, report: dict):
    data_root = str(DATA_DIR)
    for name, cols in (("queue.db", ("updates",)), ("tasks.db", ("tasks", "tasks_failed"))):
        path = os.path.join(data_root, "system", name)
        if not os.path.exists(path):
            continue
        try:
            con = sqlite3.connect(path, timeout=5)
            cur = con.cursor()
            tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in cols:
                if table not in tables:
                    continue
                fields = {c[1] for c in cur.execute(f"PRAGMA table_info({table})")}
                removed = 0
                if "user_id" in fields:
                    cur.execute(f"DELETE FROM {table} WHERE user_id = ?", (int(uid),))
                    removed += cur.rowcount
                if "payload" in fields:
                    cur.execute(f"DELETE FROM {table} WHERE payload LIKE ?", (f"%{uid}%",))
                    removed += cur.rowcount
                if removed:
                    report["deleted_from"].append(f"{path}:{table} ({removed})")
            con.commit()
            con.close()
        except Exception as e:
            report["errors"].append(f"{path}: {type(e).__name__}: {e}")


def _remove_tts_files(uid: str, report: dict):
    """Аудио/файлы TTS с uid в имени."""
    data_root = str(DATA_DIR)
    for root, dirs, files in os.walk(data_root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        low = root.lower().replace("\\", "/")
        if not any(m in low for m in TTS_MARKERS):
            continue
        for fname in files:
            if uid not in fname:
                continue
            path = os.path.join(root, fname)
            try:
                os.remove(path)
                report["deleted_from"].append(path)
            except OSError as e:
                report["errors"].append(f"{path}: {e}")


def _json_files(data_root: str):
    for root, dirs, files in os.walk(data_root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fname in files:
            if fname.endswith(".json"):
                yield os.path.join(root, fname)
            elif fname.endswith((".mp3", ".wav", ".ogg", ".opus")) and "tts" in root.lower():
                pass  # обрабатывается _remove_tts_files


def _clean_json_file(path: str, uid: str, report: dict):
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
    except Exception as e:
        report["errors"].append(f"{path}: чтение: {e}")
        return
    if uid not in raw:
        return

    try:
        data = json.loads(raw)
    except Exception as e:
        report["errors"].append(f"{path}: битый JSON: {e}")
        return

    name = os.path.basename(path)
    dropped = []
    changed = False

    if name == "roles_status.json":
        data, changed = _free_roles(data, uid, dropped)
        for item in dropped:
            report["released_roles"].append(item.replace("role:", ""))
        # ключ uid (на всякий случай) не трогаем — это имя роли
    else:
        data, changed = _clean(data, uid, dropped=dropped)

    if not changed:
        return
    if _save_cleaned(path, data, report):
        report["deleted_from"].append(f"{path} ({len(dropped)} записей)")


def scan_backups(uid: str):
    """Ищет backup-архивы с ID (не удаляет)."""
    found = []
    data_root = str(DATA_DIR)
    for root, dirs, files in os.walk(data_root):
        for fname in files:
            if not fname.lower().endswith(".zip"):
                continue
            path = os.path.join(root, fname)
            try:
                with zipfile.ZipFile(path) as zf:
                    for name in zf.namelist()[:200]:
                        if uid in name:
                            found.append(path)
                            break
                        if name.lower().endswith((".json", ".txt", ".jsonl")):
                            try:
                                content = zf.read(name).decode("utf-8", errors="ignore")
                            except Exception:
                                continue
                            if uid in content:
                                found.append(path)
                                break
            except Exception:
                continue
    return found


def find_user_occurrences(user_id: int):
    """Широкая проверка: где ещё остался ID (json, sqlite, имена файлов, tts)."""
    uid = str(user_id)
    remaining = []
    data_root = str(DATA_DIR)
    for path in _json_files(data_root):
        try:
            raw = open(path, "r", encoding="utf-8", errors="ignore").read()
        except Exception:
            continue
        if uid in raw:
            remaining.append(path)
    for root, dirs, files in os.walk(data_root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fname in files:
            if uid in fname:
                remaining.append(os.path.join(root, fname))
    for name in ("queue.db", "tasks.db"):
        path = os.path.join(data_root, "system", name)
        if not os.path.exists(path):
            continue
        try:
            con = sqlite3.connect(path, timeout=5)
            cur = con.cursor()
            tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in tables:
                fields = {c[1] for c in cur.execute(f"PRAGMA table_info({table})")}
                conditions = []
                params = []
                if "user_id" in fields:
                    conditions.append("user_id = ?")
                    params.append(int(uid))
                if "payload" in fields:
                    conditions.append("payload LIKE ?")
                    params.append(f"%{uid}%")
                if not conditions:
                    continue
                n = cur.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE " + " OR ".join(conditions), params
                ).fetchone()[0]
                if n:
                    remaining.append(f"{path}:{table} ({n})")
            con.close()
        except Exception:
            continue
    return remaining


def delete_user_data(user_id: int) -> dict:
    """Полное удаление ПД юзера из JSON/SQLite/TTS. Идемпотентно."""
    uid = str(user_id)
    report = {
        "deleted_from": [],
        "errors": [],
        "released_roles": [],
        "remaining": [],
        "backups_with_id": [],
        "user_id": user_id,
        "ran_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }

    try:
        data_root = str(DATA_DIR)
        if not os.path.isdir(data_root):
            report["errors"].append(f"data dir не найден: {data_root}")
            return report

        for path in list(_json_files(data_root)):
            _clean_json_file(path, uid, report)

        _clean_sqlite(uid, report)
        _remove_tts_files(uid, report)
        report["backups_with_id"] = scan_backups(uid)
        report["remaining"] = find_user_occurrences(user_id)
    except Exception as e:
        logger.exception(f"delete_user_data({user_id}) упал")
        report["errors"].append(f"{type(e).__name__}: {e}")

    _audit(
        f"delete_user_data uid={user_id} "
        f"deleted={len(report['deleted_from'])} errors={len(report['errors'])} "
        f"remaining={len(report['remaining'])} backups={len(report['backups_with_id'])}"
    )
    logger.info(
        f"🧹 delete_user_data({user_id}): удалено {len(report['deleted_from'])}, "
        f"ошибок {len(report['errors'])}, осталось {len(report['remaining'])}"
    )
    return report


DELETION_KIND = "deletion"


async def expire_deletion_requests(bot=None) -> int:
    """🆕 20.12.2026: просроченные (7 дней) заявки на удаление → rejected + уведомление."""
    from utils.requests_utils import load_requests, save_requests

    try:
        requests = load_requests()
    except Exception as e:
        logger.error(f"expire_deletion_requests: {e}")
        return 0

    now = datetime.datetime.now()
    expired = []
    for req_id, req in requests.items():
        if not isinstance(req, dict):
            continue
        if req.get("kind") != DELETION_KIND or req.get("status") != "pending":
            continue
        try:
            expires = datetime.datetime.fromisoformat(str(req.get("expires_at")))
        except (ValueError, TypeError):
            continue
        if now >= expires:
            req["status"] = "rejected"
            req["expired_at"] = now.isoformat(timespec="seconds")
            req["reason"] = "timeout 7 days"
            expired.append(req)

    if not expired:
        return 0
    save_requests(requests)
    for req in expired:
        logger.info(f"⌛ deletion request expired: user={req.get('user_id')}")
        if bot is not None:
            try:
                await bot.send_message(
                    int(req.get("user_id")),
                    "⌛ <b>Срок рассмотрения заявки на удаление истёк (7 дней).</b>\n\n"
                    "Если данные всё ещё нужно удалить — отправьте /deletedata снова.",
                    parse_mode="HTML",
                )
            except Exception as e:
                logger.warning(f"expire_deletion_requests notify {req.get('user_id')}: {e}")
    return len(expired)
