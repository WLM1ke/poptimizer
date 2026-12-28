import zoneinfo
from datetime import datetime, timedelta
from typing import Final, Protocol

from poptimizer.core import domain
from poptimizer.day.state import DataState

_MOEX_TZ: Final = zoneinfo.ZoneInfo(key="Europe/Moscow")

# Торги заканчиваются в 24.00, но данные публикуются 01.00
_END_HOUR: Final = 1
_END_MINUTE: Final = 0


class ProbeRepo(Protocol):
    async def get[E: domain.Entity](self, t_entity: type[E], /) -> E: ...


def last_finished_day(now: datetime | None = None) -> domain.Day:
    if now is None:
        now = datetime.now(_MOEX_TZ)

    end_of_trading = now.replace(
        hour=_END_HOUR,
        minute=_END_MINUTE,
        second=0,
        microsecond=0,
    )

    delta = 2
    if end_of_trading < now:
        delta = 1

    return now.date() - timedelta(days=delta)


async def calendar(repo: ProbeRepo) -> bool:
    state = await repo.get(DataState)

    return last_finished_day() > state.ready_day
