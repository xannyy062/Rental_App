import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from rental_app.config import Settings, get_settings


@pytest.fixture(autouse=True)
def isolate_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    fields = {name.casefold() for name in Settings.model_fields}
    for name in os.environ:
        if name.casefold() in fields:
            monkeypatch.delenv(name)

    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()
