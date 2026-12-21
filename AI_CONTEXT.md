# AI_CONTEXT — LoEzF_Bot (тест + прод)

> Полный контекст проекта для нового агента. Актуально на **20.12.2026**.
> Рабочая папка для агента: `C:\Users\olika\PycharmMiscProject\` (внутри два бота).

## 1. Общая информация
- **Проект:** Telegram-боты для ролевого сообщества «флуд» (LoEzF / LoEz): роли, заявки, ресты, калы (созывы), нормы/чистки, предупреждения, экономика/магазин, WebApp (FastAPI + Telegram WebApp), диагностика, пересыльщик поддержки с тикетами, менеджер-бот настройки флудов.
- **Два бота:**
  - **ТЕСТ:** `C:\Users\olika\PycharmMiscProject\Sec_loez_bot\` — основная работа, всё можно (кроме стоп-листа).
  - **ПРОД:** `C:\Users\olika\PycharmMiscProject\LoEZF_Bot\` — только точечные правки, формат данных НЕ менять.
- **Владелец:** Telegram `@Sedrik_loez` (и его `OWNER_ID` в `.env`).
- **Язык/стек:** Python 3.14, aiogram 3.23, FastAPI, aiohttp, Chart.js (WebApp), JSON-хранилища + SQLite (`queue.db`, `tasks.db`), matplotlib, psutil, ZoneInfo Europe/Moscow.
- **Хостинг:** локально на Windows (оба бота), WebApp — FastAPI + Tailscale Funnel (https).
- **Три Telegram-бота:** основной (`BOT_TOKEN`), SedrikAI-пересыльщик (`SEDRIKAI_BOT_TOKEN`), менеджер настройки (`MANAGER_BOT_TOKEN`). Основной = `Sec_loez_bot`/`LoEZF_Bot`; пересыльщик и менеджер запускаются как фоновые задачи внутри основного процесса (`src/sedrikai_bot.py`, `src/manager_bot.py`).

## 2. Структура проекта (Sec_loez_bot)
```
Sec_loez_bot/
├── src/
│   ├── main.py                # запуск: Dispatcher, middleware, роутеры, очередь, SedrikAI, менеджер-бот, фоновые задачи
│   ├── config.py              # env, пути data/, per-flood пути, токены, PRIVACY_URL, прокси
│   ├── sedrikai_bot.py        # второй бот: пересылка ЛС↔SUPPORT_GROUP_ID + тикеты (FSM 3 шага)
│   ├── manager_bot.py         # третий бот: настройка флудов ТОЛЬКО через HTTP к FastAPI
│   ├── manager_webapp.html    # WebApp для менеджер-бота (отдаётся на /manager)
│   ├── webapp.html            # основной WebApp (профиль, роли, заявки, топ, рейтинг, магазин, админ, диаг, консоль)
│   ├── handlers/              # 24 роутера, экспорт списка `routers` в handlers/__init__.py
│   │   ├── base_commands.py   # /start, /help, /about, /aboutme, /privacy, /members, /roles, /setbirthday, /mynorm, /history, /find…
│   │   ├── apply_handlers.py  # /apply (FSM), экран согласия apply_consent, заявки
│   │   ├── request_commands.py# /requests, /approve, /reject, кнопки view/approve/reject
│   │   ├── clear_me.py        # /clearme (самоудаление с 3 подтверждениями, теперь через privacy_utils)
│   │   ├── privacy_commands.py# /deletedata (+рус), заявки на удаление, approve/reject, expire
│   │   ├── chat_member.py     # catch-all по сообщениям флуда: варны-парсер, счётчики, экономика, AI-модерация, guard по роли
│   │   ├── admin_*.py         # управление юзерами/ролями/статами/админами
│   │   ├── rest_commands.py, call_commands.py, checknorm_commands.py
│   │   ├── economy_commands.py# /rating /shop /buy (+рус)
│   │   ├── settings_commands.py# /settings (owner): чистка день/час, читы, дата флуда (календарь), AI, TTS…
│   │   ├── diagnostic_commands.py, settings_commands.py, cleanup_reminders.py
│   │   ├── petitions.py, economy_commands.py, keyboards.py, flood_onboarding.py (my_chat_member основного бота)
│   ├── utils/                 # ~50 модулей
│   │   ├── parsers.py         # единый JSON-фуннел: load_json/save_json (tmp+os.replace+.bak), users/roles/admins/requests
│   │   ├── user_utils.py, role_utils.py, counters.py, warns_utils.py, requests_utils.py
│   │   ├── economy.py, economy_config.py (data/system/economy_config.json)
│   │   ├── settings_utils.py, privacy.py, privacy_utils.py, joined_at.py, calendar_kb.py, cleanup_reminders.py
│   │   ├── task_queue.py (SQLite tasks.db), update_queue.py (SQLite queue.db), bot_command_watcher.py, bot_control.py
│   │   ├── stats_tracker.py, backup_utils.py, tts_utils.py, ai_moderation.py, self_check_utils.py, console_feed.py, sync_utils.py
│   │   ├── tickets_utils.py, time_utils.py, text_utils.py, activity_logger.py, user_history.py
│   └── background/
│       ├── jobs.py            # все фоновые задачи по одной (auto_backup, tts_cleanup, stats_collector, network_monitor, check_rests, check_kicked, expire_warns, norm_*, birthdays, cleanup_tick, bot_control)
│       └── schedule.py        # SCHEDULES + HANDLERS (14–15 задач)
├── data/                      # ЛИЧНЫЕ ДАННЫЕ (в git не трекается, .gitignore: data/, data/**)
│   ├── flood_personal/<chat_id>/   # персональные данные флуда: users.json, roles_status.json, daily_counts.json, message_counts.json, counters.json, warns.json, aliases…; system/requests.json, system/petitions.json, system/norm_history.json, system/system_settings.json
│   ├── general_flood_info/    # глобальные данные флуда
│   ├── users/                 # users.json, aliases.json (общие)
│   ├── roles/, admins/, users_history/
│   ├── system/                # users_global.json, admins_global.json, economy_config.json, system_settings.json, tasks.db, queue.db, tickets.json, forward_map.json, bot_command*.json, stats_history.json, stats_hourly.json, console_feed.json, rest_requests.json, leftdata.json
│   └── logs/                  # error/errors, admin_actions, privacy_deletions.log, sedrikai_bot.log, manager_bot.log
├── docs/
│   ├── privacy_update_telegraph.txt   # обновлённая политика (ред. 2.0, Закон РБ №99-З)
│   └── response_to_пользователь из претензии.txt       # ответ на претензию + служебная заметка (ПРОД ещё не вычищен!)
├── AI_CONTEXT.md, CHANGELOG.md, GUIDE_FOR_AI.txt, AGENTS.md
├── webapp_api.py              # FastAPI (трекается в git через git add -f с 08.12.2026)
├── webapp.html
├── main.py                    # (устар. корневой запуск; актуальный запуск — src/main.py)
├── requirements.txt, .gitignore
├── bot/                       # чужой/черновой проект с .env — в .gitignore, не трогать/не коммитить
├── cookies.txt                # локальные Netscape-куки, в .gitignore
└── proxy_manager.py           # НЕ ТРОГАТЬ
```
- `.gitignore`: `data/` целиком, `*.json` (в т.ч. корневые json), `*.bak`, `.env`, `bot/`, `tmp*/`, `cookies.txt`, `webapp_api.py`, `AI_CONTEXT.md` (но `webapp_api.py` и `AI_CONTEXT.md` уже отслеживаются — добавлены через `git add -f`; `webapp.html` трекается).
- `AGENTS.md` — правила проекта (стоп-лист: `.env`, `main.py`, `proxy_manager.py`, `data/`(без явного разрешения), `GUIDE_FOR_AI`/docs только с разрешения). Это файл владельца — не коммитить его случайные правки без спроса.

## 3. Формат данных
> Все JSON пишутся через `utils/parsers.save_json(path, data)` — атомарно: `tmp + os.replace + .bak`, retry при WinError 5, промежуточные попытки DEBUG, финал — CRITICAL/raise; принимает `str` и `Path`.

- **`users_global.json`** (`data/system/`): `{"<user_id>": {username, full_name, birthday, agreed_to_privacy, notify_norm, rating, custom_nickname, theme, avatar_emoji, coins, purchased_title, fire_anim_disabled, consent_given, consent_date, consent_version, policy_notice_version}}`. Дефолты: rating 50.0, coins 0.0, agreed/consent false, consent_version `"2.0"` после согласия.
- **`users.json`** (per-flood, `data/flood_personal/<chat_id>/users.json`; также legacy `data/users/users.json`): `{"<uid>": {username, full_name, role, extra, changes_count, birthday, notify_norm, grace_until, rest, rest_end_date, agreed_to_privacy, is_fully_registered, apply_sent, invite_link, invite_expire, role…}}`; `load_users(chat_id)` мержит персональный + глобальный профиль, глобальная часть пишется отдельно.
- **`roles_status.json`** (per-flood): `{"<role_key>": {id, status: "свободна|занята|рест|бронь|ожидает", owner_id, username, season, extra}}`; при удалении юзера роль → `свободна`, owner_id/username → None.
- **`requests.json`** (per-flood `system/requests.json`): `{"<id>": {kind?, user_id, username, full_name, season, role, role_key, role_id, position, position_name, status: "pending|approved|rejected", created_at, updated_at, expires_at?, ...}}`. Заявки на удаление: `kind="deletion"`, `role_key="__deletion__"`, `expires_at=+7 дней`; после одобрения удаляются.
- **`daily_counts.json`** (per-flood): `{"YYYY-MM-DD": {"<uid>": count}}`; **`message_counts.json`**: `{"<uid>": {count, week_start, bonus_week, bonus_month}}`; **`counters.json`**: `{"<uid>": {...}}`; **`warns.json`**: `{"<uid>": [...]}`.
- **`stats_history.json`** (`data/system`): `{"YYYY-MM-DD": {uptime, bugtime, downtime}}` (секунды, только агрегаты, БЕЗ user_id); **`stats_hourly.json`**: `{"YYYY-MM-DDTHH:00": {...}}` (48 ч).
- **`tasks.db`** (`data/system/tasks.db`): таблица `tasks(id INTEGER PK AUTOINCREMENT, type TEXT UNIQUE NOT NULL, payload TEXT, schedule TEXT, next_run_at TEXT, attempts INTEGER DEFAULT 0, created_at TEXT)`, `tasks_failed(id,type,payload,error,ts)`, `meta(key,value)` (dropped). Публичный API в `utils/task_queue.py`: register/enqueue/bootstrap/process_loop/start_worker/summary/list_tasks/compute_next. JSON `task_queue.json` больше не читается.
- **`queue.db`** (`data/system/queue.db`): `updates(id INTEGER PK AUTOINCREMENT, chat_id INTEGER, user_id INTEGER, lane TEXT, payload TEXT, status TEXT DEFAULT 'pending', created_at TEXT, error TEXT)`. Fast-апдейты идут сразу, slow — в таблицу; 2 воркера шардируют по chat_id`; `feed_update(..., from_queue=True)`; `processing→pending` при старте; maintenance чистит done>1ч.
- **`economy_config.json`**: `{titles:{fire/legend/floodgod:{name,emoji,price,css,desc}}, items:{warn_immunity(200),cleanup_pass(300)}, rewards:{message_rating/coins, norm_rating/coins, week_rating/coins, month_rating/coins}, penalties:{warn_rating, ban_rating}}`. Инвентарь юзера (`warn_immunity`, `cleanup_pass`) — в users_global.
- **`system_settings.json`** (per-flood; глобальный — `data/system/system_settings.json`): `closed_mode, reminder_enabled, welcome_enabled, auto_rest_removal, warns_accumulate, warns_to_ban, checknorm_time_window_enabled, cleanup_day(5), cleanup_hour(20), cleanup_duration_hours(1), cleanup_reminder{window_start,notified_start,notified_mid,notified_final,skipped}, ai_moderation_enabled(false), cheats_enabled(false), flood_created_at("2026-04-12"), messages_norm, messages_norm_low, tts_mode, tts_voice…`.
- **Тикеты/пересылка:** `data/system/tickets.json` (`{"<id>": {id,user_id,username,full_name,subject,description,status,created_at,answered_at,answer,answered_by,closed_at}}`, закрытые удаляются), `data/system/forward_map.json` (`{"<message_id>": user_id}`).
- **Команды WebApp:** `bot_command.json` `{id, action: backup|clear_cache|fix_integrity|selfcheck|restart_bot|shutdown, requested_by, ts}` → `bot_command_result.json` `{id, action, status, message, report, ts}`. Watcher — 2 c, отдельный таск.

## 4. Что уже сделано (реализовано)
- **Удаление данных по претензии ID из претензии:** `utils/privacy_utils.delete_user_data(uid)` — рекурсивная чистка JSON (ключ uid, списки, объекты с id/user_id/owner_id/voter_id/from_id, value==uid), `.bak` перезаписывается очищенной версией, SQLite (updates.user_id, tasks.payload LIKE), TTS/voice-файлы с uid в имени, роли освобождаются; отчёт `deleted_from/errors/released_roles/remaining/backups_with_id`; аудит `data/logs/privacy_deletions.log`; идемпотентно.
  - **ТЕСТ:** ID ID из претензии удалён (был только в `forward_map.json`), повторный скан (JSON/.bak/SQLite/TTS) — пусто.
  - **ПРОД: НЕ УДАЛЁН!** Остались файлы: `data/roles/roles_status.json`, `data/system/daily_counts.json`, `data/system/leftdata.json`, `data/system/message_counts.json`, `data/system/requests.json`, `data/users/aliases.json`, `data/users/users.json`, `data/users_history/ID из претензии.json` + `.bak` (daily_counts, message_counts, requests, users). SQLite/TTS в ПРОД нет. Это блокер: до ручной чистки ПРОД нельзя отправлять подтверждение удаления.
- **`/deletedata`:** `handlers/privacy_commands.py`. Незарегистрированный → сразу `delete_user_data`, ответ «✅ Данные удалены» / «У вас нет данных в боте». Зарегистрированный → заявка в `requests.json` (`kind=deletion`, 7 дней) + уведомление админам (кнопки `delreq_approve_/delreq_reject_`, rank 1–2), approve → удаление + уведомление юзеру; reject → отказ. `/requests` показывает «🗑 Удаление» (`delreq_view_`). Просрочка 7 дней — `expire_deletion_requests(bot)` из `cleanup_tick`. `/clearme` переведён на `delete_user_data`.
- **`/privacy`** (+`/политика`, `/конфиденциальность`): ссылка `PRIVACY_URL` из `.env` (fallback `PRIVACY_POLICY_URL`); доступна без согласия (middleware whitelist вместе с `/deletedata`).
- **Логирование согласия:** поля `agreed_to_privacy, consent_given, consent_date, consent_version, policy_notice_version` (gl. профиль); `user_utils.set_consent(uid, "2.0")`. `/start` кнопка `agree_privacy` пишет 2.0; `/apply` без 2.0 показывает экран согласия + `apply_consent`, затем заявка. Уведомление об обновлении 2.0 один раз в `/start`/первом сообщении.
- **Запрет сбора до регистрации:** `chat_member.handle_message` пишет активность (алиасы, joined_at, счётчики, экономика, AI) только если `privacy.is_registered` (есть роль). `RegistrationCheckMiddleware` не пишет (только читает), пускает `/start`, `/privacy`, `/deletedata` без согласия. `stats_tracker` — проверено: только даты/часы, user_id НЕТ.
- **Политика:** `docs/privacy_update_telegraph.txt` — ред. 2.0 (ст. 6 №99-З, ElevenLabs → США только текст, срок до `/deletedata`, явное согласие `/apply`, контакт @Sedrik_loez). Опубликовать на Telegraph владельцу.
- **Ответ на претензию:** `docs/response_to_пользователь из претензии.txt` (официальный текст от 20.12.2026 + служебная заметка со списком файлов ПРОД). Требует ручной чистки ПРОД и замены абзаца на «удалено полностью».
- **Прочее, сделанное в сессии (детально в CHANGELOG):**
  - `/help` пересобран (группы + экономика/диагностика/алиасы).
  - WebApp-диагностика: графики Uptime/Bugtime/Downtime (day 24ч/week 7д/month 30д, `stats_hourly.json`), кнопки действий (backup/clear_cache/fix_integrity/selfcheck/restart_api/restart_bot/shutdown) через `bot_command.json` + watcher (2 c) с результатом; fire-анимация + `fire_anim_disabled`; редактор экономики (owner) `GET/PUT /api/admin/economy`.
  - SQLite-очередь: `queue.db` (2 полосы, шарды, антифлуд 5/2c & 20/10c, feed_update), `tasks.db` вместо `task_queue.json`.
  - Магазин: товары `warn_immunity` (200), `cleanup_pass` (300), тумблер `cheats_enabled`; донат-маскировка приватности: `/api/top_users`, `/api/rating/top`, `/api/roles` скрывают личное от незарегистрированных, `utils/privacy.py`.
  - Чистка: настройка дня/часа + inline-календарь даты флуда; напоминания ровно 3 раза за окно (start 0 м, mid 30 м + «⏭ Скип», final 45 м), `cleanup_reminder` + `handlers/cleanup_reminders.py`, `utils/cleanup_reminders.py`.
  - joined_at: `utils/joined_at.ensure_joined_at` — earliest из daily_counts, ≥2 дней → `now-14d`, иначе now (бэкфилл до записи «сегодня»). *Сейчас ставится при любом сообщении зарегистрированного, в т.ч. без согласия? — вызов только в ветке user (после проверки agreed) и после guard-а is_registered.*
  - Менеджер-бот: `/start` диагностика + fallback-скан creator/бот, floods API (dirs + реестр), онбординг на основном боте (my_chat_member → папка/настройки/кнопка), `/api/manager/*` (Bearer или initData HMAC менеджера + creator-check), `/manager`.
  - Пересыльщик: `SUPPORT_GROUP_ID`, самопроверка прав при старте, traceback, HTML parse_mode, тикеты, forward_map.
  - Перезапуск бота на Windows: `subprocess.Popen` в watcher (не `os.execl`), проверка диска < 500 МБ.
  - Тумблер «Читы», редактор экономики, дата флуда, `/diag`, self-check, console feed, петиции, экономика/титулы (из более ранних версий).

## 5. Что в процессе / не сделано
- **ПРОД: удалить данные ID из претензии** (список в разделе 4) — срочно, ПД.
- Очередь задач (tasks.db): перевести TTS, AI-модерацию, уведомления на общую очередь/вандализм? (сейчас часть в handler/sync-пути).
- joined_at: ставить только после согласия + через 2 дня в чате (сейчас backfill ≥2 дней → now−14д; для «через 2 дня» нужна отдельная логика).
- self-check: исключить юзеров без `agreed_to_privacy`.
- Спам окна чистки (16:00–17:00 МСК) — **уже исправлено** (3 этапа + Скип, 16.0.1); проверить на проде после переноса.
- TLS: включить проверку сертификата (`proxy_manager.py`) — НЕ ТРОГАТЬ без разрешения.
- backup_utils: путь по ОС (Linux → `./backups`), сейчас хардкод Windows.
- sync_utils: `get_chat_members` (метода нет в Bot API) — переделать.
- Дата создания флуда: FSM день→месяц→год (inline keyboard) вместо календаря (сейчас календарь `settings_fldate_*`).
- Ссылка на инфо: команда `/setinfo` в `/settings` (per-flood, убрать хардкод ссылки в `/about`).
- self-check для прода: адаптировать под формат данных прода.
- Слить тест в прод (глобализация), с миграциями.
- `test_path.py`: удалить + очистить историю Git (ПД).
- Мусор в рабочей папке: `_tmp_queue_*`, `_tmp_probe_*` (sandbox не дал удалить), `bot/`, `cookies.txt` в `.gitignore`.
- Не забыть: `PRIVACY_URL` в `.env` (ссылка на опубликованную политику).

## 6. Уязвимости (найденные помощником)
- **Высокий:** `test_path.py` в публичном репо (ID, имя, username владельца).
- **Высокий:** `webapp_api.py` в `.gitignore` (нельзя проверить авторизацию по репо; сейчас трекается через `-f`, но в ignore строка осталась).
- **Высокий:** `proxy_manager.py` — отключена проверка TLS.
- **Средний:** `config.py` — прокси по умолчанию `127.0.0.1:10808`.
- **Средний:** `backup_utils.py` — хардкод пути Windows.
- **Средний:** `sync_utils.py` — `get_chat_members` (нет в Bot API).
- **Высокий (ПД):** ПРОД всё ещё содержит данные ID из претензии (см. раздел 4); ПРОД-подтверждение нельзя отправлять до чистки.
- **Средний:** `bot/` (сторонний проект с `.env`) и `cookies.txt` лежат в рабочей папке.

## 7. Правила работы
- Только **ТЕСТ** (`Sec_loez_bot`). ПРОД не трогаем (кроме точечных правок по согласованию).
- `.env` не трогаем (только ЧИТАЕМ переменные). `proxy_manager.py` не трогаем. `main.py` — только при реальной необходимости и с отдельным коммитом-чекпоинтом перед правкой.
- Правки > 4 строк — отдавать файл целиком.
- Перед любыми правками — `git commit`-чекпоинт (точка отката). Финальный коммит — по слову владельца.
- Атомарная запись: tmp + os.replace + .bak (через `utils/parsers.save_json`).
- Данные личных пользователей (`data/`) — только по явному разрешению владельца (152-ФЗ/99-З); не выкладывать, не пересылать.
- Логи и backup-ZIP при удалении ПД не трогаем (по решению владельца), но фиксируем в отчёте.
- В конце — AI_CONTEXT.md + CHANGELOG.md и короткий отчёт (что сделано, файлы, нюансы, diff --stat).
- Стиль общения: коротко, на ты, по делу; владелец учится (объяснять, что и почему).
- Осторожно с edit-тулом на Windows: при `ReplaceFileW EIO (Win32 1175)` править файл одноразовым Python-скриптом (read → replace → write, newline="\n") и удалять скрипт. Shell/PowerShell в этом окружении бывает медленным — использовать timeout/background+job_output.

## 8. Особенности прода vs теста
- Формат данных отличается (`users.json`, роли): **прод не запустится при смене формата** — только миграции или точечные правки.
- Глобализация данных (users_global/economy/consent) в тесте новее; в ПРОД этих полей/структур может не быть — проверять перед переносом.
- ПРОД тоже локально: `C:\Users\olika\PycharmMiscProject\LoEZF_Bot` (Windows).
- ПРОД использует старый формат без SQLite `queue.db`/`tasks.db` (на 20.12.2026 их нет).
- Перенос фиксов: сначала тест → тесты → чекпоинт прода → точечная правка; если ломает формат — НЕ применять, писать «требует миграции».
- В ПРОД есть свой `.env` (не трогать).

## 9. Текущие задачи (приоритет)
1. **`test_path.py` + чистка истории Git** (срочно, ПД).
2. **ПРОД: удалить данные ID из претензии** + подтверждение пользователю; joined_at + self-check под 99-З (срочно, ПД).
3. Спам окна чистки — проверить на ПРОД после переноса (в тесте исправлено).
4. TLS (proxy_manager), backup-путь, sync (`get_chat_members`) — уязвимости.
5. Дата флуда FSM, `/setinfo` — удобство.
6. Очередь задач (TTS, модерация, уведомления) — большое.
7. Слить тест в прод (финал, с миграциями).

## 10. Полезные факты/команды
- Запуск теста: `src/main.py` (venv: `.\.venv\Scripts\python.exe`). WebApp API: `webapp_api.py` (uvicorn).
- Проверка синтаксиса: `python -m compileall -q src`, `python -m py_compile webapp_api.py`.
- Поиск следов юзера: `Get-ChildItem data -Recurse -Filter *.json | Select-String "<id>"`, SQLite `queue.db`/`tasks.db`, TTS-файлы.
- Важные env: `BOT_TOKEN, OWNER_ID, GENERAL_CHAT_ID, ADMIN_GROUP_ID, SUPPORT_GROUP_ID, SEDRIKAI_BOT_TOKEN, MANAGER_BOT_TOKEN, PRIVACY_URL, WEBAPP_API_URL, DEEPSEEK_API_KEY(_BACKUP), WEBAPP_API_URL`.
- Алиасы команд — только в одном `Command('a','b',...)` (несколько декораторов = AND-ловушка aiogram).
- Catch-all `@router.message()` в `chat_member.py` для команд делает `raise SkipHandler()`.
- `html.escape(None)` падает → `utils/text_utils.esc()`.
- Rate conflict при рестарте: старую сессию закрывать (`bot.session.close()`) перед `subprocess.Popen`.
- Для `save_json` пути с `Path` поддержаны; для новых каталогов Windows-sandbox может запрещать запись — использовать существующие каталоги/файлы.
