"""
Middleware, который кладёт chat_id флуда в контекст на время обработки update.

Регистрируется в `handlers/__init__.py` на каждом роутере (outer_middleware),
поэтому `main.py` трогать не нужно.

Логика определения флуда — `utils/flood_resolver.resolve_flood_id`:
  1. chat.id == GENERAL или известный флуд → этот chat_id;
  2. иначе from_user.id из реестра floods.json;
  3. иначе GENERAL_CHAT_ID.
"""

import logging
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware

from config import GENERAL_CHAT_ID
from flood_context import reset_current_flood, set_current_flood
from utils.flood_resolver import resolve_flood_id

logger = logging.getLogger(__name__)


class FloodContextMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[Any, Dict[str, Any]], Awaitable[Any]],
        event,
        data: Dict[str, Any],
    ) -> Any:
        try:
            flood_id = resolve_flood_id(event)
        except Exception as e:
            logger.error(f"❌ FloodContextMiddleware: не удалось определить флуд: {e}")
            flood_id = GENERAL_CHAT_ID

        token = set_current_flood(flood_id)
        try:
            return await handler(event, data)
        finally:
            reset_current_flood(token)
