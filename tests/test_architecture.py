import ast
import re
import sys
from importlib.util import resolve_name
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "rental_app"
GLOSSARY = ROOT / "docs" / "domain" / "ubiquitous-language.md"

LAYERS = {
    "domain": {"domain"},
    "services": {"domain", "ports", "services"},
    "ports": {"domain", "ports"},
    "adapters": {"domain", "ports"},
    "api": {"api", "domain", "services"},
}
EXTERNAL_IMPORTS = {
    "api": {"fastapi", "pydantic", "structlog"},
}
FILE_IMPORTS = {
    "bookings/adapters/notifications.py": {"structlog"},
    "bookings/adapters/postgres_booking_store.py": {"asyncpg"},
}
CLASS_SUFFIXES = {"manager", "data", "helper", "util", "info", "processor"}


@pytest.fixture(scope="module")
def business_sources() -> dict[Path, ast.Module]:
    sources = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        relative = path.relative_to(PACKAGE)
        if len(relative.parts) >= 3 and relative.parts[1] in LAYERS:
            sources[relative] = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    assert sources, f"No business layer files found under {PACKAGE}"
    return sources


def absolute_imports(tree: ast.Module, file: Path) -> list[tuple[int, str]]:
    package = ".".join(("rental_app", *file.parts[:-1]))
    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                try:
                    module = resolve_name("." * node.level + module, package)
                except ImportError:
                    imports.append((node.lineno, "." * node.level + module))
                    continue
            imports.extend((node.lineno, f"{module}.{alias.name}") for alias in node.names)
    return imports


def boundary_reason(file: Path, target: str) -> str | None:
    business, layer = file.parts[:2]
    root, *parts = target.split(".")
    if not root:
        return "relative import escapes the rental_app package"
    if root == "smtplib" and layer in {"domain", "ports", "services"}:
        return "SMTP client belongs to infrastructure"
    if root in sys.stdlib_module_names:
        return None
    if root != "rental_app":
        allowed = EXTERNAL_IMPORTS.get(layer, set()) | FILE_IMPORTS.get(file.as_posix(), set())
        return None if root in allowed else "third-party dependency is outside the layer contract"
    if len(parts) < 2:
        return "application root or configuration is outside the business layer"
    if parts[0] != business:
        return "cross-module import requires an agreed public interface"
    allowed_layers = LAYERS[layer]
    if file.as_posix() == "bookings/api/dependencies.py":
        allowed_layers = allowed_layers | {"adapters"}
    if parts[1] not in allowed_layers:
        return f"layer may import only: {', '.join(sorted(allowed_layers))}"
    return None


def boundary_violations(file: Path, tree: ast.Module) -> list[str]:
    violations = []
    for lineno, target in absolute_imports(tree, file):
        if reason := boundary_reason(file, target):
            layer = file.parts[1]
            violations.append(
                f"src/rental_app/{file.as_posix()}:{lineno}: {layer} -> {target}: {reason}"
            )
    return violations


def assert_no_violations(violations: list[str]) -> None:
    assert not violations, "\n" + "\n".join(sorted(violations))


def test_boundaries_of_business_layers(business_sources: dict[Path, ast.Module]) -> None:
    assert_no_violations(
        [
            error
            for file, tree in business_sources.items()
            for error in boundary_violations(file, tree)
        ]
    )


def first_table(markdown: str, heading: str, columns: set[str]) -> list[dict[str, str]]:
    sections = re.split(r"^## ", markdown, flags=re.MULTILINE)[1:]
    section = next((body for body in sections if body.splitlines()[0] == heading), None)
    if section is None:
        raise ValueError(f"Glossary section missing: {heading}")
    lines = iter(section.splitlines()[1:])
    header_line = next((line for line in lines if line.startswith("|")), "")
    headers = table_cells(header_line)
    if not columns <= set(headers) or len(headers) != len(set(headers)):
        raise ValueError(f"Glossary columns missing or repeated: {heading}")
    separator = table_cells(next(lines, ""))
    if len(separator) != len(headers) or not all(
        re.fullmatch(r":?-{3,}:?", cell) for cell in separator
    ):
        raise ValueError(f"Invalid table separator: {heading}")
    rows = []
    for line in lines:
        if not line.startswith("|"):
            break
        rows.append(dict(zip(headers, table_cells(line), strict=True)))
    if not rows:
        raise ValueError(f"Empty glossary table: {heading}")
    return rows


def table_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip("|").split("|")]


def code_names(cell: str) -> set[str]:
    return set(re.findall(r"`([A-Za-z_]\w*)`", cell))


def implemented_names(markdown: str) -> dict[str, str]:
    terms = first_table(markdown, "Термины", {"Имя в коде", "Этап", "Реализовано"})
    implemented = {}
    for term in terms:
        names = code_names(term["Имя в коде"])
        actual = code_names(term["Реализовано"])
        if (
            not names
            or not term["Этап"]
            or not actual <= names
            or (not actual and term["Реализовано"] != "—")
        ):
            raise ValueError(f"Invalid glossary implementation status: {term}")
        implemented.update(dict.fromkeys(actual, term["Этап"]))
    if not implemented:
        raise ValueError("Glossary has no implemented identifiers")
    return implemented


def definitions(tree: ast.Module) -> list[tuple[int, str, bool]]:
    names = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names.append((node.lineno, node.name, isinstance(node, ast.ClassDef)))
        elif isinstance(node, ast.arg):
            names.append((node.lineno, node.arg, False))
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.append((node.lineno, node.id, False))
        elif (
            isinstance(node, ast.Attribute)
            and isinstance(node.ctx, ast.Store)
            and isinstance(node.value, ast.Name)
            and node.value.id in {"self", "cls"}
        ):
            names.append((node.lineno, node.attr, False))
    return names


def missing_definitions(markdown: str, trees: list[ast.Module]) -> list[str]:
    names = {name for tree in trees for _, name, _ in definitions(tree)}
    return [
        f"docs/domain/ubiquitous-language.md: missing definition {name} ({stage})"
        for name, stage in implemented_names(markdown).items()
        if name not in names
    ]


def name_parts(name: str) -> list[str]:
    return [
        part.casefold()
        for part in re.findall(r"[A-Z]+(?=[A-Z][a-z]|\d|_|$)|[A-Z]?[a-z]+|\d+", name)
    ]


def forbidden_synonyms(markdown: str) -> set[str]:
    column = "Не используем"  # noqa: RUF001 — exact Cyrillic glossary heading
    rows = first_table(markdown, "Слова, которые не используются", {column})
    names = {name for row in rows for name in code_names(row[column])}
    if not names:
        raise ValueError("Glossary has no forbidden synonyms")
    return names


def language_violations(file: Path, tree: ast.Module, banned: set[str]) -> list[str]:
    domain = file.parts[1] == "domain"
    synonyms = {word: name_parts(word) for word in sorted(banned) if word != "User" or domain}
    aliases = [
        (node.lineno, node.asname, False)
        for node in ast.walk(tree)
        if isinstance(node, ast.alias) and node.asname is not None
    ]
    violations = []
    for lineno, name, is_class in definitions(tree) + aliases:
        location = f"src/rental_app/{file.as_posix()}:{lineno}"
        parts = name_parts(name)
        for synonym, words in synonyms.items():
            if any(parts[i : i + len(words)] == words for i in range(len(parts))):
                violations.append(
                    f"{location}: forbidden identifier {name} (glossary synonym {synonym})"
                )
        if domain and is_class and parts and parts[-1] in CLASS_SUFFIXES:
            violations.append(
                f"{location}: forbidden domain class {name} (generic class suffix {parts[-1]})"
            )
    return violations


def test_language_defines_implemented_terms(business_sources: dict[Path, ast.Module]) -> None:
    assert_no_violations(
        missing_definitions(GLOSSARY.read_text(encoding="utf-8"), list(business_sources.values()))
    )


def test_language_uses_canonical_identifiers(business_sources: dict[Path, ast.Module]) -> None:
    banned = forbidden_synonyms(GLOSSARY.read_text(encoding="utf-8"))
    assert_no_violations(
        [
            error
            for file, tree in business_sources.items()
            for error in language_violations(file, tree, banned)
        ]
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("import fastapi", ["fastapi"], id="absolute"),
        pytest.param("from fastapi import APIRouter", ["fastapi.APIRouter"], id="from"),
        pytest.param("import decimal, asyncpg as pg", ["asyncpg"], id="multiple-and-alias"),
        pytest.param(
            "from ..adapters import in_memory",
            ["rental_app.bookings.adapters.in_memory"],
            id="relative",
        ),
        pytest.param("from .. import adapters", ["rental_app.bookings.adapters"], id="parent"),
        pytest.param(
            "from rental_app.bookings import adapters as store; import httpx",
            ["httpx", "rental_app.bookings.adapters"],
            id="all-violations",
        ),
        pytest.param("def f():\n    import redis", ["redis"], id="inside-function"),
        pytest.param("import smtplib", ["smtplib"], id="stdlib-smtp-client"),
        pytest.param(
            "from typing import TYPE_CHECKING\n"
            "if TYPE_CHECKING:\n    from ..ports import BookingStore",
            ["rental_app.bookings.ports.BookingStore"],
            id="type-checking",
        ),
        pytest.param("from ... import config", ["rental_app.config"], id="application-root"),
        pytest.param(
            "from rental_app.catalog.domain import Listing",
            ["rental_app.catalog.domain.Listing"],
            id="cross-module",
        ),
        pytest.param(
            "import datetime, decimal\nfrom . import values\n# import fastapi", [], id="allowed"
        ),
    ],
)
def test_boundaries_resolves_imports(source: str, expected: list[str]) -> None:
    file = Path("bookings/domain/__init__.py")

    violations = boundary_violations(file, ast.parse(source))

    assert sorted(error.split(" -> ")[1].split(":")[0] for error in violations) == sorted(expected)


@pytest.mark.parametrize(
    ("file", "source", "reject"),
    [
        ("api/dependencies.py", "from ..adapters import in_memory", False),
        ("api/bookings.py", "from ..adapters import in_memory", True),
        ("services/service.py", "from .. import api", True),
        ("ports/__init__.py", "import sqlalchemy", True),
        ("adapters/notifications.py", "import structlog", False),
        ("adapters/in_memory.py", "import structlog", True),
        ("adapters/postgres_booking_store.py", "import asyncpg", False),
        ("adapters/in_memory.py", "import asyncpg", True),
        ("ports/__init__.py", "import asyncpg", True),
    ],
)
def test_boundaries_respects_composition_and_layer_scope(
    file: str, source: str, reject: bool
) -> None:
    assert bool(boundary_violations(Path("bookings") / file, ast.parse(source))) is reject


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("class Reservation: pass", "Reservation"),
        ("class BookingManager: pass", "BookingManager"),
        ("def book(renter_id): pass", "renter_id"),
        ("owner_id = None", "owner_id"),
        ("class DigitalSignatureRecord: pass", "DigitalSignatureRecord"),
        ("class User: pass", "User"),
    ],
)
def test_language_rejects_noncanonical_names(source: str, expected: str) -> None:
    banned = forbidden_synonyms(GLOSSARY.read_text(encoding="utf-8"))

    violations = language_violations(Path("bookings/domain/models.py"), ast.parse(source), banned)

    assert len(violations) == 1
    assert f" {expected} (" in violations[0]


def test_language_ignores_non_definition_text_and_external_attributes() -> None:
    source = '"""Reservation"""\n# BookingManager\ntext = "renter_id"\nurl.host\nreorder = 1'
    banned = forbidden_synonyms(GLOSSARY.read_text(encoding="utf-8"))

    assert not language_violations(Path("bookings/domain/models.py"), ast.parse(source), banned)
    demo = ast.parse("class DemoUsers: pass\nclass DemoUserReader: pass")
    assert not language_violations(Path("bookings/adapters/demo_catalog.py"), demo, banned)


@pytest.mark.parametrize(
    ("source", "missing"),
    [
        ("class Booking: pass\ndef book(tenant_id): pass", []),
        (
            "# Booking\nBookingName = 'Booking'\nfrom another import Booking",
            ["Booking", "tenant_id"],
        ),
    ],
)
def test_language_requires_only_definitions_marked_in_multi_name_row(
    source: str, missing: list[str]
) -> None:
    glossary = """
## Термины

| Имя в коде | Этап | Реализовано |
| --- | --- | --- |
| `Booking`, `tenant_id`, `RentalUnit` | ЛР 3Б/4 | `Booking`, `tenant_id` |
| `Payment` | ЛР 4 | — |
"""

    violations = missing_definitions(glossary, [ast.parse(source)])

    assert sorted(error.split("definition ")[1].split()[0] for error in violations) == sorted(
        missing
    )
