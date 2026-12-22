"""add paper_text to scrolls

Revision ID: a3d9e5c71b42
Revises: f8c4bec6e223
Create Date: 2026-12-17 10:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a3d9e5c71b42"
down_revision: Union[str, Sequence[str], None] = "f8c4bec6e223"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # The words of the paper, for search, once the paper file lives only in Tigris.
    # Null for papers uploaded before this column, until
    # scripts/copy_papers_to_tigris.py fills it in.
    op.add_column("scrolls", sa.Column("paper_text", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("scrolls", "paper_text")
