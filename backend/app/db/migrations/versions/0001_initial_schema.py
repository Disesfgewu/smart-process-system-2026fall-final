"""initial schema (19 relational tables + 6 vector tables)

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-02 22:30:00
"""

from __future__ import annotations

from alembic import op
import pgvector.sqlalchemy
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "part_class",
        sa.Column("class_id", sa.Integer(), sa.Identity(always=False), primary_key=True),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'active'")),
        sa.Column("merged_into", sa.Integer(), sa.ForeignKey("part_class.class_id"), nullable=True),
        sa.Column("dataset_object_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('active', 'merged')", name="ck_part_class_status"),
    )

    op.create_table(
        "sample_image",
        sa.Column("sample_id", sa.Integer(), sa.Identity(always=False), primary_key=True),
        sa.Column("class_id", sa.Integer(), sa.ForeignKey("part_class.class_id"), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False, unique=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("source IN ('dataset', 'user')", name="ck_sample_image_source"),
    )

    op.create_table(
        "expected_list",
        sa.Column("list_id", sa.Integer(), sa.Identity(always=False), primary_key=True),
        sa.Column("code", sa.Text(), nullable=False, unique=True),
        sa.Column("source_scene", sa.Integer(), nullable=True),
    )

    op.create_table(
        "expected_item",
        sa.Column("list_id", sa.Integer(), sa.ForeignKey("expected_list.list_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("class_id", sa.Integer(), sa.ForeignKey("part_class.class_id"), primary_key=True),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_expected_item_quantity"),
    )

    op.create_table(
        "uploaded_image",
        sa.Column("image_id", sa.Integer(), sa.Identity(always=False), primary_key=True),
        sa.Column("file_path", sa.Text(), nullable=False, unique=True),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "conversation",
        sa.Column("conversation_id", sa.Integer(), sa.Identity(always=False), primary_key=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "provider_credential",
        sa.Column("provider", sa.Text(), primary_key=True),
        sa.Column("key_encrypted", sa.LargeBinary(), nullable=False),
        sa.Column("saved_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("provider IN ('anthropic', 'nvidia', 'google')", name="ck_provider_credential_provider"),
    )

    op.create_table(
        "model",
        sa.Column("model_id", sa.Integer(), sa.Identity(always=False), primary_key=True),
        sa.Column("provider", sa.Text(), sa.ForeignKey("provider_credential.provider", ondelete="CASCADE"), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("dimension", sa.Integer(), nullable=True),
        sa.Column("supports_tools", sa.Boolean(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("listed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('chat', 'text_embedding', 'image_feature')", name="ck_model_kind"),
        sa.UniqueConstraint("provider", "name", "kind", name="uq_model_provider_name_kind", postgresql_nulls_not_distinct=True),
    )
    op.create_index(
        "uq_model_active_kind",
        "model",
        ["kind"],
        unique=True,
        postgresql_where=sa.text("is_active = true"),
    )

    op.create_table(
        "message",
        sa.Column("message_id", sa.Integer(), sa.Identity(always=False), primary_key=True),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("conversation.conversation_id", ondelete="CASCADE"), nullable=False),
        sa.Column("model_id", sa.Integer(), sa.ForeignKey("model.model_id", ondelete="SET NULL"), nullable=True),
        sa.Column("image_id", sa.Integer(), sa.ForeignKey("uploaded_image.image_id"), nullable=True),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("role IN ('user', 'assistant')", name="ck_message_role"),
    )

    op.create_table(
        "inspection",
        sa.Column("inspection_id", sa.Integer(), sa.Identity(always=False), primary_key=True),
        sa.Column("image_id", sa.Integer(), sa.ForeignKey("uploaded_image.image_id"), nullable=False),
        sa.Column("list_id", sa.Integer(), sa.ForeignKey("expected_list.list_id"), nullable=True),
        sa.Column("message_id", sa.Integer(), sa.ForeignKey("message.message_id", ondelete="SET NULL"), nullable=True),
        sa.Column("result", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("result IN ('match', 'mismatch', 'undetermined')", name="ck_inspection_result"),
    )

    op.create_table(
        "detection",
        sa.Column("detection_id", sa.Integer(), sa.Identity(always=False), primary_key=True),
        sa.Column("inspection_id", sa.Integer(), sa.ForeignKey("inspection.inspection_id", ondelete="CASCADE"), nullable=False),
        sa.Column("class_id", sa.Integer(), sa.ForeignKey("part_class.class_id"), nullable=True),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("similarity", sa.Double(), nullable=False),
        sa.Column("bbox_x", sa.Integer(), nullable=False),
        sa.Column("bbox_y", sa.Integer(), nullable=False),
        sa.Column("bbox_w", sa.Integer(), nullable=False),
        sa.Column("bbox_h", sa.Integer(), nullable=False),
        sa.Column("mask_path", sa.Text(), nullable=True),
        sa.Column("find_mode", sa.Text(), nullable=False),
        sa.CheckConstraint("decision IN ('known', 'uncertain', 'unseen')", name="ck_detection_decision"),
        sa.CheckConstraint("similarity >= 0 AND similarity <= 1", name="ck_detection_similarity"),
        sa.CheckConstraint("find_mode IN ('all', 'class', 'example')", name="ck_detection_find_mode"),
    )

    op.create_table(
        "candidate",
        sa.Column("candidate_id", sa.Integer(), sa.Identity(always=False), primary_key=True),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("nearest_class_id", sa.Integer(), sa.ForeignKey("part_class.class_id"), nullable=True),
        sa.Column("nearest_similarity", sa.Double(), nullable=True),
        sa.Column("result_class_id", sa.Integer(), sa.ForeignKey("part_class.class_id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('pending', 'approved', 'merged', 'rejected')", name="ck_candidate_status"),
    )

    op.create_table(
        "candidate_image",
        sa.Column("candidate_id", sa.Integer(), sa.ForeignKey("candidate.candidate_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("detection_id", sa.Integer(), sa.ForeignKey("detection.detection_id", ondelete="CASCADE"), primary_key=True),
    )

    op.create_table(
        "tool_setting",
        sa.Column("tool_name", sa.Text(), primary_key=True),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("effect", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.CheckConstraint("effect IN ('read', 'write')", name="ck_tool_setting_effect"),
    )

    op.create_table(
        "tool_call",
        sa.Column("call_id", sa.Integer(), sa.Identity(always=False), primary_key=True),
        sa.Column("message_id", sa.Integer(), sa.ForeignKey("message.message_id", ondelete="SET NULL"), nullable=True),
        sa.Column("tool_name", sa.Text(), sa.ForeignKey("tool_setting.tool_name"), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("arguments", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_reason", sa.Text(), nullable=True),
        sa.Column("fix_hint", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("attempt_no >= 1", name="ck_tool_call_attempt_no"),
        sa.CheckConstraint("status IN ('ok', 'error', 'held', 'denied')", name="ck_tool_call_status"),
    )

    op.create_table(
        "approval",
        sa.Column("approval_id", sa.Integer(), sa.Identity(always=False), primary_key=True),
        sa.Column("call_id", sa.Integer(), sa.ForeignKey("tool_call.call_id"), nullable=False, unique=True),
        sa.Column("candidate_id", sa.Integer(), sa.ForeignKey("candidate.candidate_id"), nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("action IN ('create_class', 'add_sample')", name="ck_approval_action"),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="ck_approval_status"),
    )

    op.create_table(
        "eval_task",
        sa.Column("task_id", sa.Integer(), sa.Identity(always=False), primary_key=True),
        sa.Column("image_id", sa.Integer(), sa.ForeignKey("uploaded_image.image_id"), nullable=True),
        sa.Column("task_type", sa.Text(), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("expected_tools", postgresql.JSONB(), nullable=False),
        sa.Column("expected_outcome", sa.Text(), nullable=False),
        sa.Column("source_file", sa.Text(), nullable=False),
        sa.CheckConstraint("task_type IN ('single', 'multi', 'write', 'refuse', 'recover')", name="ck_eval_task_type"),
    )

    op.create_table(
        "eval_run",
        sa.Column("run_id", sa.Integer(), sa.Identity(always=False), primary_key=True),
        sa.Column("model_id", sa.Integer(), sa.ForeignKey("model.model_id", ondelete="CASCADE"), nullable=False),
        sa.Column("with_skills", sa.Boolean(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "eval_result",
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("eval_run.run_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("eval_task.task_id"), primary_key=True),
        sa.Column("tool_correct", sa.Boolean(), nullable=False),
        sa.Column("completed", sa.Boolean(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("trace", postgresql.JSONB(), nullable=False),
    )

    for suffix, dim in (("vits14", 384), ("vitb14", 768)):
        op.create_table(
            f"sample_embedding_{suffix}",
            sa.Column("sample_id", sa.Integer(), sa.ForeignKey("sample_image.sample_id", ondelete="CASCADE"), primary_key=True),
            sa.Column("embedding", pgvector.sqlalchemy.Vector(dim), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index(
            f"ix_sample_embedding_{suffix}_hnsw",
            f"sample_embedding_{suffix}",
            ["embedding"],
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        )

        op.create_table(
            f"class_prototype_{suffix}",
            sa.Column("class_id", sa.Integer(), sa.ForeignKey("part_class.class_id"), primary_key=True),
            sa.Column("embedding", pgvector.sqlalchemy.Vector(dim), nullable=False),
            sa.Column("threshold", sa.Double(), nullable=False),
            sa.Column("sample_count", sa.Integer(), nullable=False),
        )

        op.create_table(
            f"detection_embedding_{suffix}",
            sa.Column("detection_id", sa.Integer(), sa.ForeignKey("detection.detection_id", ondelete="CASCADE"), primary_key=True),
            sa.Column("embedding", pgvector.sqlalchemy.Vector(dim), nullable=False),
        )
        op.create_index(
            f"ix_detection_embedding_{suffix}_hnsw",
            f"detection_embedding_{suffix}",
            ["embedding"],
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        )


def downgrade() -> None:
    for suffix in ("vitb14", "vits14"):
        op.drop_index(f"ix_detection_embedding_{suffix}_hnsw", table_name=f"detection_embedding_{suffix}")
        op.drop_table(f"detection_embedding_{suffix}")
        op.drop_table(f"class_prototype_{suffix}")
        op.drop_index(f"ix_sample_embedding_{suffix}_hnsw", table_name=f"sample_embedding_{suffix}")
        op.drop_table(f"sample_embedding_{suffix}")

    op.drop_table("eval_result")
    op.drop_table("eval_run")
    op.drop_table("eval_task")
    op.drop_table("approval")
    op.drop_table("tool_call")
    op.drop_table("tool_setting")
    op.drop_table("candidate_image")
    op.drop_table("candidate")
    op.drop_table("detection")
    op.drop_table("inspection")
    op.drop_table("message")
    op.drop_index("uq_model_active_kind", table_name="model")
    op.drop_table("model")
    op.drop_table("provider_credential")
    op.drop_table("conversation")
    op.drop_table("uploaded_image")
    op.drop_table("expected_item")
    op.drop_table("expected_list")
    op.drop_table("sample_image")
    op.drop_table("part_class")
