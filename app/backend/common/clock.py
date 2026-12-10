"""Saat soyutlaması: canlıda SystemClock, backtest ve testlerde SimClock kullanılır."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    """UTC sistem saati."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class SimClock:
    """Backtest ve birim testleri için deterministik simülasyon saati."""

    def __init__(self, initial: datetime | None = None) -> None:
        if initial is None:
            self._now = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)
        elif initial.tzinfo is None:
            self._now = initial.replace(tzinfo=timezone.utc)
        else:
            self._now = initial.astimezone(timezone.utc)

    def now(self) -> datetime:
        return self._now

    def set(self, dt: datetime) -> None:
        if dt.tzinfo is None:
            self._now = dt.replace(tzinfo=timezone.utc)
        else:
            self._now = dt.astimezone(timezone.utc)
