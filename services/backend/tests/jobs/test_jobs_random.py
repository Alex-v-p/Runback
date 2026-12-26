"""Everything that can happen to a job, in random order, against the rules that always hold.

Time is not waited for: `Life.pass_time` moves every saved moment into the past.
"""

import random
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

import pytest
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.service import OWNER, record
from runback.core import clock
from runback.jobs import hanging, leases, service
from runback.jobs.contracts import JobHandler
from runback.jobs.leases import ClaimedJob
from runback.jobs.models import Job, JobAttempt
from runback.sources.models import Source

LEASE = timedelta(minutes=1)
# An hour, and the turns after a source did not answer.
LONGEST_PAUSE = timedelta(hours=1.5)
MOST_TRIES = 4
ENDINGS = {"succeeded": "work.finished", "failed": "work.failed", "cancelled": "work.cancelled"}


class Work(BaseModel):
    pass


class Life:
    """One job, with what really happened to it."""

    def __init__(self, db: Session, chance: random.Random, *, has_more_tries: bool) -> None:
        self.db = db
        self.chance = chance
        self.claimed: ClaimedJob | None = None
        self.has_saved = False
        # How often the work broke off since the owner asked for it or tried it again.
        self.times_broken_off = 0
        self.is_removed = False
        self.endings: list[str] = []
        self.tries_before = 0
        self.has_more_tries = has_more_tries

        self.source = Source(
            key="nas", display_name="NAS", root_path="nas", origin="configured", health="healthy"
        )
        db.add(self.source)
        db.flush()
        self.job = service.enqueue(
            db, "test.work", Work(), dedupe_key="one", requested_by=OWNER, source_id=self.source.id
        )
        asked = record(
            db,
            actor=OWNER,
            action="test.requested",
            target_type="source",
            target_id=self.source.id,
            outcome="pending",
            summary="Asked",
            source="test",
        )
        self.job.asked_event_id = asked.id
        db.commit()

    # ------------------------------------------------------------ what can happen

    def steps(self) -> list[Callable[[], None]]:
        if self.claimed is not None:
            return [
                self.make_progress,
                self.make_progress,
                self.save,
                self.finish,
                self.fail,
                self.hang,
                self.kill,
                self.lose_source,
                self.lose_database,
                self.break_database,
                self.cancel,
            ]

        if self.job.state == "queued":
            return [self.claim, self.claim, self.claim, self.return_source, self.cancel, self.remove_source]

        return [self.try_again] if self.job.state != "succeeded" else []

    def claim(self) -> None:
        self.pass_time(LONGEST_PAUSE)
        self.tries_before = self.tries_left()
        self.claimed = leases.claim_next(self.db, worker="test", resources=["cpu"], lease=LEASE)
        # Whatever it waited for, an hour later it looks again.
        assert self.claimed is not None

        if self.has_saved:
            self.finish()
        elif self.is_removed:
            self.end_attempt(self._fail_with("source_unknown"))
        elif self.source.health == "offline":
            self.lose_source()

    def make_progress(self) -> None:
        assert self.claimed
        self.pass_time(timedelta(seconds=30))
        leases.renew(self.db, self.claimed, LEASE)
        assert leases.recover_lost_jobs(self.db) == 0

    def save(self) -> None:
        assert self.claimed
        leases.lock_owned(self.db, self.claimed)
        self.has_saved = True

    def finish(self) -> None:
        self.has_saved = True
        self.end_attempt(lambda claimed: leases.finish_succeeded(self.db, claimed, None))
        assert self.job.state == "succeeded"

    def fail(self) -> None:
        self.break_off(
            lambda claimed: leases.finish_failed(
                self.db,
                claimed,
                code="unexpected_error",
                detail="Unexpected.",
                retryable=True,
                may_have_saved=self.has_saved,
            )
        )

    def hang(self) -> None:
        source_answers = self.chance.random() < 0.5
        self.break_off(lambda claimed: leases.finish_stalled(self.db, claimed, source_answers=source_answers))

        if not source_answers and self.has_more_tries:
            self.assert_no_try_was_used(hanging.NOT_ANSWERING)
            self.times_broken_off -= 1

    def kill(self) -> None:
        def disappear(_claimed: ClaimedJob) -> None:
            self.pass_time(LEASE * 2)
            assert leases.recover_lost_jobs(self.db) == 1

        self.break_off(disappear)

    def lose_source(self) -> None:
        if self.has_saved:
            return

        self.source.health = "offline"
        self.end_attempt(self._fail_with("source_offline"))
        self.assert_no_try_was_used("source_offline")

    def lose_database(self) -> None:
        self.end_attempt(lambda claimed: leases.finish_database_away(self.db, claimed, is_certain=True))
        self.assert_no_try_was_used(None)

    def break_database(self) -> None:
        self.break_off(lambda claimed: leases.finish_database_away(self.db, claimed, is_certain=False))

    def return_source(self) -> None:
        if self.is_removed:
            return

        self.source.health = "healthy"
        self.source.health_checked_at = clock.now()
        self.db.commit()

        # Or the wake-up is missed, and `claim` finds it by itself.
        if self.chance.random() < 0.5:
            hanging.wake_work_of_healthy_sources(self.db)
            self.db.refresh(self.job)
            assert self.job.waiting_reason != "source_offline"

    def remove_source(self) -> None:
        self.source.removed_at = clock.now()
        self.is_removed = True

    def cancel(self) -> None:
        service.request_cancel(self.db, self.job.id)
        self.note_ending(was_active=True)

    def try_again(self) -> None:
        service.retry(self.db, self.job.id)
        self.times_broken_off = 0

    # ------------------------------------------------------------ helpers

    def _fail_with(self, code: str) -> Callable[[ClaimedJob], None]:
        return lambda claimed: leases.finish_failed(
            self.db, claimed, code=code, detail="Its source may be offline.", retryable=True
        )

    def break_off(self, end: Callable[[ClaimedJob], object]) -> None:
        self.times_broken_off += 1
        self.end_attempt(end)

    def end_attempt(self, end: Callable[[ClaimedJob], object]) -> None:
        assert self.claimed
        end(self.claimed)
        self.claimed = None
        self.note_ending(was_active=True)

    def note_ending(self, *, was_active: bool) -> None:
        self.db.commit()
        self.db.refresh(self.job)

        if was_active and self.job.state in ENDINGS:
            self.endings.append(ENDINGS[self.job.state])

    def tries_left(self) -> int:
        self.db.refresh(self.job)

        return self.job.max_attempts - self.job.attempts

    def assert_no_try_was_used(self, waiting_reason: str | None) -> None:
        if self.job.state == "queued":
            assert self.tries_left() == self.tries_before
            assert self.job.waiting_reason in (waiting_reason, hanging.NOT_ANSWERING)

    def pass_time(self, duration: timedelta) -> None:
        self.db.execute(
            update(Job).values(
                run_after=Job.run_after - duration, lease_expires_at=Job.lease_expires_at - duration
            )
        )
        self.db.execute(
            update(JobAttempt).values(
                started_at=JobAttempt.started_at - duration, finished_at=JobAttempt.finished_at - duration
            )
        )
        self.db.execute(update(Source).values(health_checked_at=Source.health_checked_at - duration))
        self.db.commit()
        self.db.expire_all()

    # ------------------------------------------------------------ the rules

    def check(self) -> None:
        self.db.commit()
        self.db.refresh(self.job)
        written = list(
            self.db.scalars(
                select(ActivityEvent.action)
                .where(ActivityEvent.action.in_(ENDINGS.values()))
                .order_by(ActivityEvent.occurred_at, ActivityEvent.id)
            )
        )
        assert written == self.endings

        if self.job.state == "failed":
            # Only after all its tries and one more look broke off.
            tries = 3 if self.has_more_tries else 1
            assert not self.has_saved or self.times_broken_off > tries

        if self.job.state == "queued" and self.job.run_after is not None:
            assert self.job.run_after - self.now() <= LONGEST_PAUSE

        if self.job.state == "running":
            assert self.claimed is not None

    def now(self) -> datetime:
        now: datetime = self.db.scalars(select(func.clock_timestamp())).one()

        return now


@pytest.mark.parametrize("seed", range(60))
def test_the_rules_hold_whatever_happens(db: Session, add_job_handler, seed: int):
    add_job_handler(
        JobHandler(
            kind="test.work",
            payload=Work,
            resource="cpu",
            run=lambda _context, _work: None,
            # Some work has a single try, so its first mishap is its last.
            max_attempts=1 if seed % 2 else 3,
        )
    )
    chance = random.Random(seed)
    life = Life(db, chance, has_more_tries=seed % 2 == 0)

    for _ in range(50):
        steps = life.steps()

        if not steps:
            break

        chance.choice(steps)()
        life.check()

    # From here on nothing goes wrong any more, so the job ends.
    if life.claimed is not None:
        life.finish()

    if life.job.state == "queued":
        life.return_source()

        for _ in range(MOST_TRIES):
            if life.job.state != "queued":
                break

            life.claim()

            if life.claimed is not None:
                life.finish()

        life.check()

    assert life.job.state in ENDINGS


# ---------------------------------------------------------------- many jobs on two sources


@dataclass
class Share:
    source: Source
    answers: bool = True


class Queue:
    """Hours of a worker on two shares. Some files hang by themselves, and a share can hang as a whole."""

    def __init__(self, db: Session, chance: random.Random) -> None:
        self.db = db
        self.chance = chance
        self.bad: set[UUID] = set()
        self.jobs: list[Job] = []
        self.shares: list[Share] = []

        for key in ("first", "second"):
            source = Source(key=key, display_name=key, root_path=key, origin="configured", health="healthy")
            db.add(source)
            db.flush()
            self.shares.append(Share(source))

    def ask(self, share: Share, *, is_bad: bool, priority: int = 100) -> Job:
        job = service.enqueue(
            self.db,
            "test.work",
            Work(),
            dedupe_key=str(len(self.jobs)),
            requested_by=OWNER,
            source_id=share.source.id,
            priority=priority,
        )
        self.db.commit()
        self.jobs.append(job)

        if is_bad:
            self.bad.add(job.id)

        return job

    def work_for_an_hour(self) -> None:
        while claimed := leases.claim_next(self.db, worker="test", resources=["cpu"], lease=LEASE):
            job = self.db.get_one(Job, claimed.id)
            share = next(share for share in self.shares if share.source.id == job.source_id)
            tries_before = job.max_attempts - job.attempts + 1

            if share.answers and claimed.id not in self.bad:
                leases.finish_succeeded(self.db, claimed, None)
            else:
                leases.finish_stalled(self.db, claimed, source_answers=share.answers)

            self.db.commit()
            self.db.refresh(job)

            if not share.answers:
                assert job.state == "queued"
                assert job.max_attempts - job.attempts == tries_before

        self.db.execute(update(Job).values(run_after=Job.run_after - LONGEST_PAUSE))
        self.db.execute(
            update(JobAttempt).values(
                started_at=JobAttempt.started_at - LONGEST_PAUSE,
                finished_at=JobAttempt.finished_at - LONGEST_PAUSE,
            )
        )
        self.db.commit()
        self.db.expire_all()

    def states(self, jobs: Iterable[Job]) -> set[str]:
        return {self.db.get_one(Job, job.id, populate_existing=True).state for job in jobs}


@pytest.fixture
def queue(db: Session, add_job_handler) -> Queue:
    add_job_handler(
        JobHandler(kind="test.work", payload=Work, resource="cpu", run=lambda _context, _work: None)
    )

    return Queue(db, random.Random(0))


@pytest.mark.parametrize("asked_after", [0, 1, 2, 3])
def test_one_file_that_hangs_stops_nobody_else_and_ends(queue: Queue, asked_after: int):
    share, other = queue.shares
    bad = queue.ask(share, is_bad=True, priority=10)

    for hour in range(48):
        if hour >= asked_after:
            new = [queue.ask(share, is_bad=False), queue.ask(other, is_bad=False)]

        queue.work_for_an_hour()

        if hour >= asked_after:
            assert queue.states(new) == {"succeeded"}

    assert queue.states([bad]) == {"failed"}


def test_a_share_that_hangs_for_days_uses_up_no_tries_and_then_all_work_is_done(queue: Queue):
    share, other = queue.shares
    share.answers = False
    waiting = [queue.ask(share, is_bad=number == 0) for number in range(4)]

    for _ in range(36):
        waiting.append(queue.ask(share, is_bad=False, priority=10))
        elsewhere = queue.ask(other, is_bad=False)
        queue.work_for_an_hour()
        assert queue.states([elsewhere]) == {"succeeded"}

    share.answers = True

    for _ in range(5):
        queue.work_for_an_hour()

    assert queue.states(waiting[:1]) == {"failed"}
    assert queue.states(waiting[1:]) == {"succeeded"}


def test_the_job_that_hung_longest_ago_or_never_looks_next(queue: Queue):
    """Also when the folder of the source wrongly seems to hang, the others get their turn."""
    share = queue.shares[0]
    bad = [queue.ask(share, is_bad=True, priority=10) for _ in range(2)]
    good = queue.ask(share, is_bad=False)
    looked: list[UUID] = []

    for _ in range(3):
        claimed = leases.claim_next(queue.db, worker="test", resources=["cpu"], lease=LEASE)
        assert claimed
        looked.append(claimed.id)
        leases.finish_stalled(queue.db, claimed, source_answers=False)
        queue.db.commit()
        # Exactly until the first of them is due.
        first = queue.db.scalars(select(func.min(Job.run_after) - func.clock_timestamp())).one()
        queue.db.execute(update(Job).values(run_after=Job.run_after - first))
        queue.db.commit()

    assert looked[:2] == [bad[0].id, bad[1].id]
    assert looked[2] == good.id


@pytest.mark.parametrize("seed", range(12))
def test_two_shares_come_and_go(queue: Queue, seed: int):
    chance = random.Random(seed)

    for _ in range(30):
        for share in queue.shares:
            if chance.random() < 0.15:
                share.answers = not share.answers

            for _ in range(chance.randrange(3)):
                queue.ask(share, is_bad=chance.random() < 0.2, priority=chance.choice((10, 100)))

        queue.work_for_an_hour()

    for share in queue.shares:
        share.answers = True

    for _ in range(5):
        queue.work_for_an_hour()

    assert queue.states(job for job in queue.jobs if job.id in queue.bad) <= {"failed"}
    assert queue.states(job for job in queue.jobs if job.id not in queue.bad) == {"succeeded"}
