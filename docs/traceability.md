# Матрица прослеживаемости Rental App

ЛР 2А–2Г, редакция от 2026-12-03. Источники: [требования](requirements.md), [карта историй и AC](user-story-map.md), [путь пользователя](customer-journey-map.md). Основа — `main` (`4bcb17a`) и согласованные R-01–R-08. Читатели: команда, преподаватель, разработчики и проверяющие следующих этапов.

Матрица связывает требования с решениями, кодом и проверками. Колонка «Решение» дополнена по ЛР 2В; проектные модели и API приведены ниже. Учебный срез реализации и его проверки указаны в отдельном разделе ниже. Состояния: Записано → Спроектировано → Реализовано → Проверено. «Записано» не означает, что требование реализовано или прошло ревью.

BR-01–BR-03 и NFR-01–NFR-09 — проектные цели; NFR-10 фиксирует согласованную цель R-08 и предложенный профиль измерения. Приоритеты FR/NFR/BR соответствуют требованиям. Архитектурные решения ADR-0001–ADR-0005 приняты. Состояние «Спроектировано» указывает на наличие модели. Выполнение проверок фиксируется в колонке «Проверка».

## Бизнес-требования

| ID | Требование | Приоритет | Источник | Решение | Код | Проверка | Состояние |
| --- | --- | --- | --- | --- | --- | --- | --- |
| BR-01 | 80% ответов до дедлайна R-01 (≤24 ч) | Should | Стороны, заказчик | [0003](adr/0003-architecture-style.md) | — | — | Спроектировано |
| BR-02 | 70% подтверждений с двумя подписями | Should | Стороны, заказчик | [0003](adr/0003-architecture-style.md), [0004](adr/0004-authentication-strategy.md) | — | — | Спроектировано |
| BR-03 | 50% завершённых с двумя отзывами за 7 дней | Should | Стороны, заказчик | [0003](adr/0003-architecture-style.md) | — | — | Спроектировано |

## Функциональные требования

| ID | Требование | Приоритет | Источник | Решение | Код | Проверка | Состояние |
| --- | --- | --- | --- | --- | --- | --- | --- |
| FR-01 | Аккаунт и вход | Must | Съёмщик, рентье / US-01 | [0004](adr/0004-authentication-strategy.md) | [API аккаунтов](../src/rental_app/accounts/api.py) | [Регистрация и сессии](../tests/test_v1_accounts.py) | Основные HTTP-сценарии |
| FR-02 | Публикация и поиск | Must | Стороны, модератор / US-02–07 | [0003](adr/0003-architecture-style.md), [0005](adr/0005-catalog-caching.md) | [Каталог](../src/rental_app/api/v1_catalog.py), [экран поиска](../frontend/src/CatalogApp.vue) | [HTTP](../tests/test_v1_accounts.py), [Playwright](../frontend/tests/catalog.spec.js) | HTTP каталога, оба тарифа и карта на локальном стенде |
| FR-03 | Закрепление периода, ответ, отмена | Must | Стороны, BR-01 / US-08–10 | [0003](adr/0003-architecture-style.md), [0005](adr/0005-catalog-caching.md) | [Агрегат](../src/rental_app/bookings/domain/models.py), [учебный маршрут](../src/rental_app/bookings/api/bookings.py) | [Бронирование, права и отказ](../tests/test_v1_accounts.py), [конкурентная запись](../tests/test_v1_booking_concurrency.py) | Учебный HTTP и защищённое бронирование на PostgreSQL |
| FR-04 | Договор, расчёт, подпись, завершение | Must | Стороны, BR-02 / US-13/15/16/18 | [0003](adr/0003-architecture-style.md), [0004](adr/0004-authentication-strategy.md) | [Переходы по времени](../src/rental_app/bookings/lifecycle.py) | [Подписи, выплата и завершение](../tests/test_v1_signatures.py), [возвраты](../tests/test_v1_complaints.py) | Локальный договор и виртуальный журнал |
| FR-05 | Обсуждение условий | Should | Стороны / US-11 | [0003](adr/0003-architecture-style.md), [0004](adr/0004-authentication-strategy.md) | [Диалоги](../src/rental_app/api/v1_communications.py) | [Браузер](../frontend/tests/journey.spec.js) | HTTP с периодическим обновлением, WebSocket в плане |
| FR-06 | Уведомления о фактах | Should | Стороны, BR-01 / US-12 | [0003](adr/0003-architecture-style.md) | [Outbox и SMTP](../src/rental_app/booking_mail.py) | [Compose М12](../tests/test_m12_compose.py) | Частично: подтверждение и явная отмена |
| FR-07 | Отзывы и рассмотрение жалоб | Should | Стороны, модератор, BR-03 / US-14/17 | [0003](adr/0003-architecture-style.md), [0004](adr/0004-authentication-strategy.md) | [Отзывы](../src/rental_app/api/v1_reviews.py), [жалобы](../src/rental_app/api/v1_complaints.py) | [HTTP](../tests/test_v1_accounts.py), [жалобы](../tests/test_v1_complaints.py) | Проверки сторон и решений на сервере |

## Требования к качеству

| ID | Требование | Приоритет | Источник | Решение | Код | Проверка | Состояние |
| --- | --- | --- | --- | --- | --- | --- | --- |
| NFR-01 | p95 поиска ≤500 мс | Should | Съёмщик, сценарий поиска | [0005](adr/0005-catalog-caching.md) | [Кеш публичных тарифов](../src/rental_app/catalog/valkey.py) | [k6](../tests/load/catalog.js), [результаты ЛР 5](testing/results.md); [сравнение ЛР 6А](runbooks/catalog-cache.md#нагрузочное-сравнение) | Изолированные замеры, не боевая нагрузка |
| NFR-02 | 20/20 переходов при отказе SMTP, 0 потерянных in-app | Must | Эксплуатация, AC-12.2 | [0003](adr/0003-architecture-style.md) | [Worker](../src/rental_app/worker.py) | [Compose М12](../tests/test_m12_compose.py) | [Прогон автора](runbooks/async.md#фактическая-проверка-15122026): SMTP отключён 600 с, 20/20 переходов, 20 in-app, доставка восстановлена |
| NFR-03 | 0 из 20 неразрешённых действий/раскрытий | Must | Стороны, модератор | [0004](adr/0004-authentication-strategy.md) | [Защита HTTP](../src/rental_app/api/middleware.py) | [20 отказов на защищённых операциях](../tests/test_v1_accounts.py), [заголовки](../tests/test_quality_contract.py) | Синтетические роли и изолированная БД |
| NFR-04 | ≥70% строк домена, тесты ≤60 секунд | Should | Разработка | [0002](adr/0002-backend-language.md), [0003](adr/0003-architecture-style.md) | [Домен бронирования](../src/rental_app/bookings/domain/), [BookingService](../src/rental_app/bookings/services/booking_service.py), [системные маршруты](../src/rental_app/api/system.py), [логирование](../src/rental_app/logging.py), [middleware](../src/rental_app/api/middleware.py) | [Доменные тесты](../tests/test_booking_domain.py), [тесты сервиса](../tests/test_booking_service.py), [тесты стратегий](../tests/test_booking_pricing.py), [архитектурные проверки](../tests/test_architecture.py), [замеры LR03-12](refactoring-notes.md#итоговый-отчёт-lr03-12), порог 70% строк `src/` в [Backend checks](../.github/workflows/ci.yml) | Локально 186 тестов, медиана 4,08 с, домен 180/186 строк (96,77%), пакет бронирования 98,40%. Отказы Boundaries и Language на намеренных нарушениях подтверждены локально. Отрицательные прогоны CI и замер на 4 vCPU впереди |
| NFR-05 | ≤5 команд, ≤10 минут до запуска | Should | Эксплуатация, разработка | [0002](adr/0002-backend-language.md), [0003](adr/0003-architecture-style.md) | [Фабрика](../src/rental_app/app.py), [системные маршруты](../src/rental_app/api/system.py), [Dockerfile](../Dockerfile), [Compose](../compose.yaml) | Установка по `uv.lock`, HTTP 200 для `/health` и `/version` на локальном сервере, тесты [маршрутов в OpenAPI](../tests/test_system_api.py) и [доступности Swagger UI](../tests/test_app.py) | Локальный запуск и системные ответы проверены. На локальном стенде Compose проверены запуск API и PostgreSQL, системные ответы и сохранение данных после перезапуска. Локально воспроизведён smoke test образа из [CI](../.github/workflows/ci.yml): HTTP 200 и проверка JSON для `/health` и `/version`. Замер на чистой машине впереди |
| NFR-06 | 20 задач за 60 секунд после готовности; 0 двойных денег | Must | Эксплуатация, AC-18.3 | [0003](adr/0003-architecture-style.md) | [Локальный обработчик](../src/rental_app/bookings/lifecycle.py) | [Перезапуск](../tests/test_v1_lifecycle_recovery.py), [однократная выплата](../tests/test_v1_signatures.py) | Локальный PostgreSQL, пауза обработчика 120 с, 20/20 сделок за 1,86 с, повтор без новых выплат |
| NFR-07 | 0 несовместимых ответов; обнаружен намеренный дефект | Should | Разработка | [0002](adr/0002-backend-language.md), [0003](adr/0003-architecture-style.md) | [Клиент](../frontend/src/api.js) | [Испорченный ответ](../frontend/tests/contract.test.js), [Schemathesis](../tests/test_v1_accounts.py) | Обязательное поле профиля и выборочная проверка ответов API |
| NFR-08 | 20 конкурирующих запросов: максимум 1 бронь | Must | BR-BOOK-08, AC-08.4 | [0003](adr/0003-architecture-style.md), [0005](adr/0005-catalog-caching.md) | [Атомарный порт](../src/rental_app/bookings/ports/__init__.py), [подключение PostgreSQL](../src/rental_app/bookings/bootstrap.py) | [HTTP через два экземпляра API](../tests/test_postgres_booking_app.py) | ЛР 4А (М09), учебный `POST /bookings`: один HTTP 201, 19 HTTP 409, одна бронь и одна блокировка на общей PostgreSQL 17.12. ЛР 4Б: защищённый POST, 200 для повтора, 422 для другого тела, 409 для конфликта дат. |
| NFR-09 | 20/20 request_id найдены, 0 секретов в логах | Should | Эксплуатация | [0002](adr/0002-backend-language.md), [0003](adr/0003-architecture-style.md), [0004](adr/0004-authentication-strategy.md) | [Middleware](../src/rental_app/api/middleware.py), [логирование](../src/rental_app/logging.py), [запуск](../src/rental_app/__main__.py), [Compose](../compose.yaml) | [Тесты контекста, безопасных полей и устранения дублей](../tests/test_middleware.py), [журнала Uvicorn](../tests/test_logging.py) и [ошибок конфигурации](../tests/test_app.py), ручной прогон с синтетическими данными | Локально найдены 20 из 20 идентификаторов, утечек в проверенной выборке stdout и stderr нет. На локальном Uvicorn для сбоя до и после начала ответа записано по одному событию `request_failed` с идентификатором. На стенде Compose подтверждена JSON-запись HTTP-запроса с request_id. Локально воспроизведён вывод диагностического журнала при отклонении неверной версии в smoke test образа |
| NFR-10 | 20/20 первоначальных PDF готовы ≤10 с | Should | R-08, FR-04, съёмщик и рентье | [0003](adr/0003-architecture-style.md) | — | — | Спроектировано |

## Ограничения

| ID | Ограничение | Источник | Решение | Код | Проверка | Состояние |
| --- | --- | --- | --- | --- | --- | --- |
| C-01 | ЛР 2 без прикладного кода, этапы курса последовательно | Методичка | [0001](adr/0001-record-architecture-decisions.md) | — | — | Спроектировано |
| C-02 | Python/FastAPI, PostgreSQL, SQL без ORM; JavaScript/Vue без TypeScript | Методички и согласованный стек | [0002](adr/0002-backend-language.md), [0003](adr/0003-architecture-style.md) | — | — | Спроектировано |
| C-03 | Веб-приложение, только Омск, частное жильё | MVP | [0003](adr/0003-architecture-style.md) | — | — | Спроектировано |
| C-04 | Два участника, один семестр, один репозиторий | Команда/курс | [0001](adr/0001-record-architecture-decisions.md), [0003](adr/0003-architecture-style.md) | — | — | Спроектировано |
| C-05 | Виртуальная оплата и демонстрационная подпись; без залога, паспортов и реального шлюза | MVP | [0003](adr/0003-architecture-style.md), [0004](adr/0004-authentication-strategy.md) | — | — | Спроектировано |
| C-06 | Compose вместо Kubernetes, Mermaid вместо графических форматов курса | Методичка | [0003](adr/0003-architecture-style.md) | — | — | Спроектировано |
| C-07 | Исходная публикация ЛР 2 исключала изменения C4 и CI | Решение пользователя | [0001](adr/0001-record-architecture-decisions.md), [0003](adr/0003-architecture-style.md) | — | — | Спроектировано |

## Критерии приёмки: проверки и план

ЛР 8. [Сценарии, экраны и реальные операции](catalog-demo.md) охватывают FR-01–07.
Браузерные проверки разделены на [сессию и отзыв заявки](../frontend/tests/session.spec.js),
[каталог и карту](../frontend/tests/catalog.spec.js) и [сделку с жалобой и возвратом](../frontend/tests/journey.spec.js).
Проверки на PostgreSQL по отдельным правилам приведены в таблице.

Ниже перечень по историям и отдельным AC-FR. Там, где проверка выполнена, указана ссылка на тест; остальное описывает план, а не факт исполнения.

| Критерий | Требование | История | Проверка или план |
| --- | --- | --- | --- |
| AC-01.1–5 | FR-01 | US-01 | ЛР 4Б/5: регистрация, права, блокировка |
| AC-02.1–5 | FR-02 | US-02 | ЛР 4А/4Б/5/8: валидация, версия, дубли |
| AC-03.1–5 | FR-02 | US-03 | [HTTP-тест](../tests/test_v1_accounts.py) и [скрытие, восстановление и редактирование в браузере](../frontend/tests/journey.spec.js). Снятие ограничения модератором в браузере не проверено |
| AC-04.1–5 | FR-02 | US-04 | ЛР 4Б/5/8: полномочия и решение модерации |
| AC-05.1 | FR-02 | US-05 | ЛР 4Б — [HTTP-тесты каталога на PostgreSQL](../tests/test_v1_accounts.py) проверяют фильтры цены, дат, удобств и рейтинга, включая порог, текущую версию и пагинацию. ЛР 8 — [параметры запроса](../frontend/tests/catalog.test.js), посуточная выдача, комнаты, пустой результат и сброс (AC-05.2) в [браузере](../frontend/tests/catalog.spec.js) |
| AC-05.2–4 | FR-02 | US-05 | ЛР 4А/5/8 — пустая выдача, смежные даты и тарифы |
| AC-06.1–3 | FR-02 | US-06 | ЛР 8 — [метки текущей выдачи](../frontend/src/CatalogMap.vue), [проверка перехода в список и отказа тайлов](../frontend/tests/catalog.spec.js). Из списка открывается [карточка](../frontend/src/AccommodationPage.vue) |
| AC-07.1–4 | FR-02 | US-07 | ЛР 4Б/7/8: публичные и приватные данные. [Сравнение и возврат к выдаче](../frontend/tests/selection.spec.js), [расчёт, заявка и договор](../frontend/tests/journey.spec.js) |
| AC-08.1–7 | FR-03 | US-08 | LR03-08 — [интервалы, цена, снимок и дедлайн](../tests/test_booking_domain.py). LR03-09 — [тесты сервиса и атомарного резервирования](../tests/test_booking_service.py), [HTTP](../tests/test_bookings_api.py). ЛР 4А (М09) — [ограничение PostgreSQL](../tests/test_migrations.py) для AC-08.4–5 и [20 конкурентных HTTP-запросов](../tests/test_postgres_booking_app.py) для AC-08.4 в учебном режиме |
| AC-09.1–4 | FR-03 | US-09 | ЛР 3Б/4Б/5: переходы и границы |
| AC-10.1–7 | FR-03 | US-10 | ЛР 3Б/4Б/5: отмена, права, возврат и сохранение дня поздней отмены |
| AC-11.1–5 | FR-05 | US-11 | ЛР 4Б/7/8: права, сообщения и переподключение |
| AC-12.1–3 | FR-06 | US-12 | М12: [отказ SMTP, повтор и восстановление lease](../tests/test_m12_compose.py) для двух видов событий |
| AC-13.1–7 | FR-04 | US-13 | ЛР 4Б/6А: приватный PDF, повторы и срок |
| AC-14.1–4 | FR-07 | US-14 | ЛР 3Б/4Б/5: право на отзыв и уникальность |
| AC-15.1–11 | FR-04 | US-15 | ЛР 3Б/4Б/5/6А: подписи, коды и лимиты |
| AC-16.1–8 | FR-04 | US-16 | ЛР 3Б/4А/5: деньги, конкуренция, округление |
| AC-17.1–6 | FR-07 | US-17 | ЛР 4Б/5/6А: жалоба, отмена при возврате активной сделки, сохранение COMPLETED и сторно |
| AC-18.1–4 | FR-04 | US-18 | ЛР 3Б/6А/7/8 — время, [восстановление и повтор](../tests/test_v1_lifecycle_recovery.py) |
| AC-FR-01.1 | FR-01 | Дополнение к FR-01 | ЛР 4Б/5; для событий FR-06 — ЛР 6А |
| AC-FR-01.2 | FR-01 | Дополнение к FR-01 | ЛР 4Б/5; для событий FR-06 — ЛР 6А |
| AC-FR-02.1 | FR-02 | Дополнение к FR-02 | ЛР 4Б/5; для событий FR-06 — ЛР 6А |
| AC-FR-05.1 | FR-05 | Дополнение к FR-05 | ЛР 4Б/5; для событий FR-06 — ЛР 6А |
| AC-FR-06.1 | FR-06 | Дополнение к FR-06 | ЛР 4Б/5; для событий FR-06 — ЛР 6А |
| AC-FR-06.2 | FR-06 | Дополнение к FR-06 | ЛР 4Б/5; для событий FR-06 — ЛР 6А |
| AC-FR-07.1 | FR-07 | Дополнение к FR-07 | ЛР 4Б/5; для событий FR-06 — ЛР 6А |

## Связь согласованных правил с критериями

| Правило | Требования | Критерии |
| --- | --- | --- |
| R-01 | FR-03, FR-04, NFR-06 | AC-08.7, AC-09.1–4, AC-10.5, AC-13.6, AC-15.5, AC-15.10, AC-16.2, AC-18.4 |
| R-02 | FR-04, NFR-06 | AC-16.3, AC-18.1–4 |
| R-03 | FR-03, FR-04 | AC-08.1, AC-16.6–7 |
| R-04 | FR-04, FR-07, NFR-06 | AC-16.3–5, AC-16.8, AC-17.4–6 |
| R-05 | FR-01, FR-02, FR-03, FR-04, FR-05, FR-07, NFR-03 | AC-01.4–5, AC-03.3–5, AC-07.4, AC-10.5–7, AC-11.5, AC-14.4, AC-17.2 |
| R-06 | FR-02, FR-03, NFR-08 | AC-02.1–5, AC-04.5, AC-05.4, AC-08.4–5 |
| R-07 | FR-04, NFR-03, NFR-09 | AC-15.1–11 |
| R-08 | FR-04, NFR-10 | AC-09.1, AC-13.1–7, AC-15.3, AC-16.1–2 |

## Обратная проверка: шаг пути пользователя без требования

| Шаг пути (ЛР 1А, уточнён в требованиях) | Из какого требования следует | Результат |
| --- | --- | --- |
| Рентье входит, размещает объявление; модератор проверяет | FR-01, FR-02 | Есть |
| Поиск свободных дат, список, карта | FR-02, NFR-01 | Есть |
| Карточка и отзывы | FR-02, FR-07, NFR-03 | Есть |
| Чат, обсуждение | FR-05, NFR-03 | Есть |
| Заявка, блокировка и ответ | FR-03, NFR-08 | Есть |
| Подтверждение, полный адрес, готовый PDF | FR-03, FR-04, NFR-03, NFR-10 | Есть; время PDF выделено в NFR-10 |
| Оплата и обе подписи | FR-04, NFR-03 | Есть |
| Заселение, выплата, завершение | FR-04, NFR-06 | Есть |
| Отмена, возврат, жалоба | FR-03, FR-04, FR-07 | Есть |
| Взаимные отзывы | FR-07 | Есть |
| Уведомления о ходе сделки | FR-06, NFR-02 | Есть |

Выполнена статическая проверка: все 18 US связаны с одним из семи FR; 97 критериев карты и 7 дополнительных AC-FR имеют ссылку на требование. Для R-08 добавлено NFR-10; все восемь согласованных уточнений связаны с критериями. Проверка реализации, фактическое ревью и результаты тестов отсутствуют. Обратная проверка кода будет возможна после начала разработки.

## Порядок обновления

- При изменении требования, критерия или бизнес-правила обновлять строку в том же запросе на слияние, не менять идентификаторы без причины.
- При изменениях ЛР 2В/2Г актуализировать «Решение» и связи проектных моделей/API.
- С ЛР 3 заполнять «Код» фактическим путём и «Проверка» именем теста или измерением; менять состояние только после выполнения соответствующего этапа.
- Если требование снято, сохранить историю и причину. Если изменилось, вернуть состояние на необходимый этап.
- Второй участник проверяет одну цепочку от случайно выбранного FR до критериев, позднее до модели, API и теста. CHANGELOG обновляется командой при публикации.

## Цепочки проектирования ЛР 2Б–2Г

Имена и таблицы сверяются с [Event Storming](domain/event-storming.md), [агрегатами](domain/aggregates.md), [ER](architecture/data/model.mmd) и [API](api/resources.md). Указанные операции и будущие проверки не реализованы.

| FR и истории | Событие / агрегат | Инвариант / ADR | Таблицы | REST / внутренний сценарий |
| --- | --- | --- | --- | --- |
| FR-01 / US-01 | AccountRegistered, AccountBlocked / Account | Уникальный email, серверные права; ADR-0004 | accounts, refresh_sessions, account_status_decisions | POST /v1/accounts, /auth/token, /auth/refresh, DELETE /auth/session |
| FR-02 / US-02–07 | ListingCreated, ListingApproved, ListingRevised, ListingHidden, ListingRestored / RentalUnit, Listing | INV-L01–05, R-05/06; ADR-0003/05 | rental_units, listings, listing_versions, rental_tariffs, listing_photos, listing_amenities, amenities, available_periods, moderation_decisions, listing_visibility_decisions | POST /v1/listings, версии, visibility, moderation-decisions, GET /v1/listings и availability |
| FR-03 / US-08–10 | BookingStatusChanged / Booking, BlockedPeriod | INV-B01–07, NFR-08; ADR-0003/05 | bookings, blocked_periods, booking_status_changes | POST /v1/bookings, confirmation, rejection, cancellation; expire_overdue |
| FR-04 / US-13/15/16/18 | PaymentHeld, ContractGenerated, ContractSigned, CheckinRecorded, PayoutCompleted, PaymentRefunded / Booking, Payment, RentalAgreement | INV-B01–07, INV-P01–05, INV-D01–05, R-01–08; ADR-0003/04 | bookings, payments, payment_operations, rental_agreements, contract_versions, pdf_generations, signatures, signature_codes, signature_deliveries | contract, pdf, pdf-generations, payment, signatures, signature-codes; mark_checkin, complete, payout |
| FR-05 / US-11 | MessageSent / Conversation, Message | Членство, уникальный ключ сообщения; ADR-0003/04 | conversations, messages | POST/GET /v1/conversations, messages, WebSocket в плане |
| FR-06 / US-12 | NotificationCreated / Notification | Уникальность адресат + событие + тип; ADR-0003 | notifications, notification_deliveries, outbox_events | GET /v1/notifications, worker |
| FR-07 / US-14/17 | ReviewCreated, ComplaintCreated, ComplaintResolved / Review, Complaint | Один отзыв на сторону, мотивированная мера, R-04/05; ADR-0003/04 | reviews, complaints, complaint_decisions, complaint_actions, payment_operations | POST /v1/bookings/{id}/reviews, /v1/complaints, decision, restoration-permissions, unblocking-decisions |

NFR-10: CONFIRMED → задача INITIAL → ContractGenerated → READY; `pdf_generations`, ADR-0003, GET contract и POST payment; проверка 20 штатных генераций в ЛР 6А. NFR-08: конкурентный POST /v1/bookings, INV-B04, ограничение EXCLUDE по availability_unit_id, ADR-0003/05; тест на PostgreSQL в ЛР 4А/5. Остальные NFR связаны с тактиками в [обзоре](architecture/overview.md). R-01–R-08 отражены в моделировании, новые FR не вводились. Код и проверки учебного среза приведены ниже.

## Реализация LR03-06 и LR03-08

Учебное создание заявки доступно в `development` и `test`.
[Код маршрута](../src/rental_app/bookings/api/bookings.py), [HTTP-тесты](../tests/test_bookings_api.py)
и [итоговые замеры LR03-12](refactoring-notes.md#итоговый-отчёт-lr03-12) относятся к этому срезу.
Состояния требований в таблицах выше описывают целевой MVP.

| Связи | Реализовано и проверено в учебном срезе | Что требуется для целевого сценария |
| --- | --- | --- |
| US-08, AC-08.1, AC-08.6, FR-03, BR-BOOK-01, INV-B02, INV-B04 | `Booking` проверяет участников и создаёт одну активную `BlockedPeriod` с ID брони, единицей доступности и периодом. Сценарий проверяет публикацию и версию, сохраняет агрегат и журналирует успех | Устойчивое хранение и доставка уведомления |
| AC-08.2–08.5, BR-BOOK-06/08, R-06, INV-B01, INV-B04, NFR-08 | `DateRange` задаёт полуоткрытый интервал. Сценарий проверяет учебного пользователя, окно доступности и конфликты по единице доступности. В одном приложении из 8 одновременных запросов разных тарифов один получил 201, семь — 409. У двух приложений отдельные календари | Настоящая авторизация, обновление календаря в клиенте и 20 конкурентных запросов на PostgreSQL по NFR-08 |
| AC-08.7, R-01, INV-B05 | `response_deadline` принимает явное время, ограничивает 24 часа заездом и отвергает создание с момента заезда. Проверены 14:00/12:00 по Омску и граница в одну микросекунду | Ответ рентье и истечение заявки |
| AC-08.1, BR-PAY-02, R-03, INV-B02 | `RentalTerms` фиксирует версию, условия, период, тариф и стоимость. [`calculate_price`](../src/rental_app/bookings/domain/pricing.py) выбирает тарифную стратегию. Месячная пропорция учитывает фактические дни месяца, `Money` округляет итог один раз | Полный снимок договора и хранение в PostgreSQL |
| NFR-04, ADR-0002, ADR-0003 | 62 теста предметной логики выполнены без общих фикстур и HTTP. Strict mypy и 30 архитектурных проверок прошли | Замер на целевом стенде |

## SQL-адаптер бронирований ЛР 4А (М09)

| Связи | Проверено на PostgreSQL 17.12 через адаптер | Что требуется для целевого сценария |
| --- | --- | --- |
| US-08, AC-08.1, AC-08.7, FR-03, R-01, R-03, INV-B02, INV-B04 | Бронь и активная блокировка сохраняются атомарно. Снимок содержит ставку, условия и итоговую цену. Сохраняется рассчитанный доменом дедлайн. При сбое второй записи первая откатывается. В учебном API сервис журналирует успех после фиксации | Доставка уведомления |
| AC-08.2, AC-08.4–08.5, BR-BOOK-08, R-06, INV-B01, INV-B04, NFR-08 | Конкурирующие транзакции на двух соединениях дают одну бронь с блокировкой и один конфликт. Разные тарифы одной единицы используют общий календарь. Смежные интервалы и те же даты для другой единицы допустимы. Из 20 запросов к двум API один сохраняет бронь, повтор после перезапуска конфликтует | Проверка целевого `POST /v1/bookings` с настоящей авторизацией |

[Тесты адаптера](../tests/test_postgres_booking_store.py) ·
[Команды запуска](architecture/data/data-notes.md#демонстрация-приложения-с-postgresql).
