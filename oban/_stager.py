from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from . import telemetry
from ._extensions import use_ext
from ._looper import Loop, Looper

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from ._notifier import Notifier
    from ._producer import Producer
    from ._query import Query


def build_stager(
    config: dict[str, Any],
    *,
    notifier: Notifier,
    producers: dict[str, Producer],
    query: Query,
) -> Looper:
    """Build the stager described by an Oban ``stager`` config.

    The default for the ``stager.build`` extension.
    """
    return Stager(notifier=notifier, producers=producers, query=query, **config)


class Stager(Looper):
    """Manages moving jobs to the 'available' state and notifying queues.

    This class is managed internally by Oban and shouldn't be constructed directly.
    Instead, configure staging via the Oban constructor:

        >>> async with Oban(
        ...     conn=conn,
        ...     queues={"default": 10},
        ...     stager={"interval": 1.0, "limit": 20_000}
        ... ) as oban:
        ...     # Stager runs automatically in the background
    """

    def __init__(
        self,
        *,
        query: Query,
        notifier: Notifier,
        producers: dict[str, Producer],
        interval: float = 1.0,
        limit: int = 20_000,
    ) -> None:
        self._query = query
        self._notifier = notifier
        self._producers = producers
        self._interval = interval
        self._limit = limit

        self._listen_token = None
        self._loop = Loop("oban-stager")

        self._validate(interval=interval, limit=limit)

    @staticmethod
    def _validate(*, interval: float, limit: int) -> None:
        if not isinstance(interval, (int, float)):
            raise TypeError(f"interval must be a number, got {interval}")
        if interval <= 0:
            raise ValueError(f"interval must be positive, got {interval}")

        if not isinstance(limit, int):
            raise TypeError(f"limit must be an integer, got {limit}")
        if limit <= 0:
            raise ValueError(f"limit must be positive, got {limit}")

    async def start(self) -> None:
        self._listen_token = await self._notifier.listen(
            "insert", self._on_notification
        )

        self._loop.every(self._interval, self._step)

        # Jobs that are already due are staged at once, rather than after the first interval
        self._loop.wake()

    async def stop(self) -> None:
        if self._listen_token:
            await self._notifier.unlisten(self._listen_token)

        await self._loop.stop()

    async def _step(self) -> None:
        try:
            await self._stage()
        except Exception:
            # Reported by the span's exception event, and producers fetch on their own
            # instead
            for producer in self._producers.values():
                producer.notify()

    async def _on_notification(self, channel: str, payload: dict) -> None:
        queue = payload["queue"]

        if queue in self._producers:
            self._producers[queue].notify()

    async def _noop(self, _query) -> None:
        pass

    async def _stage(self) -> None:
        if not self._producers:
            return

        try:
            await use_ext("stager.before_stage", self._noop, self._query)
        except Exception:
            # The hook runs outside of the span, so nothing else reports its failures
            logger.exception("Error before staging jobs")

            raise

        with telemetry.span("oban.stager.stage", {}) as collector:
            queues = list(self._producers.keys())

            (staged, active) = await self._query.stage_jobs(self._limit, queues)

            collector.add({"count": staged, "available_queues": active})

            for queue in active:
                self._producers[queue].notify()
