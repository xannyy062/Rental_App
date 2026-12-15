# Runbook М12: RabbitMQ, worker, Valkey, Mailpit

## Старт

Используйте одноразовые синтетические данные. Инструкция полной настройки
PostgreSQL, миграций и demo_seed находится в [описании API](../api/README.md#подтверждение-и-локальный-стенд-docker).
Сохраните JWT_SIGNING_SECRET на время работы выбранного стенда. В Windows
проверки бронирования вне контейнера требуют IANA `Asia/Omsk`.

После применения схемы 0022 и загрузки демо-данных общий `compose.v1.yaml`
поднимает API, PostgreSQL, worker, RabbitMQ, Valkey и Mailpit. API и интерфейсы
управления доступны только через loopback, порты управления назначаются Docker.

```powershell
docker @stack up -d --wait
docker @stack ps
docker @stack port rabbitmq 15672
docker @stack port mailpit 8025
```

Для выбранной существующей учебной БД на 0019 сначала сохраните резервную
копию, остановите её API и worker, затем выполните `alembic upgrade head`
через `docker @stack run -T --rm --no-deps api alembic upgrade head`.
Старые записи истории не переиздаются. После миграции пересоберите
API и worker и запустите весь выбранный проект.

Если нужно работать без RabbitMQ/SMTP-воркера, задайте
`$env:LOCAL_PDF_WORKER_ENABLED = 'true'` и стартуйте только db и api.
Прежний локальный PDF-режим доступен, новые outbox-события в этом режиме
накапливаются до запуска worker. Для обычной сборки M12 уберите эту
переменную и запустите все службы.

## Полный воспроизводимый сценарий отказов

Команда сама создаёт имя Compose-проекта, отдельную базу, случайные
loopback-порты и синтетические роли. При завершении удаляет только ресурсы
созданного тестового проекта.

```powershell
$env:RUN_M12_COMPOSE = '1'
try {
    uv run --locked --with tzdata pytest -v -s tests/test_m12_compose.py
} finally {
    Remove-Item Env:RUN_M12_COMPOSE
}
```

Сценарий проверяет старт API без брокера, две транзакции и PDF,
relay после возвращения брокера, SMTP-отказ и восстановление,
истёкшие lease, повторное AMQP-сообщение, безопасную DLQ для битого сообщения,
письма с причиной модераторской отмены, исчерпание четырёх SMTP-попыток
и сохранение DLQ после пересоздания контейнера RabbitMQ.
Порты RabbitMQ Management и Mailpit доступны на 127.0.0.1.

## Диагностика выбранного стенда

Запускайте команды только с аргументами `$stack` своего тестового проекта.

```powershell
docker @stack logs --tail 50 worker
docker @stack exec -T db psql -X -U rental -d rental_lr04_v1 -c "SELECT event_type,count(*) FROM outbox_events WHERE published_at IS NULL GROUP BY event_type"
docker @stack exec -T db psql -X -U rental -d rental_lr04_v1 -c "SELECT status,attempts,count(*) FROM booking_mail_deliveries GROUP BY status,attempts"
docker @stack exec -T db psql -X -U rental -d rental_lr04_v1 -c "SELECT event_type,count(*) FROM catalog_cache_outbox WHERE published_at IS NULL GROUP BY event_type"
docker @stack exec -T rabbitmq rabbitmqctl list_queues name messages_ready messages_unacknowledged durable
docker @stack exec -T valkey valkey-cli ping
```

| Признак | Действие |
| --- | --- |
| Есть неопубликованный outbox при недоступном RabbitMQ | Запустить брокер выбранного проекта. Relay продолжит с lease после восстановления |
| In-app создано, письмо PENDING | Проверить Mailpit и ждать очередного `next_attempt_at`. Бронь уже зафиксирована |
| SMTP достиг DEAD | Проверить код и попытки в DLQ. Автоматической повторной отправки DEAD нет |
| В DLQ некорректное сообщение | Сверить подписку, версию и идентификатор. Разбирать только обезличенную запись |
| PDF в GENERATING | Проверить worker и состояние PG-задачи. RabbitMQ не заменяет её расписание |

Для демонстрации отказа допускаются `docker @stack stop rabbitmq` и
`docker @stack stop mailpit`, затем `docker @stack up -d --wait rabbitmq mailpit`.
При необходимости перезапустите worker. Истёкшие lease подхватываются
автоматически. Удаление томов не требуется. Для ручного восстановления
терминальной доставки нужен отдельно согласованный повтор: DLQ не
переигрывается автоматически. Почту и токены не выводите в журналы проверки.

## Фактическая проверка 15.12.2026

На Windows, Docker Desktop и PostgreSQL 17.12 отдельный Compose-сценарий
завершился успешно (одно сквозное испытание за 124,79 с). В том числе
подтверждены доставка двух писем с причиной отмены модератором,
терминальная DLQ после четырёх попыток SMTP и её сохранение при
пересоздании RabbitMQ с прежним томом. Отдельный PostgreSQL-тест
с искусственным отказом INSERT в outbox подтвердил атомарный откат.
Обычный регрессионный набор с миграциями и PostgreSQL-тестами дал
244 успешных теста, 2 пропущенных отдельного Compose-режима, покрытие
src/ 86,19%. Coverage процессов внутри контейнеров в этот показатель не входит.
Короткий тест использует четыре попытки только для быстрой проверки DLQ.
На обычном стенде после миграции 0021 по умолчанию 32 попытки.

Для NFR-02 запустите отдельный профиль. Он остановит SMTP на 600 секунд,
проведёт 20 переходов брони, проверит накопленные задачи и сверит количество
доставленных писем после запуска Mailpit:

```powershell
$env:RUN_M12_COMPOSE = '1'
$env:RUN_M12_NFR02 = '1'
try {
    uv run --locked --with tzdata pytest -v -s tests/test_m12_compose.py -k nfr02
} finally {
    Remove-Item Env:RUN_M12_COMPOSE, Env:RUN_M12_NFR02
}
```

Повторный прогон NFR-02: SMTP был выключен 600 с. Все 20 переходов
(10 подтверждений и 10 отмен) сохранились; из 20 отдельных задач Mailpit
получил 20 писем за 38,3 с с момента запуска SMTP.
Полный регрессионный прогон с PostgreSQL и коротким Compose-сценарием:
покрытие ветвей 489/666 (73,42%) при пороге 70%.

Эти замеры относятся к почтовому срезу. Проверка связки Valkey описана в [runbook каталога](catalog-cache.md#сквозная-проверка).

Модель и ограничения описаны в [async-decisions.md](../architecture/async-decisions.md).
