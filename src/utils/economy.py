"""
Геймификация и экономика (З3, обновлено 12.12.2026).

rating / coins / purchased_title — ГЛОБАЛЬНЫЕ поля, живут ТОЛЬКО в users_global.json.
Поэтому модуль работает через parsers.load_users_global / get_user_global /
save_users_global и НЕ принимает chat_id (флуд тут не при чём).

Монеты никогда не уходят в минус, рейтинг может.

Все цены/награды/штрафы берутся из utils.economy_config при каждом вызове
(кэш внутри economy_config по mtime), хардкода тут больше нет.

Правила (значения по умолчанию, меняются в data/system/economy_config.json):
  сообщение      +0.1 R / +0.2 C
  норма          +1.0 R / +2.0 C
  неделя без варнов (и была активность)  +0.5 R / +1.0 C
  месяц без варнов (и была активность)   +7.0 R / +14.0 C
  варн           −17.0 R (монеты не трогаем)
  бан (ручной)   −50.0 R (монеты не трогаем)

Товары (расходники) — счётчики в тех же глобальных профилях:
  warn_immunity — следующий варн не выдаётся;
  cleanup_pass  — пропуск одной чистки.
"""

import datetime
import logging

from utils import counters as counters_mod
from utils import economy_config
from utils import parsers
from utils.time_utils import now_msk
from utils.warns_utils import get_warns_count

logger = logging.getLogger(__name__)

UNSET = object()


# ============================================================
# БАЗА (глобальные данные)
# ============================================================

def get_balance(user_id) -> dict:
    """Баланс и титул юзера из users_global.json или None, если профиля нет."""
    user = parsers.get_user_global(user_id)
    if not user:
        return None

    titles = economy_config.load_config()['titles']
    title_key = user.get('purchased_title')
    title = titles.get(title_key) if title_key else None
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
    rewards = economy_config.load_config()['rewards']
    return award(user_id, rewards['message_rating'], rewards['message_coins'])


def award_norm(user_id) -> bool:
    rewards = economy_config.load_config()['rewards']
    logger.info(
        f"🏅 Норма: {user_id} +{rewards['norm_rating']}R / +{rewards['norm_coins']}C"
    )
    return award(user_id, rewards['norm_rating'], rewards['norm_coins'])


def penalize_warn(user_id) -> bool:
    penalty = economy_config.load_config()['penalties']['warn_rating']
    logger.info(f"⚠️ Варн: {user_id} {penalty}R")
    return _apply(user_id, rating_delta=penalty)


def penalize_ban(user_id) -> bool:
    penalty = economy_config.load_config()['penalties']['ban_rating']
    logger.info(f"🚫 Бан: {user_id} {penalty}R")
    return _apply(user_id, rating_delta=penalty)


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

        rewards = economy_config.load_config()['rewards']
        now = now_msk()
        week_start_str = counters_mod._get_current_week_start()
        week_start = datetime.date.fromisoformat(week_start_str)

        # --- неделя ---
        if info.get('bonus_week') != week_start_str:
            prev_start = week_start - datetime.timedelta(days=7)
            activity = _daily_sum(user_id, prev_start, week_start)
            warns = get_warns_count(user_id)
            if activity > 0 and warns == 0:
                award(user_id, rewards['week_rating'], rewards['week_coins'])
                awarded['week'] = True
                logger.info(
                    f"🎁 Бонус недели: {user_id} +{rewards['week_rating']}R / "
                    f"+{rewards['week_coins']}C (сообщений: {activity})"
                )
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
                award(user_id, rewards['month_rating'], rewards['month_coins'])
                awarded['month'] = True
                logger.info(
                    f"🎁 Бонус месяца: {user_id} +{rewards['month_rating']}R / "
                    f"+{rewards['month_coins']}C (сообщений: {activity})"
                )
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
        titles = economy_config.load_config()['titles']
        for uid_str, user in parsers.load_users_global().items():
            if not isinstance(user, dict):
                continue
            title_key = user.get('purchased_title')
            title = titles.get(title_key) if title_key else None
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


def get_title_by_key(title_key):
    """Титул по ключу (для WebApp/витрин), без похода в профиль."""
    if not title_key:
        return None
    return economy_config.load_config()['titles'].get(title_key)


def get_title(user_id):
    user = parsers.get_user_global(user_id)
    if not user:
        return None
    return get_title_by_key(user.get('purchased_title'))


def get_title_badge(user_id) -> str:
    title = get_title(user_id)
    if not title:
        return ''
    return f"{title['emoji']} {title['name']}"


def titles_for_shop(user_id=None) -> list:
    balance = get_balance(user_id) if user_id is not None else None
    owned = (balance or {}).get('purchased_title')
    result = []
    for key, title in economy_config.load_config()['titles'].items():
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
    titles = economy_config.load_config()['titles']
    q = query.strip().lower()
    if q in titles:
        return q
    for key, title in titles.items():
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

    title = economy_config.load_config()['titles'][key]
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


# ============================================================
# ТОВАРЫ (расходники) — счётчики в глобальном профиле
# ============================================================

def get_inventory(user_id) -> dict:
    """Инвентарь юзера: {item_key: count}. Нет профиля → все нули."""
    items = economy_config.load_config()['items']
    user = parsers.get_user_global(user_id)
    inventory = {}
    for key in items:
        try:
            inventory[key] = max(0, int((user or {}).get(key, 0) or 0))
        except (TypeError, ValueError):
            inventory[key] = 0
    return inventory


def items_for_shop(user_id=None) -> list:
    """Витрина расходников + сколько уже в инвентаре."""
    inventory = get_inventory(user_id) if user_id is not None else {}
    result = []
    for key, item in economy_config.load_config()['items'].items():
        result.append({
            'key': key,
            'name': item['name'],
            'emoji': item['emoji'],
            'price': item['price'],
            'desc': item['desc'],
            'owned_count': inventory.get(key, 0),
        })
    return result


def resolve_item_key(query: str):
    """Принимает 'warn_immunity', 'иммунитет от варна', '🛡️'."""
    if not query:
        return None
    items = economy_config.load_config()['items']
    q = query.strip().lower()
    if q in items:
        return q
    for key, item in items.items():
        if q == item['name'].lower() or q == item['emoji']:
            return key
    return None


def _add_item(user_id, key: str, delta: int) -> bool:
    """Атомарно меняет счётчик товара в users_global.json (не ниже нуля)."""
    try:
        if key not in economy_config.load_config()['items']:
            return False
        users = parsers.load_users_global()
        uid = str(user_id)
        if uid not in users:
            logger.debug(f"economy._add_item: глобального профиля {user_id} нет")
            return False

        user = users[uid]
        try:
            current = int(user.get(key, 0) or 0)
        except (TypeError, ValueError):
            current = 0
        user[key] = max(0, current + int(delta))
        return parsers.save_users_global(users)
    except Exception as e:
        logger.error(f"❌ economy._add_item({user_id}, {key}): {e}")
        return False


def has_item(user_id, key: str) -> bool:
    return get_inventory(user_id).get(key, 0) > 0


def consume_item(user_id, key: str) -> bool:
    """Уменьшает товар на 1, если он есть. Атомарно, иначе False."""
    try:
        if key not in economy_config.load_config()['items']:
            return False
        users = parsers.load_users_global()
        uid = str(user_id)
        if uid not in users:
            return False
        user = users[uid]
        try:
            current = int(user.get(key, 0) or 0)
        except (TypeError, ValueError):
            current = 0
        if current <= 0:
            return False
        user[key] = current - 1
        return parsers.save_users_global(users)
    except Exception as e:
        logger.error(f"❌ economy.consume_item({user_id}, {key}): {e}")
        return False


def buy_item(user_id, key: str):
    """
    Покупка расходника: цена из конфига, списание монет, +1 в инвентарь.
    Возвращает (ok, payload): payload = dict или строка-причина.
    """
    item_key = resolve_item_key(key)
    if not item_key:
        return False, "такого товара нет"

    item = economy_config.load_config()['items'][item_key]
    balance = get_balance(user_id)
    if balance is None:
        return False, "профиля нет в users_global.json"

    price = float(item['price'])
    if balance['coins'] < price:
        return False, f"не хватает монет: нужно {price:.0f}, у тебя {balance['coins']:.2f}"

    if not _apply(user_id, coins_delta=-price):
        return False, "не удалось сохранить покупку"

    if not _add_item(user_id, item_key, 1):
        # откатываем списание, чтобы юзер не остался без монет и без товара
        _apply(user_id, coins_delta=price)
        return False, "не удалось сохранить покупку"

    return True, {
        'key': item_key,
        'name': item['name'],
        'emoji': item['emoji'],
        'price': price,
        'coins_left': round(balance['coins'] - price, 2),
        'owned_count': get_inventory(user_id).get(item_key, 0),
    }
