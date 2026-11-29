"""
Middleware фида консоли (P5): сообщения, FSM-состояния, heartbeat.

Регистрируется как ВНУТРЕННИЙ middleware (router.message.middleware), чтобы
`data['raw_state']` уже был заполнен FSM-слоем aiogram.
"""

import logging
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware

logger = logging.getLogger(__name__)


class ConsoleFeedMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[Any, Dict[str, Any]], Awaitable[Any]],
        event,
        data: Dict[str, Any],
    ) -> Any:
        try:
            from utils.console_feed import note_message, note_fsm, note_heartbeat

            chat = getattr(event, 'chat', None)
            message = getattr(event, 'message', None)
            if chat is None:
                chat = getattr(message, 'chat', None)

            chat_id = getattr(chat, 'id', None)
            user = getattr(event, 'from_user', None)
            user_id = getattr(user, 'id', None)

            text = getattr(event, 'text', None) or getattr(event, 'caption', None) or ''

            if chat_id and user_id:
                note_message(chat_id, user_id, str(text))

            raw_state = data.get('raw_state')
            if raw_state is not None and chat_id and user_id:
                note_fsm(chat_id, user_id, str(raw_state))
            elif chat_id:
                note_heartbeat()
        except Exception as e:
            logger.debug(f"ConsoleFeedMiddleware: {e}")

        return await handler(event, data)
