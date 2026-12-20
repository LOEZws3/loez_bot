from .base_commands import router as base_commands_router
from .keyboards import router as keyboards_router
from .admin_stats import router as admin_stats_router
from .admin_roles import router as admin_roles_router
from .admin_users import router as admin_users_router
from .admin_management import router as admin_management_router
from .request_commands import router as request_commands_router
from .call_commands import router as call_commands_router
from .rest_commands import router as rest_commands_router
from .settings_commands import router as settings_commands_router
from .diagnostic_commands import router as diagnostic_commands_router
from .apply_handlers import router as apply_router
from .clear_me import router as clear_me_router
from .privacy_commands import router as privacy_commands_router
from .checknorm_commands import router as checknorm_router
from .economy_commands import router as economy_router
from .chat_member import router as chat_member_router
from .flood_onboarding import router as flood_onboarding_router
from .cleanup_reminders import router as cleanup_reminders_router
from .petitions import router as petitions_router

routers = [
    base_commands_router,
    keyboards_router,
    admin_stats_router,
    admin_roles_router,
    admin_users_router,
    admin_management_router,
    request_commands_router,
    call_commands_router,
    rest_commands_router,
    settings_commands_router,
    diagnostic_commands_router,
    apply_router,
    clear_me_router,
    privacy_commands_router,
    checknorm_router,
    economy_router,
    chat_member_router,
    flood_onboarding_router,
    cleanup_reminders_router,
    petitions_router,
]

# ============================================================
# 🆕 ЭТАП 3: контекст флуда на каждом роутере
# ============================================================
# Устанавливаем chat_id флуда в ContextVar перед обработкой update,
# чтобы утилиты данных сами брали нужный флуд без правки 276 вызовов.
# main.py трогать не нужно: список роутеров берётся отсюда.

from middlewares.flood_context import FloodContextMiddleware

_flood_context_middleware = FloodContextMiddleware()

for _router in routers:
    for _observer_name in ('message', 'edited_message', 'callback_query',
                           'chat_member', 'my_chat_member'):
        _observer = getattr(_router, _observer_name, None)
        if _observer is None:
            continue
        try:
            _observer.outer_middleware(_flood_context_middleware)
        except Exception:
            pass

# P3: одноразовый запуск фонового Self-Check при первом update
from middlewares.self_check_starter import SelfCheckStarterMiddleware

_self_check_middleware = SelfCheckStarterMiddleware()

for _router in routers:
    _observer = getattr(_router, 'message', None)
    if _observer is None:
        continue
    try:
        _observer.outer_middleware(_self_check_middleware)
    except Exception:
        pass

# P5: фид для консоли наблюдения (внутренний middleware — после FSM-слоя)
from middlewares.console_feed import ConsoleFeedMiddleware

_console_feed_middleware = ConsoleFeedMiddleware()

for _router in routers:
    for _observer_name in ('message', 'edited_message', 'callback_query'):
        _observer = getattr(_router, _observer_name, None)
        if _observer is None:
            continue
        try:
            _observer.middleware(_console_feed_middleware)
        except Exception:
            pass