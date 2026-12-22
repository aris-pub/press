"""New uploads save the paper file to Tigris and the paper's words to the database.

Paper files are moving out of the database (bead prs-nk3). This first step adds the
Tigris copy, and the plain text that search will use, while Press still reads papers
from the database. scripts/copy_papers_to_tigris.py does the same for earlier papers.
"""

from contextlib import contextmanager
from unittest.mock import patch

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import undefer

from app.models.scroll import Scroll
from app.papers import paper_file_key, paper_text
from app.storage.memory import InMemoryStorage
from scripts.copy_papers_to_tigris import CopyError, copy_papers
from tests.conftest import create_content_addressable_scroll
from tests.test_zip_upload_flow import VALID_HTML, make_zip_bytes


class RecordingStorage(InMemoryStorage):
    def __init__(self) -> None:
        super().__init__()
        self.writes: list[str] = []

    async def put(self, key, data, content_type="application/octet-stream"):
        self.writes.append(key)
        await super().put(key, data, content_type)


class CorruptingStorage(RecordingStorage):
    async def put(self, key, data, content_type="application/octet-stream"):
        await super().put(key, data[:-1], content_type)


class FailingStorage(RecordingStorage):
    async def put(self, key, data, content_type="application/octet-stream"):
        raise ConnectionError("Tigris is unreachable")


@pytest.fixture
def storage():
    storage = RecordingStorage()
    with patch("app.storage.get_storage", return_value=storage):
        yield storage


FORM = {
    "authors": "Test Author, Test User",
    "abstract": "A test abstract",
    "keywords": "test",
    "license": "cc-by-4.0",
    "confirm_rights": "true",
    "action": "publish",
}


async def _scroll_titled(test_db, title: str) -> Scroll:
    test_db.expire_all()
    result = await test_db.execute(
        select(Scroll).options(undefer(Scroll.paper_text)).where(Scroll.title == title)
    )
    return result.scalar_one()


# The paper's words, as search will read them


@pytest.mark.parametrize(
    "html, words",
    [
        ("<p>The Hausdorff dimension.</p>", "The Hausdorff dimension."),
        ("<ul><li>first</li><li>second</li></ul><p>third</p>", "first second third"),
        ("<table><tr><td>a</td><td>b</td></tr></table>", "a b"),
        ("<p>one<br>two</p>", "one two"),
        (
            "<p>Haus<em>dorff</em> and <a href='#x'>Besicovitch</a></p>",
            "Hausdorff and Besicovitch",
        ),
        ("<p>Erd&ouml;s &amp; R&eacute;nyi</p>", "Erdös & Rényi"),
        ("<p>a\n\n     b\t c</p>", "a b c"),
        ("Text without <b>any</b> page structure", "Text without any page structure"),
    ],
    ids=["paragraph", "list", "table", "line-break", "inline", "entities", "spaces", "bare"],
)
def test_paper_text_keeps_the_words_that_readers_see(html, words):
    assert paper_text(html) == words


def test_paper_text_leaves_out_scripts_styles_and_the_page_head():
    html = (
        "<html><head><title>Tab title</title><style>.box{color:red}</style>"
        "<script>var hidden = 1</script></head>"
        "<body><script>var alsoHidden = 2</script><style>p{margin:0}</style>"
        "<p>Visible</p><template><p>Not rendered</p></template></body></html>"
    )

    assert paper_text(html) == "Visible"


def test_paper_text_leaves_out_attribute_values():
    html = '<p class="theorem-box" data-label="hidden" title="tooltip">Shown</p>'

    assert paper_text(html) == "Shown"


# Uploads


async def test_upload_form_saves_the_paper_file_to_tigris(
    authenticated_client, test_db, test_subject, storage
):
    html = "<html><body><h1>Gromov hyperbolic groups</h1><p>Thin triangles.</p></body></html>"

    response = await authenticated_client.post(
        "/upload-form",
        data={**FORM, "title": "Hyperbolic", "subject_id": str(test_subject.id)},
        files={"file": ("paper.html", html.encode(), "text/html")},
        follow_redirects=False,
    )

    assert response.status_code == 303
    scroll = await _scroll_titled(test_db, "Hyperbolic")
    assert await storage.get(paper_file_key(scroll.content_hash)) == html.encode()
    assert scroll.paper_text == "Gromov hyperbolic groups Thin triangles."


async def test_resubmitting_a_preview_keeps_its_paper_file(
    authenticated_client, test_db, test_subject, storage
):
    html = b"<html><body><p>Kakeya sets.</p></body></html>"
    form = {**FORM, "title": "Kakeya", "subject_id": str(test_subject.id)}
    await authenticated_client.post(
        "/upload-form",
        data=form,
        files={"file": ("paper.html", html, "text/html")},
        follow_redirects=False,
    )
    scroll = await _scroll_titled(test_db, "Kakeya")
    await authenticated_client.post(f"/preview/{scroll.url_hash}/edit", follow_redirects=False)

    response = await authenticated_client.post(
        "/upload-form", data={**form, "title": "Kakeya, revised"}, follow_redirects=False
    )

    assert response.status_code == 303
    scroll = await _scroll_titled(test_db, "Kakeya, revised")
    assert await storage.get(paper_file_key(scroll.content_hash)) == html
    assert scroll.paper_text == "Kakeya sets."


async def test_upload_does_not_save_the_paper_when_tigris_fails(
    authenticated_client, test_db, test_subject
):
    with patch("app.storage.get_storage", return_value=FailingStorage()):
        await authenticated_client.post(
            "/upload-form",
            data={**FORM, "title": "Lost upload", "subject_id": str(test_subject.id)},
            files={"file": ("paper.html", b"<html><body><p>Gone</p></body></html>", "text/html")},
            follow_redirects=False,
        )

    test_db.expire_all()
    result = await test_db.execute(select(Scroll).where(Scroll.title == "Lost upload"))
    assert result.scalar_one_or_none() is None


async def test_archive_upload_saves_the_words_of_its_main_page(
    authenticated_client, test_db, test_subject, storage
):
    await authenticated_client.post(
        "/upload-form",
        data={**FORM, "title": "Archive paper", "subject_id": str(test_subject.id)},
        files={
            "file": (
                "paper.zip",
                make_zip_bytes({"index.html": VALID_HTML, "style.css": "body{}"}),
                "application/zip",
            )
        },
    )
    storage.writes.clear()

    await authenticated_client.post(
        "/upload/confirm-entry-point", data={"entry_point": "index.html"}
    )

    scroll = await _scroll_titled(test_db, "Archive paper")
    assert scroll.paper_text.startswith("Research Paper Title This is a comprehensive")
    assert sorted(storage.writes) == [
        f"scrolls/{scroll.content_hash}/index.html",
        f"scrolls/{scroll.content_hash}/style.css",
    ]


# Copying papers uploaded before this change


async def _earlier_paper(test_db, test_user, test_subject, html: str) -> Scroll:
    return await create_content_addressable_scroll(
        test_db, test_user, test_subject, title=html[:20], html_content=html
    )


async def test_copy_saves_the_file_and_words_of_an_earlier_paper(test_db, test_user, test_subject):
    html = "<html><body><p>Szemerédi regularity.</p></body></html>"
    paper = await _earlier_paper(test_db, test_user, test_subject, html)
    paper_id, key = paper.id, paper_file_key(paper.content_hash)
    storage = RecordingStorage()

    result = await copy_papers(test_db, storage)

    assert await storage.get(key) == html.encode()
    assert result.files_copied == [key]
    assert result.texts_added == 1
    stored = await test_db.scalar(select(Scroll.paper_text).where(Scroll.id == paper_id))
    assert stored == "Szemerédi regularity."


async def test_copy_saves_only_the_words_of_an_archive_paper(test_db, test_user, test_subject):
    paper = await _earlier_paper(test_db, test_user, test_subject, "<p>Archive words.</p>")
    paper.storage_type = "archive"
    await test_db.commit()
    paper_id = paper.id
    storage = RecordingStorage()

    result = await copy_papers(test_db, storage)

    assert storage.writes == []
    assert result.texts_added == 1
    stored = await test_db.scalar(select(Scroll.paper_text).where(Scroll.id == paper_id))
    assert stored == "Archive words."


async def test_copy_keeps_the_time_of_the_papers_last_change(test_db, test_user, test_subject):
    # The sitemap gives search engines this time as the paper's last change.
    paper = await _earlier_paper(test_db, test_user, test_subject, "<p>Words.</p>")
    paper_id = paper.id
    changed = select(Scroll.updated_at).where(Scroll.id == paper_id)
    before = await test_db.scalar(changed)

    result = await copy_papers(test_db, RecordingStorage())

    assert result.texts_added == 1
    assert await test_db.scalar(changed) == before


async def test_copy_leaves_an_existing_tigris_file_alone(test_db, test_user, test_subject):
    html = "<p>Already in Tigris.</p>"
    paper = await _earlier_paper(test_db, test_user, test_subject, html)
    storage = RecordingStorage()
    await storage.put(paper_file_key(paper.content_hash), html.encode())
    storage.writes.clear()

    result = await copy_papers(test_db, storage)

    assert storage.writes == []
    assert result.files_copied == []


async def test_a_second_copy_run_changes_nothing(test_db, test_user, test_subject):
    await _earlier_paper(test_db, test_user, test_subject, "<p>Run twice.</p>")
    storage = RecordingStorage()
    await copy_papers(test_db, storage)
    storage.writes.clear()

    result = await copy_papers(test_db, storage)

    assert storage.writes == []
    assert result.files_copied == []
    assert result.texts_added == 0


async def test_copy_stops_when_a_tigris_file_differs_from_the_database(
    test_db, test_user, test_subject
):
    await _earlier_paper(test_db, test_user, test_subject, "<p>Must match.</p>")

    with pytest.raises(CopyError, match="scrolls/"):
        await copy_papers(test_db, CorruptingStorage())


# The words are read only by search, inside the database


@contextmanager
def statements_returning_paper_text(test_db):
    engine = test_db.bind.sync_engine
    returned = []

    def record(conn, cursor, statement, parameters, context, executemany):
        columns = [column[0] for column in cursor.description or []]
        if any("paper_text" in column for column in columns):
            returned.append(columns)

    event.listen(engine, "after_cursor_execute", record)
    try:
        yield returned
    finally:
        event.remove(engine, "after_cursor_execute", record)


@pytest.mark.parametrize("path", ["/", "/search?q=Notes", "/api/v1/scrolls"])
async def test_pages_that_list_papers_do_not_read_their_words(
    client, test_db, test_user, test_subject, path
):
    paper = await _earlier_paper(test_db, test_user, test_subject, "<p>Notes body.</p>")
    paper.title = "Notes on words"
    paper.paper_text = "Notes body."
    await test_db.commit()

    with statements_returning_paper_text(test_db) as returned:
        response = await client.get(path)

    assert response.status_code == 200
    assert returned == []
