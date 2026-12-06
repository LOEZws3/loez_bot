"""
Геймификация и экономика (З3, обновлено 05.12.2026).

rating / coins / purchased_title — ГЛОБАЛЬНЫЕ поля, живут ТОЛЬКО в users_global.json.
Поэтому модуль работает через parsers.load_users_global / get_user_global /
save_users_global и НЕ принимает chat_id (флуд тут не при чём).

Монеты никогда не уходят в минус, рейтинг может.

Правила:
  сообщение      +0.1 R / +0.2 C
  норма          +1.0 R / +2.0 C
  неделя без варнов (и была активность)  +0.5 R / +1.0 C
  месяц без варнов (и была активность)   +7.0 R / +14.0 C
  варн           −17.0 R (монеты не трогаем)
  бан (ручной)   −50.0 R (монеты не трогаем)
"""

import datetime
import logging

from utils import counters as counters_mod
from utils import parsers
from utils.time_utils import now_msk
from utils.warns_utils import get_warns_count

logger = logging.getLogger(__name__)

UNSET = object()

# --- титулы ---
TITLES = {
    'fire': {
        'name': 'Огонь',
        'emoji': '🔥',
        'price': 100.0,
        'css': 'fire',
        'desc': 'Пламя рядом с ником (анимация в WebApp)',
    },
    'legend': {
        'name': 'Легенда',
        'emoji': '🌟',
        'price': 500.0,
        'css': 'legend',
        'desc': 'Золотая звезда в профиле и списках',
    },
    'floodgod': {
        'name': 'Бог флуда',
        'emoji': '👑',
        'price': 1000.0,
        'css': 'floodgod',
        'desc': 'Корона повелителя флуда',
    },
}

RATING_MESSAGE = 0.1
COINS_MESSAGE = 0.2

RATING_NORM = 1.0
COINS_NORM = 2.0

RATING_WEEK = 0.5
COINS_WEEK = 1.0

RATING_MONTH = 7.0
COINS_MONTH = 14.0

PENALTY_WARN = -17.0
PENALTY_BAN = -50.0


# ============================================================
# БАЗА (глобальные данные)
# ============================================================

def get_balance(user_id) -> dict:
    """Баланс и титул юзера из users_global.json или None, если профиля нет."""
    user = parsers.get_user_global(user_id)
    if not user:
        return None

    title_key = user.get('purchased_title')
    title = TITLES.get(title_key) if title_key else None
    return {
        'rating': round(float(user.get('rating') or 0.0), 2),
        'coins': round(float(user.get('coins') or 0.0), 2),
        'purchased_title': title_key,
        'title_name': title['name'] if title else None,
        'title_emoji': title['emoji'] if title else None,
    }


def _apply(user_id, rating_delta: float = 0.0, coins_delta: float = 0.0,
           title=UNSET) -> bool:
    """Атомарно меняет рейтинг/монеты/титул в users_global.json."""
    try:
        users = parsers.load_users_global()
        uid = str(user_id)
        if uid not in users:
            logger.debug(f"economy: глобального профиля {user_id} нет — пропуск")
            return False

        user = users[uid]
        user['rating'] = round(float(user.get('rating') or 0.0) + rating_delta, 2)
        coins = float(user.get('coins') or 0.0) + coins_delta
        user['coins'] = round(max(0.0, coins), 2)
        if title is not UNSET:
            user['purchased_title'] = title

        return parsers.save_users_global(users)
    except Exception as e:
        logger.error(f"❌ economy._apply({user_id}): {e}")
        return False


def add_rating(user_id, delta: float) -> bool:
    return _apply(user_id, rating_delta=delta)


def add_coins(user_id, delta: float) -> bool:
    return _apply(user_id, coins_delta=delta)


def award(user_id, rating_delta: float, coins_delta: float) -> bool:
    return _apply(user_id, rating_delta=rating_delta, coins_delta=coins_delta)


# ============================================================
# НАЧИСЛЕНИЯ
# ============================================================

def award_message(user_id) -> bool:
    return award(user_id, RATING_MESSAGE, COINS_MESSAGE)


def award_norm(user_id) -> bool:
    logger.info(f"🏅 Норма: {user_id} +{RATING_NORM}R / +{COINS_NORM}C")
    return award(user_id, RATING_NORM, COINS_NORM)


def penalize_warn(user_id) -> bool:
    logger.info(f"⚠️ Варн: {user_id} {PENALTY_WARN}R")
    return _apply(user_id, rating_delta=PENALTY_WARN)


def penalize_ban(user_id) -> bool:
    logger.info(f"🚫 Бан: {user_id} {PENALTY_BAN}R")
    return _apply(user_id, rating_delta=PENALTY_BAN)


# ============================================================
# БОНУСЫ ЗА НЕДЕЛЮ/МЕСЯЦ БЕЗ ВАРНОВ
# (счётчики флуда — через контекст, явный chat_id не нужен)
# ============================================================

def _daily_sum(user_id, start: datetime.date, end: datetime.date) -> int:
    """Сумма сообщений за [start, end) по daily_counts текущего флуда."""
    try:
        data = parsers.load_json(counters_mod.daily_counts_file(), default={})
        if not isinstance(data, dict):
            return 0
        total = 0
        day = start
        uid = str(user_id)
        while day < end:
            total += int((data.get(day.isoformat()) or {}).get(uid, 0))
            day += datetime.timedelta(days=1)
        return total
    except Exception as e:
        logger.error(f"economy._daily_sum: {e}")
        return 0


def _set_marker(user_id, marker: str, value: str):
    try:
        data = counters_mod.load_counters()
        entry = data.get(str(user_id))
        if not isinstance(entry, dict):
            return
        entry[marker] = value
        counters_mod.save_counters(data)
    except Exception as e:
        logger.error(f"economy._set_marker({marker}): {e}")


def apply_period_bonuses(user_id) -> dict:
    """
    Начисляет бонусы за прошедшую неделю/месяц.
    Требование: была активность (≥1 сообщение) И 0 активных варнов.
    Вызывается при первом сообщении (другого планировщика нет: main.py запрещён).
    Возвращает {'week': bool, 'month': bool}.
    """
    awarded = {'week': False, 'month': False}
    try:
        info = counters_mod.load_counters().get(str(user_id))
        if not isinstance(info, dict):
            return awarded

        now = now_msk()
        week_start_str = counters_mod._get_current_week_start()
        week_start = datetime.date.fromisoformat(week_start_str)

        # --- неделя ---
        if info.get('bonus_week') != week_start_str:
            prev_start = week_start - datetime.timedelta(days=7)
            activity = _daily_sum(user_id, prev_start, week_start)
            warns = get_warns_count(user_id)
            if activity > 0 and warns == 0:
                award(user_id, RATING_WEEK, COINS_WEEK)
                awarded['week'] = True
                logger.info(f"🎁 Бонус недели: {user_id} +{RATING_WEEK}R / +{COINS_WEEK}C (сообщений: {activity})")
            _set_marker(user_id, 'bonus_week', week_start_str)

        # --- месяц ---
        month_key = now.strftime('%Y-%m')
        if info.get('bonus_month') != month_key:
            first_this_month = now.date().replace(day=1)
            prev_month_end = first_this_month
            prev_month_start = (first_this_month - datetime.timedelta(days=1)).replace(day=1)
            activity = _daily_sum(user_id, prev_month_start, prev_month_end)
            warns = get_warns_count(user_id)
            if activity > 0 and warns == 0:
                award(user_id, RATING_MONTH, COINS_MONTH)
                awarded['month'] = True
                logger.info(f"🎁 Бонус месяца: {user_id} +{RATING_MONTH}R / +{COINS_MONTH}C (сообщений: {activity})")
            _set_marker(user_id, 'bonus_month', month_key)

    except Exception as e:
        logger.error(f"❌ economy.apply_period_bonuses({user_id}): {e}")
    return awarded


# ============================================================
# ТОП И ТИТУЛЫ
# ============================================================

def top_by_rating(limit: int = 10) -> list:
    result = []
    try:
        for uid_str, user in parsers.load_users_global().items():
            if not isinstance(user, dict):
                continue
            title_key = user.get('purchased_title')
            title = TITLES.get(title_key) if title_key else None
            result.append({
                'id': int(uid_str),
                'name': user.get('custom_nickname') or user.get('full_name') or f"User {uid_str}",
                'username': user.get('username') or '',
                'rating': round(float(user.get('rating') or 0.0), 2),
                'coins': round(float(user.get('coins') or 0.0), 2),
                'purchased_title': title_key,
                'title_name': title['name'] if title else None,
                'title_emoji': title['emoji'] if title else None,
                'title_css': title['css'] if title else None,
            })
    except Exception as e:
        logger.error(f"❌ economy.top_by_rating: {e}")
        return []

    result.sort(key=lambda x: x['rating'], reverse=True)
    return result[:limit]


def get_title(user_id):
    user = parsers.get_user_global(user_id)
    if not user:
        return None
    return TITLES.get(user.get('purchased_title'))


def get_title_badge(user_id) -> str:
    title = get_title(user_id)
    if not title:
        return ''
    return f"{title['emoji']} {title['name']}"


def titles_for_shop(user_id=None) -> list:
    balance = get_balance(user_id) if user_id is not None else None
    owned = (balance or {}).get('purchased_title')
    result = []
    for key, title in TITLES.items():
        result.append({
            'key': key,
            'name': title['name'],
            'emoji': title['emoji'],
            'price': title['price'],
            'desc': title['desc'],
            'css': title['css'],
            'owned': key == owned,
        })
    return result


def resolve_title_key(query: str):
    """Принимает 'fire', 'огонь', '🔥', 'бог флуда' и т.п."""
    if not query:
        return None
    q = query.strip().lower()
    if q in TITLES:
        return q
    for key, title in TITLES.items():
        if q == title['name'].lower() or q == title['emoji']:
            return key
    return None


def buy_title(user_id, title_key: str):
    """
    Покупка титула: списываем монеты, ставим purchased_title (старый заменяется).
    Возвращает (ok, payload): payload = dict или строка-причина.
    """
    key = resolve_title_key(title_key)
    if not key:
        return False, "такого титула нет"

    title = TITLES[key]
    balance = get_balance(user_id)
    if balance is None:
        return False, "профиля нет в users_global.json"

    if balance['purchased_title'] == key:
        return False, "у тебя уже есть этот титул"

    if balance['coins'] < title['price']:
        return False, f"не хватает монет: нужно {title['price']:.0f}, у тебя {balance['coins']:.2f}"

    if not _apply(user_id, coins_delta=-title['price'], title=key):
        return False, "не удалось сохранить покупку"

    return True, {
        'key': key,
        'name': title['name'],
        'emoji': title['emoji'],
        'price': title['price'],
        'coins_left': round(balance['coins'] - title['price'], 2),
    }
