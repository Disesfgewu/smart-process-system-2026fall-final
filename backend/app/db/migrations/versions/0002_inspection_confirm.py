"""Add manual inspection confirmation fields."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0002_inspection_confirm"
# The existing initial migration declares revision="0001_initial".
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("inspection", sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("inspection", sa.Column("confirmed_counts", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("inspection", sa.Column("confirmed_note", sa.Text(), nullable=True))


def downgrade() -> None:
    for name in ("confirmed_note", "confirmed_counts", "confirmed_at"):
        op.drop_column("inspection", name)
