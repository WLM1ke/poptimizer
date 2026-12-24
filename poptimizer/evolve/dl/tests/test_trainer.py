from collections.abc import Mapping, Sequence
from datetime import date
from typing import cast

import pytest
from pydantic import ValidationError

from poptimizer.core import consts, domain, errors, fsm
from poptimizer.evolve.dl import builder, datasets, trainer, training, worker
from poptimizer.evolve.models import evolve, genotype


def _check_keys(phenotype: Mapping[str, object], cfg: Mapping[str, object]) -> None:
    for k, v in phenotype.items():
        assert k in cfg

        if isinstance(v, dict):
            _check_keys(cast("Mapping[str, object]", v), cast("Mapping[str, object]", cfg[k]))


def test_cfg_match_phenotype() -> None:
    phenotype = genotype.Genotype().phenotype
    cfg = worker.Cfg.model_validate(phenotype).model_dump()
    _check_keys(phenotype, cfg)


class _FakeRunner:
    def __init__(self, script: Sequence[training.TrainingResult | Exception]) -> None:
        self._script = list(script)

    async def __call__(
        self,
        job: training.TrainingJob,  # noqa: ARG002
        data: training.TrainingData,  # noqa: ARG002
    ) -> training.TrainingResult:
        item = self._script.pop(0)
        if isinstance(item, Exception):
            raise item

        return item


class _FakeBuilder(builder.Builder):
    def __init__(self) -> None:
        super().__init__()
        self.built: list[tuple[domain.Day, domain.Tickers, datasets.Days, builder.Batch]] = []

    async def build(
        self,
        ctx: fsm.Ctx,  # noqa: ARG002
        day: domain.Day,
        tickers: domain.Tickers,
        days: datasets.Days,
        batch: builder.Batch,
    ) -> tuple[list[datasets.TickerData], list[int], list[int]]:
        self.built.append((day, tickers, days, batch))

        return [], [1], [1]


class _FakeCtx:
    def __init__(self) -> None:
        self.infos: list[tuple[str, tuple[object, ...]]] = []
        self.warnings: list[str] = []
        self.deleted: list[object] = []

    def info(self, msg: str, *args: object) -> None:
        self.infos.append((msg, args))

    def warning(self, msg: str, *args: object) -> None:
        self.warnings.append(msg % args)

    async def count_models(self) -> int:
        return 1

    async def delete(self, entity: object) -> None:
        self.deleted.append(entity)


def _ctx(fake: _FakeCtx) -> fsm.Ctx:
    return cast("fsm.Ctx", fake)  # pyright: ignore[reportInvalidCast]


def _result() -> training.TrainingResult:
    return training.TrainingResult(
        forecast=training.Forecast(mean=[[1.0]], cov=[[2.0]]),
        duration=5.0,
        test=evolve.TestResults(llh=[1.0, 3.0], alfa=0.1, ret=0.2),
    )


async def test_success_applies_result() -> None:
    result = _result()
    fake_builder = _FakeBuilder()
    step = trainer.Trainer(_FakeRunner([result]), fake_builder)
    ctx = _FakeCtx()
    model = evolve.Model(uid=evolve.random_model_uid())
    evolution = evolve.Evolution(uid=evolve.random_model_uid(), test_days_delta=-10)

    test = await step.update_model_metrics(_ctx(ctx), evolution, model)

    assert test == result.test
    assert model.mean == [[1.0]]
    assert model.cov == [[2.0]]
    assert model.alfa == 0.1
    assert model.llh == 2.0
    assert model.duration == 5.0
    assert evolution.step == 2
    assert model.day == evolution.day
    assert evolution.test_days == consts.INITIAL_TEST_DAYS
    assert evolution.test_days_delta == -10
    assert [days.test for _, _, days, _ in fake_builder.built] == [consts.INITIAL_TEST_DAYS]
    assert not ctx.deleted
    assert not ctx.warnings


async def test_short_history_adjusts_and_retries() -> None:
    result = _result()
    fake_builder = _FakeBuilder()
    step = trainer.Trainer(
        _FakeRunner([errors.TooShortHistoryError(domain.Ticker("TEST"), 1000), result]),
        fake_builder,
    )
    ctx = _FakeCtx()
    model = evolve.Model(uid=evolve.random_model_uid(), mean=[[0.0]], cov=[[0.0]])
    evolution = evolve.Evolution(uid=evolve.random_model_uid(), test_days=5)

    test = await step.update_model_metrics(_ctx(ctx), evolution, model)

    assert test == result.test
    assert model.mean == [[1.0]]
    assert evolution.minimal_returns_days == 1000
    assert evolution.test_days == 4
    assert evolution.test_days_delta == 0
    assert [days.test for _, _, days, _ in fake_builder.built] == [5, 4]
    assert ctx.warnings == [
        "Minimal return days increased - 1000",
        "Test days reset - 4",
    ]
    assert not ctx.deleted


async def test_short_history_retry_persists_smaller_test_days_for_next_model() -> None:
    result = _result()
    fake_builder = _FakeBuilder()
    step = trainer.Trainer(
        _FakeRunner(
            [
                errors.TooShortHistoryError(domain.Ticker("TEST"), 1000),
                result,
                errors.TooShortHistoryError(domain.Ticker("TEST"), 1000),
                result,
            ],
        ),
        fake_builder,
    )
    ctx = _FakeCtx()
    evolution = evolve.Evolution(uid=evolve.random_model_uid(), test_days=5)

    first = evolve.Model(uid=evolve.random_model_uid(), mean=[[0.0]], cov=[[0.0]])
    second = evolve.Model(uid=evolve.random_model_uid(), mean=[[0.0]], cov=[[0.0]])

    await step.update_model_metrics(_ctx(ctx), evolution, first)
    await step.update_model_metrics(_ctx(ctx), evolution, second)

    assert evolution.test_days == 3
    assert evolution.test_days_delta == 0
    assert [days.test for _, _, days, _ in fake_builder.built] == [5, 4, 4, 3]
    assert ctx.warnings == [
        "Minimal return days increased - 1000",
        "Test days reset - 4",
        "Test days reset - 3",
    ]


async def test_short_history_at_minimal_test_days_deletes_model() -> None:
    fake_builder = _FakeBuilder()
    step = trainer.Trainer(
        _FakeRunner([errors.TooShortHistoryError(domain.Ticker("TEST"), 1000)]),
        fake_builder,
    )
    ctx = _FakeCtx()
    model = evolve.Model(uid=evolve.random_model_uid(), mean=[[0.0]], cov=[[0.0]])
    evolution = evolve.Evolution(uid=evolve.random_model_uid(), test_days=evolve.MINIMAL_TEST_DAYS)

    assert await step.update_model_metrics(_ctx(ctx), evolution, model) is None

    assert ctx.deleted == [model]
    assert evolution.test_days == evolve.MINIMAL_TEST_DAYS
    assert evolution.test_days_delta == 0
    assert evolution.minimal_returns_days == 1000
    assert [days.test for _, _, days, _ in fake_builder.built] == [evolve.MINIMAL_TEST_DAYS]


async def test_short_history_exhausts_test_days_and_deletes_model() -> None:
    fake_builder = _FakeBuilder()
    short_history = errors.TooShortHistoryError(domain.Ticker("TEST"), 1000)
    step = trainer.Trainer(
        _FakeRunner([short_history, short_history, short_history]),
        fake_builder,
    )
    ctx = _FakeCtx()
    model = evolve.Model(uid=evolve.random_model_uid(), mean=[[0.0]], cov=[[0.0]])
    evolution = evolve.Evolution(uid=evolve.random_model_uid(), test_days=4)

    assert await step.update_model_metrics(_ctx(ctx), evolution, model) is None

    assert ctx.deleted == [model]
    assert evolution.test_days == evolve.MINIMAL_TEST_DAYS
    assert evolution.test_days_delta == 0
    assert evolution.minimal_returns_days == 1000
    assert [days.test for _, _, days, _ in fake_builder.built] == [4, 3, 2]
    assert ctx.warnings == [
        "Minimal return days increased - 1000",
        "Test days reset - 3",
        "Test days reset - 2",
    ]


async def test_new_model_short_history_is_deleted_without_touching_delta() -> None:
    fake_builder = _FakeBuilder()
    step = trainer.Trainer(
        _FakeRunner([errors.TooShortHistoryError(domain.Ticker("TEST"), 1000)]),
        fake_builder,
    )
    ctx = _FakeCtx()
    model = evolve.Model(uid=evolve.random_model_uid())
    evolution = evolve.Evolution(uid=evolve.random_model_uid(), test_days=5)
    initial_minimal_returns_days = evolution.minimal_returns_days

    assert await step.update_model_metrics(_ctx(ctx), evolution, model) is None

    assert ctx.deleted == [model]
    assert evolution.test_days == 5
    assert evolution.test_days_delta == 0
    assert evolution.minimal_returns_days == initial_minimal_returns_days
    assert [days.test for _, _, days, _ in fake_builder.built] == [5]


async def test_other_error_deletes_model() -> None:
    step = trainer.Trainer(_FakeRunner([errors.UseCasesError("boom")]), _FakeBuilder())
    ctx = _FakeCtx()
    model = evolve.Model(uid=evolve.random_model_uid())
    evolution = evolve.Evolution(uid=evolve.random_model_uid())

    assert await step.update_model_metrics(_ctx(ctx), evolution, model) is None

    assert ctx.deleted == [model]


async def test_failed_evaluation_advances_step_and_day() -> None:
    step = trainer.Trainer(_FakeRunner([errors.UseCasesError("boom")]), _FakeBuilder())
    ctx = _FakeCtx()
    model = evolve.Model(uid=evolve.random_model_uid())
    day = date(2020, 2, 2)
    evolution = evolve.Evolution(uid=evolve.random_model_uid(), day=day, tickers=(domain.Ticker("TEST"),))

    assert await step.update_model_metrics(_ctx(ctx), evolution, model) is None

    assert evolution.step == 2
    assert model.day == day


async def test_invalid_batch_config_fails_validation() -> None:
    genes = genotype.Genotype().genes
    genes["batch"] = 1.0
    model = evolve.Model(uid=evolve.random_model_uid(), genes=genes)
    step = trainer.Trainer(_FakeRunner([]), _FakeBuilder())

    with pytest.raises(ValidationError):
        await step.update_model_metrics(_ctx(_FakeCtx()), evolve.Evolution(uid=evolve.random_model_uid()), model)
