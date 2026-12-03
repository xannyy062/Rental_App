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

Проверки backend:

```bash
uv lock --check
uv run ruff format --check .
uv run ruff check .
uv run mypy src/
uv run pytest --cov=src --cov-fail-under=70
```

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
