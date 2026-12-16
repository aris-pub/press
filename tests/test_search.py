"""What Press's search finds, and in what order.

These tests describe search as readers use it. They pass while search reads the stored
paper HTML, and they must keep passing once search reads the paper's plain text instead.

Tests marked postgres_only depend on Postgres word matching (for example, "graphs"
finds "graph", and the words of a query may be far apart in a paper). The SQLite
database used for local runs does not have it. CI runs the whole file on Postgres.
"""

from datetime import datetime, timedelta, timezone
import re
import uuid

import pytest
from sqlalchemy import func, select

from app.models.scroll import Scroll
from tests.conftest import TEST_DATABASE_URL, create_content_addressable_scroll

postgres_only = pytest.mark.skipif(
    "sqlite" in TEST_DATABASE_URL, reason="needs Postgres word matching"
)


def _page(body: str) -> str:
    return f"<!DOCTYPE html><html><head><title>Paper</title></head><body>{body}</body></html>"


async def _paper(
    test_db,
    test_user,
    test_subject,
    *,
    title: str = "Untitled study",
    authors: str = "A. Author",
    abstract: str = "A short abstract.",
    body: str = "<p>Plain text.</p>",
) -> Scroll:
    # The comment keeps each paper's content hash distinct, so tests do not depend on
    # how Press handles two uploads of the same file.
    html = _page(f"<!-- {uuid.uuid4().hex} -->{body}")
    return await create_content_addressable_scroll(
        test_db,
        test_user,
        test_subject,
        title=title,
        authors=authors,
        abstract=abstract,
        html_content=html,
    )


async def _search(client, query: str) -> list[str]:
    """Return the url_hash of each result, in the order listed on the page."""
    response = await client.get("/search", params={"q": query})
    assert response.status_code == 200
    return re.findall(
        r'class="preview search-result".*?href="/scroll/([^"]+)"', response.text, re.S
    )


# Where search looks


async def test_finds_a_word_in_the_title(client, test_db, test_user, test_subject):
    paper = await _paper(test_db, test_user, test_subject, title="Percolation on random graphs")
    await _paper(test_db, test_user, test_subject)

    assert await _search(client, "percolation") == [paper.url_hash]


async def test_finds_a_word_in_the_authors(client, test_db, test_user, test_subject):
    paper = await _paper(test_db, test_user, test_subject, authors="Ada Lovelace, C. Babbage")
    await _paper(test_db, test_user, test_subject)

    assert await _search(client, "Lovelace") == [paper.url_hash]


async def test_finds_a_word_in_the_abstract(client, test_db, test_user, test_subject):
    paper = await _paper(
        test_db, test_user, test_subject, abstract="We bound the chromatic number."
    )
    await _paper(test_db, test_user, test_subject)

    assert await _search(client, "chromatic") == [paper.url_hash]


@pytest.mark.parametrize(
    "body",
    [
        "<p>The Hausdorff dimension of the set.</p>",
        "<h2>Hausdorff dimension</h2>",
        "<ul><li>first</li><li>Hausdorff dimension</li></ul>",
        "<table><tr><td>Hausdorff</td><td>1.26</td></tr></table>",
        "<figure><img src='a.png' alt=''><figcaption>Hausdorff dimension</figcaption></figure>",
        "<p>The <em>Hausdorff</em> dimension.</p>",
        "<p>See <a href='https://example.org'>Hausdorff</a>.</p>",
        "<div><section><blockquote><span>Hausdorff</span></blockquote></section></div>",
        "<aside class='footnote'>Hausdorff, 1918.</aside>",
    ],
    ids=["paragraph", "heading", "list", "table", "caption", "emphasis", "link", "nested", "note"],
)
async def test_finds_a_word_that_appears_only_in_the_paper_text(
    client, test_db, test_user, test_subject, body
):
    paper = await _paper(test_db, test_user, test_subject, body=body)
    await _paper(test_db, test_user, test_subject)

    assert await _search(client, "Hausdorff") == [paper.url_hash]


async def test_finds_a_word_in_a_paper_uploaded_as_an_archive(
    client, test_db, test_user, test_subject
):
    paper = await _paper(test_db, test_user, test_subject, body="<p>Kuratowski's theorem.</p>")
    paper.storage_type = "archive"
    await test_db.commit()

    assert await _search(client, "Kuratowski") == [paper.url_hash]


async def test_finds_a_word_in_a_long_paper(client, test_db, test_user, test_subject):
    filler = "<p>" + "The proof continues by induction. " * 20000 + "</p>"
    paper = await _paper(
        test_db, test_user, test_subject, body=filler + "<p>Finally, Szemeredi.</p>"
    )

    assert await _search(client, "Szemeredi") == [paper.url_hash]


# How words match


async def test_ignores_letter_case(client, test_db, test_user, test_subject):
    paper = await _paper(test_db, test_user, test_subject, body="<p>algebraic topology</p>")

    assert await _search(client, "TOPOLOGY") == [paper.url_hash]


async def test_finds_the_start_of_a_word_in_the_paper_text(
    client, test_db, test_user, test_subject
):
    paper = await _paper(test_db, test_user, test_subject, body="<p>The eigenvalues are real.</p>")

    assert await _search(client, "eigenval") == [paper.url_hash]


async def test_finds_a_singular_word_written_in_the_plural(
    client, test_db, test_user, test_subject
):
    paper = await _paper(test_db, test_user, test_subject, body="<p>Random graphs.</p>")

    assert await _search(client, "graph") == [paper.url_hash]


@postgres_only
async def test_finds_a_plural_word_written_in_the_singular(
    client, test_db, test_user, test_subject
):
    paper = await _paper(test_db, test_user, test_subject, body="<p>Every planar graph.</p>")

    assert await _search(client, "graphs") == [paper.url_hash]


@postgres_only
async def test_finds_two_words_that_are_far_apart_in_the_paper_text(
    client, test_db, test_user, test_subject
):
    paper = await _paper(
        test_db,
        test_user,
        test_subject,
        body="<p>The spectral theorem holds.</p><p>It covers all symmetric matrices.</p>",
    )

    assert await _search(client, "spectral matrices") == [paper.url_hash]


async def test_does_not_find_a_paper_that_lacks_one_of_the_words(
    client, test_db, test_user, test_subject
):
    await _paper(test_db, test_user, test_subject, body="<p>The spectral theorem.</p>")

    assert await _search(client, "spectral zebra") == []


async def test_finds_words_with_accents(client, test_db, test_user, test_subject):
    paper = await _paper(test_db, test_user, test_subject, body="<p>Turán's theorem.</p>")

    assert await _search(client, "Turán") == [paper.url_hash]


async def test_finds_a_name_with_an_apostrophe(client, test_db, test_user, test_subject):
    paper = await _paper(test_db, test_user, test_subject, authors="Siobhan O'Brien")

    assert await _search(client, "O'Brien") == [paper.url_hash]


@pytest.mark.parametrize(
    "query",
    ["'", '"', "%", "_", "\\", "100%", "a_b", "'; DROP TABLE scrolls; --", "(", "!", "&", "|"],
)
async def test_queries_with_special_characters_do_not_fail(
    client, test_db, test_user, test_subject, query
):
    await _paper(test_db, test_user, test_subject, title="Ramsey numbers")

    response = await client.get("/search", params={"q": query})

    assert response.status_code == 200
    assert await _search(client, "Ramsey") != []


# Which papers are listed


async def test_does_not_list_a_paper_that_is_still_a_preview(
    client, test_db, test_user, test_subject
):
    paper = await _paper(test_db, test_user, test_subject, body="<p>Banach spaces.</p>")
    paper.status = "preview"
    await test_db.commit()

    assert await _search(client, "Banach") == []


async def test_lists_only_the_latest_version_of_a_paper(client, test_db, test_user, test_subject):
    series = uuid.uuid4()
    first = await _paper(test_db, test_user, test_subject, body="<p>Zermelo and Fraenkel.</p>")
    latest = await _paper(test_db, test_user, test_subject, body="<p>Fraenkel only.</p>")
    first.scroll_series_id, first.version = series, 1
    latest.scroll_series_id, latest.version = series, 2
    await test_db.commit()

    assert await _search(client, "Fraenkel") == [latest.url_hash]
    assert await _search(client, "Zermelo") == []


# Order and number of results


@postgres_only
async def test_lists_a_title_match_before_a_match_in_the_paper_text(
    client, test_db, test_user, test_subject
):
    in_title = await _paper(test_db, test_user, test_subject, title="Manifolds with boundary")
    in_text = await _paper(test_db, test_user, test_subject, body="<p>Smooth manifolds.</p>")
    # The text match is newer, so newest-first order alone would list it first.
    in_title.created_at = datetime.now(timezone.utc) - timedelta(days=1)
    await test_db.commit()

    assert await _search(client, "manifolds") == [in_title.url_hash, in_text.url_hash]


async def test_lists_equal_matches_newest_first(client, test_db, test_user, test_subject):
    older = await _paper(test_db, test_user, test_subject, body="<p>Lattice packings.</p>")
    newer = await _paper(test_db, test_user, test_subject, body="<p>Lattice coverings.</p>")
    older.created_at = datetime.now(timezone.utc) - timedelta(days=2)
    newer.created_at = datetime.now(timezone.utc) - timedelta(days=1)
    await test_db.commit()

    assert await _search(client, "lattice") == [newer.url_hash, older.url_hash]


async def test_lists_at_most_fifty_results(client, test_db, test_user, test_subject):
    for _ in range(51):
        await _paper(test_db, test_user, test_subject, body="<p>Cohomology.</p>")
    total = await test_db.scalar(select(func.count()).select_from(Scroll))
    assert total == 51

    assert len(await _search(client, "cohomology")) == 50
