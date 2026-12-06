"""
Тикеты поддержки (второй бот-пересыльщик).

Глобальный файл (не по флудам): data/system/tickets.json
Формат:
{
  "1": {
    "id": 1,
    "user_id": 123,
    "username": "x",
    "full_name": "...",
    "subject": "...",
    "description": "...",
    "status": "open" | "answered" | "closed",
    "created_at": "ISO",
    "answered_at": "ISO" | null,
    "answer": "...",
    "answered_by": null,
    "closed_at": "ISO" | null
  }
}

Запись — только через parsers.save_json (атомарно, tmp + os.replace + .bak).
Битый JSON → пустой словарь (не роняем бота).
"""

import json
import logging
import os

from config import DATA_DIR
from utils import parsers
from utils.time_utils import now_msk

logger = logging.getLogger(__name__)

TICKETS_FILE = os.path.join(DATA_DIR, 'system', 'tickets.json')

MAX_SUBJECT_LEN = 120
MAX_DESCRIPTION_LEN = 2000
MAX_ANSWER_LEN = 2000

STATUS_OPEN = 'open'
STATUS_ANSWERED = 'answered'
STATUS_CLOSED = 'closed'
VALID_STATUSES = (STATUS_OPEN, STATUS_ANSWERED, STATUS_CLOSED)


def _key(ticket_id) -> str | None:
    """Приводит ID тикета к строковому ключу файла."""
    try:
        return str(int(ticket_id))
    except (ValueError, TypeError):
        return None


def load_tickets() -> dict:
    """
    Читает tickets.json.

    Битый/невалидный JSON → {} (без падения). Резервный .bak здесь
    сознательно не подмешивается: «битый файл = пусто», как в ТЗ.
    """
    path = TICKETS_FILE
    if not os.path.exists(path):
        return {}

    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as e:
        logger.error(f"❌ Ошибка чтения тикетов {path}: {e}")
        return {}

    if not isinstance(data, dict):
        logger.error(f"❌ tickets.json имеет неверный формат ({type(data).__name__})")
        return {}

    result = {}
    for key, value in data.items():
        if not isinstance(value, dict):
            continue
        norm_key = _key(key)
        if norm_key is None:
            continue
        result[norm_key] = value
    return result


def save_tickets(data: dict) -> bool:
    """Атомарно сохраняет тикеты."""
    if not isinstance(data, dict):
        return False
    return parsers.save_json(TICKETS_FILE, data)


def next_id(data: dict | None = None) -> int:
    """Следующий свободный ID (max + 1)."""
    if data is None:
        data = load_tickets()
    ids = []
    for key in data.keys():
        try:
            ids.append(int(key))
        except (ValueError, TypeError):
            continue
    return max(ids, default=0) + 1


def create_ticket(user_id: int, username: str, full_name: str,
                  subject: str, description: str):
    """
    Создаёт тикет.

    Возвращает (ok: bool, ticket | reason: str).
    """
    subject = (subject or '').strip()
    description = (description or '').strip()

    if not subject:
        return False, "тема не может быть пустой"
    if len(subject) > MAX_SUBJECT_LEN:
        return False, f"тема слишком длинная (максимум {MAX_SUBJECT_LEN} символов)"
    if not description:
        return False, "описание не может быть пустым"
    if len(description) > MAX_DESCRIPTION_LEN:
        return False, f"описание слишком длинное (максимум {MAX_DESCRIPTION_LEN} символов)"

    data = load_tickets()
    ticket_id = next_id(data)

    ticket = {
        'id': ticket_id,
        'user_id': int(user_id),
        'username': (username or '')[:64],
        'full_name': (full_name or '')[:128],
        'subject': subject,
        'description': description,
        'status': STATUS_OPEN,
        'created_at': now_msk().isoformat(),
        'answered_at': None,
        'answer': '',
        'answered_by': None,
        'closed_at': None,
    }

    data[str(ticket_id)] = ticket
    if not save_tickets(data):
        return False, "не удалось сохранить тикет"

    logger.info(f"🎫 Создан тикет #{ticket_id} от {user_id}")
    return True, ticket


def get_ticket(ticket_id):
    """Возвращает тикет или None."""
    key = _key(ticket_id)
    if key is None:
        return None
    return load_tickets().get(key)


def list_tickets(status: str | None = None, offset: int = 0, limit: int = 10):
    """
    Список тикетов (новые первыми).

    Возвращает (items, total), где total — общее число подходящих тикетов.
    """
    data = load_tickets()
    items = list(data.values())

    if status:
        items = [t for t in items if t.get('status') == status]

    items.sort(key=lambda t: t.get('id', 0), reverse=True)
    total = len(items)

    try:
        offset = max(0, int(offset))
    except (ValueError, TypeError):
        offset = 0
    try:
        limit = int(limit)
    except (ValueError, TypeError):
        limit = 10
    limit = max(1, min(100, limit))

    return items[offset:offset + limit], total


def answer_ticket(ticket_id, admin_id: int, answer: str):
    """
    Отвечает на тикет: status -> answered.

    Возвращает (ok: bool, ticket | reason: str).
    """
    key = _key(ticket_id)
    if key is None:
        return False, "некорректный ID тикета"

    answer = (answer or '').strip()
    if not answer:
        return False, "ответ не может быть пустым"
    if len(answer) > MAX_ANSWER_LEN:
        return False, f"ответ слишком длинный (максимум {MAX_ANSWER_LEN} символов)"

    data = load_tickets()
    ticket = data.get(key)
    if not ticket:
        return False, "тикет не найден"

    ticket['status'] = STATUS_ANSWERED
    ticket['answer'] = answer
    ticket['answered_at'] = now_msk().isoformat()
    ticket['answered_by'] = int(admin_id)
    data[key] = ticket

    if not save_tickets(data):
        return False, "не удалось сохранить ответ"

    logger.info(f"💬 Ответ на тикет #{key} от админа {admin_id}")
    return True, ticket


def close_ticket(ticket_id, actor_id: int, is_admin: bool):
    """
    Закрывает тикет и УДАЛЯЕТ его из файла.

    Закрыть может админ или автор (только свой тикет).
    Возвращает (ok: bool, ticket | reason: str) — удалённый тикет с closed_at.
    """
    key = _key(ticket_id)
    if key is None:
        return False, "некорректный ID тикета"

    data = load_tickets()
    ticket = data.get(key)
    if not ticket:
        return False, "тикет не найден"

    if not is_admin and ticket.get('user_id') != actor_id:
        return False, "нет прав: это чужой тикет"

    ticket['status'] = STATUS_CLOSED
    ticket['closed_at'] = now_msk().isoformat()

    del data[key]
    if not save_tickets(data):
        return False, "не удалось закрыть тикет"

    logger.info(f"🔒 Тикет #{key} закрыт ({'админ' if is_admin else 'автор'} {actor_id})")
    return True, ticket


def count_open() -> int:
    """Сколько тикетов в статусе open."""
    return sum(1 for t in load_tickets().values() if t.get('status') == STATUS_OPEN)
