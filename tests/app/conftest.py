"""İzole pytest ortamı: testler asla canlı SQLite veritabanına dokunmaz."""

from __future__ import annotations

import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

# Import öncesi izole geçici DB ayarla
_TMP_DIR = Path(tempfile.mkdtemp(prefix="smc_studio_test_"))
os.environ["SMC_SQLITE_PATH"] = str(_TMP_DIR / "test_default.db")

from app.backend.common.clock import SimClock
from app.backend.storage.db import DatabaseManager


@pytest.fixture()
def sim_clock() -> SimClock:
    # Pazartesi 12:00 UTC — tüm piyasalar açık, rollover yok
    return SimClock(datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc))


@pytest.fixture()
def temp_db(tmp_path: Path, sim_clock: SimClock) -> DatabaseManager:
    return DatabaseManager(db_path=tmp_path / "test.db", clock=sim_clock)
