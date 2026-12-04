# Исходное состояние сценария бронирования LR03-06

Замер выполнен 04.12.2026 на Windows с CPython 3.13.18, зависимостями из `uv.lock` и базовой ревизией `3be936b`. Это замер исходной реализации перед рефакторингом.

| Показатель | До рефакторинга |
| --- | ---: |
| Строк в `src/rental_app/bookings/api/bookings.py` | 188 |
| Самая длинная функция, `create_bookings_router`, включая вложенный обработчик | 101 строка |
| Вложенный HTTP-обработчик `create_booking` | 83 строки |
| Максимальная вложенность управляющих конструкций | 2 |
| Максимальная цикломатическая сложность, `create_booking` | 22 |
| Покрытие строк `src/` | 94,72% (269 из 284) |
| Покрытие строк модуля обработчика | 99,13% (114 из 115) |
| HTTP-тесты бронирования, включая параметры | 37 |
| Доменные тесты бронирования без HTTP | 0 |
| Время полного прогона с покрытием | 3,62 с (92 теста) |
| Замечания Ruff | 0 |
| Замечания mypy | 0 |

## Как воспроизвести замер

1. Выполните `uv sync --locked` и проверьте `ZoneInfo("Asia/Omsk")` по [инструкции запуска](../README.md#учебное-бронирование).
2. Запустите `uv run pytest --cov=src --cov-report=term-missing --cov-fail-under=70`. Для общего покрытия и покрытия модуля делите исполненные строки на измеряемые. Время берите из итоговой строки полного прогона. Для сравнения сохраните версию Python, параметры команды и сведения об окружении.
3. Посчитайте собранные HTTP-сценарии через `uv run pytest -o addopts= --collect-only -q tests/test_bookings_api.py`. Доменные тесты считайте отдельно по сценариям без `TestClient`.
4. Выполните `uv run ruff check . --statistics` и `uv run mypy src/`.

Для замера структуры передайте следующий код на стандартный ввод `uv run python -` из корня проекта. Длина функции считается от объявления до последней строки её тела включительно. Вложенная функция измеряется отдельно, а её управляющие конструкции исключаются из вложенности и сложности внешней. Сложность начинается с единицы и учитывает узлы ветвления, циклы, обработчики исключений, генераторы с фильтрами и дополнительные операнды `and` и `or`.

```python
import ast
from pathlib import Path

path = Path("src/rental_app/bookings/api/bookings.py")
source = path.read_text(encoding="utf-8")
tree = ast.parse(source)
functions = (ast.FunctionDef, ast.AsyncFunctionDef)
blocks = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.With,
    ast.AsyncWith,
    ast.Try,
    ast.TryStar,
    ast.Match,
)
decisions = (
    ast.If,
    ast.IfExp,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.ExceptHandler,
    ast.comprehension,
    ast.match_case,
)


def measure(node, depth=0):
    depth += isinstance(node, blocks)
    weight = int(isinstance(node, decisions))
    if isinstance(node, ast.BoolOp):
        weight += len(node.values) - 1
    if isinstance(node, ast.comprehension):
        weight += len(node.ifs)
    children = [
        measure(x, depth) for x in ast.iter_child_nodes(node) if not isinstance(x, functions)
    ]
    return max([depth] + [d for d, _ in children]), weight + sum(c for _, c in children)


print("Module lines:", len(source.splitlines()))
for fn in (node for node in ast.walk(tree) if isinstance(node, functions)):
    depth, extra = measure(fn)
    print(fn.name, fn.end_lineno - fn.lineno + 1, depth, extra + 1)
```

## Границы проверки

- В одном обработчике связаны HTTP-валидация, правила, цена, часы, генерация UUID, запись и журнал. Изменения бизнес-правил проверяются через HTTP с подменой часов и синтетического каталога. Снимок дополнительно проверяется в памяти приложения, поскольку у него пока нет маршрута чтения.
- Заявка и активный интервал хранятся одной записью. Блокировка защищает проверку и добавление в пределах одного экземпляра приложения в одном процессе. Хранилище теряется при перезапуске, а конфликт проверяется линейным проходом по сохранённым заявкам.
- Временный эксперимент заменил строгое сравнение границы пересечения на нестрогое. Сценарий `ends-at-checkin` получил 409 при ожидаемом 201. После восстановления исходных байтов все 37 HTTP-тестов бронирования прошли.
- Непокрытая строка модуля вызывает системные часы. В HTTP-тестах часы подменяются. Отдельная проверка запущенного сервера с системными часами дала 201 и затем 409 для повторного запроса.
- Закреплённые версии Starlette и httpx выдают предупреждение о совместимости TestClient. Стандартная установка Python 3.13 в Windows на стенде также не нашла `Asia/Omsk`. Прогон использовал существующую базу IANA через `PYTHONTZPATH`. Модуль проверяет явный отказ 503 при отсутствии зоны.
