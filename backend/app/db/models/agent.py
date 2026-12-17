"""對話、工具與人工核准資料表（SPEC 4.4）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Integer, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base


class Conversation(Base):
    __tablename__ = "conversation"

    conversation_id: Mapped[int] = mapped_column(Integer, Identity(always=False), primary_key=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Message(Base):
    __tablename__ = "message"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="ck_message_role"),
    )

    message_id: Mapped[int] = mapped_column(Integer, Identity(always=False), primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("conversation.conversation_id", ondelete="CASCADE"), nullable=False
    )
    model_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("model.model_id", ondelete="SET NULL"), nullable=True
    )
    image_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("uploaded_image.image_id"), nullable=True
    )
    role: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ToolSetting(Base):
    __tablename__ = "tool_setting"
    __table_args__ = (
        CheckConstraint("effect IN ('read', 'write')", name="ck_tool_setting_effect"),
    )

    tool_name: Mapped[str] = mapped_column(Text, primary_key=True)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    effect: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))


class ToolCall(Base):
    __tablename__ = "tool_call"
    __table_args__ = (
        CheckConstraint("attempt_no >= 1", name="ck_tool_call_attempt_no"),
        CheckConstraint("status IN ('ok', 'error', 'held', 'denied')", name="ck_tool_call_status"),
    )

    call_id: Mapped[int] = mapped_column(Integer, Identity(always=False), primary_key=True)
    message_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("message.message_id", ondelete="SET NULL"), nullable=True
    )
    tool_name: Mapped[str] = mapped_column(
        Text, ForeignKey("tool_setting.tool_name"), nullable=False
    )
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    error_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    fix_hint: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Approval(Base):
    __tablename__ = "approval"
    __table_args__ = (
        CheckConstraint("action IN ('create_class', 'add_sample')", name="ck_approval_action"),
        CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="ck_approval_status"),
    )

    approval_id: Mapped[int] = mapped_column(Integer, Identity(always=False), primary_key=True)
    call_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("tool_call.call_id"), unique=True, nullable=False
    )
    candidate_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("candidate.candidate_id"), nullable=True
    )
    action: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
