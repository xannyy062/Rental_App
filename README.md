# Платформа аренды жилья в Омске: посуточно и на длительный срок

Rental App — платформа аренды жилья между частными лицами, без агентств. Объявления проходят модерацию, стороны обсуждают условия в чате, фиксируют бронирование и договор, оценивают друг друга после аренды.

- **Команда**: Проценко Е. (@zhenyaprgr-ux), Романов С. (@xannyy062)
- **Курс**: Технологии разработки программных систем, ОмГТУ, 09.03.01
- **Предметная область**: Платформа аренды жилья в Омске

## О проекте

Для людей, снимающих жильё в Омске посуточно или надолго, и владельцев, сдающих его сами. MVP сопровождает сделку от публикации и поиска до бронирования, формирования PDF-договора, имитации оплаты и удержания средств, демонстрационного подписания по email-коду, заселения, имитации выплаты и взаимных отзывов. Предусмотрены отмена, возврат и рассмотрение жалоб.

Оплата, комиссия 10%, возвраты и выплаты — **только имитация**. Реальные банковские данные не используются. Подписание по коду — демонстрационное, не заявляется как юридически значимая электронная подпись. Модерация не подтверждает личность или право собственности.

Подробнее: [требования](docs/requirements.md).

## Как запустить

### Демонстрация Rental App на Windows (ЛР 8)

Запустите Docker Desktop с Linux-контейнерами. Нужны PowerShell 7.3+, Node.js 24,
интернет и свободные порты 8080 и 5173. Из корня проекта выполните

```powershell
pwsh -NoProfile -File ./scripts/demo/start.ps1
```

Скрипт выполняет `npm ci`, создаёт отдельный проект Compose с новым томом, применяет
миграции, поднимает API, PostgreSQL, worker, RabbitMQ, Valkey и Mailpit. Затем через API
создаёт и одобряет шесть синтетических объявлений с фото, выводит временные данные
для входа и запускает Vite. Если npm отсутствует, скрипт получает npm 11.6.2
из реестра, проверяет SHA-512 и распаковывает его в `tmp`.

Откройте [каталог](http://127.0.0.1:5173/). Для одновременного показа ролей используйте
разные профили браузера. Пароль из терминала общий для трёх учебных учётных записей.
Съёмщик входит как `tenant@example.net`, владелец как `landlord@example.net`,
модератор как `moderator@example.net`. Вводите только вымышленные данные.
Дальнейшие шаги, получение кодов и остановка описаны в [сценарии показа](docs/catalog-demo.md).
Для проверки на новом стенде с установленным Edge добавьте к команде `-Check`.
Этот режим запускает линтер, Vitest, сборку и Playwright. Перед каждым набором
проверок сессий предусмотрена минутная пауза для штатного лимита входа.
Результаты и ограничения приведены в [отчёте об аудите](docs/reviews/full-project-audit.md).

### Отдельный запуск сервера для разработки

Для локального запуска backend установите [uv](https://docs.astral.sh/uv/getting-started/installation/).
Команды проверены с uv 0.13.12.
Команда `uv sync --locked` использует Python из `.python-version` и зависимости из `uv.lock`.
Выполните из корня репозитория в PowerShell:

```powershell
uv sync --locked
Copy-Item .env.example .env
uv run python -m rental_app
```

В Bash для копирования используйте `cp .env.example .env`. Если `.env` уже настроен, используйте его.
Откройте [Swagger UI](http://localhost:8080/docs) или [схему OpenAPI](http://localhost:8080/openapi.json).
При другом значении `PORT` подставьте его в адрес.

`DATABASE_URL` обязателен и должен быть DSN PostgreSQL. Для запуска каркаса достаточно
демонстрационного DSN из примера. Переменные окружения переопределяют значения из `.env`.

Проверьте системные эндпоинты после запуска:

```powershell
curl.exe -i http://localhost:8080/health
curl.exe -i http://localhost:8080/version
```

В Bash используйте `curl`. Оба запроса возвращают HTTP 200.
`/health` отвечает `{"status":"ok"}` и проверяет только живость процесса.
`/version` возвращает версию и среду из настроек приложения.
Со значениями из `.env.example` ответ будет `{"version":"0.0.0-dev","environment":"development"}`.

## Учебное бронирование

Запустите backend по инструкции выше с `ENVIRONMENT=development` или `ENVIRONMENT=test`.
`POST /bookings` использует синтетический каталог. По умолчанию `BOOKING_STORE=memory`
хранит заявки в памяти одного экземпляра приложения. Для `BOOKING_STORE=postgres`
используйте [стенд ЛР 4А](docs/architecture/data/data-notes.md#демонстрация-приложения-с-postgresql)
с миграцией и синтетическими данными.
Поле `tenant_id` имитирует идентификацию. В `production` маршрут отсутствует.
Допустимые тарифы примера — `daily` и `monthly`.

В Windows `uv sync --locked` устанавливает базу часовых поясов `tzdata`.
Проверьте доступность зоны IANA перед запуском. При отсутствии зоны маршрут отвечает HTTP 503.

```powershell
uv run python -c "from zoneinfo import ZoneInfo; print(ZoneInfo('Asia/Omsk'))"
```

В другом окне PowerShell выполните два одинаковых запроса к запущенному серверу.

```powershell
$start = (Get-Date).AddDays(3)
$payload = @{
    tenant_id = '00000000-0000-4000-8000-000000000001'
    listing_id = '00000000-0000-4000-8000-000000000101'
    start_date = $start.ToString('yyyy-MM-dd')
    end_date = $start.AddDays(2).ToString('yyyy-MM-dd')
    rental_type = 'daily'
} | ConvertTo-Json -Compress
$payload | curl.exe -i -H 'Content-Type: application/json' --data-binary '@-' http://localhost:8080/bookings
$payload | curl.exe -i -H 'Content-Type: application/json' --data-binary '@-' http://localhost:8080/bookings
```

Первый ответ — HTTP 201 с `PENDING`, ценой `"5001.00"` RUB и дедлайном в часовом поясе Омска.
Второй — HTTP 409, поскольку первый запрос уже занял период.
В журнале успешного запроса появится `booking_notification_simulated`.
[Исходные показатели и методика измерения](docs/refactoring-notes.md).
[Итоговый отчёт ЛР 3Б](docs/refactoring-notes.md#итоговый-отчёт-lr03-12).

## Проверки в CI

При открытии или обновлении PR в `main` и при push в `main` [workflow CI](.github/workflows/ci.yml)
запускает проверку документации, `Backend checks`, `Frontend checks` и `Docker image builds`.
В `frontend/` на Node.js 24 выполняются `npm ci`, `npm audit --audit-level=high`,
`npm run lint`, `npm test` и `npm run build`. Браузерные тесты запускаются отдельно на стенде.

Для локального прогона `Backend checks` выполните из корня репозитория:

```bash
uv lock --check
uv sync --locked
uv run ruff format --check .
uv run ruff check .
uv run mypy src/
uv run --locked pytest --cov=src --cov-branch --cov-report=term-missing --cov-report=json:coverage.json
uv run --locked python scripts/check-lr05-branches.py coverage.json
```

Порог покрытия ветвей — 70%. Для полного прогона нужны отдельные пустые базы
`rental_migrations_test` и `rental_accounts_test` и переменные из задания `backend`.
Без них часть тестов пропускается, итоговое покрытие отличается. Используйте
только временные БД, поскольку тесты выполняют миграции в обе стороны.

Задание `Docker image builds` проверяет Compose через `docker compose config --quiet`,
собирает `rental-app:ci` с версией из SHA запуска и запускает один временный контейнер API.
Оно ожидает HTTP 200 и проверяет JSON обоих маршрутов: `/health` и `/version`.
При сбое задание выводит журнал контейнера, а очистка выполняется при любом результате.

## Запуск в Docker Compose

Понадобятся Git, запущенный Docker Engine для Linux-контейнеров, Docker Compose v2 или новее и
доступ к реестрам образов и PyPI. На хосте должен быть свободен порт 8080.
Из корня клонированного репозитория выполните в PowerShell:

```powershell
docker compose up -d --build
curl.exe --fail http://localhost:8080/health
curl.exe --fail http://localhost:8080/version
```

В Bash используйте `curl`. API запускается после готовности PostgreSQL по `pg_isready`.
Когда API готов, `/health` возвращает `{"status":"ok"}`, а `/version` по умолчанию —
`{"version":"0.0.0-dev","environment":"test"}`. Если запрос сделан до старта API, повторите его.

Настройки `DATABASE_URL`, `PORT`, `LOG_LEVEL` и `ENVIRONMENT` заданы в `compose.yaml`.
Compose не передаёт локальный `.env` в контейнер. В контейнере DSN указывает на `db:5432`
во внутренней сети, а `localhost` из `.env.example` относится к запуску через uv на хосте.
Реквизиты PostgreSQL в Compose предназначены для локальной демонстрации. Порт базы наружу не опубликован.
`APP_VERSION` передаётся только при сборке: значение из окружения оболочки имеет приоритет
над значением из локального `.env`, затем применяется значение по умолчанию.
Чтобы сменить версию, задайте `APP_VERSION` и повторите сборку через `docker compose up -d --build`.

Для проверки JSON-журнала отправьте запрос с известным идентификатором и найдите запись
с этим `request_id` в журнале API:

```powershell
curl.exe --fail -H "X-Request-Id: compose-check-1" http://localhost:8080/version
docker compose logs --no-log-prefix api
```

Команда `docker compose down` останавливает стенд. Данные PostgreSQL сохраняются
в именованном томе `pgdata` и используются при следующем запуске.
Опция `-v` у `docker compose down` удаляет том вместе с данными.

## Журнал приложения

В среде `development` журнал выводится в читаемом виде, а в `test` и `production` — по одному
JSON-объекту на строку. Рабочий журнал направляется в stdout. Уровень задаёт `LOG_LEVEL` в
`.env` или в окружении процесса. Допустимые значения — `debug`, `info` (по умолчанию),
`warning` и `error`. Ошибки валидации при запуске выводятся в stderr без входных значений.

`X-Request-Id` связывает ответ с записью в журнале. Сервер сохраняет один идентификатор длиной
1–64 символа из набора `A–Z`, `a–z`, `0–9`, `.`, `-`, `_`. В остальных случаях он
создаёт UUID v4. В PowerShell отправьте запрос с собственным идентификатором.

```powershell
curl.exe -i -H "X-Request-Id: manual-check-1" http://localhost:8080/version
```

Так выглядит запись в среде `test`.

```json
{"path":"/version","status_code":200,"duration_ms":13.308600056916475,"event":"request_handled","method":"GET","request_id":"manual-check-1","level":"info","timestamp":"2026-12-03T18:24:53.268438Z"}
```

В журнал попадают шаблоны зарегистрированных маршрутов, для остальных используется
`<unmatched>`. Query string, тела, заголовки авторизации, cookie и текст исключений
исключены из журнала. Корректный по формату идентификатор всё равно получен от клиента.
Используйте для него технические значения без персональных данных и секретов.

## Как внести изменение

1. Создайте ветку от `main`: `git switch -c feat/lr-03-service-health` (для документов — `docs/`).
2. Внесите изменения, закоммитьте по [соглашению о коммитах](CONTRIBUTING.md).
3. Отправьте ветку и откройте запрос на слияние.
4. Дождитесь зелёного конвейера и ревью второго участника.

ИИ используется для подготовки и реализации согласованных задач; решения и результаты проверяет команда. См. [процесс](docs/process.md) и [инструкции для агента](AGENTS.md). Пока разработка не разрешена, изменения вносят только участники по явному согласованию.

## Документация

| Документ | Содержание |
| --- | --- |
| [docs/requirements.md](docs/requirements.md) | Проблема, персоны, MVP, бизнес-правила, состояния и границы |
| [docs/customer-journey-map.md](docs/customer-journey-map.md) | Карты пути клиента |
| [docs/user-story-map.md](docs/user-story-map.md) | Истории, критерии приёмки, приоритеты |
| [docs/roadmap.md](docs/roadmap.md) | Дорожная карта |
| [docs/gantt.md](docs/gantt.md) | План по этапам курса |
| [docs/process.md](docs/process.md) | Процесс команды, DoR, DoD и ИИ |
| [docs/domain/event-storming.md](docs/domain/event-storming.md) | События, политики, агрегаты, Hotspots |
| [docs/architecture/tech-stack.md](docs/architecture/tech-stack.md) | Согласованные технологии, ограничения и открытые решения |
| [Обзор архитектуры и ADR](docs/architecture/overview.md) | Границы системы, принятые решения и их основания |
| [Матрица прослеживаемости](docs/traceability.md) | Связь требований с критериями, моделями и проверками |
| [docs/architecture/c4/README.md](docs/architecture/c4/README.md) | C4: контекст, контейнеры, компоненты, код бронирования |
| [CHANGELOG.md](CHANGELOG.md) | Журнал изменений |

## Настройка окружения разработчика

Для текущих проверок документации:

```bash
pip install pre-commit
pre-commit install
```

Согласованный стек: Python/FastAPI, PostgreSQL/asyncpg/Alembic, Vue 3/Vite/JavaScript/Pinia, Leaflet/OpenStreetMap, Docker Compose/GitHub Actions. Вспомогательные технологии перечислены в [tech-stack.md](docs/architecture/tech-stack.md). Вводятся по этапам курса, версии фиксируются при создании каркаса.

## Лицензия

MIT. Текст — в [LICENSE](LICENSE).
