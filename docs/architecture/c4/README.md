# C4 — архитектурные диаграммы Rental App

Адаптация четырёх исходных SVG к согласованному стеку и MVP. Это проектные схемы, не диаграммы существующего кода. Исходная архитектура — модульный монолит — сохранена. Mermaid flowchart используется для уровней 1–3 с обозначением C4-типов, classDiagram — для уровня 4. Исходники `.mmd` пригодны для отдельной отрисовки; GitHub-страница ниже содержит те же диаграммы в Markdown-блоках для просмотра. При изменении синхронизировать обе формы.

## Пояснения и ограничения

- Level 1: добавлен гость; роли съёмщика и рентье могут принадлежать одному аккаунту. Внешний платёжный шлюз исключён из MVP, его заменяет внутренний имитатор. Leaflet/OSM не равнозначны выбранному поставщику тайлов или геокодинга.
- Level 2: Vue, FastAPI, PostgreSQL, S3, Nginx и согласованная инфраструктура. Worker и планировщик запускаются из одной кодовой базы, пользуются теми же доменными сервисами и БД. RabbitMQ/Valkey и наблюдаемость добавляются по ЛР 6–7; Mailpit — локальная замена SMTP. Схема показывает целевое состояние, не обязательную установку всех контейнеров в ЛР 3.
- Level 3: сохранены исходные компоненты и их ответственность. Стрелки к RabbitMQ показывают логическую доставку через общий адаптер публикации, а не прямую зависимость доменного класса от брокера. Связи между оплатой, договором и бронированием — через публичные операции/факты, а не прямую запись чужих таблиц. Критические переходы должны быть согласованы транзакционно; события не заменяют подтверждение атомарных операций. Обработка повторов и точная граница транзакции уточняются в ЛР 2Б/4А/6А. Компоненты представляют общие модули, которые вызывают API, worker и планировщик.
- Level 4: вместо DRF Serializer/ViewSet — модели Pydantic и FastAPI Router. Методы домена, сервисов и репозиториев — проектные сигнатуры, не готовый API. Предлагаются UUID для связанных сущностей (в исходной диаграмме `Booking.id` и `BookingStatusChanged.booking_id` имели разные типы); точный выбор PK/FK утверждается в ЛР 2Г. `actor_id` может отсутствовать для системной команды. `checked_in_at` опционален до заселения, `deadline_at` — для текущего ожидающего этапа. `availability_unit_id` — предложенный идентификатор R-06.
- `BlockedPeriod` — SQL `daterange` с `[)` и exclusion constraint по идентификатору жилья/единицы доступности для активных блокировок. Проверка пересечений и запись должны быть атомарными; `is_free()` — подсказка, а не гарантия. История завершённого периода сохраняется; освобождение не должно разрешать повторное бронирование прошедшего времени.
- Восемь статусов из исходной диаграммы сохранены. `complete()` — системный переход при выезде, не публичная ручная команда. Заселение и выплата — отдельные факты, без введения девятого статуса. R-01–R-08 в [требованиях](../../requirements.md) ещё требуют ревью. Точный интерфейс модулей и дерево файлов не утверждены.

## Level 1 — контекст

[Mermaid-исходник](context.mmd).

```mermaid
flowchart TB
    G["Гость<br/>[Человек]<br/>Поиск без регистрации"]
    T["Съёмщик<br/>[Человек]<br/>Поиск, заявка, оплата и подпись в деморежиме"]
    L["Рентье<br/>[Человек]<br/>Объявления, заявки, подписи и отзывы"]
    M["Модератор<br/>[Человек]<br/>Проверка объявлений и жалоб"]
    S["Rental App<br/>[Программная система]<br/>Аренда жилья в Омске, договор, имитация расчётов"]
    MAP["OSM-совместимый картографический сервис<br/>[Внешняя система; поставщик не выбран]"]
    EMAIL["Почтовый сервис<br/>[Внешняя система; SMTP]"]
    G -->|Ищет и просматривает| S
    T -->|Бронирует, пишет в чат, подписывает| S
    L -->|Размещает жильё и отвечает на заявки| S
    M -->|Модерирует и рассматривает жалобы| S
    S -->|Карта и геокодирование| MAP
    S -->|Уведомления и коды подписи| EMAIL
    classDef person fill:#174c7b,color:#fff,stroke:#174c7b
    classDef system fill:#287bb5,color:#fff,stroke:#185b90
    classDef external fill:#68747e,color:#fff,stroke:#505b65
    class G,T,L,M person
    class S system
    class MAP,EMAIL external
```

## Level 2 — контейнеры

[Mermaid-исходник](container.mmd).

```mermaid
flowchart TB
    G["Гость / съёмщик / рентье / модератор<br/>[Люди]"]
    MAP["OSM-совместимые тайлы и геокодирование<br/>[Внешняя система; поставщик TBD]"]
    SMTP["Почтовый сервис<br/>[Внешняя система; SMTP]"]
    subgraph APP["Rental App — граница системы"]
        UI["Веб-приложение SPA<br/>[Vue 3, Vite, JS, Pinia, Leaflet]<br/>Клиентские сценарии"]
        NG["Nginx<br/>[Web server / reverse proxy]"]
        API["API и WebSocket<br/>[Python, FastAPI, Pydantic]<br/>Модульный монолит, Mock Payment Gateway"]
        WORK["Worker<br/>[Python, RabbitMQ client]<br/>Обработка событий, email, PDF по R-08"]
        SCHED["Планировщик<br/>[Python, APScheduler]<br/>Дедлайны, заселение, завершение"]
        DB[("PostgreSQL<br/>Брони, блокировки, сделки, чат, история")]
        FILES[("S3-совместимое хранилище<br/>Фото и приватные PDF")]
        MQ["RabbitMQ<br/>События и очереди"]
        CACHE[("Valkey<br/>Кеш, вспомогательные данные")]
        OBS["Наблюдаемость<br/>Prometheus, Grafana, OpenTelemetry<br/>Получатель трассировок TBD"]
    end
    G -->|HTTPS| NG
    NG -->|Отдаёт SPA в браузер| UI
    UI -->|HTTPS REST, WSS| NG
    NG -->|HTTP REST, WebSocket| API
    UI -->|Тайлы карты| MAP
    API -->|Геокодирование при необходимости| MAP
    API -->|SQL asyncpg| DB
    API -->|S3 API| FILES
    API -->|Кеш| CACHE
    API -->|События после commit| MQ
    WORK -->|Получает события| MQ
    WORK -->|SQL через модули приложения| DB
    WORK -->|S3 API| FILES
    WORK -->|Кеш и дедупликация| CACHE
    WORK -->|SMTP| SMTP
    SCHED -->|Команды модулей, SQL| DB
    SCHED -->|События после commit| MQ
    API -.->|Метрики и трассы| OBS
    WORK -.->|Метрики и трассы| OBS
    SCHED -.->|Метрики и трассы| OBS
    classDef person fill:#174c7b,color:#fff,stroke:#174c7b
    classDef container fill:#287bb5,color:#fff,stroke:#185b90
    classDef external fill:#68747e,color:#fff,stroke:#505b65
    class G person
    class UI,NG,API,WORK,SCHED,DB,FILES,MQ,CACHE,OBS container
    class MAP,SMTP external
```

## Level 3 — компоненты

[Mermaid-исходник](components.mmd).

```mermaid
flowchart TB
    NG["Nginx [Контейнер]"]
    SCH["APScheduler [Процесс того же приложения]"]
    WORK["Worker [Процесс того же приложения]"]
    DB[("PostgreSQL [Контейнер]")]
    S3[("S3 [Контейнер]")]
    MQ["RabbitMQ [Контейнер]"]
    CACHE[("Valkey [Контейнер]")]
    SMTP["SMTP [Внешняя система]"]
    MAP["OSM-совместимый сервис [Внешняя система]"]
    subgraph API["Серверное приложение — модули монолита"]
        HTTP["REST API / WebSocket<br/>FastAPI, Pydantic, проверка прав"]
        USERS["Профили и отзывы<br/>Регистрация, JWT, Argon2id, рейтинг"]
        LIST["Объявления и модерация<br/>Версии, фото, жалобы"]
        SEARCH["Поиск и карта<br/>Фильтры, координаты, доступность"]
        BOOK["Бронирование<br/>Заявки, блокировки, статусы, сроки"]
        PAY["Оплата<br/>Виртуальное удержание, возврат, выплата, комиссия"]
        DOC["Договор<br/>WeasyPrint, PDF, email-коды"]
        CHAT["Чат<br/>Диалоги, сообщения, WebSocket"]
        NOTIF["Уведомления<br/>In-app и email"]
        PORTS["Адаптеры инфраструктуры<br/>SQL-репозитории, S3, SMTP, события и кеш"]
        MOCK["Mock Payment Gateway<br/>Внутренний адаптер, без реальных операций"]
    end
    NG --> HTTP
    HTTP --> USERS
    HTTP --> LIST
    HTTP --> SEARCH
    HTTP --> BOOK
    HTTP --> PAY
    HTTP --> DOC
    HTTP --> CHAT
    HTTP --> NOTIF
    SEARCH -->|Одобренные версии| LIST
    SEARCH -->|Доступность| BOOK
    BOOK -->|Проверить жильё и цену| LIST
    BOOK -->|Сформировать договор| DOC
    BOOK -->|Команды расчёта| PAY
    USERS -->|Проверить завершённую аренду| BOOK
    LIST -->|Решение по жалобе| BOOK
    BOOK -->|Запрос возврата по решению| PAY
    SCH -->|Проверка сроков и переходов| BOOK
    SCH -->|Выплата после заселения| PAY
    PAY --> MOCK
    PAY -.->|Факт оплаты или возврата| MQ
    DOC -.->|Факт двух подписей| MQ
    BOOK -.->|BookingStatusChanged| MQ
    LIST -.->|Решение модерации| MQ
    CHAT -.->|MessageSent| MQ
    MQ --> WORK
    WORK -->|Вызывает обработчик события| NOTIF
    WORK -.->|Политики оплаты и подписи| BOOK
    WORK -.->|PDF при асинхронном варианте R-08| DOC
    USERS --> PORTS
    LIST --> PORTS
    SEARCH --> PORTS
    BOOK --> PORTS
    PAY --> PORTS
    DOC --> PORTS
    CHAT --> PORTS
    NOTIF --> PORTS
    PORTS --> DB
    PORTS --> S3
    PORTS --> CACHE
    PORTS --> SMTP
    SEARCH --> MAP
    classDef comp fill:#dbeafe,stroke:#2563eb,color:#172554
    classDef ext fill:#e5e7eb,stroke:#6b7280,color:#111827
    class HTTP,USERS,LIST,SEARCH,BOOK,PAY,DOC,CHAT,NOTIF,PORTS,MOCK comp
    class NG,SCH,WORK,DB,S3,MQ,CACHE,SMTP,MAP ext
```

## Level 4 — код бронирования

[Mermaid-исходник](code-bookings.mmd).

```mermaid
classDiagram
    direction TB
    class BookingRouter {
        +create()
        +list()
        +retrieve()
        +confirm()
        +reject()
        +cancel()
    }
    class BookingRequest {
        +listing_id UUID
        +start_date date
        +end_date date
        +validate()
    }
    class BookingResponse {
        +id UUID
        +status BookingStatus
        +total_price Decimal
    }
    class BookingService {
        +create_request(tenant_id, listing_id, period)
        +confirm(booking_id, landlord_id)
        +reject(booking_id, landlord_id)
        +cancel(booking_id, actor_id, reason)
        +mark_paid(booking_id, payment_id)
        +mark_signed(booking_id, contract_id)
        +mark_checkin(booking_id, now)
        +complete(booking_id, now)
        +expire_overdue(now) int
    }
    class BookingSelectors {
        +get(booking_id)
        +for_tenant(user_id)
        +for_landlord(user_id)
        +has_completed(tenant_id, landlord_id)
    }
    class AvailabilityService {
        +is_free(unit_id, period) bool
        +block(booking) BlockedPeriod
        +release(booking)
        +occupied_unit_ids(period) set
    }
    class Booking {
        +id UUID
        +listing_id UUID
        +availability_unit_id UUID
        +tenant_id UUID
        +landlord_id UUID
        +listing_version_id UUID
        +start_date date
        +end_date date
        +status BookingStatus
        +total_price Decimal
        +created_at datetime
        +deadline_at datetime
        +checkin_at datetime
        +checkout_at datetime
        +checked_in_at datetime
        +can_move_to(status) bool
        +is_final() bool
    }
    class BookingStatus {
        <<enumeration>>
        PENDING
        CONFIRMED
        PAID
        SIGNED
        COMPLETED
        REJECTED
        EXPIRED
        CANCELLED
    }
    class BlockedPeriod {
        +id UUID
        +availability_unit_id UUID
        +booking_id UUID
        +period daterange
        +active bool
    }
    class BookingRepository {
        <<interface>>
        +get_for_update(id)
        +add(booking)
        +save(booking)
        +find_due(now)
    }
    class AvailabilityRepository {
        <<interface>>
        +insert_block(period)
        +release(booking_id)
        +find_overlaps(unit_id, period)
    }
    class UnitOfWork {
        <<interface>>
        +begin()
        +commit()
        +rollback()
    }
    class PostgresBookingRepository
    class PostgresAvailabilityRepository
    class BookingStatusChanged {
        +event_id UUID
        +booking_id UUID
        +old_status BookingStatus
        +new_status BookingStatus
        +actor_id UUID
        +occurred_at datetime
    }
    class BookingError
    class DatesUnavailable
    class InvalidTransition
    class CancellationTooLate
    class PermissionDenied
    class DeadlineExceeded
    class ListingsPort {
        <<interface>>
        +get_approved_listing(id)
    }
    class PaymentsPort {
        <<interface>>
        +refund(booking_id)
    }
    class ContractsPort {
        <<interface>>
        +create_for_booking(booking_id)
    }
    class EventPort {
        <<interface>>
        +record(event)
    }
    class Scheduler
    class Notifications
    BookingRouter ..> BookingRequest : validates
    BookingRouter ..> BookingResponse : returns
    BookingRouter --> BookingService : commands
    BookingRouter --> BookingSelectors : queries
    BookingService --> Booking : transitions
    BookingService --> AvailabilityService : dates
    BookingService --> UnitOfWork : transaction
    BookingService --> BookingRepository : persistence
    BookingSelectors --> BookingRepository : reads
    Booking --> BookingStatus
    Booking "1" --> "0..1" BlockedPeriod : blocking interval
    AvailabilityService --> AvailabilityRepository
    BookingRepository <|.. PostgresBookingRepository
    AvailabilityRepository <|.. PostgresAvailabilityRepository
    BookingService --> ListingsPort
    BookingService --> PaymentsPort
    BookingService --> ContractsPort
    BookingService --> EventPort
    BookingService ..> BookingStatusChanged : records
    BookingService ..> BookingError : raises
    BookingError <|-- DatesUnavailable
    BookingError <|-- InvalidTransition
    BookingError <|-- CancellationTooLate
    BookingError <|-- PermissionDenied
    BookingError <|-- DeadlineExceeded
    Scheduler --> BookingService : deadline and completion
    Notifications ..> BookingStatusChanged : consumes
```
