# 🧠 AI_CONTEXT.md — Память и заметки для ИИ (Версия 13.0.0)

Этот файл создан для сохранения контекста разработки бота LoEzF_Bot. 
Любая новая модель ИИ должна прочитать этот файл ПЕРЕД началом работы.

## 🏗️ Архитектурные правила проекта
1. Все данные пишутся/читаются ТОЛЬКО через `src/utils/parsers.py`.
2. JSON-файлы нормализуются (если поля нет — функция подставляет значение по умолчанию).
3. Логика владельцев: `is_owner()` = `OWNER_ID` из `.env` ИЛИ ранг `1` в `admins.json`.
4. Кнопки в InlineKeyboardButton всегда с `text=`.
5. **Атомарная запись:** Все `save_json` идут через `tmp` + `os.replace` + `.bak`.
6. **Статистика:** `stats_tracker.py` пишет аптайм/даунтайм/богтайм в `stats_history.json`. `main.py` раз в минуту собирает стату.
7. **Очистка данных:** `/free` больше не удаляет юзера из базы (сохраняет `changes_count`).
8. **Бэкапы:** Логика вынесена в `utils/backup_utils.py`. Авто-бэкап раз в сутки в 03:00 МСК.
9. **Юридический щит (152-ФЗ):** Бот НЕ собирает ПД (не пишет в JSON, не считает сообщения, не проверяет профиль), пока юзер не нажал кнопку «Согласен» (`agreed_to_privacy: true`).
10. **TTS (Голос):** Генерация через ElevenLabs в `utils/tts_utils.py`. Настройки в `system_settings.json` (`tts_mode`, `tts_voice`).
11. **Самоконтроль (Self-Check):** `utils/self_check_utils.py` раз в час проверяет целостность баз и присылает отчет владельцу.
12. **⚠️ КРИТИЧЕСКОЕ ПРАВИЛО ДОКУМЕНТАЦИИ:** Любые изменения в `GUIDE_FOR_AI.txt`, `AI_CONTEXT.md`, `CHANGELOG.md` делаются ТОЛЬКО с разрешения владельца. Файлы всегда выдаются ЦЕЛИКОМ. Никаких "сокращений" и "удалений лишнего" без явного приказа.
13. **WebApp:** Стек FastAPI (`webapp_api.py`) + HTML (`webapp.html`). Раздается через `Tailscale Funnel`. В JS используются относительные пути (`/api/...`).
14. **Кастомизация WebApp:** В `users.json` добавлены поля `theme`, `avatar_emoji`, `custom_nickname`. API отдает их фронтенду для отрисовки.
15. **Лента событий:** `activity_logger.py` пишет в `activity_feed.json` (хранит 250 последних событий). Вызывается в `apply_handlers.py`, `request_commands.py`, `chat_member.py` и `webapp_api.py`.
16. **🆕 ЭТАП 3 — мультифлуд:** данные делятся на `data/general_flood_info/` (общее) и `data/flood_personal/{chat_id}/` (на флуд). Реестр юзер→флуд: `data/system/floods.json`. Пути строятся через `config.get_flood_dir(chat_id)`. Движок (`main.py`, `proxy_manager.py`) остаётся на `data/system/` и `data/logs/`.
17. **🆕 Membership (важно!):** Членство во флуде = запись в `flood_personal/{chat_id}/users.json`. `users_global.json` — только профили (username, birthday, theme...). Юзер, который есть в global, но не в personal этого флуда, **не является участником** этого флуда. `load_users(chat_id)` собирает участников из personal и подтягивает профиль из global.

## 🐞 Известные грабли (Bugs/Gotchas)
1. **`set_chat_member_tag`:** Метод СУЩЕСТВУЕТ. Требует права `can_manage_tags`. Лимит 16 символов.
2. **`chat_member` vs `my_chat_member`:** Для вступления людей используется `@router.chat_member()`.
3. **Спам в чате:** В `chat_member.py` нельзя проверять `is_fully_registered`, только наличие юзера `if user:`. Если юзера нет — шлем напоминалку про `/apply`.
4. **`callback is too old`:** Нужен `try/except TelegramBadRequest` (юзаем `_safe_answer`).
5. **Циклический импорт:** Нельзя импортировать `format_role_display` из `role_utils` в `admin_utils`.
6. **Прокси:** Каскад Happ (10808) -> Karing (3066) -> напрямую. Не трогать.
7. **`WinError 5`:** Ошибка «Отказано в доступе» при записи JSON. Возникает, если файл открыт в редакторе или антивирус блокирует. Атомарная запись спасает от потери данных.
8. **`WSAEACCES (10013)` при туннелях:** Главная причина — **Kill Switch в VPN**. Если он включен, ни один туннель не пробьётся. Выключить Kill Switch или использовать Tailscale Funnel.
9. **403 Forbidden в WebApp:** При использовании Tailscale заголовок `Authorization` может вырезаться. В WebApp API мы перешли на кастомный заголовок `X-Telegram-Init-Data`.
10. **🆕 `UnicodeEncodeError` (cp1251):** `print()` и `logging` с эмодзи падают в Windows-консоли. В `config.ensure_directories()` используется `_safe_print()`, в миграторе — `sys.stdout.reconfigure(encoding='utf-8')`. Не заменять на голый `print()`.
11. **🆕 Split `users.json`:** `save_users` пишет персональный файл флуда целиком, а `users_global.json` — update-merge (чтобы не снести профили юзеров других флудов). `remove_user` удаляет только из флуда, профиль в global остаётся.
12. **🆕 `add_user` и профиль:** при регистрации во втором флуде функция берёт существующий профиль из global, чтобы не затереть `theme`/`avatar_emoji`/`birthday` дефолтами.
13. **🆕 Контекст флуда:** `flood_context.get_current_flood()` — ContextVar. Нельзя читать/писать данные вне update-обработчика с расчётом на конкретный флуд: контекст там пуст → GENERAL. В `handlers/__init__.py` middleware навешивается на `message/edited_message/callback_query/chat_member/my_chat_member` каждого роутера.
14. **🆕 `data/` в git:** папка с данными лежит в репозитории — после миграции git показывает удаление старых JSON (они переименованы в `.old`). Не коммитить вслепую.
15. **🆕 `is_new_user` (фикс 29.11.2026):** «новый» = только свежий `joined_at` (<N дней). Отсутствие `joined_at` → **False**. Раньше было наоборот, из-за чего `/checknorm` и авто-напоминания о норме молча выкидывали всех легаси-юзеров (и получалось «✅ Все молодцы»). Если снова понадобится «не наказывать без данных» — делать это явным флагом, а не дефолтом.
16. **🆕 WebApp — отдельный процесс:** бот и `webapp_api.py` не делят память. Всё, что WebApp показывает про бота (heartbeat, FSM, последние сообщения), бот пишет в `data/system/console_feed.json` (`utils/console_feed.py` + `middlewares/console_feed.py`). `ACTIVE_SESSIONS` из `checknorm_commands` в WebApp **не видны**.
17. **🆕 Консоль WebApp:** только rank 1-2 (`_require_console_admin`), 403 остальным. `main.py`-циклы консоль честно помечает как `not_observable` — они не пишут heartbeat.
18. **🆕 Русские алиасы:** кириллица в `Command()` работает (фильтр aiogram парсит текст, не entity). `ignore_mention` по умолчанию False → `/старт@бот` тоже сработает. `/обновить` = `/update`; у `/refresh` алиас `/обновить_список` (чтобы не было коллизии).
19. **🆕 `html.escape(None)` = краш (29.11.2026):** `dict.get(key, default)` подставляет default только если ключа НЕТ. Если ключ есть со значением `None` (например `role: null` в `requests.json`), `html.escape` падает с `'NoneType' object has no attribute 'replace'`. Решение: `utils/text_utils.esc(value, default='?')` — во всех хендлерах `html.escape(` заменён на `esc(` (77 мест). **Не возвращать `html.escape` для данных из JSON.** Также `req.get('created_at')[:16]` заменено на `(… or '')[:16]` в `webapp_api.py` (None-срез = TypeError).
20. **🚨 aiogram: несколько фильтров в декораторе = AND, не OR (30.11.2026):** `@router.message(Command('start'), Command('старт'))` требует, чтобы текст был одновременно `/start` и `/старт` → не матчится НИКОГДА. Симптом: бот «handled» за 20 мс, в логах пусто, ответа нет. Правильно: **один** `Command('start', 'старт', 'помощь')` (мультиаргументный). Проверять так: `h.filters[i].callback.commands` должен содержать все имена в одной коллекции. Поймали на P2 (русские алиасы) — после фикса 63 декоратора склеены.
21. **🚨 catch-all `@router.message()` глотает команды (30.11.2026):** в `chat_member.py` есть ловящий все сообщения хендлер `handle_message`. Для команд он делал `return` — а это НЕ передаёт эстафету дальше: propagation останавливается, и роутеры ПОСЛЕ chat_member (петиции, любые новые) команду не видят. Правильно: `raise SkipHandler()` (from `aiogram.dispatcher.event.bases`). Симптом: конкретная команда молчит, при этом другие (из более ранних роутеров) работают. **Новые роутеры добавлять ДО chat_member или проверять, что catch-all кидает SkipHandler.**

## 📈 Реализованные фичи (актуально на 16.11.2026)
- **WebApp v1.5:** Запущен Mini App. Поддерживает кастомные темы (10 штук), аватарки-эмодзи, кастомный никнейм, графики по дням/неделям, ленту событий, диагностику.
- **TTS (ElevenLabs):** Бот озвучивает поздравления с ДР и уведомления о снятии реста.
- **152-ФЗ Комплаенс:** Бот блокирует любые действия для юзеров без `agreed_to_privacy`.
- **Диагностика:** `/diag` в боте и вкладка "Диаг" в WebApp (с диаграммами CPU/RAM/Uptime).
- **Заявки:** Rate-limit, проверка `closed_mode`, атомарность, откат. В WebApp есть защита от "тыка" (красная плашка).

## 🔄 Жизненный цикл пользователя (User Lifecycle)
1. **Трафик:** Юзер приходит как "Нью".
2. **Согласие (152-ФЗ):** Пишет `/start` ➡️ Жмет «✅ Согласен» ➡️ Бот начинает собирать данные.
3. **Подача заявки:** Через WebApp или `/apply` в ЛС.
4. **Вступление:** Принятие во флуд по ссылке.
5. **Общение:** Юзер пишет в чат. Бот считает сообщения (в день/неделю).
6. **Уход:** Ливает ➡️ `check_kicked_loop` чистит данные.

## 📝 Текущий статус (TODO)
- [x] **Этап 1-5:** База, Заявки, TTS, Self-Check, 152-ФЗ (ЗАВЕРШЕНЫ)
- [x] **Этап 6:** Telegram WebApp v1.0 (Базовый запуск).
- [x] **Этап 7:** WebApp v1.5 (Кастомизация, диагностика, лента событий).
- [ ] **Этап 8:** WebApp v2.0 (Геймификация, AI-модерация, пуш-уведомления).
- [ ] **Этап 3 (мультифлуд):** ЗАВЕРШЁН (A-G).
- [x] **P1 — фикс `/checknorm` (29.11.2026):** категории считаются напрямую по `get_message_count` и порогам; нью/рест/без-роли показываются в сводке и не наказываются; «все молодцы» больше не врёт. Сейчас по ТЕСТУ: варн 3, бан 10, нью 3, без роли 4.
- [x] **P2 — русификация команд (29.11.2026):** 59 декораторов `Command()` получили русские алиасы (13 файлов хендлеров). Английские не тронуты. В `/help` добавлена группа «🇷🇺 Русские алиасы». Конфликт `/обновить` решён: `/update` → `/обновить`, `/refresh` → `/обновить_список`. `set_bot_commands()` в `main.py` НЕ обновлён (файл запрещён) — нужно отдельное разрешение.
- [x] **P3 — тотал Self-Check (29.11.2026):** создан `utils/self_check_utils.py` (10 проверок: битые JSON, размеры счётчиков, расхождения users↔roles, свежесть бэкапа, пинг прокси, зависшие заявки, `joined_at`, конфликты рангов админов, занятые роли без владельца, просроченные ресты). Отчёт ✅/⚠️/❌. Кнопка «🔍 Self-Check» в `/diag`. Фоновый цикл раз в час запускается из `middlewares/self_check_starter.py` при первом update (main.py не тронут).
- [x] **P4 — петиции (29.11.2026):** `utils/petitions_utils.py` + `handlers/petitions.py` + роутер. Файл `flood_personal/{chat_id}/system/petitions.json`. Команды `/petition_create|vote|list|cancel` + русские алиасы. Лимит 3 активных, один голос, нельзя за себя; при достижении цели/предложении — уведомление в `ADMIN_GROUP_ID`.
- [x] **P5 — консоль WebApp (29.11.2026):** 7 эндпоинтов `/api/console/*` (status, errors, fsm_sessions, requests_queue, system_load, recent_messages, background_tasks), только rank 1-2. Бот пишет `data/system/console_feed.json` через `middlewares/console_feed.py` (сообщения, FSM, heartbeat; троттлинг 1 c). Фронт: вкладка «🖥️ Консоль» с терминалом (чёрный фон, зелёный текст, сканлайны, мигающий курсор, typewriter), автообновление 5 c, пауза/обновить.

## 🚧 ЭТАП 3: Мультифлуд — детальный статус

### Что сделано
- [x] **Этап A — `src/config.py`:** новые константы (`GENERAL_FLOOD_INFO_DIR`, `FLOOD_PERSONAL_DIR`, `FLOODS_REGISTRY_FILE`, `USERS_GLOBAL_FILE`, `ADMINS_GLOBAL_FILE`, `SYSTEM_SETTINGS_GLOBAL_FILE`, `ALIASES_GLOBAL_FILE`, `UNSUBSCRIBED_GLOBAL_FILE`, `USERS_HISTORY_GLOBAL_DIR`, `ENGINE_TTS_DIR`), функции `get_flood_dir()`, `get_flood_system_dir()`, `ensure_flood_dirs()`. Старые константы помечены DEPRECATED (пока смотрят на старые пути).
- [x] **Этап B — `src/migrate_data_structure.py`:** миграция выполнена в ТЕСТ 29.11.2026. Перенесено: 20 юзеров (split), 3 админа (2 global rank 1 + 1 personal rank 3), 556 ролей, 16 message_counts, 9 daily_counts, 27 заявок, 19 файлов истории, 20 настроек. `floods.json` — 20 записей → `-1002525087180`. Оригиналы переименованы в `.old`, бэкап `data/_pre_migration_backup_2026-11-29_19-12-09/`, лог `data/migration.log`. Повторный запуск блокируется (exit 2).
- [x] **Этап C — `utils/parsers.py`:** многоключевой кэш по chat_id, `chat_id=None` во всех функциях данных, merge/split users, membership по personal-файлу, admins с `scope` и эффективным рангом `min`, requests/roles по флуду, settings глобальные, `clear_cache(chat_id=None)`. Круг load→save→load идентичен, данные сверены с бэкапом (0 расхождений).
- [x] **Этап E — мультифлуд в хендлерах:** через `ContextVar` + `FloodContextMiddleware` на всех роутерах (`handlers/__init__.py`), без правки 276 вызовов и без касания `main.py`. `config.get_flood_dir()` при `chat_id=None` берёт флуд из контекста. `handlers/utils.py` переведён на config-пути (был хардкод `data/users/...`). Для `/start` добавлен `parsers.get_global_profile()` — согласие 152-ФЗ проверяется глобально.
- [x] **Этап F — `webapp_api.py`:** `sys.path` на `src`, пути на GENERAL-флуд, `users` читаются/пишутся через `parsers.load_users/save_users` (merge/split). Round-trip проверен: 20 юзеров, 0 расхождений с бэкапом.
- [x] **Этап G — документация:** `GUIDE_FOR_AI.txt` — раздел 9 (карта новых путей + membership) и раздел 35 (актуальное дерево data/); старое помечено как историческое. `AI_CONTEXT.md` обновлён.

### Что осталось (этап 3 завершён)
- [x] **Этап E:** мультифлуд в хендлерах через контекст (см. выше).
- [x] **Этап F:** `webapp_api.py` — новые пути + parsers.
- [x] **Этап G:** `GUIDE_FOR_AI.txt` (разделы 9 и 35) + этот файл.
- [ ] Дальше — «Этап 5» (см. идеи): фоновые циклы по всем флудам, `/floods`, кросс-флуд статистика.

### Ограничения текущего этапа
- **Контекст флуда** (`src/flood_context.py`) устанавливается `middlewares/flood_context.py` на каждом роутере. Вне обработки update (скрипты, фоновые задачи, `main.py`) контекст пуст → используется `GENERAL_CHAT_ID`.
- `RegistrationCheckMiddleware` висит на `dp.message` и выполняется ДО роутеров → проверяет согласие/админа по `GENERAL`-флуду. Юзер, который есть только во втором флуде, может получить требование пройти `/start`. Лечится в этапе 5 переносом проверки в контекст.
- `main.py` фоновые циклы (`check_rests_loop`, нормы, авто-ресты) и `sync_roles_from_files()` — только `GENERAL_CHAT_ID`.
- WebApp жёстко на `GENERAL_CHAT_ID` (выбор флуда — этап 5).
- `data/logs/` и `data/roles/*.txt` остаются на месте (`main.py`/`proxy_manager.py` не трогаем).
- `.old`-файлы и `data/_pre_migration_backup_*` не удалять до стабилизации. Git видит удаление `data/roles/roles_status.json` и `data/system/free_role_ids.json` — это переименование в `.old`, не потеря. `data/` лучше исключить из git (идея).

### Идеи на будущее
- **Этап 5:** цикл по реестру флудов для фоновых задач (ресты, нормы, синк ролей, бэкапы).
- Команда владельца `/floods` для управления `floods.json` (подключить юзера ко второму флуду без правки файла).
- Кросс-флуд статистика (глобальный `/stats` по всем флудам).
- После стабилизации — удалить `.old`, `data/_pre_migration_backup_*` и deprecated-константы из `config.py`.
- `backup_utils.py` — собирать бэкап по всем флудам из реестра.
- WebApp: выбор флуда (сейчас жёстко GENERAL).

### Принятые архитектурные решения
- `resolve_flood_id()`: `chat.id == GENERAL` или `chat.id` есть среди значений `floods.json` → `chat.id`; иначе `from_user.id` из реестра; не нашли → `GENERAL_CHAT_ID`.
- `admins_global.json` — ранги 1–2; `flood_personal/{chat_id}/admins.json` — 1–3; эффективный ранг = `min`; `is_admin` = true, если есть в любом из двух.
- Split `users.json`: global — `username, full_name, birthday, agreed_to_privacy, notify_norm, rating, custom_nickname, theme, avatar_emoji` (+неизвестные поля), personal — `role, extra, changes_count, rest, rest_end_date, invite_link, invite_expire, apply_sent, grace_until, is_fully_registered`.
- Форматы JSON не меняются — только пути и разбиение.

### ⚠️ Инцидент 29.11.2026 (для истории)
При тестировании `add_user` в фейковый флуд `-999999` тестовое имя записалось в `users_global.json` реальному юзеру. Обнаружено сразу, профиль восстановлен из `_pre_migration_backup_2026-11-29_19-12-09/` (3 поля), сверка с бэкапом: 0 расхождений. Вывод: тестовые записи делать только на копии данных или с фиктивным uid.

22. **🆕 `save_json` теперь может кинуть `RuntimeError` (02.12.2026):** на `OSError` с `winerror==5` / `errno in (5,13)` делаем 5 попыток по 1 с; после пятой — удаляем `.tmp`, `CRITICAL` и `raise`. Не-WinError5 ошибки по-прежнему `log + return False`. Вызывающий код, который не ждёт исключения, должен быть готов.
23. **🆕 Экономика — ТОЛЬКО `users_global` (обновлено 05.12.2026):** `rating` (float, 50.0), `coins` (float, 0.0), `purchased_title` (str|null) живут только в `users_global.json`. `utils/economy.py` работает через `parsers.load_users_global() / get_user_global() / save_users_global()` и **не принимает chat_id** — membership во флуде не нужен. Старые сигнатуры с `chat_id` удалены, все вызовы (`chat_member`, `economy_commands`, `webapp_api`) обновлены. Если правишь экономику — не возвращай `load_users(chat_id)`/`get_user(uid, chat_id)`, иначе рейтинг уедет в персональные файлы флуда.
24. **🆕 Маркеры бонусов в counters (02.12.2026):** `bonus_week` / `bonus_month` лежат в записи `message_counts.json` флуда и переживают ролловер недели (перенос в `increment_message_count`). Бонус даётся только при активности за прошлый период и 0 варнов; молчавшим — нет.
25. **🆕 AI-модерация (02.12.2026):** только `GENERAL_CHAT_ID`, только оповещение в `ADMIN_GROUP_ID` (без санкций). Ключи: `DEEPSEEK_API_KEY` → `DEEPSEEK_API_KEY_BACKUP`, URL `DEEPSEEK_BASE_URL` (дефолт `https://api.deepseek.com/v1`). Настройка `ai_moderation_enabled` по умолчанию **False**. Cooldown 10 c/юзер, вызов в `asyncio.create_task`.
26. **🆕 Бан — только ручной:** рейтинг −50 снимается ТОЛЬКО в ветке `бан @user` от админа (`_try_parse_warn_command`). Выход/кик юзера рейтинг не трогает; `/checknorm` — только рекомендации.

## 🆕 АПДЕЙТ 02.12.2026 (З1-З5: баги + геймификация + AI)

### Что сделано
- [x] **З1 — WinError 5:** `parsers.save_json` ретраит `os.replace` 5 раз по 1 c (winerror 5 / errno 5,13), после пятой — CRITICAL + `RuntimeError`, `.tmp` удаляется. Плюс терпимость к `path` без директории.
- [x] **З2 — datetime:** новый `utils/time_utils.py` (`MSK`, `now_msk`, `parse_msk`, `days_ago_msk`). `admin_stats` (`_parse_iso`, cutoffs, strptime), `counters.is_new_user`, `chat_member` — все даты aware Europe/Moscow.
- [x] **З3 — геймификация/экономика:** поля `rating`/`coins`/`purchased_title`; `utils/economy.py` (сообщение +0.1R/+0.2C, норма +1R/+2C, неделя +0.5R/+1C, месяц +7R/+14C, варн −17R, бан −50R, магазин титулов); хуки в `chat_member`; `handlers/economy_commands.py` (`/rating`, `/shop`, `/buy` + RU-алиасы), роутер до `chat_member`; титулы в `/members` и WebApp; вкладки «🏆 Рейтинг»/«🛒 Магазин» + огонь-CSS.
- [x] **З4 — AI-модерация:** `utils/ai_moderation.py` (2 ключа + fallback, base URL из env, JSON-парсинг, cooldown); только GENERAL; уведомление в админ-группу со ссылкой; настройка `ai_moderation_enabled` + кнопка в `/settings` (default off).
- [x] **З5 — push:** хук `send_petition_notification()` в `utils/petitions_utils.py`, используется в `handlers/petitions.py`; AI-уведомление — через `ADMIN_GROUP_ID`.

### Форматы JSON (новое)
`users_global.json` — добавлены поля:
- `rating`: float (по умолчанию 50.0), может уходить в минус
- `coins`: float (0.0), не уходит в минус
- `purchased_title`: `"fire" | "legend" | "floodgod" | null`
`message_counts.json` (флуд) — служебные маркеры: `bonus_week` (ISO-дата начала недели), `bonus_month` (`YYYY-MM`).
`system_settings.json` — `ai_moderation_enabled` (bool, default false).

### Тесты
`save_json` (2 фейла → успех; 5 → RuntimeError, tmp удалён), datetime-хелперы, economy (сообщение/норма/варн/бан/покупка/топ/бонусы активности), AI (disabled/no_key/парсинг/ссылка), WebApp (rating/shop), 17 роутеров, команды economy. Все зелёные.

27. **🆕 Очередь задач (06.12.2026):** все фоновые задачи идут через `utils/task_queue.py` — ОДИН worker, последовательно. Файл `data/system/task_queue.json`, лимит 1000 (drop oldest), failed — `task_queue_failed.json` (3 попытки). Регистрация: `background/schedule.py` (`SCHEDULES` + `HANDLERS`), сами тела — `background/jobs.py`. Интервалы (06.12.2026): bot_control 30 c, network_monitor/stats_collector 300 c, check_rests/check_kicked 600 c, expire_warns 3600 c, cleanup_tick 300 c; auto_backup/tts_cleanup/sync_roles/birthdays — daily, norm_* — weekly. Одна периодическая задача на тип (дедуп в enqueue + prune в bootstrap), при ошибке — ОДИН retry, без дубля. Циклов в `main.py` больше НЕТ (удалены, стартует `task_queue.start_worker(bot)`).
28. **🆕 Управление ботом из WebApp:** `data/system/bot_command.json` (`{"action":"restart|shutdown","requested_by","ts"}`); исполняет задача очереди `bot_control` (раз в 5 c) через `utils/bot_control.py` (`os.execl`/`os._exit`). Просроченные команды (>120 c) игнорируются.
29. **🆕 Чистка по расписанию (06.12.2026):** настройки `cleanup_day` (Пн=0), `cleanup_hour` (0–23, UI с AM/PM), `cleanup_duration_hours=1` (фикс), `cleanup_last_notified`. `/checknorm` пускает только в это окно (если `checknorm_time_window_enabled`). `cleanup_tick` в очереди (каждые 5 мин) шлёт напоминание админам.
30. **🆕 joined_at бэкфилл:** если `joined_at` пуст и в `daily_counts` есть активность ≥2 дней назад → ставим `now-14d` (один раз, при сообщении). Новичкам без истории — не ставим.
31. **🆕 Пересыльщик + тикеты (06.12.2026):** отдельный бот `src/sedrikai_bot.py` (токен `SEDRIKAI_BOT_TOKEN`, нет токена → не стартует), свой Dispatcher, лог `data/logs/sedrikai_bot.log`. НЕ читает `users.json`/`admins.json`. Свои файлы: `data/system/tickets.json`, `data/system/forward_map.json`. Тикеты глобальные, после закрытия удаляются.
32. **🆕 WebApp-поле `fire_anim_disabled`:** глобальный bool профиля; тумблер в настройках WebApp отключает летящие искры при титуле «Огонь». Искры — CSS/JS слой `#fire-embers`, Chart.js для графиков (уже был подключён).
33. **🆕 WebApp diag/actions:** `/api/admin/diag` расширен (uptime_stats, background, integrity, proxy ping), `/api/admin/diag/chart` (day/week/month), `/api/admin/diag/action` (rank 1: backup/clear_cache/fix_integrity/selfcheck/restart_api/restart_bot/shutdown). `restart_bot`/`shutdown` НЕ убивают API — пишут `bot_command.json`.

## 🆕 БОЛЬШОЙ АПДЕЙТ 06.12.2026

### Что сделано
- [x] **З1 `/help`:** пересобраны группы (Основное / Экономика / Заявки / Ресты / Калы / Админ / Диагностика / Владелец / Алиасы), добавлены `/rating /shop /buy`, петиции, кнопки «🪙 Экономика» и «🩺 Диагностика».
- [x] **З2 WebApp:** `/api/admin/diag` (реальные uptime-статы, фон-задачи, целостность, пинг прокси), `/api/admin/diag/chart?period=day|week|month`, `/api/admin/diag/action` (rank 1: бэкап/кэш/починка/selfcheck/перезапуски/стоп). В UI: bar-график с периодами, doughnut Uptime/Bugtime/Downtime, кнопки действий, карточки background/integrity, рестайл магазина/рейтинга, летящие искры при титуле «Огонь» + тумблер `fire_anim_disabled`.
- [x] **З3:** очередь задач (`utils/task_queue.py`, 15 типов, лимит 1000, последовательный worker, retry×3, failed-файл); ВСЕ 13 циклов `main.py` перенесены в `background/jobs.py` + удалены из `main.py`; настройки чистки (день/час/1 час фикс) + `cleanup_tick`; `joined_at` бэкфилл (активность ≥2 дней → now-14d).
- [x] **З4 Пересыльщик + тикеты:** `src/sedrikai_bot.py` (второй Dispatcher в `main.py`), пересылка ЛС↔админ-группа (Reply, кнопка, `/reply`), тикеты FSM 3 шага, админ-меню с пагинацией, ответ/закрытие с уведомлениями, `data/system/tickets.json`. `users.json`/`admins.json` не трогаются.
- [x] `bot/` (внешний проект с `.env`) добавлен в `.gitignore`.

### Форматы JSON (новое)
- `task_queue.json`: `{"seq":N,"dropped":N,"items":[{"id","type","payload","schedule","next_run_at","created_at","attempts"}]}`
- `task_queue_failed.json`: `{"items":[задача + "error","failed_at"]}` (хранит 200 последних)
- `bot_command.json`: `{"action":"restart|shutdown","requested_by":id,"ts":ISO}`
- `tickets.json`: `{"<id>":{"id","user_id","username","full_name","subject","description","status","created_at","answered_at","answer","answered_by","closed_at"}}`
- `forward_map.json`: `{"<message_id_в_админке>": user_id}`
- `system_settings.json`: `cleanup_day`, `cleanup_hour`, `cleanup_duration_hours`, `cleanup_last_notified`
- `users_global.json`: `fire_anim_disabled` (bool, false)

### Ограничения / нюансы
- Очередь последовательная: долгая задача (например, norm_reset с ожиданием до 15 мин) задерживает остальные — так и задумано.
- Тикеты и очередь — глобальные (не по флудам).
- `webapp_api.py` в `.gitignore` — правки WebApp живут только на диске, в git без `-f` не попадут.
- Пересыльщик при реконнекте пересоздаёт Dispatcher → незавершённые FSM сбрасываются.
- `bot/` — чужой проект, не трогаем и не коммитим.

34. **🆕 SedrikAI: группа поддержки (08.12.2026):** пересыльщик и тикеты работают через `SUPPORT_GROUP_ID` (config, из .env), `ADMIN_GROUP_ID` больше не используется. При старте `_check_support_group()`: `get_chat` + `get_chat_member(bot)` → проверка id (`-100...`), членства и прав. Провал → warning + одно ЛС `OWNER_ID`, юзеру «поддержка временно недоступна». В `_safe_send` теперь `logger.exception` (полный traceback).
35. **🆕 Ошибка forward_map/forward (08.12.2026):** раньше `_safe_send` терял причину — теперь traceback в `data/logs/sedrikai_bot.log`; forward_map пишется после успешной отправки.
36. **🆕 Uptime-график (08.12.2026):** старый `/api/admin/diag/chart` (сообщения) УДАЛЁН. Новый `/api/admin/diag/uptime_chart?period=day|week|month` → `series {uptime, downtime, bugtime}` в минутах: day=24 часа (`stats_hourly.json`, хранит 48 ч), week=7 дней, month=30 дней из `stats_history.json`. `stats_tracker.add_time()` пишет в оба файла.
37. **🆕 Команды WebApp (08.12.2026):** отдельный watcher `utils/bot_command_watcher.py` (2 c, НЕ в общей очереди). Протокол: `bot_command.json` `{id,action,requested_by,ts}` → `bot_command_result.json` `{id,action,status,message,report,ts}`. API: POST `/api/admin/diag/action` → `{id,status:"queued"}`, GET `/api/admin/diag/action/status?id=` → pending/ok/error. `restart_bot`/`shutdown` пишут результат ДО `os.execl`/`os._exit`. Команды без id или старше 120 c игнорируются.
38. **🆕 Приватность (08.12.2026):** `utils/privacy.py`; зарегистрирован = роль не пустая/не `'0'`; админ rank 1-2 видит всё; своя карточка полная. Маскируются `id/username/full_name/custom_nickname/birthday/invite_*/extra/owner_id/coins/титул`; рейтинг/счётчики остаются. Маска — на сервере (API), не в JS: `/api/top_users`, `/api/rating/top`, `/api/roles` (добавлена auth-зависимость). `/api/profile` отдаёт `registered`.

## 🆕 БАГФИКС-БАТЧ 08.12.2026

### Баг 1 — SedrikAI
- `SUPPORT_GROUP_ID` в `config.py`; все ссылки пересыльщика переведены с `ADMIN_GROUP_ID`.
- `_check_support_group()` при старте: формат id, `get_chat`, членство и права бота; warning + одно ЛС владельцу; юзеру «поддержка временно недоступна» без спама.
- `_safe_send` и forward: полный traceback в `data/logs/sedrikai_bot.log`; forward_map пишется только после успешной отправки.

### Баг 2 — График
- Удалён график «Сообщения» и его API. Новый grouped-bar Uptime/Bugtime/Downtime с периодами День (24 ч) / Неделя (7 дн) / Месяц (30 дн).
- Новая почасовая агрегация `data/system/stats_hourly.json` (48 ч), дневная история не менялась. Doughnut общего итога сохранён.

### Баг 3 — Кнопки диагностики
- Отдельный watcher команд (2 c), не в общей очереди.
- Полный цикл: API ставит команду с id → бот исполняет → результат в `bot_command_result.json` → WebApp опрашивает статус до 15 c и показывает текст результата («бэкап создан», «кэш сброшен», ошибка).
- `restart_bot`/`shutdown` пишут результат до перезапуска; все действия — только rank 1.

### Баг 4 — Приватность
- `utils/privacy.py`: маска на уровне API для незарегистрированных (без роли), своя карточка и админ — полностью.
- Замаскированы `/api/top_users`, `/api/rating/top`, `/api/roles` (добавлена auth-зависимость); в WebApp — «🔒 Участник» и плашка «Пройди /apply».
- Бот: подсказки в `/members` и `/roles`; остальные не-админские команды личных данных не отдают.

### Форматы JSON (новое)
- `stats_hourly.json`: `{"YYYY-MM-DDTHH:00": {"uptime":сек,"bugtime":сек,"downtime":сек}}` (48 ч)
- `bot_command.json`: `{"id","action","requested_by","ts"}`
- `bot_command_result.json`: `{"id","action","status":"ok|error","message","report","ts"}`


39. **🆕 Чистка логов очереди/вотчера (08.12.2026):** битый/без-id `bot_command.json` вотчер удаляет молча (DEBUG один раз, без .bak-фолбэка). Задачи неизвестных типов (например старый `bot_control`) выкидываются из очереди в `bootstrap` и при `pop` — без WARNING и без возврата. `parsers.save_json(..., retry_delay=0.1)` + `await asyncio.sleep(0.1)` перед retry — меньше WinError 5.

40. **🆕 Двухполосная очередь (11.12.2026):** апдейты идут через `dp.update.outer_middleware(QueueMiddleware)` (`utils/update_queue.py`). Fast (`/start,/help,/about,/aboutme,/menu,/hide` + алиасы, лёгкие callback'и) — сразу; slow → `data/system/queue.db` (`updates`), воркеры (2) шардируют по `chat_id` и возвращают через `dp.feed_update(bot, update, from_queue=True)`. Антифлуд до очереди: 5/2c, 20/10c. `processing→pending` при старте; maintenance чистит done>1ч.
41. **🆕 Планировщик на SQLite:** `utils/task_queue.py` переписан на `data/system/tasks.db` (tasks/tasks_failed/meta), публичная API та же. `task_queue.json` НЕ читается (лежит как архив). Воркеры стартуют в `main.py` после `on_startup` (`start_update_workers(dp, bot, 2)`), там же `run_manager_bot`.
42. **🆕 Экономика в JSON:** все цены/награды/штрафы — `data/system/economy_config.json` (`utils/economy_config.py`, дефолты, mtime-кэш). `economy.py` больше не держит констант. Редактор: `GET/PUT /api/admin/economy` (rank 1) + модалка в WebApp.
43. **🆕 Читы/расходники:** `cheats_enabled` (per-flood, default False) в `/settings`. Товары `warn_immunity` (200) и `cleanup_pass` (300) — инвентарь в глобальном профиле (`warn_immunity`,`cleanup_pass`). `warns_utils.add_warn` гасит варн при иммунитете; `checknorm_commands._build_commands` гасит санкцию при `cleanup_pass`. При выключенных читах покупка/использование запрещены, в `/shop` и WebApp товары скрыты.
44. **🆕 Дата флуда:** `flood_created_at` в `system_settings.json` (default 2026-04-12), `/about` считает возраст, в `/settings` inline-календарь (`utils/calendar_kb.py`, callbacks `settings_fldate_*`).
45. **🆕 joined_at бэкфилл (фикс 11.12.2026):** раньше `set_joined_at(now)` вызывался ДО проверки истории → бэкфилл не срабатывал. Теперь `utils/joined_at.ensure_joined_at`: сначала earliest из `daily_counts`; если ≥2 дней → `now-14d`, иначе now. DEBUG-логи.
46. **🆕 Менеджер-бот (11.12.2026):** `src/manager_bot.py` (третий бот, токен `MANAGER_BOT_TOKEN`), только HTTP к FastAPI. Эндпоинты `/api/manager/floods|get_settings|update_settings`: `Authorization: Bearer <MANAGER_BOT_TOKEN>` (бот) или `X-Telegram-Init-Data` (WebApp, HMAC токеном менеджера) + creator-check через `get_chat_member`. Страница `/manager` → `src/manager_webapp.html`. Онбординг: `handlers/flood_onboarding.py` (`my_chat_member`) создаёт настройки и шлёт deep-link «⚙️ Настроить».
47. **🆕 HTML в тикетах (11.12.2026):** всем `message.answer` с тегами в `sedrikai_bot.py` добавлен `parse_mode='HTML'`.
48. **🆕 Логи retry (11.12.2026):** промежуточные WinError 5 — DEBUG, WARNING только на финальный провал; `save_json` принимает `Path`.

## 🆕 БОЛЬШОЙ БАТЧ 11.12.2026

- **Баги:** HTML parse_mode во всех тикет-сообщениях; joined_at бэкфилл починен (порядок вызова); retry-логи WinError 5 → DEBUG/WARNING только на финал.
- **Экономика:** `economy_config.json` (цены титулов, награды, штрафы), редактор в WebApp (owner), расходники `warn_immunity`/`cleanup_pass`, тумблер «Читы» в `/settings`.
- **Дата флуда:** `/about` + календарь в `/settings`, хранение `flood_created_at`.
- **Очередь:** SQLite `queue.db` (две полосы, шардирование по chat_id, антифлуд, feed_update) + планировщик `tasks.db`.
- **Менеджер-бот:** третий бот, онбординг чатов, настройка через FastAPI (`/api/manager/*`, `/manager`), HMAC initData токеном менеджера.
- **ENV:** добавить `MANAGER_BOT_TOKEN` (и опционально `WEBAPP_API_URL`, по умолчанию `http://127.0.0.1:8000`).

### Новые файлы данных
- `data/system/queue.db` (updates), `data/system/tasks.db` (tasks/failed/meta)
- `data/system/economy_config.json`
- `data/system/manager_bot.log`, `data/logs/manager_bot.log`

49. **🆕 Manager floods/диагностика (12.12.2026):** `/start` менеджера логирует HTTP-код/тело `GET /api/manager/floods` и статусы `get_chat_member(chat, user)`/`(chat, bot)`; при `ApiError` — честное «Не могу получить список чатов», при пустом списке — «добавь меня», при не-creator — «🔒 не владелец». `_manager_token()` нормализует кавычки/пробелы (оба процесса), лог fingerprint (`len`, `sha256[:8]`). API floods = `data/flood_personal/*` + опциональный `data/system/floods_registry.json`, дедуп, только отрицательные id.
50. **🆕 Онбординг (12.12.2026):** `handlers/flood_onboarding.py` живёт на ОСНОВНОМ диспетчере (в менеджере его НЕТ). Основной бот при добавлении в чат создаёт dirs/настройки и шлёт кнопку «⚙️ Настроить»; username менеджера резолвится через отдельный `Bot(MANAGER_BOT_TOKEN).get_me()` (кэш).
51. **🆕 Напоминания о чистке (12.12.2026):** `system_settings.json → cleanup_reminder` `{window_start, notified_start, notified_mid, notified_final, skipped}` (общий путь у `cleanup_tick` и callback «⏭ Скип», `utils/cleanup_reminders.py`). Этапы: start (0 мин), mid (30, +кнопка `cleanup_skip_<target>`), final (45). Флаги сбрасываются при смене окна/дня/после конца; при ошибке отправки флаг не ставится. Старый `cleanup_last_notified` не читается.

52. **🆕 Перезапуск бота на Windows (12.12.2026):** `os.execl` убран (падал `OSError 12`). `diag_restart` и WebApp-кнопка только кладут `restart_bot` в `bot_command.json`; watcher закрывает сессию, запускает новый процесс через `subprocess.Popen([sys.executable, *sys.argv], creationflags=CREATE_NEW_CONSOLE|CREATE_NEW_PROCESS_GROUP)` и делает `os._exit(0)`. Перед этим `psutil.disk_usage('C:')` — <500 МБ → предупреждение юзеру/в result.
53. **🆕 №99-З (20.12.2026):** `utils/privacy_utils.py::delete_user_data(uid)` — рекурсивная чистка всех JSON под `data/` (ключ uid, списки, объекты с `id/user_id/owner_id/voter_id/from_id`, value==uid, роли освобождаются, `.bak` перезаписывается очищенной версией), SQLite `queue.db`/`tasks.db`, TTS/voice файлы с uid; `remaining`/`backups_with_id` в отчёте; аудит `data/logs/privacy_deletions.log`. Логи и backup-zip не удаляются. ID ID из претензии удалён (был только в `forward_map.json`), повторный скан пуст.
54. **🆕 Согласие (20.12.2026):** поля `consent_given/consent_date/consent_version/policy_notice_version` в global-профиле; `user_utils.set_consent(uid, "2.0")`. `/apply` без версии 2.0 показывает экран согласия + кнопку `apply_consent` (создаёт минимальный профиль role=0), `/start` кнопка `agree_privacy` пишет 2.0. guards: `chat_member` пишет активность (алиасы/joined_at/счётчики/economy) только если `privacy.is_registered` (есть роль); middleware пускает `/privacy` и `/deletedata` без согласия. `stats_tracker` проверен: только даты/часы + uptime/bugtime/downtime, user_id НЕТ.
55. **🆕 `/deletedata` (20.12.2026):** `handlers/privacy_commands.py`. Незарегистрированный → сразу `delete_user_data`, ответ «✅ Данные удалены» / «У вас нет данных в боте». Зарегистрированный → заявка в `requests.json` (`kind="deletion"`, `role_key="__deletion__"`, `expires_at=+7д`) + уведомление админам (кнопки `delreq_approve_/delreq_reject_`, rank 1-2), approve → удаление + удаление заявки, reject → отказ. `/requests` показывает «🗑 Удаление» (`delreq_view_`). Просрочка 7д — `expire_deletion_requests(bot)` из `cleanup_tick`. `/clearme` переведён на `delete_user_data`. `/privacy` шлёт `PRIVACY_URL` (env, fallback `PRIVACY_POLICY_URL`). Уведомление о политике 2.0 — в `/start` и первом сообщении зарегистрированного.
56. **🆕 `docs/privacy_update_telegraph.txt`** — дополненный текст политики для публикации (99-З, ElevenLabs США, сроки, /deletedata).

## 🧭 ЧТО ДАЛЬШЕ (после P5, 29.11.2026)
- **Этап 5:** фоновые циклы `main.py` (авто-ресты, нормы, синк ролей, бэкапы) — цикл по всем флудам из реестра, а не только GENERAL.
- **Мультифлуд-UI:** команда `/floods` (добавить/убрать юзера из флуда), WebApp: выбор флуда (сейчас жёстко GENERAL).
- **Онбординг во втором флуде:** `RegistrationCheckMiddleware` висит на `dp.message` до роутеров и проверяет согласие по GENERAL — для новых флудов надо перенести проверку в контекст.
- **Чистка:** после стабилизации удалить `*.old`, `data/_pre_migration_backup_*` и deprecated-константы `config.py`.
- **`set_bot_commands()` в `main.py`:** добавить русские команды в меню Telegram (нужно разрешение владельца на правку main.py).
- **`.gitignore`:** `data/` исключена 29.11.2026 — проверить, что ничего нужного из data в репо не осталось (роли `*.txt` теперь только на диске).

## 💡 ROADMAP: LoezF WebApp v2.0 (Утвержден 16.11.2026)

1. **🕹️ Система "Голосования" в WebApp**: Коллегиальное решение по спорным заявкам.
2. **🔔 Push-уведомления через бота**: Моментальные красивые открытки в ЛС при одобрении заявки.СДЕЛАНО!!!
3. **🎮 Геймификация (Рейтинг)**: Страница "Топ-10 активных юзеров"ЭТО СДЕЛАННО!. (Очки к рейтингу за активность. это не сделанно!)  ✅ 02.12.2026: рейтинг/монеты/титулы, /rating, /shop, /buy, вкладки Rating/Shop в WebApp
4. **🤖 AI-модерация**: Подключение DeepSeek/Gemini для варнов за токсичность. ✅ 02.12.2026: DeepSeek, только оповещение админов (без санкций), 2 ключа + fallback, toggle в /settings
5. **💸 Экономика (Валюта)**: Монеты за активность. Покупка кастомных титулов. ✅ 02.12.2026: coins + 3 титула (Огонь/Легенда/Бог флуда)
6. **Тотальный Самоконтроль (Self-Check):** `main.py` раз в час собирает стату.

## 🗓️ История обновлений
- **11.12.2026:** Багфиксы (HTML тикетов, joined_at, логи), экономика в JSON + расходники/читы + редактор, дата флуда с календарём, SQLite-очередь (2 полосы, шарды, антифлуд), менеджер-бот через FastAPI.
- **08.12.2026:** Багфикс-батч: SedrikAI переведён на SUPPORT_GROUP_ID + самопроверка прав и traceback; uptime-график вместо сообщений (+stats_hourly); кнопки диагностики через отдельный watcher с результатом; маскировка личных данных для незарегистрированных.
- **06.12.2026:** Большой апдейт: /help актуализирован, WebApp-диагностика (графики/действия/искры), последовательная очередь задач (все циклы main.py перенесены), расписание чистки, joined_at бэкфилл, встроенный пересыльщик SedrikAI + тикеты.
- **05.12.2026:** economy переведена на глобальные данные: новые `parsers.load_users_global/get_user_global/save_users_global`, из `economy.*` убран `chat_id`, обновлены вызовы в `chat_member`, `economy_commands`, `webapp_api`. Экономика больше не требует membership во флуде.
- **02.12.2026:** З1-З5: retry WinError 5, aware-даты, геймификация/экономика (rating/coins/титулы, /rating /shop /buy, WebApp Rating/Shop), AI-модерация DeepSeek с 2 ключами, хук уведомлений петиций.
- **29.11.2026:** P2-P5 закрыты: 59 русских алиасов + группа в `/help`; Self-Check (10 проверок, `/diag` + часовой цикл); петиции (utils + handlers, 4 команды); консоль наблюдения в WebApp (7 API + терминальная вкладка).
- **29.11.2026:** P1: починен `/checknorm` — `is_new_user` больше не считает отсутствие `joined_at` «новым»; категории по реальным `get_message_count`; в сводке видны нью/рест/без-роли.
- **29.11.2026:** ЭТАП 3 ЗАВЕРШЁН (A-G): структура `data/` для мультифлуда, миграция (20 юзеров, 3 админа, 556 ролей, 27 заявок), `parsers` merge/split, контекст флуда через middleware, WebApp на parsers, GFA обновлён.
- **29.11.2026:** ЭТАП 3, этап D: все утилиты на `chat_id`/`get_flood_dir()`, добавлен `flood_resolver.py`. Хендлеры импортятся и видят данные (20 юзеров, 3 админа).
- **29.11.2026:** ЭТАП 3, этапы A+B+C: структура data/, миграция (20 юзеров, 556 ролей, 27 заявок), новый `parsers.py` с merge/split и per-chat кэшем.
- **29.11.2026:** ЭТАП 3, этап A: обновлён `config.py` — новые пути/функции, фикс `UnicodeEncodeError`.
- **16.11.2026:** Версия 13.0.0. WebApp v1.5 (Темы, аватарки, лента, диагностика).
- **15.11.2026:** Версия 12.0.0. Запущен Telegram WebApp (FastAPI + Tailscale). Утвержден Roadmap v2.0.
- **07.11.2026:** Версия 11.4.0. Интегрирован TTS (ElevenLabs). Сделан Self-Check. Внедрен строгий комплаенс 152-ФЗ.
