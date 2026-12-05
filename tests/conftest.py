"""pytest 公共夹具：独立临时 SQLite，避免污染正式数据。"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.config import settings


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = str(tmp_path / "test-approvals.sqlite3")
    monkeypatch.setattr(settings, "db_path", db_path)
    from fastapi.testclient import TestClient  # noqa: PLC0415

    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture()
def fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures"


@pytest.fixture()
def upload_pair(fixtures_dir):
    def _load(round_name: str):
        return {
            "osd_dump": (fixtures_dir / f"{round_name}.osd.json").read_bytes(),
            "pg_dump": (fixtures_dir / f"{round_name}.pg.json").read_bytes(),
        }

    return _load
