from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from . import _period, telemetry
from ._extensions import use_ext
from ._looper import Loop, Looper

if TYPE_CHECKING:
    from ._leader import Leader
    from ._query import Query


async def _prune(query: Query, max_age: int, limit: int) -> None:
    with telemetry.span("oban.pruner.prune", {}) as collector:
        pruned = await query.prune_jobs(max_age, limit)

        collector.add({"count": pruned})


def build_pruner(config: dict[str, Any], *, leader: Leader, query: Query) -> Looper:
    """Build the pruner described by an Oban ``pruner`` config.

    The default for the ``pruner.build`` extension.
    """
    return Pruner(leader=leader, query=query, **config)


class Pruner(Looper):
    """Manages periodic deletion of completed, cancelled, and discarded jobs.

    This class is managed internally by Oban and shouldn't be constructed directly.
    Instead, configure pruning via the Oban constructor:

        >>> async with Oban(
        ...     conn=conn,
        ...     queues={"default": 10},
        ...     pruner={"max_age": "1 day", "interval": 60.0, "limit": 20_000}
        ... ) as oban:
        ...     # Pruner runs automatically in the background
    """

    def __init__(
        self,
        *,
        query: Query,
        leader: Leader,
        max_age: int | str | timedelta = 86_400,
        interval: float = 60.0,
        limit: int = 20_000,
    ) -> None:
        try:
            max_age = _period.to_seconds(max_age)
        except ValueError as error:
            raise ValueError(f"max_age is invalid: {error}") from None

        self._leader = leader
        self._max_age = max_age
        self._interval = interval
        self._limit = limit
        self._query = query

        self._loop = Loop("oban-pruner")

        self._validate(max_age=max_age, interval=interval, limit=limit)

    @staticmethod
    def _validate(*, max_age: int, interval: float, limit: int) -> None:
        if max_age <= 0:
            raise ValueError(f"max_age must be positive, got {max_age}")

        if not isinstance(interval, (int, float)):
            raise TypeError(f"interval must be a number, got {interval}")
        if interval <= 0:
            raise ValueError(f"interval must be positive, got {interval}")

        if not isinstance(limit, int):
            raise TypeError(f"limit must be an integer, got {limit}")
        if limit <= 0:
            raise ValueError(f"limit must be positive, got {limit}")

    async def start(self) -> None:
        self._loop.every(self._interval, self._step)

    async def stop(self) -> None:
        await self._loop.stop()

    async def _step(self) -> None:
        if self._leader.is_leader:
            await self._prune()

    async def _prune(self) -> None:
        await use_ext("pruner.prune", _prune, self._query, self._max_age, self._limit)
