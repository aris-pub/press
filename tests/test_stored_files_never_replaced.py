"""An upload never changes the stored files of a paper that is already on Press.

The content hash ignores line endings, and the hash is also the folder of the paper's
files in Tigris. Uploading a published archive again with other line endings therefore
wrote to the published paper's own files, before Press rejected the upload as a
duplicate (bead prs-k32).
"""

from unittest.mock import patch

import pytest
from sqlalchemy import select, update

from app.auth.utils import get_password_hash
from app.models.scroll import Scroll
from app.models.user import User
from app.papers import paper_file_key
from tests.test_paper_files import FORM, RecordingStorage
from tests.test_zip_upload_flow import VALID_HTML, make_zip_bytes

PAGE = VALID_HTML.replace("</p>", "</p>\n")
UNIX = {"index.html": PAGE.encode(), "style.css": b"body{\n}\n"}
WINDOWS = {name: data.replace(b"\n", b"\r\n") for name, data in UNIX.items()}


@pytest.fixture
def storage():
    storage = RecordingStorage()
    with patch("app.storage.get_storage", return_value=storage):
        yield storage


@pytest.fixture
def subject_id(test_subject) -> str:
    return str(test_subject.id)


async def _upload_archive(client, subject_id, files, title="Archive"):
    await client.post(
        "/upload-form",
        data={**FORM, "title": title, "subject_id": subject_id},
        files={"file": ("paper.zip", make_zip_bytes(files), "application/zip")},
    )
    return await client.post(
        "/upload/confirm-entry-point",
        data={"entry_point": "index.html"},
        follow_redirects=False,
    )


async def _files(storage) -> dict[str, bytes]:
    return {key: await storage.get(key) for key in await storage.list_prefix("scrolls/")}


async def _change_scroll(test_db, **values):
    await test_db.execute(update(Scroll).values(**values))
    await test_db.commit()
    test_db.expire_all()


async def test_uploading_a_published_archive_again_leaves_its_files_alone(
    authenticated_client, test_db, subject_id, storage
):
    await _upload_archive(authenticated_client, subject_id, UNIX)
    await _change_scroll(test_db, status="published")
    before = await _files(storage)
    storage.writes.clear()

    response = await _upload_archive(authenticated_client, subject_id, WINDOWS)

    assert response.status_code == 422
    assert "already been published" in response.text
    assert storage.writes == []
    assert await _files(storage) == before


async def test_uploading_another_persons_preview_leaves_its_files_alone(
    authenticated_client, test_db, subject_id, storage
):
    other = User(
        email="other@example.com",
        password_hash=get_password_hash("password-of-the-other-person"),
        display_name="Other Person",
        email_verified=True,
    )
    test_db.add(other)
    await test_db.commit()
    other_id = other.id
    await _upload_archive(authenticated_client, subject_id, UNIX)
    await _change_scroll(test_db, user_id=other_id)
    before = await _files(storage)
    storage.writes.clear()

    response = await _upload_archive(authenticated_client, subject_id, WINDOWS)

    assert response.status_code == 422
    assert storage.writes == []
    assert await _files(storage) == before


async def test_uploading_your_own_preview_again_stores_the_new_files(
    authenticated_client, subject_id, storage
):
    await _upload_archive(authenticated_client, subject_id, UNIX)

    response = await _upload_archive(authenticated_client, subject_id, WINDOWS)

    assert response.status_code == 303
    assert sorted((await _files(storage)).values()) == sorted(WINDOWS.values())


async def test_a_single_file_is_stored_as_uploaded_after_a_cancelled_preview(
    authenticated_client, test_db, subject_id, storage
):
    """Cancelling a preview leaves its file in Tigris, with the same key."""

    async def upload(html: bytes):
        return await authenticated_client.post(
            "/upload-form",
            data={**FORM, "title": "Single", "subject_id": subject_id},
            files={"file": ("paper.html", html, "text/html")},
            follow_redirects=False,
        )

    assert (await upload(UNIX["index.html"])).status_code == 303
    scroll = (await test_db.execute(select(Scroll))).scalar_one()
    key = paper_file_key(scroll.content_hash)
    await authenticated_client.post(f"/preview/{scroll.url_hash}/cancel", follow_redirects=False)
    test_db.expire_all()
    assert (await test_db.execute(select(Scroll.id))).first() is None

    assert (await upload(WINDOWS["index.html"])).status_code == 303

    row = (await test_db.execute(select(Scroll.content_hash, Scroll.html_content))).one()
    assert paper_file_key(row.content_hash) == key
    assert await storage.get(key) == row.html_content.encode()
