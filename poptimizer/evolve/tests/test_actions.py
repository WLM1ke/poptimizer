from datetime import date
from typing import cast

from poptimizer.core import consts, domain, fsm
from poptimizer.data import events as data_events
from poptimizer.evolve import actions, events
from poptimizer.evolve.models import evolve
from poptimizer.portfolio.models import portfolio


class _FakeCtx:
    def __init__(self, evolution: evolve.Evolution, port: portfolio.Portfolio) -> None:
        self.evolution = evolution
        self.port = port
        self.sent: list[fsm.Event] = []
        self.infos: list[str] = []

    def info(self, msg: str, *args: object) -> None:
        if args:
            self.infos.append(msg % args)
        else:
            self.infos.append(msg)

    def warning(self, msg: str, *args: object) -> None:
        if args:
            self.infos.append(msg % args)
        else:
            self.infos.append(msg)

    async def get_for_update(self, t_entity: type[object], _uid: object = None) -> object:
        assert t_entity is evolve.Evolution
        return self.evolution

    async def get(self, t_entity: type[object], _uid: object = None) -> object:
        assert t_entity is portfolio.Portfolio
        return self.port

    async def count_models(self) -> int:
        return 1

    def send(self, event: fsm.Event) -> None:
        self.sent.append(event)


def _ctx(ctx: _FakeCtx) -> fsm.Ctx:
    return cast("fsm.Ctx", ctx)  # pyright: ignore[reportInvalidCast]


def _portfolio(day: date) -> portfolio.Portfolio:
    return portfolio.Portfolio(uid=domain.UID("Portfolio"), day=day)


async def test_init_evolution_applies_delta_on_new_day() -> None:
    evolution = evolve.Evolution(
        uid=evolve.random_model_uid(),
        day=date(2026, 12, 23),
        test_days=360,
        test_days_delta=1.5,
        minimal_returns_days=1000,
    )
    ctx = _FakeCtx(evolution, _portfolio(date(2026, 12, 24)))

    await actions.InitEvolutionAction()(_ctx(ctx), data_events.DataUpdated(day=date(2026, 12, 24)))

    assert evolution.day == date(2026, 12, 24)
    assert evolution.test_days == 361
    assert evolution.test_days_delta == 0
    assert evolution.minimal_returns_days == 999
    assert ctx.sent == [events.BaseModelNotEvaluated()]
    assert not ctx.infos


async def test_init_evolution_same_day_keeps_delta() -> None:
    evolution = evolve.Evolution(
        uid=evolve.random_model_uid(),
        day=date(2026, 12, 24),
        test_days=360,
        test_days_delta=1.5,
        minimal_returns_days=1000,
    )
    ctx = _FakeCtx(evolution, _portfolio(date(2026, 12, 24)))

    await actions.InitEvolutionAction()(_ctx(ctx), data_events.DataUpdated(day=date(2026, 12, 24)))

    assert evolution.test_days == 360
    assert evolution.test_days_delta == 1.5
    assert evolution.minimal_returns_days == 1000
    assert ctx.sent == [events.BaseModelNotEvaluated()]
    assert not ctx.infos


async def test_init_evolution_new_day_without_change_keeps_test_days() -> None:
    evolution = evolve.Evolution(
        uid=evolve.random_model_uid(),
        day=date(2026, 12, 23),
        test_days=consts.INITIAL_TEST_DAYS,
    )
    ctx = _FakeCtx(evolution, _portfolio(date(2026, 12, 24)))

    await actions.InitEvolutionAction()(_ctx(ctx), data_events.DataUpdated(day=date(2026, 12, 24)))

    assert evolution.test_days == consts.INITIAL_TEST_DAYS
    assert evolution.test_days_delta == 0
    assert not ctx.infos
