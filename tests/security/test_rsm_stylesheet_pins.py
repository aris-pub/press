# ruff: noqa: F811 (fixtures are imported from the groundwork tests)
"""Old RSM papers are served with RSM's stylesheet pinned to one commit.

Six papers built with early RSM link to the stylesheet on RSM's main branch, so every
change to that stylesheet restyled them, and by December 2026 they looked broken. Press
swaps the branch for the commit that was current when each paper was created. The swap
happens as the paper is served. The stored file and the download are never changed.
"""

import re

import pytest
import pytest_asyncio

from app.paper_bridge import BRIDGE_SCRIPT, paper_etag, prepare_paper_html
from app.rsm_stylesheet_pins import PINNED_RSM_COMMITS, pin_rsm_stylesheet
from tests.security.test_groundwork_headers import (  # noqa: F401
    CONTENT_HASH,
    patched_storage,
    published_archive,
    raw_client,
    storage,
)

ON_MAIN = "https://cdn.jsdelivr.net/gh/aris-pub/rsm@main/braiid/braiid.css"
COMMIT = "e86e5cda56b8531ae05cac6da4bfa90289878d7b"
PINNED = f"https://cdn.jsdelivr.net/gh/aris-pub/rsm@{COMMIT}/braiid/braiid.css"
PAPER = (
    "<!DOCTYPE html><html><head>"
    f'<link rel="stylesheet" type="text/css" href="{ON_MAIN}" />'
    "</head><body><p>pin-marker</p></body></html>"
)


@pytest.fixture
def pinned(monkeypatch):
    """Pin a scroll for one test. Returns a function that takes the scroll's url_hash."""

    def pin(url_hash):
        monkeypatch.setitem(PINNED_RSM_COMMITS, url_hash, COMMIT)

    return pin


@pytest_asyncio.fixture
async def old_rsm_scroll(test_db, test_user, test_subject):
    from tests.conftest import create_content_addressable_scroll

    scroll = await create_content_addressable_scroll(
        test_db, test_user, test_subject, title="Old RSM", html_content=PAPER
    )
    scroll.publication_year = 2026
    scroll.slug = "old-rsm"
    await test_db.commit()
    return scroll


def test_a_listed_paper_gets_its_commit(pinned):
    pinned("abc123abc123")

    assert (
        pin_rsm_stylesheet(PAPER.encode(), "abc123abc123")
        == PAPER.replace(ON_MAIN, PINNED).encode()
    )


def test_a_paper_that_is_not_listed_is_unchanged():
    assert pin_rsm_stylesheet(PAPER.encode(), "abc123abc123") == PAPER.encode()
    assert pin_rsm_stylesheet(PAPER.encode(), None) == PAPER.encode()


def test_the_six_old_rsm_papers_are_listed_with_full_commit_hashes():
    assert set(PINNED_RSM_COMMITS) == {
        "5ad25f0c0d6c",
        "9bf73ea5ee86",
        "74f8605ec05c",
        "413669028f65",
        "d777d2bda4b2",
        "a53f35091073",
    }
    assert all(re.fullmatch(r"[0-9a-f]{40}", commit) for commit in PINNED_RSM_COMMITS.values())


def test_prepared_paper_is_pinned_and_has_the_bridge(pinned):
    pinned("abc123abc123")

    served = prepare_paper_html(PAPER, "abc123abc123")

    assert PINNED.encode() in served
    assert ON_MAIN.encode() not in served
    assert BRIDGE_SCRIPT in served


def test_a_pinned_paper_has_its_own_cache_tag(pinned):
    """Browsers and Cloudflare hold the paper under its tag, so the tag must change when
    a pin is added or moved, or they keep the copy with the old stylesheet link."""
    before = paper_etag("somehash", "abc123abc123")
    pinned("abc123abc123")

    assert paper_etag("somehash", "abc123abc123") != before
    assert before == paper_etag("somehash")


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/scroll/{hash}/paper", "/2026/old-rsm/paper"])
async def test_inline_paper_is_served_pinned(raw_client, old_rsm_scroll, pinned, path):
    pinned(old_rsm_scroll.url_hash)

    response = await raw_client.get(path.format(hash=old_rsm_scroll.url_hash))

    assert response.status_code == 200
    assert PINNED in response.text
    assert ON_MAIN not in response.text
    assert response.headers["etag"] == paper_etag(
        old_rsm_scroll.content_hash, old_rsm_scroll.url_hash
    )


@pytest.mark.asyncio
async def test_inline_paper_that_is_not_listed_is_served_as_stored(raw_client, old_rsm_scroll):
    response = await raw_client.get(f"/scroll/{old_rsm_scroll.url_hash}/paper")

    assert response.status_code == 200
    assert ON_MAIN in response.text
    assert response.headers["etag"] == paper_etag(old_rsm_scroll.content_hash)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path", ["/scroll/{hash}/download", "/scroll/{hash}/raw", "/api/v1/scrolls/{hash}/content"]
)
async def test_the_stored_file_is_handed_out_unchanged(raw_client, old_rsm_scroll, pinned, path):
    pinned(old_rsm_scroll.url_hash)

    response = await raw_client.get(path.format(hash=old_rsm_scroll.url_hash))

    assert response.status_code == 200
    assert COMMIT.encode() not in response.content


@pytest.mark.asyncio
async def test_download_is_byte_for_byte_the_upload(raw_client, old_rsm_scroll, pinned):
    pinned(old_rsm_scroll.url_hash)

    response = await raw_client.get(f"/scroll/{old_rsm_scroll.url_hash}/download")

    assert response.text == PAPER


@pytest.mark.asyncio
async def test_archive_entry_page_is_served_pinned(
    raw_client, published_archive, patched_storage, pinned
):
    await patched_storage.put(f"scrolls/{CONTENT_HASH}/index.html", PAPER.encode(), "text/html")
    pinned(CONTENT_HASH)

    response = await raw_client.get(f"/scroll/{CONTENT_HASH}/paper/")

    assert response.status_code == 200
    assert PINNED in response.text
    assert ON_MAIN not in response.text
    assert response.headers["etag"] == paper_etag(CONTENT_HASH, CONTENT_HASH)


@pytest.mark.asyncio
async def test_other_archive_html_files_are_served_pinned(
    raw_client, published_archive, patched_storage, pinned
):
    await patched_storage.put(f"scrolls/{CONTENT_HASH}/page2.html", PAPER.encode(), "text/html")
    pinned(CONTENT_HASH)

    response = await raw_client.get(f"/scroll/{CONTENT_HASH}/paper/page2.html")

    assert response.status_code == 200
    assert PINNED in response.text
    assert ON_MAIN not in response.text
