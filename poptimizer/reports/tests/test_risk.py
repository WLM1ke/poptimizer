from datetime import date
from typing import cast

import pandas as pd
import pytest

from poptimizer.core import domain, errors
from poptimizer.data.moex import index
from poptimizer.reports import risk
from poptimizer.reports.funds import funds
from poptimizer.runtime import uow

_INVESTOR: funds.Investor = funds.Investor("I")
_MONTHS = 3


class _FakeRepo:
    def __init__(self, fund: funds.Fund, market: index.Index, rf: index.Index) -> None:
        self._fund = fund
        self._indexes: dict[domain.UID, index.Index] = {
            domain.UID(index.MCF2TRR): market,
            domain.UID(index.RUGBITR1Y): rf,
        }

    async def get(self, t_obj: type[object], uid: domain.UID | None = None) -> object:
        if t_obj is funds.Fund:
            return self._fund

        assert uid is not None

        return self._indexes[uid]


def _repo(fake: _FakeRepo) -> uow.Repo:
    return cast("uow.Repo", fake)  # pyright: ignore[reportInvalidCast]


def _fund() -> funds.Fund:
    return funds.Fund(
        uid=domain.UID("Fund"),
        rows=[
            funds.Row(day=date(2025, 9, 1), value=100.0, inflows={_INVESTOR: 100.0}, shares={_INVESTOR: 1.0}),
            funds.Row(day=date(2025, 10, 1), value=120.0, inflows={_INVESTOR: 12.0}, shares={_INVESTOR: 1.0}),
            funds.Row(day=date(2025, 11, 1), value=130.0, inflows={_INVESTOR: 13.0}, shares={_INVESTOR: 1.0}),
            funds.Row(day=date(2025, 12, 1), value=143.0, inflows={_INVESTOR: 11.0}, shares={_INVESTOR: 1.0}),
        ],
    )


def _market() -> index.Index:
    return index.Index(
        uid=domain.UID(index.MCF2TRR),
        df=[
            index.Row(begin=date(2025, 9, 1), close=100.0),
            index.Row(begin=date(2025, 10, 1), close=110.0),
            index.Row(begin=date(2025, 11, 1), close=121.0),
            index.Row(begin=date(2025, 12, 1), close=133.1),
        ],
    )


def _rf() -> index.Index:
    return index.Index(
        uid=domain.UID(index.RUGBITR1Y),
        df=[
            index.Row(begin=date(2025, 9, 1), close=50.0),
            index.Row(begin=date(2025, 10, 1), close=50.5),
            index.Row(begin=date(2025, 11, 1), close=51.005),
            index.Row(begin=date(2025, 12, 1), close=51.51505),
        ],
    )


async def test_prepare_cum_returns_uses_datetime_index() -> None:
    returns = await risk.prepare_cum_returns(_repo(_FakeRepo(_fund(), _market(), _rf())), _MONTHS)

    assert isinstance(returns.index, pd.DatetimeIndex)
    assert [timestamp.date() for timestamp in returns.index] == [
        date(2025, 9, 1),
        date(2025, 10, 1),
        date(2025, 11, 1),
        date(2025, 12, 1),
    ]
    assert returns[risk.PORTFOLIO].tolist() == pytest.approx([1.0, 1.08, 1.053, 1.0692])
    assert returns[risk.MOEX].tolist() == pytest.approx([1.0, 1.1, 1.21, 1.331])
    assert returns[risk.RF].tolist() == pytest.approx([1.0, 1.01, 1.0201, 1.030301])


async def test_prepare_cum_returns_rejects_too_many_months() -> None:
    repo = _repo(_FakeRepo(_fund(), _market(), _rf()))

    with pytest.raises(errors.DomainError, match="too many months"):
        await risk.prepare_cum_returns(repo, months=4)
