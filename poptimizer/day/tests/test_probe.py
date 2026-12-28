from datetime import date, datetime
from typing import cast
from zoneinfo import ZoneInfo

import pytest

from poptimizer.core import domain
from poptimizer.day import probe
from poptimizer.day.probe import last_finished_day
from poptimizer.day.state import DataState

_MOEX_TZ = ZoneInfo("Europe/Moscow")


class _Repo:
    def __init__(self, ready_day: domain.Day) -> None:
        self._state = DataState(uid=domain.UID(DataState.__name__), ready_day=ready_day)

    async def get[E: domain.Entity](
        self,
        t_entity: type[E],
        uid: domain.UID | None = None,
        /,
    ) -> E:
        assert t_entity is DataState
        assert uid is None

        return cast("E", self._state)


def test_last_finished_day_before_publication() -> None:
    now = datetime(2026, 11, 23, 0, 30, tzinfo=_MOEX_TZ)

    assert last_finished_day(now) == date(2026, 11, 21)


def test_last_finished_day_after_publication() -> None:
    now = datetime(2026, 11, 23, 2, 0, tzinfo=_MOEX_TZ)

    assert last_finished_day(now) == date(2026, 11, 22)


def _fixed_day(_now: datetime | None = None) -> domain.Day:
    return date(2026, 11, 20)


async def test_calendar_compares_the_ready_day_with_the_last_finished_day(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(probe, "last_finished_day", _fixed_day)

    assert await probe.calendar(_Repo(date(2026, 11, 20))) is False
    assert await probe.calendar(_Repo(date(2026, 11, 19))) is True
