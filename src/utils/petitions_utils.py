"""
Петиции (P4).

Файл флуда: data/flood_personal/{chat_id}/system/petitions.json
Формат:
{
  "1": {
    "id": 1,
    "type": "goal" | "suggestion",
    "author_id": 123,
    "author_name": "Nick",
    "text": "...",
    "target_votes": 15,
    "current_votes": 8,
    "voters": [123, 456],
    "status": "active" | "completed" | "cancelled",
    "created_at": "ISO",
    "completed_at": null
  }
}
"""

import datetime
import logging
import os

from config import get_flood_system_dir
from utils import parsers

logger = logging.getLogger(__name__)

MAX_ACTIVE_PER_USER = 3
MAX_TEXT_LEN = 500
MIN_TARGET_VOTES = 1
MAX_TARGET_VOTES = 1000
DEFAULT_TARGET_VOTES = 15

TYPE_GOAL = 'goal'
TYPE_SUGGESTION = 'suggestion'

VALID_TYPES = {
    TYPE_GOAL: TYPE_GOAL,
    'цель': TYPE_GOAL,
    TYPE_SUGGESTION: TYPE_SUGGESTION,
    'предложение': TYPE_SUGGESTION,
}


def petitions_file(chat_id: int = None) -> str:
    return os.path.join(get_flood_system_dir(chat_id), 'petitions.json')


def load_petitions(chat_id: int = None) -> dict:
    data = parsers.load_json(petitions_file(chat_id), default={})
    if not isinstance(data, dict):
        return {}
    return data


def save_petitions(data: dict, chat_id: int = None) -> bool:
    return parsers.save_json(petitions_file(chat_id), data)


def _next_id(data: dict) -> int:
    ids = []
    for key in data.keys():
        try:
            ids.append(int(key))
        except (ValueError, TypeError):
            continue
    return max(ids, default=0) + 1


def count_active_by_author(author_id: int, chat_id: int = None) -> int:
    return sum(
        1 for p in load_petitions(chat_id).values()
        if isinstance(p, dict) and p.get('author_id') == author_id and p.get('status') == 'active'
    )


def get_petition(petition_id: int, chat_id: int = None) -> dict:
    return load_petitions(chat_id).get(str(petition_id))


def list_active(chat_id: int = None) -> list:
    result = []
    for p in load_petitions(chat_id).values():
        if isinstance(p, dict) and p.get('status') == 'active':
            result.append(p)
    return sorted(result, key=lambda p: p.get('id', 0))


def create_petition(author_id: int, author_name: str, text: str, ptype: str = TYPE_GOAL,
                    target_votes: int = DEFAULT_TARGET_VOTES, chat_id: int = None):
    """
    Возвращает (ok: bool, payload).
    payload = созданная петиция или строка-причина отказа.
    """
    text = (text or '').strip()
    if len(text) < 5:
        return False, "текст слишком короткий (минимум 5 символов)"
    if len(text) > MAX_TEXT_LEN:
        return False, f"текст слишком длинный (максимум {MAX_TEXT_LEN} символов)"

    ptype = VALID_TYPES.get((ptype or '').lower().strip())
    if ptype is None:
        return False, "тип должен быть goal/цель или suggestion/предложение"

    active = count_active_by_author(author_id, chat_id)
    if active >= MAX_ACTIVE_PER_USER:
        return False, f"у тебя уже {active} активных петиций (максимум {MAX_ACTIVE_PER_USER})"

    try:
        target_votes = int(target_votes)
    except (ValueError, TypeError):
        target_votes = DEFAULT_TARGET_VOTES
    target_votes = max(MIN_TARGET_VOTES, min(MAX_TARGET_VOTES, target_votes))

    data = load_petitions(chat_id)
    petition_id = _next_id(data)

    petition = {
        'id': petition_id,
        'type': ptype,
        'author_id': author_id,
        'author_name': author_name or '',
        'text': text,
        'target_votes': target_votes,
        'current_votes': 0,
        'voters': [],
        'status': 'active',
        'created_at': datetime.datetime.now().isoformat(timespec='seconds'),
        'completed_at': None,
    }
    data[str(petition_id)] = petition

    if not save_petitions(data, chat_id):
        return False, "не удалось сохранить petitions.json"

    logger.info(f"🗳️ Петиция #{petition_id} создана юзером {author_id} (type={ptype})")
    return True, petition


def vote(petition_id: int, user_id: int, chat_id: int = None):
    """
    Возвращает (ok: bool, payload).
    payload = петиция (после голосования) или строка-причина.
    """
    data = load_petitions(chat_id)
    petition = data.get(str(petition_id))

    if not isinstance(petition, dict):
        return False, "петиция не найдена"
    if petition.get('status') != 'active':
        return False, f"петиция уже {petition.get('status')}"
    if petition.get('author_id') == user_id:
        return False, "нельзя голосовать за свою петицию"

    voters = petition.get('voters') or []
    if user_id in voters:
        return False, "ты уже голосовал"

    voters.append(user_id)
    petition['voters'] = voters
    petition['current_votes'] = len(voters)

    completed = petition['current_votes'] >= int(petition.get('target_votes', 0))
    if completed:
        petition['status'] = 'completed'
        petition['completed_at'] = datetime.datetime.now().isoformat(timespec='seconds')

    data[str(petition_id)] = petition
    if not save_petitions(data, chat_id):
        return False, "не удалось сохранить голос"

    logger.info(f"🗳️ Голос за петицию #{petition_id} от {user_id} "
                f"({petition['current_votes']}/{petition['target_votes']})")
    return True, petition


def cancel_petition(petition_id: int, user_id: int, chat_id: int = None):
    """Отменить свою петицию. Возвращает (ok, payload)."""
    data = load_petitions(chat_id)
    petition = data.get(str(petition_id))

    if not isinstance(petition, dict):
        return False, "петиция не найдена"
    if petition.get('author_id') != user_id:
        return False, "отменить может только автор"
    if petition.get('status') != 'active':
        return False, f"петиция уже {petition.get('status')}"

    petition['status'] = 'cancelled'
    petition['completed_at'] = datetime.datetime.now().isoformat(timespec='seconds')
    data[str(petition_id)] = petition

    if not save_petitions(data, chat_id):
        return False, "не удалось сохранить отмену"
    return True, petition


# ============================================================
# 🆕 З5: ПУБЛИЧНЫЙ ХУК УВЕДОМЛЕНИЯ О ЗАВЕРШЕНИИ ПЕТИЦИИ
# ============================================================

async def send_petition_notification(bot, petition: dict, admin_group_id: int = None) -> bool:
    """
    Отправляет уведомление в админ-группу о завершённой петиции.
    Готовый хук: можно звать из любого места (бот, WebApp, фон).
    """
    from config import ADMIN_GROUP_ID as DEFAULT_ADMIN_GROUP
    import html as _html

    target = admin_group_id or DEFAULT_ADMIN_GROUP
    if not target:
        logger.warning("ADMIN_GROUP_ID не задан — уведомление о петиции пропущено")
        return False

    text = (
        f"🎯 <b>Петиция #{petition.get('id')} выполнена!</b>\n\n"
        f"👤 Автор: {_html.escape(str(petition.get('author_name') or '—'))}\n"
        f"🗳️ Голосов: {petition.get('current_votes')}/{petition.get('target_votes')}\n\n"
        f"Текст: {_html.escape(str(petition.get('text') or ''))}"
    )
    try:
        await bot.send_message(target, text, parse_mode="HTML")
        logger.info(f"📩 Уведомление о петиции #{petition.get('id')} отправлено админам")
        return True
    except Exception as e:
        logger.error(f"❌ Не удалось уведомить админов о петиции: {e}")
        return False
