"""照片、檢驗、偵測與新類別候選資料表（SPEC 4.3）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Double, ForeignKey, Identity, Integer, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base


class UploadedImage(Base):
    __tablename__ = "uploaded_image"

    image_id: Mapped[int] = mapped_column(Integer, Identity(always=False), primary_key=True)
    file_path: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Inspection(Base):
    __tablename__ = "inspection"
    __table_args__ = (
        CheckConstraint(
            "result IN ('match', 'mismatch', 'undetermined')",
            name="ck_inspection_result",
        ),
    )

    inspection_id: Mapped[int] = mapped_column(Integer, Identity(always=False), primary_key=True)
    image_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("uploaded_image.image_id"), nullable=False
    )
    list_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("expected_list.list_id"), nullable=True
    )
    message_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("message.message_id", ondelete="SET NULL"), nullable=True
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_counts: Mapped[dict[str, int] | None] = mapped_column(JSONB, nullable=True)
    confirmed_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    result: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Detection(Base):
    __tablename__ = "detection"
    __table_args__ = (
        CheckConstraint("decision IN ('known', 'uncertain', 'unseen')", name="ck_detection_decision"),
        CheckConstraint("similarity >= 0 AND similarity <= 1", name="ck_detection_similarity"),
        CheckConstraint("find_mode IN ('all', 'class', 'example')", name="ck_detection_find_mode"),
    )

    detection_id: Mapped[int] = mapped_column(Integer, Identity(always=False), primary_key=True)
    inspection_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("inspection.inspection_id", ondelete="CASCADE"), nullable=False
    )
    class_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("part_class.class_id"), nullable=True
    )
    decision: Mapped[str] = mapped_column(Text, nullable=False)
    similarity: Mapped[float] = mapped_column(Double, nullable=False)
    bbox_x: Mapped[int] = mapped_column(Integer, nullable=False)
    bbox_y: Mapped[int] = mapped_column(Integer, nullable=False)
    bbox_w: Mapped[int] = mapped_column(Integer, nullable=False)
    bbox_h: Mapped[int] = mapped_column(Integer, nullable=False)
    mask_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    find_mode: Mapped[str] = mapped_column(Text, nullable=False)


class Candidate(Base):
    __tablename__ = "candidate"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'merged', 'rejected')",
            name="ck_candidate_status",
        ),
    )

    candidate_id: Mapped[int] = mapped_column(Integer, Identity(always=False), primary_key=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    nearest_class_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("part_class.class_id"), nullable=True
    )
    nearest_similarity: Mapped[float | None] = mapped_column(Double, nullable=True)
    result_class_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("part_class.class_id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CandidateImage(Base):
    __tablename__ = "candidate_image"

    candidate_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("candidate.candidate_id", ondelete="CASCADE"), primary_key=True
    )
    detection_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("detection.detection_id", ondelete="CASCADE"), primary_key=True
    )
