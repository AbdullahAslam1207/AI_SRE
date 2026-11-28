"""baseline

Revision ID: 0001
Revises:
Create Date: 2026-11-28 22:10:26.318759

Empty on purpose: it proves the migration pipeline works end to end.
The first real tables (workflow engine) arrive in Phase 1.
"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
