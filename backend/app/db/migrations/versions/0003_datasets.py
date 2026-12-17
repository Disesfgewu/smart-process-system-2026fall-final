"""Add dataset table; part classes and work orders belong to a dataset."""
from alembic import op
import sqlalchemy as sa

revision = "0003_datasets"
down_revision = "0002_inspection_confirm"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dataset",
        sa.Column("dataset_id", sa.Integer(), sa.Identity(always=False), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False, unique=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'ready'")),
        sa.Column("status_message", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("source IN ('builtin', 'zip', 'folder')", name="ck_dataset_source"),
        sa.CheckConstraint("status IN ('importing', 'ready', 'failed')", name="ck_dataset_status"),
    )
    op.create_index(
        "uq_dataset_single_active",
        "dataset",
        ["is_active"],
        unique=True,
        postgresql_where=sa.text("is_active = true"),
    )
    # 既有資料全部歸入內建 T-LESS 資料集並設為使用中
    op.execute(
        "INSERT INTO dataset (name, description, source, status, is_active) "
        "VALUES ('T-LESS', 'T-LESS 工業零件資料集（內建）', 'builtin', 'ready', true)"
    )

    op.add_column("part_class", sa.Column("dataset_id", sa.Integer(), nullable=True))
    op.add_column("part_class", sa.Column("source_label", sa.Text(), nullable=True))
    op.add_column("expected_list", sa.Column("dataset_id", sa.Integer(), nullable=True))
    backfill = "(SELECT dataset_id FROM dataset WHERE name = 'T-LESS')"
    op.execute(f"UPDATE part_class SET dataset_id = {backfill}")
    op.execute(f"UPDATE expected_list SET dataset_id = {backfill}")
    for table in ("part_class", "expected_list"):
        op.alter_column(table, "dataset_id", nullable=False)
        op.create_foreign_key(f"fk_{table}_dataset", table, "dataset", ["dataset_id"], ["dataset_id"])
        op.create_index(f"ix_{table}_dataset_id", table, ["dataset_id"])


def downgrade() -> None:
    for table in ("expected_list", "part_class"):
        op.drop_index(f"ix_{table}_dataset_id", table_name=table)
        op.drop_constraint(f"fk_{table}_dataset", table, type_="foreignkey")
        op.drop_column(table, "dataset_id")
    op.drop_column("part_class", "source_label")
    op.drop_index("uq_dataset_single_active", table_name="dataset")
    op.drop_table("dataset")
