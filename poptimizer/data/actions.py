import asyncio
from typing import Protocol

from poptimizer.core import consts, fsm
from poptimizer.data import events
from poptimizer.data.cpi import cpi
from poptimizer.data.div import processed, raw, status
from poptimizer.data.features import day as day_features
from poptimizer.data.features import indexes as indexes_features
from poptimizer.data.features import quotes as quotes_features
from poptimizer.data.features import securities as securities_features
from poptimizer.data.moex import index, quotes, securities
from poptimizer.day.probe import last_finished_day
from poptimizer.day.state import DataState
from poptimizer.portfolio.events import PortfolioRevalued


class MigrationClient(Protocol):
    async def migrate(self, ctx: fsm.Ctx, last_version: str) -> None: ...
    async def ensure_dividends(self, ctx: fsm.Ctx) -> None: ...


class CheckDataStatusAction:
    def __init__(self, migration_client: MigrationClient) -> None:
        self._migration_client = migration_client

    async def __call__(self, ctx: fsm.Ctx) -> None:
        await self._migration_client.ensure_dividends(ctx)

        state = await ctx.get(DataState)

        event = events.DataUpdated(day=state.data_day)

        if state.outdated or state.ready_day != last_finished_day():
            event = events.QuotesUpdateRequired()

        if state.app_version != consts.__version__:
            event = events.VersionChanged()

        ctx.send(event)


class MigrateAction:
    def __init__(self, migration_client: MigrationClient) -> None:
        self._migration_client = migration_client

    async def __call__(self, ctx: fsm.Ctx) -> None:
        state = await ctx.get_for_update(DataState)
        await self._migration_client.migrate(ctx, state.app_version)
        state.app_version = consts.__version__
        state.outdated = True
        ctx.send(events.QuotesUpdateRequired())


class DataClient(
    index.Client,
    securities.Client,
    quotes.Client,
    status.Client,
    cpi.Client,
    raw.Client,
    Protocol,
): ...


class UpdateQuotesAction:
    def __init__(self, data_client: DataClient) -> None:
        self._data_client = data_client

    async def __call__(self, ctx: fsm.Ctx) -> None:
        last_day = last_finished_day()

        async with asyncio.TaskGroup() as tg:
            state_task = tg.create_task(ctx.get_for_update(DataState))
            tg.create_task(index.update(ctx, self._data_client, last_day, warn=ctx))
            tg.create_task(cpi.update(ctx, self._data_client, warn=ctx))
            sec_task = tg.create_task(securities.update(ctx, self._data_client))
            tg.create_task(processed.update(ctx, sec_task))
            trading_days = await quotes.update(ctx, self._data_client, last_day, sec_task)

        state = await state_task
        state.ready_day = last_day

        data_day = trading_days[-1]
        if data_day > state.data_day:
            state.data_day = data_day
            state.outdated = True

        event = events.DataUpdated(day=state.data_day)
        if state.outdated:
            event = events.QuotesUpdated(trading_days=trading_days)

        ctx.send(event)


class UpdateFeaturesAction:
    def __init__(self, data_client: DataClient) -> None:
        self._data_client = data_client

    async def __call__(self, ctx: fsm.Ctx, event: PortfolioRevalued) -> None:
        async with asyncio.TaskGroup() as tg:
            state_task = tg.create_task(ctx.get_for_update(DataState))
            status_task = tg.create_task(status.update(ctx, self._data_client))
            tg.create_task(raw.update(ctx, self._data_client, status_task))
            await quotes_features.update(ctx, event.trading_days)
            tg.create_task(indexes_features.update(ctx, event.trading_days))
            tg.create_task(securities_features.update(ctx))
            tg.create_task(day_features.update(ctx, event.trading_days))

        state = await state_task
        state.outdated = False
        ctx.send(events.DataUpdated(day=state.data_day))


class CheckDayAction:
    async def __call__(self, ctx: fsm.Ctx) -> None:
        state = await ctx.get(DataState)

        event = events.DayNotChanged()

        if state.ready_day != last_finished_day():
            event = events.QuotesUpdateRequired()

        ctx.send(event)
