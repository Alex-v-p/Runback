import pytest

from runback.documents import recognition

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
