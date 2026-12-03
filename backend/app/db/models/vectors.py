"""雙影像特徵模型（_vits14 384 維與 _vitb14 768 維）之向量資料表（SPEC 4.6）。"""

from __future__ import annotations

from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, Double, ForeignKey, Index, Integer, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base


class SampleEmbeddingVits14(Base):
    __tablename__ = "sample_embedding_vits14"
    __table_args__ = (
        Index(
            "ix_sample_embedding_vits14_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    sample_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("sample_image.sample_id", ondelete="CASCADE"), primary_key=True
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(384), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ClassPrototypeVits14(Base):
    __tablename__ = "class_prototype_vits14"

    class_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("part_class.class_id"), primary_key=True
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(384), nullable=False)
    threshold: Mapped[float] = mapped_column(Double, nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False)


class DetectionEmbeddingVits14(Base):
    __tablename__ = "detection_embedding_vits14"
    __table_args__ = (
        Index(
            "ix_detection_embedding_vits14_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    detection_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("detection.detection_id", ondelete="CASCADE"), primary_key=True
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(384), nullable=False)


class SampleEmbeddingVitb14(Base):
    __tablename__ = "sample_embedding_vitb14"
    __table_args__ = (
        Index(
            "ix_sample_embedding_vitb14_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    sample_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("sample_image.sample_id", ondelete="CASCADE"), primary_key=True
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(768), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ClassPrototypeVitb14(Base):
    __tablename__ = "class_prototype_vitb14"

    class_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("part_class.class_id"), primary_key=True
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(768), nullable=False)
    threshold: Mapped[float] = mapped_column(Double, nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False)


class DetectionEmbeddingVitb14(Base):
    __tablename__ = "detection_embedding_vitb14"
    __table_args__ = (
        Index(
            "ix_detection_embedding_vitb14_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    detection_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("detection.detection_id", ondelete="CASCADE"), primary_key=True
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(768), nullable=False)


VECTOR_TABLES_BY_MODEL = {
    "dinov2_vits14": (
        SampleEmbeddingVits14,
        ClassPrototypeVits14,
        DetectionEmbeddingVits14,
    ),
    "dinov2_vitb14": (
        SampleEmbeddingVitb14,
        ClassPrototypeVitb14,
        DetectionEmbeddingVitb14,
    ),
}
