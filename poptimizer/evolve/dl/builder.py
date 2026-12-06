import asyncio
from collections.abc import Iterable
from typing import cast

from pydantic import BaseModel

from poptimizer.core import consts, domain, errors, fsm
from poptimizer.data.features import features
from poptimizer.evolve.dl import datasets


class NumFeatures(BaseModel):
    open: bool
    close: bool
    high: bool
    low: bool
    dividends: bool
    returns: bool
    turnover: bool
    mcf2trr: bool
    mebctrr: bool
    mecntrr: bool
    mefntrr: bool
    memmtrr: bool
    meogtrr: bool
    mesmtrr: bool
    moex10: bool
    imoex2: bool
    rvi: bool
    rgbitr: bool
    rugbitr1y: bool
    rugbitr3y: bool
    rugbitr5y: bool
    rugbitr10y: bool
    rucbitrl1: bool
    rucbitrl2: bool
    rucbitrl3: bool
    rumbitr1y: bool
    mredc: bool
    rtsusdcur: bool


class EmbFeatures(BaseModel):
    ticker: bool
    ticker_type: bool
    sector: bool


class EmbSeqFeatures(BaseModel):
    week_day: bool
    week: bool
    month_day: bool
    month: bool
    year_day: bool


class Batch(BaseModel):
    size: int
    num_feats: NumFeatures
    emb_feats: EmbFeatures
    emb_seq_feats: EmbSeqFeatures
    use_lag_feat: bool
    history_days: int

    @property
    def num_feat_count(self) -> int:
        return sum(on for _, on in cast("Iterable[tuple[str, bool]]", self.num_feats))


class Builder:
    def __init__(self) -> None:
        self._day = consts.START_DAY
        self._tickers: tuple[domain.Ticker, ...] = ()
        self._cache: list[features.Features] = []
        self._embedding_sizes: dict[features.EmbFeat, int] = {}
        self._embedding_seq_sizes: dict[features.EmbSeqFeat, int] = {}

    async def build(
        self,
        ctx: fsm.Ctx,
        day: domain.Day,
        tickers: tuple[domain.Ticker, ...],
        days: datasets.Days,
        batch: Batch,
    ) -> tuple[list[datasets.TickerData], list[int], list[int]]:
        await self._update_cache(ctx, day, tickers)

        emb_feat_selected = sorted(
            features.EmbFeat(feat) for feat, on in cast("Iterable[tuple[str, bool]]", batch.emb_feats) if on
        )
        emb_seq_feat_selected = sorted(
            features.EmbSeqFeat(feat) for feat, on in cast("Iterable[tuple[str, bool]]", batch.emb_seq_feats) if on
        )
        emb_seq_feat_size = [self._embedding_seq_sizes[feat] for feat in emb_seq_feat_selected]
        if batch.use_lag_feat:
            emb_seq_feat_size.append(days.history)

        return (
            [
                datasets.TickerData(
                    ticker=ticker,
                    days=days,
                    num_feat=feat.numerical,
                    num_feat_selected=sorted(
                        features.NumFeat(feat) for feat, on in cast("Iterable[tuple[str, bool]]", batch.num_feats) if on
                    ),
                    emb_feat=[feat.embedding[selected].value for selected in emb_feat_selected],
                    emb_seq_feat=[feat.embedding_seq[selected].sequence for selected in emb_seq_feat_selected],
                    lag_feat=batch.use_lag_feat,
                )
                for ticker, feat in zip(tickers, self._cache, strict=True)
            ],
            [self._embedding_sizes[feat] for feat in emb_feat_selected],
            emb_seq_feat_size,
        )

    async def _update_cache(
        self,
        ctx: fsm.Ctx,
        day: domain.Day,
        tickers: tuple[domain.Ticker, ...],
    ) -> None:
        if self._day == day and self._tickers == tickers:
            return

        self._day = day
        self._tickers = tickers

        async with asyncio.TaskGroup() as tg:
            tasks = [tg.create_task(ctx.get(features.Features, domain.UID(ticker))) for ticker in tickers]

        self._cache = [await task for task in tasks]

        first_embedding = self._cache[0].embedding
        self._embedding_sizes = {feat: desc.size for feat, desc in first_embedding.items()}
        for n in range(1, len(self._cache)):
            embedding = self._cache[n].embedding
            if {feat: desc.size for feat, desc in embedding.items()} != self._embedding_sizes:
                raise errors.UseCasesError(f"unequal embeddings sizes for {tickers[n]}")

        first_embedding_seq = self._cache[0].embedding_seq
        self._embedding_seq_sizes = {feat: desc.size for feat, desc in first_embedding_seq.items()}
        for n in range(1, len(self._cache)):
            embedding_seq = self._cache[n].embedding_seq
            if {feat: desc.size for feat, desc in embedding_seq.items()} != self._embedding_seq_sizes:
                raise errors.UseCasesError("unequal embeddings seq sizes")
