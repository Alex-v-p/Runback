from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from runback.core.config import Settings, get_settings
from runback.core.errors import StartupRefused
from runback.jobs.contracts import JobContext, PermanentJobError
from runback.sources.comparison import CompareRequest, run_comparison
from runback.sources.mounts import ensure_sources_are_read_only, writable_mounts
from runback.worker import __main__ as worker_process

SOURCES = Path("/sources")


def mount(point: str, options: str = "ro,relatime", super_options: str = "rw") -> str:
    return f"36 35 0:40 / {point} {options} master:1 - cifs //nas/share {super_options}\n"


ROOT = mount("/", "rw,relatime")


@pytest.mark.parametrize(
    ("mounts", "writable"),
    [
        pytest.param(mount("/sources"), [], id="read-only"),
        pytest.param(mount("/sources", "rw,relatime"), ["/sources"], id="writable"),
        pytest.param(
            mount("/sources") + mount("/sources/Recordings/2024", "rw"),
            ["/sources/Recordings/2024"],
            id="a writable year in a read-only folder",
        ),
        pytest.param(
            mount("/sources") + mount("/sources/Old\\040years", "rw"), ["/sources/Old years"], id="a space"
        ),
        pytest.param(mount("/sources", "rw", "ro,vers=3.0"), [], id="a read-only file system"),
        pytest.param(mount("/sources") + mount("/sources-old", "rw"), [], id="a folder next to it"),
        pytest.param(mount("/sources", "rw") + mount("/sources"), [], id="covered by a later mount"),
        # "errors=remount-ro" and "rootcontext" contain "ro" without meaning it.
        pytest.param(mount("/sources", "rw", "rw,errors=remount-ro"), ["/sources"], id="similar options"),
    ],
)
def test_every_mount_below_the_sources_must_be_read_only(mounts: str, writable: list[str]):
    assert [str(folder) for folder in writable_mounts(SOURCES, ROOT + mounts)] == writable


def test_only_a_real_library_refuses_to_start(stores: Path, tmp_path: Path, monkeypatch):
    mount_info = tmp_path / "mountinfo"
    folder = str((stores / "sources").resolve())
    mount_info.write_text(ROOT + mount(folder, "rw"), encoding="utf-8")

    ensure_sources_are_read_only(get_settings(), mount_info)

    monkeypatch.setenv("RUNBACK_MODE", "real")
    get_settings.cache_clear()

    with pytest.raises(StartupRefused, match="read_only") as refusal:
        ensure_sources_are_read_only(get_settings(), mount_info)

    assert folder in str(refusal.value)


def test_the_worker_does_not_start_on_recordings_that_it_could_change(monkeypatch):
    def fail(*_arguments: object) -> bool:
        pytest.fail("The worker went on after the check of the mounts.")

    monkeypatch.setenv("RUNBACK_MODE", "real")
    monkeypatch.setenv("RUNBACK_HOST_SOURCES", "true")
    get_settings.cache_clear()
    # The process of the test keeps its own logging, database and signals.
    monkeypatch.setattr(worker_process, "configure_logging", lambda: None)
    monkeypatch.setattr(worker_process, "configure_database", lambda _engine: None)
    monkeypatch.setattr("signal.signal", lambda *_arguments: None)
    monkeypatch.setattr(worker_process, "prepare_database", fail)
    monkeypatch.setattr("runback.sources.mounts.writable_mounts", lambda *_arguments: [SOURCES])

    assert worker_process.main() == 1


def test_a_job_does_not_open_recordings_that_it_could_change(stores: Path, monkeypatch):
    def refuse(_settings: Settings) -> None:
        raise StartupRefused("mounted writable")

    monkeypatch.setattr("runback.sources.mounts.ensure_sources_are_read_only", refuse)

    with pytest.raises(PermanentJobError) as failure:
        run_comparison(cast(JobContext, None), CompareRequest(match_id=uuid4()))

    assert failure.value.code == "sources_writable"
