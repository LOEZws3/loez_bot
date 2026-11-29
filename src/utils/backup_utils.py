"""
Бэкап данных бота (ЭТАП 3: собираем и глобальные, и флудовые файлы).
"""

import os
import zipfile
import time
import datetime
import logging

from config import (
    DATA_DIR, GENERAL_FLOOD_INFO_DIR, USERS_GLOBAL_FILE, ADMINS_GLOBAL_FILE,
    SYSTEM_SETTINGS_GLOBAL_FILE, USERS_HISTORY_GLOBAL_DIR,
    FLOODS_REGISTRY_FILE, get_flood_dir, get_flood_system_dir,
)

logger = logging.getLogger(__name__)
BACKUP_DIR = r"C:\Users\olika\PyCharmMiscProject\backup"
BACKUP_MAX_AGE_DAYS = 90


def _flood_backup_files(chat_id: int = None) -> list:
    flood_dir = get_flood_dir(chat_id)
    flood_sys = get_flood_system_dir(chat_id)
    return [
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


def create_backup() -> str:
    os.makedirs(BACKUP_DIR, exist_ok=True)
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    zip_filename = os.path.join(BACKUP_DIR, f"loez_backup_{timestamp}.zip")

    files_to_backup = [
        # --- Глобальные ---
        USERS_GLOBAL_FILE,
        ADMINS_GLOBAL_FILE,
        SYSTEM_SETTINGS_GLOBAL_FILE,
        FLOODS_REGISTRY_FILE,
    ]

    # --- Персональные файлы флудов из реестра (плюс GENERAL по умолчанию) ---
    flood_ids = set()
    try:
        from utils.flood_resolver import get_known_floods
        flood_ids.update(get_known_floods())
    except Exception as e:
        logger.warning(f"⚠️ Не удалось прочитать реестр флудов: {e}")

    from config import GENERAL_CHAT_ID
    flood_ids.add(str(GENERAL_CHAT_ID))

    for chat_id_str in sorted(flood_ids):
        try:
            chat_id = int(chat_id_str)
        except (ValueError, TypeError):
            continue
        files_to_backup.extend(_flood_backup_files(chat_id))

    with zipfile.ZipFile(zip_filename, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for file_path in files_to_backup:
            if os.path.exists(file_path):
                # arcname: сохраняем структуру, иначе одноимённые файлы флудов перетираются
                arcname = os.path.relpath(file_path, DATA_DIR)
                zipf.write(file_path, arcname=arcname)

    # История юзеров — отдельная папка
    if os.path.isdir(USERS_HISTORY_GLOBAL_DIR):
        with zipfile.ZipFile(zip_filename, 'a', zipfile.ZIP_DEFLATED) as zipf:
            for name in os.listdir(USERS_HISTORY_GLOBAL_DIR):
                if name.endswith('.json'):
                    full = os.path.join(USERS_HISTORY_GLOBAL_DIR, name)
                    zipf.write(full, arcname=os.path.join('general_flood_info', 'users_history', name))

    # Очистка старых
    now = time.time()
    for filename in os.listdir(BACKUP_DIR):
        if filename.endswith(".zip"):
            filepath = os.path.join(BACKUP_DIR, filename)
            if os.path.getmtime(filepath) < now - (BACKUP_MAX_AGE_DAYS * 86400):
                try:
                    os.remove(filepath)
                except Exception:
                    pass
    return zip_filename
