"""
Контекст текущего флуда (ЭТАП 3).

Позволяет ВСЕМ функциям данных автоматически работать в рамках флуда,
из которого пришло событие, не протаскивая chat_id через 276 вызовов.

Как работает:
  • middleware (`middlewares/flood_context.py`) на каждый update кладёт
    chat_id флуда в ContextVar;
  • `config.get_flood_dir(chat_id=None)` при chat_id=None берёт значение из контекста;
  • явно переданный chat_id всегда имеет приоритет над контекстом.

Если контекст пуст (скрипты, фоновые задачи, main.py) — используется GENERAL_CHAT_ID.
"""

from contextvars import ContextVar
from typing import Optional

# default=None: "контекст не установлен" (а не "флуд 0")
_current_flood: ContextVar[Optional[int]] = ContextVar('current_flood_id', default=None)


def get_current_flood() -> Optional[int]:
    """chat_id текущего флуда или None, если контекст не установлен."""
    return _current_flood.get()


def set_current_flood(chat_id) -> object:
    """Устанавливает флуд в контекст. Возвращает token для reset."""
    try:
        value = int(chat_id) if chat_id is not None else None
    except (TypeError, ValueError):
        value = None
    return _current_flood.set(value)


def reset_current_flood(token):
    """Снимает контекст (обязательно в finally)."""
    try:
        _current_flood.reset(token)
    except (ValueError, LookupError):
        # token из другого контекста — не критично
        pass
