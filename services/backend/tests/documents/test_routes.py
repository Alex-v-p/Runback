import io
import shutil
from datetime import timedelta
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import select, update

from runback.core import clock
from runback.documents import pdfs, recognition, service, store
from runback.documents.tools import ToolFailed, ToolStopped, ToolTimedOut
from runback.jobs.models import Job
from runback.media.models import DerivedAsset
from runback.sources.models import Content

from .conftest import FIELD_NOTES


@pytest.fixture(autouse=True)
def no_recognition(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(recognition, "recognise_text", lambda path, *, workdir: "")


@pytest.mark.parametrize(
    ("name", "source_name"),
    [
        ("page.pdf", "Documents/Web page.pdf"),
        ("page.png", "Images/Not a picture.png"),
        ("drawing.svg", "Images/Script drawing.svg"),
    ],
)
def test_content_that_can_run_scripts_is_only_a_download(
    signed_in_client, share, edge_case_files, name, source_name
):
    entry = share.add(name, edge_case_files(source_name))

    response = signed_in_client.get(f"/api/documents/files/{entry.id}/original")

    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in response.headers["content-security-policy"]


def test_a_pdf_is_served_inline_and_byte_for_byte(signed_in_client, share):
    entry = share.add("Field notes.pdf", FIELD_NOTES)

    response = signed_in_client.get(f"/api/documents/files/{entry.id}/original")

    assert response.content == FIELD_NOTES.read_bytes()
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline;")


def test_changed_bytes_are_not_served_as_the_old_file(signed_in_client, share):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    (share.root / "Field notes.pdf").write_bytes(b"%PDF-other")

    response = signed_in_client.get(f"/api/documents/files/{entry.id}/original")

    assert (response.status_code, response.json()["code"]) == (409, "file_changed")


def test_an_offline_source_keeps_details_and_pictures(signed_in_client, share, run_jobs):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    run_jobs()
    share.source.health = "offline"
    share.db.commit()
    base = f"/api/documents/files/{entry.id}"

    details = signed_in_client.get(base).json()

    assert (details["availability"], details["state"]) == ("offline", "ok")
    assert details["pdf"]["page_count"] == 2
    assert signed_in_client.get(f"{base}/thumbnail").status_code == 200
    assert signed_in_client.get(f"{base}/pages/2/picture").status_code == 200
    assert signed_in_client.get(f"{base}/original").json()["code"] == "file_offline"


def test_a_page_outside_the_document_does_not_exist(signed_in_client, share, run_jobs):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    run_jobs()

    response = signed_in_client.get(f"/api/documents/files/{entry.id}/pages/3")

    assert response.status_code == 404


def test_an_unknown_file_is_listed_as_unsupported(signed_in_client, share):
    entry = share.add("Capture.ridge", b"synthetic")

    details = signed_in_client.get(f"/api/documents/files/{entry.id}").json()

    assert (details["state"], details["availability"]) == ("unsupported", "available")


def test_neighbouring_images_follow_natural_order(signed_in_client, share, edge_case_files):
    entries = {
        number: share.add(f"frame-{number}.png", edge_case_files(f"Images/Sequence/frame-{number}.png"))
        for number in (10, 1, 2)
    }

    details = signed_in_client.get(f"/api/documents/files/{entries[2].id}").json()

    assert details["previous_image_id"] == str(entries[1].id)
    assert details["next_image_id"] == str(entries[10].id)


def test_try_again_reads_a_damaged_file_once_more(signed_in_client, share, run_jobs, edge_case_files):
    entry = share.add("journal.pdf", edge_case_files("Documents/Damaged journal.pdf"))
    run_jobs()

    response = signed_in_client.post(f"/api/documents/files/{entry.id}/retry")

    assert response.status_code == 202
    assert run_jobs() == 1


# ---------------------------------------------------------------- pictures whose files are gone


def _add_pdf_and_picture(share) -> tuple[str, str]:
    """As after a restore: both are read, and the store of derived files is empty."""
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), "navy").save(buffer, "PNG")
    pdf = share.add("Field notes.pdf", FIELD_NOTES)
    picture = share.add("picture.png", buffer.getvalue())

    return f"/api/documents/files/{pdf.id}", f"/api/documents/files/{picture.id}"


def _clear_derived_pictures(stores: Path) -> None:
    shutil.rmtree(stores / "derived" / "documents")


@pytest.mark.parametrize("asked", ["thumbnail", "pages/2/picture", "pages/2", ""])
def test_lost_pictures_are_drawn_again_when_asked_for(signed_in_client, share, run_jobs, stores, asked):
    pdf, picture = _add_pdf_and_picture(share)
    run_jobs()
    _clear_derived_pictures(stores)

    signed_in_client.get(f"{pdf}/{asked}".rstrip("/"))
    signed_in_client.get(f"{picture}/thumbnail")
    run_jobs()

    for address in (f"{pdf}/thumbnail", f"{pdf}/pages/1/picture", f"{pdf}/pages/2/picture"):
        assert signed_in_client.get(address).status_code == 200, address

    assert signed_in_client.get(f"{picture}/thumbnail").status_code == 200


def test_lost_pictures_are_drawn_again_when_the_file_is_announced(share, run_jobs, stores):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    run_jobs()
    _clear_derived_pictures(stores)

    service.on_content_ready(share.db, share.db.get_one(Content, entry.content_id), entry)
    share.db.commit()
    run_jobs()

    assert service.find_thumbnail(share.db, entry.content_id) is not None
    assert service.find_page_picture(share.db, entry.content_id, 2) is not None


@pytest.mark.parametrize("state", ["cancelled", "failed"])
def test_a_drawing_that_was_stopped_is_not_started_by_looking(
    signed_in_client, share, run_jobs, stores, state
):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    run_jobs()
    _clear_derived_pictures(stores)
    address = f"/api/documents/files/{entry.id}/thumbnail"
    assert signed_in_client.get(address).status_code == 404
    [job] = share.db.scalars(select(Job).where(Job.state == "queued")).all()
    job.state = state
    share.db.commit()

    assert signed_in_client.get(address).status_code == 404

    assert share.db.scalars(select(Job.id).where(Job.state == "queued")).all() == []


def test_asking_twice_draws_once(signed_in_client, share, run_jobs, stores):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    run_jobs()
    _clear_derived_pictures(stores)

    for _request in range(2):
        signed_in_client.get(f"/api/documents/files/{entry.id}/thumbnail")

    assert len(share.db.scalars(select(Job.id).where(Job.state == "queued")).all()) == 1


def _run_every_try(share, run_jobs) -> None:
    while run_jobs():
        share.db.execute(update(Job).where(Job.state == "queued").values(run_after=None))
        share.db.commit()


def _page_picture_states(share) -> dict[str, str]:
    share.db.expire_all()

    return {asset.config_key: asset.state for asset in share.db.scalars(select(DerivedAsset))}


@pytest.mark.parametrize("problem", [ToolTimedOut(), ToolStopped(), ToolFailed("Broken.")])
def test_a_drawing_that_fails_keeps_the_picture_asked_for(
    signed_in_client, share, run_jobs, stores, monkeypatch, problem
):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    run_jobs()
    before = _page_picture_states(share)
    _clear_derived_pictures(stores)
    address = f"/api/documents/files/{entry.id}/pages/2/picture"

    def fail(*_arguments: object, **_options: object) -> None:
        raise problem

    with monkeypatch.context() as patch:
        patch.setattr(pdfs, "render_page", fail)
        signed_in_client.get(address)
        _run_every_try(share, run_jobs)

    assert _page_picture_states(share) == before

    # Not at once again, but after a while.
    signed_in_client.get(address)
    assert run_jobs() == 0

    share.db.execute(update(Job).values(finished_at=clock.now() - timedelta(days=2)))
    share.db.commit()
    signed_in_client.get(address)
    run_jobs()

    assert signed_in_client.get(address).status_code == 200


def test_a_lost_small_picture_is_made_from_the_first_page(
    signed_in_client, share, run_jobs, stores, monkeypatch
):
    entry = share.add("Field notes.pdf", FIELD_NOTES)
    run_jobs()
    before = _page_picture_states(share)
    [small] = (stores / "derived" / "documents").rglob(f"{store.THUMBNAIL_KEY}.webp")
    small.unlink()

    def fail(*_arguments: object, **_options: object) -> None:
        raise ToolTimedOut()

    monkeypatch.setattr(pdfs, "render_page", fail)
    address = f"/api/documents/files/{entry.id}/thumbnail"
    signed_in_client.get(address)
    run_jobs()

    assert signed_in_client.get(address).status_code == 200
    assert _page_picture_states(share) == before
