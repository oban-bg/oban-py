from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from . import telemetry
from ._looper import Loop, Looper
from ._serialization import encode_json
from .worker import worker_name

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from ._leader import Leader
    from ._query import Query
    from .job import Job

DOW_ALIASES = {
    "SUN": "0",
    "MON": "1",
    "TUE": "2",
    "WED": "3",
    "THU": "4",
    "FRI": "5",
    "SAT": "6",
}

MON_ALIASES = {
    "JAN": "1",
    "FEB": "2",
    "MAR": "3",
    "APR": "4",
    "MAY": "5",
    "JUN": "6",
    "JUL": "7",
    "AUG": "8",
    "SEP": "9",
    "OCT": "10",
    "NOV": "11",
    "DEC": "12",
}

MIN_SET = frozenset(range(60))
HRS_SET = frozenset(range(24))
DAY_SET = frozenset(range(1, 32))
MON_SET = frozenset(range(1, 13))
DOW_SET = frozenset(range(8))  # 0-7, both 0 and 7 mean Sunday

NICKNAMES = {
    "@annually": "0 0 1 1 *",
    "@yearly": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@midnight": "0 0 * * *",
    "@daily": "0 0 * * *",
    "@hourly": "0 * * * *",
}


def cron_hash(expression: str, worker: str, opts: dict) -> str:
    data = f"{expression}:{worker}:{encode_json(opts, sort_keys=True)}".encode()
    hash = hashlib.sha256(data).hexdigest()

    return hash[:8]


@dataclass(slots=True, frozen=True)
class ScheduledEntry:
    expression: Expression
    worker_cls: type
    timezone: tzinfo | None = None


_scheduled_entries: list[ScheduledEntry] = []


def scheduled_entries() -> list[ScheduledEntry]:
    """Return a copy of all registered scheduled entries.

    Returns:
        A list of all scheduled entries registered via @worker or @job decorators
        with cron expressions.

    Example:
        >>> from oban._scheduler import scheduled_entries
        >>> entries = scheduled_entries()
        >>> for entry in entries:
        ...     print(f"{entry.expression.input} -> {entry.worker_cls.__name__}")
    """
    return _scheduled_entries.copy()


def clear_scheduled() -> None:
    """Clear all registered scheduled entries."""
    _scheduled_entries.clear()


def register_scheduled(cron: str | dict, worker_cls: type) -> None:
    """Register a worker or job for periodic execution.

    Args:
        cron: Either a cron expression string (e.g., "0 0 * * *" or "@daily")
              or a dict with "expr" and optional "timezone" keys.
              The "timezone" must be a string timezone name (e.g., "America/Chicago").
        worker_cls: The worker class to execute

    Raises:
        ValueError: If the cron expression is invalid

    Examples:
        >>> register_scheduled("0 0 * * *", MyWorker)
        >>> register_scheduled({"expr": "@daily", "timezone": "America/Chicago"}, MyWorker)
    """
    if isinstance(cron, str):
        expression = cron
        tz = None
    else:
        expression = cron["expr"]
        tz_name = cron.get("timezone")
        tz = ZoneInfo(tz_name) if tz_name else None

    parsed = Expression.parse(expression)
    entry = ScheduledEntry(expression=parsed, worker_cls=worker_cls, timezone=tz)

    _scheduled_entries.append(entry)


def build_scheduler(config: dict[str, Any], *, leader: Leader, query: Query) -> Looper:
    """Build the scheduler described by an Oban ``scheduler`` config.

    The default for the ``scheduler.build`` extension.
    """
    return Scheduler(leader=leader, query=query, **config)


@dataclass(slots=True, frozen=True)
class Expression:
    input: str
    minutes: set
    hours: set
    days: set
    months: set
    weekdays: set

    @staticmethod
    def _replace_aliases(expression: str, aliases: dict[str, str]) -> str:
        for name, value in aliases.items():
            expression = expression.replace(name, value)

        return expression

    @staticmethod
    def _parse_literal(part: str) -> set[int]:
        return {int(part)}

    @staticmethod
    def _parse_step(part: str, allowed: frozenset[int] | set[int]) -> set[int]:
        step = int(part.replace("*/", ""))

        return set(range(min(allowed), max(allowed) + 1, step))

    @staticmethod
    def _parse_range(part: str, allowed: frozenset[int] | set[int]) -> set[int]:
        match part.split("-"):
            case [rmin]:
                rmin = int(rmin)
                return set(range(rmin, max(allowed) + 1))
            case [rmin, rmax]:
                rmin = int(rmin)
                rmax = int(rmax)

                if rmin > rmax:
                    raise ValueError(f"min {rmin} must be less than or equal to max")

                if rmin < min(allowed) or rmax > max(allowed):
                    raise ValueError(f"range {part} is out of range: {allowed}")

                return set(range(rmin, rmax + 1))
            case _:
                raise ValueError(f"unrecognized range: {part}")

    @staticmethod
    def _parse_range_step(part: str, allowed: frozenset[int] | set[int]) -> set[int]:
        range_part, step_value = part.split("/")
        range_set = Expression._parse_range(range_part, allowed)
        step_part = f"*/{step_value}"

        return Expression._parse_step(step_part, range_set)

    @staticmethod
    def _parse_part(part: str, allowed: frozenset[int]) -> set[int]:
        if part == "*":
            return set(allowed)
        elif re.match(r"^\d+$", part):
            return Expression._parse_literal(part)
        elif re.match(r"^\*\/[1-9]\d?$", part):
            return Expression._parse_step(part, allowed)
        elif re.match(r"^\d+(\-\d+)?\/[1-9]\d?$", part):
            return Expression._parse_range_step(part, allowed)
        elif re.match(r"^\d+\-\d+$", part):
            return Expression._parse_range(part, allowed)
        else:
            raise ValueError(f"unrecognized expression: {part}")

    @staticmethod
    def _parse_field(field: str, allowed: frozenset[int]) -> set[int]:
        parsed = set()

        for part in re.split(r"\s*,\s*", field):
            parsed.update(Expression._parse_part(part, allowed))

        if not parsed.issubset(allowed):
            raise ValueError(f"field {field} is out of range: {allowed}")

        return parsed

    @classmethod
    def parse(cls, expression: str) -> Expression:
        """Parse a crontab expression into an Expression object.

        Supports standard cron syntax with five fields: minute, hour, day, month,
        weekday. Each field can contain:

        - Literal values: "5"
        - Wildcards: "*"
        - Ranges: "1-5"
        - Steps: "*/10" or "1-30/5"
        - Lists: "1,2,5,10"

        Also supports nickname expressions:

        - @hourly, @daily, @midnight, @weekly, @monthly, @yearly, @annually

        Month and weekday names are case-sensitive and must be uppercase:

        - Months: JAN, FEB, MAR, APR, MAY, JUN, JUL, AUG, SEP, OCT, NOV, DEC
        - Weekdays: MON, TUE, WED, THU, FRI, SAT, SUN

        Args:
            expression: A cron expression string (e.g., "0 0 * * *" or "@daily")

        Returns:
            An Expression object with parsed minute, hour, day, month, and weekday sets

        Raises:
            ValueError: If the expression format is invalid or values are out of range

        Examples:
            >>> Expression.parse("0 0 * * *") # Daily at midnight
            >>> Expression.parse("*/15 * * * *") # Every 15 minutes
            >>> Expression.parse("0 9-17 * * MON-FRI") # 9am-5pm on weekdays
            >>> Expression.parse("@hourly") # Every hour
        """
        trimmed = expression.strip()
        normalized = NICKNAMES.get(trimmed, trimmed)

        match normalized.split():
            case [min_part, hrs_part, day_part, mon_part, dow_part]:
                mon_part = cls._replace_aliases(mon_part, MON_ALIASES)
                dow_part = cls._replace_aliases(dow_part, DOW_ALIASES)

                weekdays = cls._parse_field(dow_part, DOW_SET)
                if 7 in weekdays:
                    weekdays = (weekdays - {7}) | {0}

                return cls(
                    input=expression,
                    minutes=cls._parse_field(min_part, MIN_SET),
                    hours=cls._parse_field(hrs_part, HRS_SET),
                    days=cls._parse_field(day_part, DAY_SET),
                    months=cls._parse_field(mon_part, MON_SET),
                    weekdays=weekdays,
                )
            case _:
                raise ValueError(f"incorrect number of fields: {expression}")

    def is_now(self, time: None | datetime = None) -> bool:
        """Check whether a cron expression matches the current date and time."""
        time = time or datetime.now(UTC)

        if len(self.hours) == len(HRS_SET):
            return self._matches(time)

        if time.fold:
            return False

        return self._matches(time) or any(
            self._matches(skipped) for skipped in self._skipped(time)
        )

    def _matches(self, time: datetime) -> bool:
        return (
            time.isoweekday() % 7 in self.weekdays
            and time.month in self.months
            and time.day in self.days
            and time.hour in self.hours
            and time.minute in self.minutes
        )

    @staticmethod
    def _skipped(time: datetime) -> list[datetime]:
        if time.tzinfo is None:
            return []

        minute = timedelta(minutes=1)
        before = (time.astimezone(UTC) - minute).astimezone(time.tzinfo)
        elapsed = time.replace(tzinfo=None) - before.replace(tzinfo=None)

        return [time - minute * step for step in range(1, elapsed // minute)]


class Scheduler(Looper):
    """Manages periodic job scheduling based on cron expressions.

    This class is managed internally by Oban and shouldn't be constructed directly.
    Instead, configure scheduling via the Oban constructor:

        >>> async with Oban(
        ...     conn=conn,
        ...     queues={"default": 10},
        ...     scheduler={"timezone": "America/Chicago"}
        ... ) as oban:
        ...     # Scheduler runs automatically in the background
    """

    def __init__(
        self,
        *,
        leader: Leader,
        query: Query,
        timezone: str = "UTC",
    ) -> None:
        self._leader = leader
        self._query = query
        self._timezone = ZoneInfo(timezone)

        self._last_target = None
        self._loop = Loop("oban-cron")
        self._target = None

    async def start(self) -> None:
        self._loop.every(self._until_target, self._tick)

    async def stop(self) -> None:
        await self._loop.stop()

    def _until_target(self) -> float:
        now = self._now()

        self._target = self._next_minute(now)

        return (self._target - now).total_seconds()

    async def _tick(self) -> None:
        target = self._target

        # Timers may fire a fraction of a millisecond before the wall clock reaches the
        # target, and the next wait covers what's left.
        if target is None or self._now() < target:
            return

        if not self._leader.is_leader:
            logger.debug("Skipping cron evaluation at %s, not the leader", target)

            return

        # Guard against backward wall-clock steps (NTP, VM resume) re-entering a minute this
        # leader already evaluated.
        if self._last_target and target <= self._last_target:
            return

        self._last_target = target

        await self._evaluate(target)

    async def _evaluate(self, target: datetime) -> None:
        cron_at = target.isoformat()

        with telemetry.span(
            "oban.scheduler.evaluate", {"cron_at": cron_at}
        ) as collector:
            jobs = [
                self._build_job(entry, cron_at)
                for entry in _scheduled_entries
                if self._is_now(entry, target)
            ]

            collector.add({"count": len(jobs)})

            if jobs:
                await self._enqueue(jobs)

    async def _enqueue(self, jobs: list[Job]) -> list[Job]:
        with telemetry.span("oban.jobs.enqueue", {"jobs": jobs}) as collector:
            result = await self._query.insert_jobs(jobs)

            collector.add({"jobs": result, "count": len(result)})

        return result

    def _is_now(self, entry: ScheduledEntry, target: datetime) -> bool:
        local = target.astimezone(entry.timezone or self._timezone)

        return entry.expression.is_now(local)

    def _build_job(self, entry: ScheduledEntry, cron_at: str) -> Job:
        work_name = worker_name(entry.worker_cls)
        opts = {}

        if entry.timezone:
            opts["timezone"] = str(entry.timezone)

        cron_name = cron_hash(entry.expression.input, work_name, opts)

        job = entry.worker_cls.new()  # ty: ignore[missing-attribute]

        job.meta = {
            **job.meta,
            "cron": True,
            "cron_at": cron_at,
            "cron_expr": entry.expression.input,
            "cron_name": cron_name,
            "cron_tz": str(entry.timezone or self._timezone),
        }

        return job

    def _now(self) -> datetime:
        return datetime.now(UTC)

    def _next_minute(self, time: None | datetime = None) -> datetime:
        time = time or self._now()

        return (time + timedelta(minutes=1)).replace(second=0, microsecond=0)
