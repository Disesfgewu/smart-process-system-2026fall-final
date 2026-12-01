"""Database entity models for the 12 PostgreSQL tables and the result types wrapping them."""

from src.db.models.audit import AuditLog
from src.db.models.calibration import CalibrationScope, ScoreCalibration
from src.db.models.detection import Detection
from src.db.models.embedding import ImageEmbedding
from src.db.models.exemplar import Exemplar
from src.db.models.machine import MachineReading, MachineWindowStats, MaintenanceTicket
from src.db.models.observation import NO_REFERENCE, ObservationKey, VlmObservation
from src.db.models.rag import InspectionAnswer, RagChunk, RagHit, SensorRagResult
from src.db.models.sensor import SensorReading
from src.db.models.session import InspectionSession
from src.db.models.skill import PublishResult, Skill

__all__ = [
    "NO_REFERENCE",
    "AuditLog",
    "CalibrationScope",
    "Detection",
    "Exemplar",
    "ImageEmbedding",
    "InspectionAnswer",
    "InspectionSession",
    "MachineReading",
    "MachineWindowStats",
    "MaintenanceTicket",
    "ObservationKey",
    "PublishResult",
    "RagChunk",
    "RagHit",
    "ScoreCalibration",
    "SensorRagResult",
    "SensorReading",
    "Skill",
    "VlmObservation",
]
