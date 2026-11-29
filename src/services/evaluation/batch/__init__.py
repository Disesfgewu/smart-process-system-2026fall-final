"""Batch test: score a catalog subset with a registered strategy, local scorer first, then the VLM.

Ordering matters: every local (PatchCore / WinCLIP, torch) score is computed before the
reasoner (whose LLM router loads faiss) is created, which avoids the macOS faiss+torch OpenMP
crash. A local strategy with the calibrated decision first scores the category's calibration
set (train/good only) with the same scorer and stores its ``good_max`` threshold. The VLM
re-check always goes through ``Reasoner.visual_check`` (the online prompt and parser), and the
patchcore+vlm hit rule is the harness rule (``decide_visual_hit``) under the spec's
``DecisionRule``. With an observation store every VLM answer goes through ``ObservationCache``:
a cached answer is used without a request and without spending the VLM budget.

Modules: ``resolve`` (spec -> ResolvedBatch), ``scoring`` (strategy registry), ``local`` (local
scorers and their cache), ``vlm`` (the budgeted VLM phase), ``runner`` (BatchRunner),
``metrics``, ``reports`` (report files and terminal summary) and ``jobs`` (job ids, report and
event files shared by every job kind).
"""

from src.services.evaluation.batch.jobs import (
    EmitEvent,
    JsonlEventWriter,
    checked_batch_id,
    checked_job_id,
    new_batch_id,
    new_job_id,
)
from src.services.evaluation.batch.local import (
    PATCHCORE_SCORER_ID,
    LocalObservation,
    LocalScoreCache,
    LocalScorer,
    LocalScorerFactory,
    PatchCoreScorer,
    local_scorer_factories,
    planned_vlm_calls,
)
from src.services.evaluation.batch.metrics import compute_batch_metrics
from src.services.evaluation.batch.reports import (
    batch_events_path,
    batch_report_path,
    format_batch_summary,
    list_reports,
    read_report,
    summarize,
    write_report,
)
from src.services.evaluation.batch.resolve import (
    LOCAL_THRESHOLDS,
    ChecklistSource,
    ResolvedBatch,
    load_generic_checklist,
    resolve_batch,
    select_samples,
)
from src.services.evaluation.batch.runner import (
    NOT_EVALUATED,
    PHASE_LOCAL_CALIBRATION,
    PHASE_PATCHCORE,
    BatchRunner,
    CalibrationStore,
)
from src.services.evaluation.batch.scoring import (
    SCORING_STRATEGIES,
    Decision,
    LocalScoring,
    PatchCoreVlmScoring,
    ScoringStrategy,
    VlmScoring,
    decide_visual_hit,
    needs_visual_recheck,
)
from src.services.evaluation.batch.vlm import BUDGET_EXHAUSTED, PHASE_VLM, PREFLIGHT_CALLS

__all__ = [
    "BUDGET_EXHAUSTED",
    "LOCAL_THRESHOLDS",
    "NOT_EVALUATED",
    "PATCHCORE_SCORER_ID",
    "PHASE_LOCAL_CALIBRATION",
    "PHASE_PATCHCORE",
    "PHASE_VLM",
    "PREFLIGHT_CALLS",
    "SCORING_STRATEGIES",
    "BatchRunner",
    "CalibrationStore",
    "ChecklistSource",
    "Decision",
    "EmitEvent",
    "JsonlEventWriter",
    "LocalObservation",
    "LocalScoreCache",
    "LocalScorer",
    "LocalScorerFactory",
    "LocalScoring",
    "PatchCoreScorer",
    "PatchCoreVlmScoring",
    "ResolvedBatch",
    "ScoringStrategy",
    "VlmScoring",
    "batch_events_path",
    "batch_report_path",
    "checked_batch_id",
    "checked_job_id",
    "compute_batch_metrics",
    "decide_visual_hit",
    "format_batch_summary",
    "list_reports",
    "load_generic_checklist",
    "local_scorer_factories",
    "needs_visual_recheck",
    "new_batch_id",
    "new_job_id",
    "planned_vlm_calls",
    "read_report",
    "resolve_batch",
    "select_samples",
    "summarize",
    "write_report",
]
