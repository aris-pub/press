#!/usr/bin/env python3
"""Save the file and the words of every paper uploaded before keep_paper existed.

New uploads save each single-file paper's HTML to Tigris and the paper's words to
Scroll.paper_text (app.papers.keep_paper). This script does the same for earlier papers,
reading their HTML from the database one last time. It checks each copy by reading it
back, never replaces a file that Tigris already has, and can be run again safely.

Run once on production after the deploy:
    fly ssh console -a scroll-press -C "python scripts/copy_papers_to_tigris.py"
"""

import asyncio
from dataclasses import dataclass, field
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select, update  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.models.scroll import Scroll  # noqa: E402
from app.papers import load_paper, paper_file_key, paper_text  # noqa: E402
from app.storage.backend import StorageBackend  # noqa: E402


class CopyError(Exception):
    pass


@dataclass
class CopyResult:
    files_copied: list[str] = field(default_factory=list)
    texts_added: int = 0


async def copy_papers(db: AsyncSession, storage: StorageBackend) -> CopyResult:
    result = CopyResult()
    rows = (
        await db.execute(
            select(Scroll.id, Scroll.content_hash, Scroll.storage_type, Scroll.paper_text)
        )
    ).all()

    for scroll_id, content_hash, storage_type, words in rows:
        key = paper_file_key(content_hash)
        needs_file = storage_type != "archive" and not await storage.exists(key)
        if not needs_file and words is not None:
            continue

        html = await load_paper(db, scroll_id)
        if needs_file:
            data = html.encode("utf-8")
            await storage.put(key, data, content_type="text/html")
            stored = await storage.get(key)
            if hashlib.sha256(stored).digest() != hashlib.sha256(data).digest():
                raise CopyError(f"The Tigris copy {key} differs from the database")
            result.files_copied.append(key)
        if words is None:
            # The paper itself does not change, so the time of its last change must not
            # either: the sitemap gives that time to search engines.
            await db.execute(
                update(Scroll)
                .where(Scroll.id == scroll_id)
                .values(paper_text=paper_text(html), updated_at=Scroll.updated_at)
            )
            await db.commit()
            result.texts_added += 1

    return result


async def main() -> None:
    from app.database import AsyncSessionLocal
    from app.storage import get_storage

    async with AsyncSessionLocal() as db:
        result = await copy_papers(db, get_storage())
    print(f"Copied {len(result.files_copied)} paper files to Tigris.")
    for key in result.files_copied:
        print(f"- {key}")
    print(f"Saved the words of {result.texts_added} papers.")


if __name__ == "__main__":
    asyncio.run(main())
