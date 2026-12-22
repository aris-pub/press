"""The one place that reads a paper's HTML from where it is stored.

Some papers are over 10 MB, and every read of the HTML from the database is Supabase
egress. Scroll.html_content is therefore never loaded together with a scroll, and code
that needs the HTML calls load_paper.

Paper files are moving to Tigris (bead prs-nk3). New uploads already save the file to
Tigris, and the paper's words to Scroll.paper_text for search, through keep_paper.
"""

import re
import uuid

from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.scroll import Scroll

# Elements that a browser draws on a new line. Their text is separated by a space, so
# that "<li>a</li><li>b</li>" gives two words, while inline elements such as <em> do not
# split a word.
_BLOCKS = frozenset(
    "address article aside blockquote br caption dd details div dl dt fieldset "
    "figcaption figure footer form h1 h2 h3 h4 h5 h6 header hr li main nav ol p pre "
    "section summary table tbody td tfoot th thead tr ul".split()
)
_NOT_SHOWN = ("head", "script", "style", "template", "noscript")


async def load_paper(db: AsyncSession, scroll_id: uuid.UUID) -> str:
    """Return the HTML of the scroll with this id."""
    result = await db.execute(select(Scroll.html_content).where(Scroll.id == scroll_id))
    return result.scalar_one()


def paper_file_key(content_hash: str) -> str:
    """Where Tigris keeps the HTML of a single-file paper."""
    return f"scrolls/{content_hash}/index.html"


def paper_text(html: str) -> str:
    """Return the words of a paper as a reader sees them, for search."""
    soup = BeautifulSoup(html, "lxml")
    for element in soup.find_all(_NOT_SHOWN):
        element.decompose()
    for element in soup.find_all(_BLOCKS):
        element.insert_before(" ")
        element.insert_after(" ")
    return re.sub(r"\s+", " ", soup.get_text()).strip()


async def keep_paper(scroll: Scroll, html: str) -> None:
    """Save the paper's words on the scroll, and a single-file paper's HTML to Tigris.

    Call before the scroll is committed, so that a failed write to Tigris stops the
    upload instead of leaving a scroll with no paper file. Archive papers already have
    their files in Tigris.

    The scroll must be a preview or a new scroll, never a published one. Its key can then
    hold only its own file or one left by a cancelled preview. The content hash ignores
    line endings, so that file can differ from this upload and is replaced.
    """
    from app.storage import get_storage

    scroll.paper_text = paper_text(html)
    if scroll.storage_type == "archive":
        return
    await get_storage().put(
        paper_file_key(scroll.content_hash), html.encode("utf-8"), content_type="text/html"
    )
