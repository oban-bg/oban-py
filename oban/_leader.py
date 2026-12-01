from __future__ import annotations

from contextlib import suppress
from typing import TYPE_CHECKING, Any

from . import telemetry
from ._looper import Loop, Looper

if TYPE_CHECKING:
    from ._notifier import Notifier
    from ._query import Query


def build_leader(
    config: dict[str, Any], *, name: str, node: str, notifier: Notifier, query: Query
) -> Leader:
    """Build the leader for an Oban instance, with ``enabled`` from its ``leadership`` option.

    The default for the ``leader.build`` extension.
    """
    return Leader(name=name, node=node, notifier=notifier, query=query, **config)


class Leader(Looper):
    """Manages leadership election and coordination across Oban nodes.

    This class is managed internally by Oban and shouldn't be constructed directly.
    Instead, check leadership status via the Oban.is_leader property:

        >>> async with Oban(pool=pool, queues={"default": 10}) as oban:
        ...     if oban.is_leader:
        ...         # Perform leader-only operations
    """

    def __init__(
        self,
        *,
        enabled: bool = True,
        interval: float = 30.0,
        name: str = "Oban",
        node: str,
        notifier: Notifier,
        query: Query,
    ) -> None:
        self._enabled = enabled
        self._interval = interval
        self._name = name
        self._node = node

        self._lease = f"py:{name}"
        self._notifier = notifier
        self._query = query

        self._is_leader = False
        self._listen_token = None
        self._loop = Loop("oban-leader")

        self._validate(interval=interval)

    @staticmethod
    def _validate(*, interval: float) -> None:
        if not isinstance(interval, (int, float)):
            raise TypeError(f"interval must be a number, got {interval}")
        if interval <= 0:
            raise ValueError(f"interval must be positive, got {interval}")

    @property
    def is_leader(self) -> bool:
        return self._is_leader

    async def start(self) -> None:
        if not self._enabled:
            return

        self._listen_token = await self._notifier.listen(
            "leader", self._on_notification
        )

        # The first election finishes before start returns, so leadership is known once started
        with suppress(Exception):
            await self._election()

        self._loop.every(self._election_interval, self._election)

    async def stop(self) -> None:
        if self._listen_token:
            await self._notifier.unlisten(self._listen_token)

        await self._loop.stop()

        if self._is_leader:
            payload = {"action": "resign", "node": self._node, "name": self._name}

            await self._query.resign_leader(self._lease, self._node)
            await self._notifier.notify("leader", payload)

    def _election_interval(self) -> float:
        # The leader refreshes twice per interval so its lease never lapses between elections
        return self._interval / 2 if self._is_leader else self._interval

    async def _election(self) -> None:
        meta = {"leader": self._is_leader}

        with telemetry.span("oban.leader.election", meta) as collector:
            try:
                self._is_leader = await self._query.attempt_leadership(
                    self._lease, self._node, int(self._interval)
                )
            except Exception:
                # Without a result there's no way to know whether the lease is still held,
                # so give it up. A held lease is reclaimed by the next election because
                # the query renews the node's own row.
                self._is_leader = False

                raise
            finally:
                collector.add({"leader": self._is_leader})

    async def _on_notification(self, _channel: str, _payload: dict) -> None:
        # Elections run one at a time, whether from the interval or a resignation notice
        self._loop.wake()
