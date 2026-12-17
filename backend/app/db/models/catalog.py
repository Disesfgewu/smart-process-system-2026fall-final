"""資料集、零件類別、樣本影像與工單資料表（SPEC 4.2；資料集為 0003 擴充）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, Integer, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base


class Dataset(Base):
    """零件資料集：類別與工單皆隸屬於一個資料集，同時間只有一個使用中。"""

    __tablename__ = "dataset"
    __table_args__ = (
        CheckConstraint("source IN ('builtin', 'zip', 'folder')", name="ck_dataset_source"),
        CheckConstraint("status IN ('importing', 'ready', 'failed')", name="ck_dataset_status"),
        Index("uq_dataset_single_active", "is_active", unique=True, postgresql_where=text("is_active = true")),
    )

    dataset_id: Mapped[int] = mapped_column(Integer, Identity(always=False), primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ready'"))
    status_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PartClass(Base):
    __tablename__ = "part_class"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'merged')", name="ck_part_class_status"),
    )

    class_id: Mapped[int] = mapped_column(Integer, Identity(always=False), primary_key=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'active'"))
    merged_into: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("part_class.class_id"), nullable=True
    )
    dataset_object_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dataset_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dataset.dataset_id"), nullable=False, index=True
    )
    source_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SampleImage(Base):
    __tablename__ = "sample_image"
    __table_args__ = (
        CheckConstraint("source IN ('dataset', 'user')", name="ck_sample_image_source"),
    )

    sample_id: Mapped[int] = mapped_column(Integer, Identity(always=False), primary_key=True)
    class_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("part_class.class_id"), nullable=False
    )
    file_path: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ExpectedList(Base):
    __tablename__ = "expected_list"

    list_id: Mapped[int] = mapped_column(Integer, Identity(always=False), primary_key=True)
    code: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    source_scene: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dataset_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dataset.dataset_id"), nullable=False, index=True
    )


class ExpectedItem(Base):
    __tablename__ = "expected_item"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_expected_item_quantity"),
    )

    list_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("expected_list.list_id", ondelete="CASCADE"), primary_key=True
    )
    class_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("part_class.class_id"), primary_key=True
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
