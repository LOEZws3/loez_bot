# Промпт для нового агента (PyCharmMiscProject)

## Контекст
Ты работаешь в общей папке `C:\Users\olika\PycharmMiscProject`, внутри ДВА бота:
- **ТЕСТ:** `C:\Users\olika\PycharmMiscProject\Sec_loez_bot\` (основная работа, всё можно, кроме стоп-листа)
- **ПРОД:** `C:\Users\olika\PycharmMiscProject\LoEZF_Bot\` (ТОЛЬКО точечные правки!)

Проект: Telegram-боты для ролевого сообщества «флуд» (роли, заявки, ресты, калы, нормы/чистки, варны, экономика/магазин, WebApp FastAPI, диагностика, пересыльщик поддержки с тикетами, менеджер-бот настройки флудов).
Стек: Python 3.14, aiogram 3.23, FastAPI, aiohttp, JSON-хранилища + SQLite (`queue.db`, `tasks.db`), Chart.js, psutil.
Владелец: @Sedrik_loez. Стиль: коротко, на ты, по делу; владелец учится — объясняй что и почему.

Полный контекст проекта: `Sec_loez_bot/AI_CONTEXT.md` (обязательно прочитай первым), история — `CHANGELOG.md`, правила — `AGENTS.md`.

## Правила для ПРОДА (LoEZF_Bot)
1. Формат данных ПРОДА НЕ МЕНЯТЬ (`users.json`/роли у него другие — от смены формата прод не запустится).
2. Правки в проде — только перенос готовых фиксов из теста (ПД, баги, фичи), точечно.
3. Перед любой правкой в проде — `git commit`-чекпоинт в `LoEZF_Bot`.
4. Если правка теста ломает формат прода — НЕ применять к проду, вынести в отчёт как «требует миграции».
5. `.env` прода не трогать.
6. У прода нет SQLite `queue.db`/`tasks.db` (на 20.12.2026) — учитывать при переносе.

## Общие правила
- `.env` не трогаем (только ЧИТАЕМ переменные). `proxy_manager.py` не трогаем.
- `main.py` — только при реальной необходимости + отдельный коммит-чекпоинт перед правкой.
- Правки > 4 строк — отдавать файл целиком (в этом окружении агент меняет файлы сам, в чат код не выводит).
- Атомарная запись: `tmp + os.replace + .bak` (через `utils/parsers.save_json`).
- Перед стартом работ — git-чекпоинт (точка отката). Финальный коммит — по слову владельца.
- `data/` — личные данные пользователей (152-ФЗ / Закон РБ №99-З): не выкладывать, читать/менять только по явному разрешению.
- В конце — `AI_CONTEXT.md` + `CHANGELOG.md` и короткий отчёт (что сделано, файлы, нюансы, diff --stat).
- Если правишь `webapp_api.py` — он трекается (добавлен через `git add -f`), но в `.gitignore` строка осталась.

## Задачи (по порядку)
Скопировано из AI_CONTEXT.md, раздел 9:
1. **`test_path.py` + чистка истории Git** (срочно, ПД) — удалить файл и вычистить из истории.
2. **ПРОД: удалить данные ID из претензии** + подтверждение пользователю; joined_at + self-check под 99-З (срочно, ПД).
3. Спам окна чистки — проверить на ПРОД после переноса (в тесте исправлено: 3 этапа + Скип).
4. TLS (`proxy_manager.py` — НЕ трогать без разрешения), backup-путь по ОС, sync (`get_chat_members` нет в Bot API) — уязвимости.
5. Дата флуда FSM (день→месяц→год), `/setinfo` в `/settings` (per-flood, убрать хардкод ссылки в `/about`).
6. Очередь задач (TTS, AI-модерация, уведомления) — большое.
7. Слить тест в прод (глобализация, с миграциями) — финал.

## Уязвимости
Скопировано из AI_CONTEXT.md, раздел 6:
- **Высокий:** `test_path.py` в публичном репо (ID, имя, username владельца).
- **Высокий:** `webapp_api.py` в `.gitignore` (нельзя проверить авторизацию по репо; сейчас трекается через `-f`, строка в ignore осталась).
- **Высокий:** `proxy_manager.py` — отключена проверка TLS.
- **Средний:** `config.py` — прокси по умолчанию `127.0.0.1:10808`.
- **Средний:** `backup_utils.py` — хардкод пути Windows.
- **Средний:** `sync_utils.py` — `get_chat_members` (нет в Bot API).
- **Высокий (ПД):** ПРОД всё ещё содержит данные ID из претензии; подтверждение удаления нельзя отправлять до чистки.
- **Средний:** `bot/` (сторонний проект с `.env`) и `cookies.txt` лежат в рабочей папке (в `.gitignore`).

## Что уже сделано
Скопировано из AI_CONTEXT.md, раздел 4 (кратко; подробно — в файле):
- `utils/privacy_utils.delete_user_data(uid)` — удаление ПД из JSON (+`.bak`), SQLite, TTS/voice; роли освобождаются; отчёт и аудит-лог. ТЕСТ: ID из претензии удалён, повторный скан пуст. **ПРОД: НЕ удалён** — файлы: `roles/roles_status.json`, `system/daily_counts.json`, `system/leftdata.json`, `system/message_counts.json`, `system/requests.json`, `users/aliases.json`, `users/users.json`, `users_history/ID из претензии.json` + `.bak`.
- `/deletedata` (незарегистрированным — мгновенно; зарегистрированным — заявка админам, 7 дней, approve/reject, уведомления); `/clearme` переведён на общее удаление.
- `/privacy` — ссылка `PRIVACY_URL` из `.env` (fallback `PRIVACY_POLICY_URL`); доступна без согласия.
- Согласие 2.0: поля `agreed_to_privacy, consent_given, consent_date, consent_version, policy_notice_version`; `/start` кнопка и `/apply` экран согласия (`apply_consent`); уведомление об обновлении 2.0 один раз.
- Запрет сбора до регистрации: активность пишется только при наличии роли (`privacy.is_registered`); middleware пускает `/start`, `/privacy`, `/deletedata` без согласия; `stats_tracker` — только агрегаты без user_id.
- `docs/privacy_update_telegraph.txt` (ред. 2.0, Закон РБ №99-З), `docs/response_to_пользователь из претензии.txt` (ответ на претензию + служебная заметка).
- Ранее в сессии: WebApp-диагностика (uptime-графики, действия через watcher 2 c, fire-анимация), SQLite-очередь (`queue.db`, `tasks.db`), экономика в JSON + товары/читы + редактор, дата флуда + календарь, напоминания о чистке 3 этапа + скип, менеджер-бот + `/api/manager/*`, пересыльщик на `SUPPORT_GROUP_ID` + самопроверка прав, Windows-рестарт через `subprocess.Popen`.

## Формат данных
Скопировано из AI_CONTEXT.md, раздел 3 (полные схемы — в файле):
- `users_global.json` (`data/system/`): username, full_name, birthday, agreed_to_privacy, notify_norm, rating, custom_nickname, theme, avatar_emoji, coins, purchased_title, fire_anim_disabled, consent_given, consent_date, consent_version, policy_notice_version.
- `users.json` (per-flood `data/flood_personal/<chat_id>/users.json`; legacy `data/users/users.json`): username, full_name, role, extra, changes_count, birthday, notify_norm, grace_until, rest, rest_end_date, agreed_to_privacy, is_fully_registered, apply_sent, invite_link, invite_expire. `load_users()` мержит personal+global.
- `roles_status.json` (per-flood): `<role_key>: {id, status: свободна|занята|рест|бронь|ожидает, owner_id, username, season, extra}`.
- `requests.json` (per-flood `system/`): `kind?`, user_id, username, full_name, season, role, role_key, role_id, position, position_name, status, created_at, updated_at, expires_at?. Удаление: `kind="deletion"`, `role_key="__deletion__"`.
- `daily_counts.json`: `{"YYYY-MM-DD": {"<uid>": count}}`; `message_counts.json`: `{"<uid>": {count, week_start, bonus_week, bonus_month}}`; `counters.json`; `warns.json`.
- `stats_history.json`: `{"YYYY-MM-DD": {uptime, bugtime, downtime}}`; `stats_hourly.json`: `{"YYYY-MM-DDTHH:00": {...}}`.
- `tasks.db`: `tasks(id PK, type UNIQUE, payload, schedule, next_run_at, attempts, created_at)`, `tasks_failed(id,type,payload,error,ts)`, `meta(key,value)`.
- `queue.db`: `updates(id PK, chat_id, user_id, lane, payload, status, created_at, error)`.
- `economy_config.json`: titles (fire/legend/floodgod), items (warn_immunity/cleanup_pass), rewards, penalties.
- `system_settings.json`: closed_mode, reminder/welcome/auto_rest, warns_accumulate/to_ban, checknorm_time_window_enabled, cleanup_day/hour/duration/cleanup_reminder, ai_moderation_enabled, cheats_enabled, flood_created_at, messages_norm(_low), tts_mode/voice.
- `tickets.json`, `forward_map.json`, `bot_command.json` → `bot_command_result.json`.

## Особенности прода vs теста
Скопировано из AI_CONTEXT.md, раздел 8:
- Формат данных отличается (`users.json`, роли): прод не запустится при смене формата — только миграции/точечные правки.
- Глобализация данных (users_global/economy/consent) в тесте новее; проверять наличие полей в ПРОД перед переносом.
- ПРОД тоже локально: `C:\Users\olika\PycharmMiscProject\LoEZF_Bot` (Windows).
- В ПРОД нет SQLite `queue.db`/`tasks.db`.
- Перенос: тест → тесты → чекпоинт прода → точечная правка; ломает формат — «требует миграции».
- В ПРОД свой `.env` — не трогать.

## Чек-лист первого дня
1. `git status` в `Sec_loez_bot`; прочитать `AI_CONTEXT.md`, `CHANGELOG.md` (верх), `docs/HANDOVER_PROMPT.md`.
2. Убедиться, что ТЕСТ не сломан: `python -m compileall -q src`, `python -m py_compile webapp_api.py`.
3. **Срочно:** удалить данные ID из претензии из ПРОД (список файлов выше) и проверить поиск по JSON/`.bak`; только после этого можно подтверждать удаление пользователю.
4. Проверить `test_path.py` и его наличие в истории Git; подготовить план очистки истории (нужно согласование владельца).
5. Не трогать `.env`, `proxy_manager.py`, `AGENTS.md`; перед правками — чекпоинт.
