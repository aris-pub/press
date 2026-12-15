"""The one place that reads a paper's HTML from where it is stored.

Some papers are over 10 MB, and every read of the HTML from the database is Supabase
egress. Scroll.html_content is therefore never loaded together with a scroll, and code
that needs the HTML calls load_paper.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.scroll import Scroll


async def load_paper(db: AsyncSession, scroll_id: uuid.UUID) -> str:
    """Return the HTML of the scroll with this id."""
    result = await db.execute(select(Scroll.html_content).where(Scroll.id == scroll_id))
    return result.scalar_one()
