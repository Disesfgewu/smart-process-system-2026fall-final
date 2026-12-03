"""服務金鑰、模型清單與評測資料表（SPEC 4.5）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base


class ProviderCredential(Base):
    __tablename__ = "provider_credential"
    __table_args__ = (
        CheckConstraint(
            "provider IN ('anthropic', 'nvidia', 'google')",
            name="ck_provider_credential_provider",
        ),
    )

    provider: Mapped[str] = mapped_column(Text, primary_key=True)
    key_encrypted: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    saved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ModelEntry(Base):
    __tablename__ = "model"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('chat', 'text_embedding', 'image_feature')",
            name="ck_model_kind",
        ),
        UniqueConstraint(
            "provider",
            "name",
            "kind",
            name="uq_model_provider_name_kind",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "uq_model_active_kind",
            "kind",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
    )

    model_id: Mapped[int] = mapped_column(Integer, Identity(always=False), primary_key=True)
    provider: Mapped[str | None] = mapped_column(
        Text, ForeignKey("provider_credential.provider", ondelete="CASCADE"), nullable=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    dimension: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supports_tools: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    listed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class EvalTask(Base):
    __tablename__ = "eval_task"
    __table_args__ = (
        CheckConstraint(
            "task_type IN ('single', 'multi', 'write', 'refuse', 'recover')",
            name="ck_eval_task_type",
        ),
    )

    task_id: Mapped[int] = mapped_column(Integer, Identity(always=False), primary_key=True)
    image_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("uploaded_image.image_id"), nullable=True
    )
    task_type: Mapped[str] = mapped_column(Text, nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    expected_tools: Mapped[list[Any] | dict[str, Any]] = mapped_column(JSONB, nullable=False)
    expected_outcome: Mapped[str] = mapped_column(Text, nullable=False)
    source_file: Mapped[str] = mapped_column(Text, nullable=False)


class EvalRun(Base):
    __tablename__ = "eval_run"

    run_id: Mapped[int] = mapped_column(Integer, Identity(always=False), primary_key=True)
    model_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("model.model_id", ondelete="CASCADE"), nullable=False
    )
    with_skills: Mapped[bool] = mapped_column(Boolean, nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EvalResult(Base):
    __tablename__ = "eval_result"

    run_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("eval_run.run_id", ondelete="CASCADE"), primary_key=True
    )
    task_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("eval_task.task_id"), primary_key=True
    )
    tool_correct: Mapped[bool] = mapped_column(Boolean, nullable=False)
    completed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    trace: Mapped[list[Any] | dict[str, Any]] = mapped_column(JSONB, nullable=False)
