"""
Одноразовый стартер фонового Self-Check.

Почему middleware, а не main.py: `main.py` трогать нельзя, а цикл должен
стартовать после появления бота. Ловим первый update и запускаем задачу один раз.
"""

import asyncio
import logging
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware

logger = logging.getLogger(__name__)


class SelfCheckStarterMiddleware(BaseMiddleware):
    _started = False

    async def __call__(
        self,
        handler: Callable[[Any, Dict[str, Any]], Awaitable[Any]],
        event,
        data: Dict[str, Any],
    ) -> Any:
        if not SelfCheckStarterMiddleware._started:
            SelfCheckStarterMiddleware._started = True
            bot = data.get("bot")
            if bot is not None:
                try:
                    from utils.self_check_utils import self_check_loop
                    asyncio.create_task(self_check_loop(bot))
                    logger.info("🔍 Фоновый Self-Check запущен (раз в час)")
                except Exception as e:
                    logger.error(f"❌ Не удалось запустить Self-Check: {e}")
        return await handler(event, data)
