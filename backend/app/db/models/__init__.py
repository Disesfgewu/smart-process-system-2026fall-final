"""統一匯出所有資料庫模型（維持 app.db.models 相容介面）。"""

from app.db.models.agent import Approval, Conversation, Message, ToolCall, ToolSetting
from app.db.models.base import Base
from app.db.models.catalog import Dataset, ExpectedItem, ExpectedList, PartClass, SampleImage
from app.db.models.eval_models import (
    EvalResult,
    EvalRun,
    EvalTask,
    ModelEntry,
    ProviderCredential,
)
from app.db.models.inspection import (
    Candidate,
    CandidateImage,
    Detection,
    Inspection,
    UploadedImage,
)
from app.db.models.vectors import (
    VECTOR_TABLES_BY_MODEL,
    ClassPrototypeVitb14,
    ClassPrototypeVits14,
    DetectionEmbeddingVitb14,
    DetectionEmbeddingVits14,
    SampleEmbeddingVitb14,
    SampleEmbeddingVits14,
)

__all__ = [
    "Approval",
    "Base",
    "Candidate",
    "CandidateImage",
    "ClassPrototypeVitb14",
    "ClassPrototypeVits14",
    "Conversation",
    "Dataset",
    "Detection",
    "DetectionEmbeddingVitb14",
    "DetectionEmbeddingVits14",
    "EvalResult",
    "EvalRun",
    "EvalTask",
    "ExpectedItem",
    "ExpectedList",
    "Inspection",
    "Message",
    "ModelEntry",
    "PartClass",
    "ProviderCredential",
    "SampleEmbeddingVitb14",
    "SampleEmbeddingVits14",
    "SampleImage",
    "ToolCall",
    "ToolSetting",
    "UploadedImage",
    "VECTOR_TABLES_BY_MODEL",
]
