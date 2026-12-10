# Начальная схема PostgreSQL для ЛР 4А (М09)

Ревизия `0001` переносит из [ER-модели ЛР 2Г](model.mmd) восемь таблиц для
создания заявки: профиль, жильё, объявление, версии, тарифы, периоды доступности,
брони и блокировки. История переходов и остальные сущности остаются для следующих
ревизий. Учебный маршрут по умолчанию хранит брони в памяти.

- Периоды хранятся как календарные даты Омска. PostgreSQL хранит `daterange`
  в канонической полуоткрытой форме `[начало, конец)`. Ограничение
  `blocked_periods_no_overlap` использует GiST и `btree_gist`: сравнивает
  `availability_unit_id` на равенство и проверяет пересечение только активных
  периодов. Один календарь действует для всех тарифов и версий жилья.
- Составные внешние ключи не позволяют связать заявку с версией, тарифом или
  единицей доступности другого объявления. Удаление связанных записей ограничено.
- Откат удаляет таблицы и их данные. Расширение `btree_gist` не удаляется:
  оно может обслуживать другие схемы той же базы.

## Как проверить

Из корня репозитория запустите в PowerShell при работающем Docker Desktop
в режиме Linux-контейнеров. Понадобится `uv`.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\check-lr04-migrations.ps1
```

Сценарий запускает PostgreSQL 17.12 с отдельной БД `rental_migrations_test`
на случайном локальном порту, печатает версию, запускает тесты миграции и удаляет
контейнер с томом при выходе. Параметр `-ExecutionPolicy` применяется в этом
процессе PowerShell. Чтобы прогнать весь набор с покрытием, добавьте `-All`.
Этот режим подключает временный пакет `tzdata` для `Asia/Omsk` в Windows.
Если образ и зависимости уже загружены, можно добавить `-Offline`.

На защите покажите два результата:

1. `test_initial_schema_is_reversible` проверяет три цикла
   `upgrade → downgrade → upgrade` и очищает схему после каждого цикла.
2. `test_initial_schema_enforces_blocked_periods` запускает две SQL-транзакции
   для одного жилья с разными тарифами и версиями. После отказа
   `blocked_periods_no_overlap` остаётся одна заявка и одна блокировка.
   Затем тест проверяет стыкующиеся даты, те же даты для другого жилья,
   неактивную блокировку и повторное занятие дат после освобождения,
   а также отказ для пустого или неограниченного диапазона и обратных дат.

Для ручного прогона тестов передайте DSN пустой отдельной БД
`rental_migrations_test` в `MIGRATIONS_TEST_DATABASE_URL` и выполните
`uv run --locked pytest -v tests/test_migrations.py`. Без этой переменной оба
теста миграции пропускаются. Сценарий подтверждает ограничение на уровне
PostgreSQL. Проверка 20 HTTP-запросов приведена ниже.

## Как проверить SQL-адаптер бронирований

Запустите из корня репозитория при работающем Docker в режиме
Linux-контейнеров. В Windows подключите `tzdata` для часового пояса Омска.

```powershell
$env:RUN_POSTGRES_TESTS = '1'
uv run --locked --with tzdata pytest -q tests/test_postgres_booking_store.py
Remove-Item Env:RUN_POSTGRES_TESTS
```

В Bash выполните `RUN_POSTGRES_TESTS=1 uv run --locked pytest -q tests/test_postgres_booking_store.py`.
Testcontainers запускает отдельный PostgreSQL 17.12, накатывает миграции Alembic
и удаляет контейнер после прогона. Без `RUN_POSTGRES_TESTS=1` тесты адаптера
пропускаются.

`BookingStore.reserve` вызывается из рабочего потока. Адаптер принимает
соединение asyncpg и его работающий цикл событий. При активной внешней
транзакции запись пары защищена точкой сохранения. Владелец внешней транзакции
решает, фиксировать ли её. При самостоятельном вызове обе записи фиксируются
до возврата из `reserve`.

## Демонстрация приложения с PostgreSQL

В режиме `BOOKING_STORE=postgres` приложение открывает пул asyncpg в lifespan.
Каждый вызов учебного сервиса получает своё соединение. После отмены HTTP-задачи
соединение остаётся занятым до завершения операции рабочего потока, включая
фиксацию или откат. Затем приложение возвращает соединение в пул.
Учебный маршрут доступен в средах `development` и `test`.

Для проверки на Windows запустите Docker Desktop в режиме Linux-контейнеров.
Из корня репозитория выполните в PowerShell:

```powershell
$env:RUN_POSTGRES_APP_TESTS = '1'
uv run --locked pytest -v -s tests/test_postgres_booking_app.py
Remove-Item Env:RUN_POSTGRES_APP_TESTS
```

Тест создаёт отдельный проект Compose и применяет Alembic и синтетические данные.
Он распределяет 20 параллельных `POST /bookings` поровну между двумя экземплярами
API. На Windows и PostgreSQL 17.12 получены один HTTP 201, 19 HTTP 409,
одна запись в `bookings` и одна активная запись в `blocked_periods`.
После перезапуска обоих API повтор на каждом возвращает HTTP 409. Тест сверяет
неизменность строк по идентификатору заявки и диапазону. Тестовый проект и его
том удаляются при завершении.

Чтобы оставить стенд запущенным для ручного показа:

```powershell
$compose = @('compose', '-f', 'compose.postgres.yaml')
docker @compose up -d --wait db
docker @compose build api
docker @compose run -T --rm --no-deps api alembic upgrade head
Get-Content -Raw .\scripts\seed-lr04-demo.sql |
    docker @compose exec -T db psql -X -U rental -d rental_lr04_demo -v ON_ERROR_STOP=1
docker @compose up -d --no-build --wait --scale api=2 api
docker @compose port --index 1 api 8080
docker @compose port --index 2 api 8080
```

Откройте `/docs` по любому из двух адресов `127.0.0.1:<порт>`. Используйте
синтетические идентификаторы и пример запроса из [README](../../../README.md#учебное-бронирование),
подставив выданный порт и свободные будущие даты. Команда `docker @compose down`
останавливает стенд с сохранением тома. Флаг `--volumes` удаляет данные стенда.

Для общего прогона на Windows включите оба набора PostgreSQL-тестов:

```powershell
$env:RUN_POSTGRES_TESTS = '1'
$env:RUN_POSTGRES_APP_TESTS = '1'
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\check-lr04-migrations.ps1 -All
Remove-Item Env:RUN_POSTGRES_TESTS, Env:RUN_POSTGRES_APP_TESTS
```

Локальный прогон с обоими наборами и флагом `-Offline` дал 202 успешных теста
и 95,81% покрытия `src/`. Starlette выдал предупреждение о TestClient с `httpx`.
