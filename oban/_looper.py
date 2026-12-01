from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Protocol, runtime_checkable


@runtime_checkable
class Looper(Protocol):
    """Protocol for background components with a start/stop lifecycle driving a periodic loop.

    Implementations start a background loop in ``start`` that runs until ``stop`` signals
    it to exit. Examples include Stager, Pruner, Scheduler, Refresher, Lifeline, Leader,
    Metrics, and Producer.
    """

    async def start(self) -> None:
        """Spawn the background loop task and register any listeners."""
        ...

    async def stop(self) -> None:
        """Stop the background loop task and clean up listeners."""
        ...


# Long enough for an in-flight query to finish, short enough not to hang shutdown when the
# database is unreachable.
STOP_TIMEOUT = 5.0

type Interval = float | None | Callable[[], float]


class Loop:
    def __init__(self, name: str) -> None:
        self._name = name
        self._stopping = asyncio.Event()
        self._task = None
        self._woken = asyncio.Event()

    def every(
        self,
        interval: Interval,
        step: Callable[[], Awaitable[object]],
    ) -> None:
        # The interval is asked for again before each wait when it's a function, and ``None``
        # waits until woken.
        self._stopping.clear()
        self._task = asyncio.create_task(self._run(interval, step), name=self._name)

    async def stop(self) -> bool:
        # Cancelling a task mid-query can strand the connection inside a transaction, so the
        # loop is asked to exit at its next safe point and only cancelled when that takes too
        # long. Returns whether there was a loop to stop.
        self._stopping.set()

        if self._task is None:
            return False

        self._woken.set()

        with suppress(TimeoutError, asyncio.CancelledError):
            await asyncio.wait_for(self._task, timeout=STOP_TIMEOUT)

        self._task = None
        self._woken.clear()

        return True

    def wake(self) -> None:
        # Runs a step now instead of waiting out the interval. A wake during a step, or before
        # starting, is kept for the next wait, and several of them amount to one.
        self._woken.set()

    async def _run(
        self,
        interval: Interval,
        step: Callable[[], Awaitable[object]],
    ) -> None:
        task = asyncio.current_task()

        # A driver may surface cancellation as an error of its own, which a failed step would
        # otherwise swallow
        while task and not task.cancelling() and not self._stopping.is_set():
            if interval is None or isinstance(interval, (int, float)):
                seconds = interval
            else:
                seconds = interval()

            with suppress(TimeoutError):
                await asyncio.wait_for(self._woken.wait(), timeout=seconds)

            self._woken.clear()

            if self._stopping.is_set():
                break

            try:
                await step()
            except Exception:  # noqa: S110
                # Reported by the span's exception event
                pass
