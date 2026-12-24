import logging
from datetime import datetime

import pytest
from pydantic import TypeAdapter

from poptimizer.adapters import mongo
from poptimizer.clients import migration
from poptimizer.evolve.models import evolve
from poptimizer.fsm import tx


@pytest.mark.parametrize(
    ("last_version", "migrated"),
    [
        ("4.6.0", True),
        ("5.0.0", False),
    ],
)
async def test_the_portfolio_exclusions_move_to_settings_once(
    test_db: mongo.MongoDatabase,
    last_version: str,
    migrated: bool,  # noqa: FBT001
) -> None:
    await test_db["Portfolio"].insert_one({"_id": "Portfolio", "ver": 0, "exclude": ["GAZP", "SBER"]})
    store = mongo.Store(test_db)

    async with tx.Tx(logging.getLogger("test"), store, tx.Dispatcher()) as ctx:
        await migration.Client().migrate(ctx, last_version)

    settings = await test_db["Settings"].find_one({"_id": "Settings"})

    if not migrated:
        assert settings is None

        return

    assert settings is not None
    exclude = TypeAdapter(list[str]).validate_python(settings["exclude"])
    assert sorted(exclude) == ["GAZP", "SBER"]

    port = await test_db["Portfolio"].find_one({"_id": "Portfolio"})
    assert port is not None
    assert "exclude" not in port


@pytest.mark.parametrize(
    ("last_version", "migrated"),
    [
        ("5.0.0", True),
        ("5.1.0", False),
    ],
)
async def test_legacy_fractional_test_days_are_truncated_once(
    test_db: mongo.MongoDatabase,
    last_version: str,
    migrated: bool,  # noqa: FBT001
) -> None:
    day = datetime(2026, 12, 23)
    await test_db["Evolution"].insert_one(
        {
            "_id": "Evolution",
            "ver": 0,
            "day": day,
            "test_days": 128.105,
            "test_days_delta": -0.5,
        },
    )
    store = mongo.Store(test_db)

    async with tx.Tx(logging.getLogger("test"), store, tx.Dispatcher()) as ctx:
        await migration.Client().migrate(ctx, last_version)

    doc = await test_db["Evolution"].find_one({"_id": "Evolution"})
    assert doc is not None

    if not migrated:
        assert doc["test_days"] == 128.105
        assert doc["ver"] == 0

        return

    assert doc["test_days"] == 128
    assert doc["ver"] == 1
    assert doc["day"] == day
    assert doc["test_days_delta"] == pytest.approx(-0.5)

    async with tx.Tx(logging.getLogger("test"), store, tx.Dispatcher()) as ctx:
        evolution = await ctx.get(evolve.Evolution)

    assert evolution.test_days == 128
