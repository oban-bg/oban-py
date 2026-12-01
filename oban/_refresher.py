from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import telemetry
from ._looper import Loop, Looper

if TYPE_CHECKING:
    from ._leader import Leader
    from ._producer import Producer
    from ._query import Query


def build_refresher(
    config: dict[str, Any],
    *,
    leader: Leader,
    producers: dict[str, Producer],
    query: Query,
) -> Looper:
    """Build the refresher described by an Oban ``refresher`` config.

    The default for the ``refresher.build`` extension.
    """
    return Refresher(leader=leader, producers=producers, query=query, **config)


class Refresher(Looper):
    def __init__(
        self,
        *,
        query: Query,
        leader: Leader,
        producers: dict[str, Producer],
        interval: float = 15.0,
        max_age: float = 60.0,
    ) -> None:
        self._leader = leader
        self._interval = interval
        self._max_age = max_age
        self._producers = producers
        self._query = query

        self._loop = Loop("oban-refresher")

        self._validate(interval=interval, max_age=max_age)

    @staticmethod
    def _validate(*, interval: float, max_age: float) -> None:
        if not isinstance(interval, (int, float)):
            raise TypeError(f"interval must be a number, got {interval}")
        if interval <= 0:
            raise ValueError(f"interval must be positive, got {interval}")

        if not isinstance(max_age, (int, float)):
            raise TypeError(f"max_age must be a number, got {max_age}")
        if max_age <= 0:
            raise ValueError(f"max_age must be positive, got {max_age}")

    async def start(self) -> None:
        self._loop.every(self._interval, self._step)

    async def stop(self) -> None:
        await self._loop.stop()

    async def _step(self) -> None:
        await self._refresh()
        await self._cleanup()

    async def _refresh(self) -> None:
        with telemetry.span("oban.refresher.refresh", {}) as collector:
            producers = list(self._producers.values())

            if producers:
                uuids = [producer._uuid for producer in producers]
                refreshed = await self._query.refresh_producers(uuids)
            else:
                refreshed = []

            missing = [prod for prod in producers if prod._uuid not in refreshed]

            for producer in missing:
                await producer.restore()

            collector.add({"count": len(refreshed), "restored_count": len(missing)})

    async def _cleanup(self) -> None:
        if not self._leader.is_leader:
            return

        with telemetry.span("oban.refresher.cleanup", {}) as collector:
            cleaned_up = await self._query.cleanup_expired_producers(self._max_age)

            collector.add({"count": cleaned_up})
