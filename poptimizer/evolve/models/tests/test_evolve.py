from datetime import date
from typing import cast

import pytest

from poptimizer.core import consts, domain, fsm
from poptimizer.evolve.dl import datasets
from poptimizer.evolve.models import evolve
from poptimizer.portfolio.models import portfolio


class _FakeCtx:
    def __init__(self) -> None:
        self.infos: list[str] = []

    def info(self, msg: str, *args: object) -> None:
        self.infos.append(msg % args if args else msg)


def _ctx(ctx: _FakeCtx) -> fsm.Ctx:
    return cast("fsm.Ctx", ctx)  # pyright: ignore[reportInvalidCast]


def _evolution(  # noqa: PLR0913
    *,
    day: date = consts.START_DAY,
    test_days: int = consts.INITIAL_TEST_DAYS,
    test_days_delta: float = 0,
    minimal_returns_days: int | None = None,
    alfa: float = 0,
    llh: list[float] | None = None,
    radius: float = 1,
    cnt: int = 1,
) -> evolve.Evolution:
    evolution = evolve.Evolution(
        uid=evolve.random_model_uid(),
        day=day,
        test_days=test_days,
        test_days_delta=test_days_delta,
        alfa=alfa,
        llh=llh or [],
        radius=radius,
        cnt=cnt,
    )
    if minimal_returns_days is not None:
        evolution.minimal_returns_days = minimal_returns_days

    return evolution


def _portfolio(day: date) -> portfolio.Portfolio:
    return portfolio.Portfolio(uid=domain.UID("Portfolio"), day=day)


def test_initial_test_period_is_month() -> None:
    evolution = _evolution()

    assert evolution.test_days == consts.INITIAL_TEST_DAYS
    assert evolution.test_days == consts.MONTH_IN_TRADING_DAYS
    assert evolution.test_days == 30
    assert evolution.test_days_delta == 0
    assert (
        evolution.minimal_returns_days
        == datasets.Days(
            history=consts.INITIAL_HISTORY_DAYS_END,
            forecast=consts.INITIAL_FORECAST_DAYS,
            test=consts.INITIAL_TEST_DAYS,
        ).minimal_returns_days
    )


def test_legacy_fractional_test_days_are_truncated() -> None:
    evolution = evolve.Evolution.model_validate({"uid": evolve.random_model_uid(), "test_days": 128.105})

    assert evolution.test_days == 128
    assert evolution.test_days_delta == 0


def test_model_accepted_overshoot_accumulates_delta() -> None:
    evolution = _evolution(test_days=5, radius=1, cnt=1)

    evolution.model_accepted()

    assert evolution.test_days == 5
    assert evolution.radius == 1
    assert evolution.test_days_delta == pytest.approx((1 - 0.234) / 0.234)


def test_model_accepted_without_radius_overshoot_keeps_delta() -> None:
    evolution = _evolution(test_days=5, radius=1.05, cnt=100)

    evolution.model_accepted()

    assert evolution.test_days == 5
    assert evolution.radius == pytest.approx(1.05 - (1 - 0.234) / 0.234 / 100)
    assert evolution.test_days_delta == 0


def test_model_rejected_keeps_test_days_and_delta() -> None:
    evolution = _evolution(test_days=5, radius=1.5, cnt=10)

    evolution.model_rejected()

    assert evolution.test_days == 5
    assert evolution.test_days_delta == 0
    assert evolution.radius == pytest.approx(1.6)


async def test_low_return_rejection_accumulates_positive_delta() -> None:
    evolution = _evolution(test_days=5, alfa=0.05, llh=[1.0, 2.0])
    model = evolve.Model(uid=evolve.random_model_uid())
    results = evolve.TestResults(llh=[1.0, 2.0], alfa=-0.01, ret=0.02)

    accepted = await evolve.is_accepted(_ctx(_FakeCtx()), evolution, model, results)

    assert not accepted
    assert evolution.test_days == 5
    assert evolution.test_days_delta == 1


async def test_llh_rejection_subtracts_delta_and_keeps_test_days() -> None:
    evolution = _evolution(test_days=5, alfa=0.05, llh=[2.0, 2.5, 2.2])
    model = evolve.Model(uid=evolve.random_model_uid())
    results = evolve.TestResults(llh=[1.0, 1.1, 1.2], alfa=0.1, ret=0.2)

    accepted = await evolve.is_accepted(_ctx(_FakeCtx()), evolution, model, results)

    assert not accepted
    assert evolution.test_days == 5
    assert evolution.test_days_delta == -consts.P_VALUE / (1 - consts.P_VALUE)


async def test_acceptance_subtracts_delta_and_keeps_test_days() -> None:
    evolution = _evolution(test_days=5, alfa=0.05, llh=[1.0, 2.0, 1.5])
    model = evolve.Model(uid=evolve.random_model_uid())
    results = evolve.TestResults(llh=[2.0, 2.8, 2.7], alfa=0.1, ret=0.2)

    accepted = await evolve.is_accepted(_ctx(_FakeCtx()), evolution, model, results)

    assert accepted
    assert evolution.test_days == 5
    assert evolution.test_days_delta == -consts.P_VALUE / (1 - consts.P_VALUE)


async def test_low_return_with_alfa_not_below_base_subtracts_delta() -> None:
    evolution = _evolution(test_days=5, alfa=0.05, llh=[1.0, 2.0, 1.5])
    model = evolve.Model(uid=evolve.random_model_uid())
    results = evolve.TestResults(llh=[2.0, 2.8, 2.7], alfa=0.06, ret=-0.01)

    accepted = await evolve.is_accepted(_ctx(_FakeCtx()), evolution, model, results)

    assert accepted
    assert evolution.test_days == 5
    assert evolution.test_days_delta == -consts.P_VALUE / (1 - consts.P_VALUE)


def test_day_end_applies_positive_delta_and_resets_it() -> None:
    evolution = _evolution(
        day=date(2026, 12, 23),
        test_days=consts.INITIAL_TEST_DAYS,
        test_days_delta=2.7,
        minimal_returns_days=1000,
    )

    evolution.init_day(_portfolio(date(2026, 12, 24)))

    assert evolution.test_days == consts.INITIAL_TEST_DAYS + 1
    assert evolution.test_days_delta == 0
    assert evolution.day == date(2026, 12, 24)
    assert evolution.minimal_returns_days == 999


def test_day_end_applies_negative_delta_and_resets_it() -> None:
    evolution = _evolution(test_days=consts.INITIAL_TEST_DAYS, test_days_delta=-0.3)

    evolution.init_day(_portfolio(date(2026, 12, 24)))

    assert evolution.test_days == consts.INITIAL_TEST_DAYS - 1
    assert evolution.test_days_delta == 0


def test_day_end_with_zero_delta_keeps_test_days() -> None:
    evolution = _evolution(test_days=consts.INITIAL_TEST_DAYS)

    evolution.init_day(_portfolio(date(2026, 12, 24)))

    assert evolution.test_days == consts.INITIAL_TEST_DAYS
    assert evolution.test_days_delta == 0


def test_day_end_treats_cancelled_delta_as_zero() -> None:
    evolution = _evolution(test_days=consts.INITIAL_TEST_DAYS)
    evolution.test_days_delta -= consts.P_VALUE / (1 - consts.P_VALUE)
    evolution.test_days_delta += 1
    for _ in range(18):
        evolution.test_days_delta -= consts.P_VALUE / (1 - consts.P_VALUE)

    assert evolution.test_days_delta != 0

    evolution.init_day(_portfolio(date(2026, 12, 24)))

    assert evolution.test_days == consts.INITIAL_TEST_DAYS
    assert evolution.test_days_delta == 0


def test_day_end_does_not_go_below_minimal_test_days() -> None:
    evolution = _evolution(test_days=evolve.MINIMAL_TEST_DAYS, test_days_delta=-5)

    evolution.init_day(_portfolio(date(2026, 12, 24)))

    assert evolution.test_days == evolve.MINIMAL_TEST_DAYS
    assert evolution.test_days_delta == 0


def test_day_end_increases_test_days_from_minimal() -> None:
    evolution = _evolution(test_days=evolve.MINIMAL_TEST_DAYS, test_days_delta=5)

    evolution.init_day(_portfolio(date(2026, 12, 24)))

    assert evolution.test_days == evolve.MINIMAL_TEST_DAYS + 1
    assert evolution.test_days_delta == 0


def test_day_end_moves_test_days_by_one_regardless_of_delta_magnitude() -> None:
    evolution = _evolution(test_days=consts.INITIAL_TEST_DAYS, test_days_delta=100)

    evolution.init_day(_portfolio(date(2026, 12, 24)))

    assert evolution.test_days == consts.INITIAL_TEST_DAYS + 1
    assert evolution.test_days_delta == 0


async def test_selection_delta_does_not_change_test_days_intraday() -> None:
    evolution = _evolution(
        day=date(2026, 12, 23),
        test_days=consts.INITIAL_TEST_DAYS,
        radius=1,
        cnt=1,
        alfa=0.05,
        llh=[1.0, 2.0, 1.5],
    )
    model = evolve.Model(uid=evolve.random_model_uid())

    evolution.model_accepted()
    evolution.model_rejected()
    await evolve.is_accepted(
        _ctx(_FakeCtx()),
        evolution,
        model,
        evolve.TestResults(llh=[1.0, 2.0, 1.5], alfa=-0.01, ret=0.02),
    )
    await evolve.is_accepted(
        _ctx(_FakeCtx()),
        evolution,
        model,
        evolve.TestResults(llh=[2.0, 2.8, 2.7], alfa=0.1, ret=0.2),
    )

    assert evolution.test_days == consts.INITIAL_TEST_DAYS
    assert evolution.test_days_delta > 0

    evolution.init_day(_portfolio(date(2026, 12, 24)))

    assert evolution.test_days == consts.INITIAL_TEST_DAYS + 1
    assert evolution.test_days_delta == 0


def test_test_days_can_decrease_after_negative_day() -> None:
    evolution = _evolution(day=date(2026, 12, 23), test_days=consts.INITIAL_TEST_DAYS)

    for day in (date(2026, 12, 24), date(2026, 12, 25)):
        evolution.test_days_delta -= consts.P_VALUE / (1 - consts.P_VALUE)
        evolution.init_day(_portfolio(day))
        assert evolution.test_days == consts.INITIAL_TEST_DAYS - (day.day - 23)
        assert evolution.test_days_delta == 0
