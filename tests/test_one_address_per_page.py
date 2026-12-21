"""Each Press page has one address that search engines index.

Search Console reported "Duplicate without user-selected canonical" for scroll.press:
www.scroll.press served a second copy of the whole site, and pages other than papers
named no canonical address. Paper pages already name their canonical address.
"""

import re

import pytest

from tests.conftest import create_content_addressable_scroll

BASE = "https://scroll.press"
CANONICAL = re.compile(r'<link rel="canonical" href="([^"]*)"')
NOINDEX = '<meta name="robots" content="noindex">'


def _canonicals(html: str) -> list[str]:
    return CANONICAL.findall(html)


# www.scroll.press


@pytest.mark.parametrize("path", ["/", "/about", "/2026/glee", "/search?q=graphs&page=2"])
async def test_www_sends_every_address_to_scroll_press(client, path):
    response = await client.get(path, headers={"host": "www.scroll.press"})

    assert response.status_code == 301
    assert response.headers["location"] == BASE + path


async def test_www_keeps_the_method_of_a_form_submission(client):
    response = await client.post("/login", headers={"host": "www.scroll.press"})

    assert response.status_code == 308
    assert response.headers["location"] == BASE + "/login"


@pytest.mark.parametrize(
    "host", ["scroll.press", "test", "abc123def456.scrollusercontent.eu", "scroll-press.fly.dev"]
)
async def test_other_hosts_are_not_redirected(client, host):
    response = await client.get("/about", headers={"host": host})

    assert response.status_code != 301


# Canonical addresses


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/about",
        "/how-it-works",
        "/contact",
        "/terms",
        "/privacy",
        "/legal",
        "/content-policy",
        "/roadmap",
        "/docs/quick-start",
        "/docs/faq",
        "/login",
        "/register",
    ],
)
async def test_pages_name_their_own_address_on_scroll_press(client, path):
    response = await client.get(path)

    assert response.status_code == 200
    assert _canonicals(response.text) == [BASE + path]


async def test_a_listing_filtered_by_subject_names_the_home_page(client):
    response = await client.get("/", params={"subject": "Mathematics"})

    assert response.status_code == 200
    assert _canonicals(response.text) == [BASE + "/"]


async def test_a_paper_page_names_one_address(client, test_db, test_user, test_subject):
    scroll = await create_content_addressable_scroll(test_db, test_user, test_subject)
    scroll.publication_year, scroll.slug = 2026, "one-address"
    await test_db.commit()

    response = await client.get("/2026/one-address/v1")

    assert response.status_code == 200
    assert _canonicals(response.text) == [BASE + "/2026/one-address"]


async def test_search_results_are_not_indexed(client):
    response = await client.get("/search", params={"q": "graphs"})

    assert response.status_code == 200
    assert NOINDEX in response.text
    assert _canonicals(response.text) == []


async def test_a_missing_page_names_no_address(client):
    response = await client.get("/no-such-page")

    assert response.status_code == 404
    assert _canonicals(response.text) == []
