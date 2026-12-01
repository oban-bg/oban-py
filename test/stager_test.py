import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from oban import Job
from oban._extensions import _extensions
from oban._stager import Stager


class TestStagerValidation:
    def test_valid_config_passes(self):
        Stager._validate(interval=1.0, limit=20_000)

    def test_interval_must_be_numeric(self):
        with pytest.raises(TypeError, match="interval must be a number"):
            Stager._validate(interval="not a number", limit=20_000)

    def test_interval_must_be_positive(self):
        with pytest.raises(ValueError, match="interval must be positive"):
            Stager._validate(interval=0, limit=20_000)

        with pytest.raises(ValueError, match="interval must be positive"):
            Stager._validate(interval=-1.0, limit=20_000)

    def test_limit_must_be_integer(self):
        with pytest.raises(TypeError, match="limit must be an integer"):
            Stager._validate(interval=1.0, limit=999.5)

        with pytest.raises(TypeError, match="limit must be an integer"):
            Stager._validate(interval=1.0, limit="10000")

    def test_limit_must_be_positive(self):
        with pytest.raises(ValueError, match="limit must be positive"):
            Stager._validate(interval=1.0, limit=0)

        with pytest.raises(ValueError, match="limit must be positive"):
            Stager._validate(interval=1.0, limit=-1)


class FakeNotifier:
    async def listen(self, channel, callback):
        return "token"

    async def unlisten(self, token):
        pass


class TestStagerStop:
    async def test_stop_lets_in_flight_staging_finish(self):
        staging = asyncio.Event()
        finished = asyncio.Event()

        class SlowQuery:
            async def stage_jobs(self, limit, queues):
                staging.set()
                await asyncio.sleep(0.02)
                finished.set()

                return (0, [])

        class Producer:
            def notify(self):
                pass

        stager = Stager(
            query=SlowQuery(),
            notifier=FakeNotifier(),
            producers={"default": Producer()},
        )

        await stager.start()
        await asyncio.wait_for(staging.wait(), timeout=1.0)
        await stager.stop()

        assert finished.is_set()


class TestStagerFailure:
    async def test_notifies_all_producers_when_staging_fails(self):
        notified = asyncio.Event()

        class FailingQuery:
            async def stage_jobs(self, limit, queues):
                raise RuntimeError("staging failed")

        class Producer:
            def notify(self):
                notified.set()

        stager = Stager(
            query=FailingQuery(), notifier=None, producers={"default": Producer()}
        )

        await stager._step()

        assert notified.is_set()


class TestStaging:
    async def test_skips_staging_without_producers(self, monkeypatch):
        class UnusedQuery:
            async def stage_jobs(self, limit, queues):
                raise AssertionError("staged without producers")

        async def before_stage(_query):
            raise AssertionError("ran before_stage without producers")

        monkeypatch.setitem(_extensions, "stager.before_stage", before_stage)

        stager = Stager(query=UnusedQuery(), notifier=None, producers={})

        await stager._stage()

    @pytest.mark.oban(queues={})
    async def test_reports_staged_count_and_queues(self, oban_instance):
        async with oban_instance() as oban:
            past = datetime.now(UTC) - timedelta(seconds=1)

            await oban.enqueue(Job(worker="Worker", queue="alpha", scheduled_at=past))
            await oban.enqueue(Job(worker="Worker", queue="alpha", scheduled_at=past))

            (staged, queues) = await oban._query.stage_jobs(10, ["alpha", "omega"])

            assert staged == 2
            assert queues == ["alpha"]
