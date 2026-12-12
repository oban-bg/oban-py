import logging
from typing import Any

from .._serialization import encode_json
from . import core

# Successful work is logged when it stops, so only job starts are worth logging on their own
EVENTS = [
    name
    for name in core.EVENTS
    if name == "oban.job.start" or not name.endswith(".start")
]

JOB_FIELDS = [
    "id",
    "worker",
    "queue",
    "attempt",
    "max_attempts",
    "args",
    "meta",
    "tags",
]


class _LoggerHandler:
    def __init__(
        self,
        *,
        level: int,
        logger: logging.Logger | None = None,
    ):
        self.level = level
        self.logger = logger or logging.getLogger("oban")

    def _handle_event(self, name: str, meta: dict[str, Any]) -> None:
        if name == "oban.queue.shutdown" and not meta["orphaned"]:
            return

        data = self._format_event(name, meta)
        level = self._get_level(name)
        message = encode_json(data)

        self.logger.log(level, message)

    def _format_event(self, name: str, meta: dict[str, Any]) -> dict[str, Any]:
        if name.startswith("oban.job."):
            return self._format_job_event(name, meta)
        elif name.startswith("oban.jobs."):
            return self._format_jobs_event(name, meta)
        elif name == "oban.queue.shutdown":
            return self._format_shutdown_event(name, meta)
        else:
            return self._format_loop_event(name, meta)

    def _format_job_event(self, name: str, meta: dict[str, Any]) -> dict[str, Any]:
        job = meta.get("job")

        data = {field: getattr(job, field) for field in JOB_FIELDS}
        data["event"] = name

        match name:
            case "oban.job.start":
                pass

            case "oban.job.stop":
                data["state"] = meta["state"]
                data["duration"] = self._to_ms(meta["duration"])
                data["queue_time"] = self._to_ms(meta["queue_time"])

            case "oban.job.exception":
                data["state"] = meta["state"]
                data["error_type"] = meta["error_type"]
                data["error_message"] = meta["error_message"]
                data["duration"] = self._to_ms(meta["duration"])
                data["queue_time"] = self._to_ms(meta["queue_time"])

        return data

    def _format_jobs_event(self, name: str, meta: dict[str, Any]) -> dict[str, Any]:
        data = {"event": name}

        if "duration" in meta:
            data["duration"] = self._to_ms(meta["duration"])

        if name.endswith(".stop"):
            data["count"] = meta["count"]
            data["job_ids"] = [job.id for job in meta["jobs"]]
        else:
            if name.endswith(".exception"):
                data["error_type"] = meta["error_type"]
                data["error_message"] = meta["error_message"]

            if "job_ids" in meta:
                data["job_ids"] = meta["job_ids"]

        return data

    def _format_shutdown_event(self, name: str, meta: dict[str, Any]) -> dict[str, Any]:
        return {
            "duration": self._to_ms(meta["duration"]),
            "event": name,
            "message": "jobs were orphaned because they didn't finish executing in the allotted time",
            "orphaned": meta["orphaned"],
            "queue": meta["queue"],
        }

    def _format_loop_event(self, name: str, meta: dict[str, Any]) -> dict[str, Any]:
        data = {key: val for key, val in meta.items() if key != "system_time"}

        if "duration" in data:
            data["duration"] = self._to_ms(data["duration"])

        data["event"] = name

        return data

    def _get_level(self, name: str) -> int:
        if name.startswith("oban.job."):
            return self.level
        elif name == "oban.queue.shutdown":
            return logging.WARNING
        elif name.endswith(".exception"):
            return logging.ERROR
        else:
            return logging.DEBUG

    def _to_ms(self, value: int) -> float:
        return round(value / 1_000_000, 2)


def attach(
    *,
    level: int = logging.INFO,
    logger: logging.Logger | None = None,
    events: list[str] | None = None,
) -> None:
    """Attach a logger handler to telemetry events.

    Emits structured logs for Oban telemetry events using Python's standard
    logging module.

    Args:
        level: Logging level for job events (default: INFO). Other events are logged at
            DEBUG, or ERROR for exceptions, and queue shutdowns that orphan jobs at WARNING.
        logger: Custom logger instance (default: logging.getLogger("oban"))
        events: Specific events to log (default: every event except span starts, other than
            oban.job.start)

    Example:
        >>> import logging
        >>>
        >>> # Configure Python logging
        >>> logging.basicConfig(level=logging.INFO)
        >>>
        >>> # Attach logger to telemetry events
        >>> oban.telemetry.logger.attach()
    """
    handler = _LoggerHandler(level=level, logger=logger)
    events = events or EVENTS

    core.attach("oban-logger", events, handler._handle_event)


def detach() -> None:
    """Detach the logger handler from telemetry events.

    Example:
        >>> oban.telemetry.logger.detach()
    """
    core.detach("oban-logger")
