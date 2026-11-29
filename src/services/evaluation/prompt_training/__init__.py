"""PromptTrainer: rewrite a skill's checklist with the batch-test score as the reward.

This is prompt search (OPRO / ProTeGi style), not gradient RL: no model weight changes.
Each round takes the current best checklist's dev mistakes, asks the tier-3 model for k
rewrites (``Reasoner.propose_checklists``), rejects any rewrite that fails the Skill audit or
the length cap without scoring it, scores the rest on the same dev subset through
``BatchRunner`` (same scoring strategies and metric core), and keeps the best
(reward = balanced accuracy; ties go to the lower good false-alarm rate).

Dev only: the dev subset is drawn once (stratified) and shared by every candidate; the
holdout subset is resolved, scored by PatchCore, and checked by the VLM only after training
has stopped, once for the initial and once for the best checklist. It never picks a winner.

Ordering: the dev PatchCore scores (torch) are computed before the reasoner (faiss) exists;
each sample's PatchCore score is computed once and cached across candidates. VLM answers go
through the shared ObservationCache (vlm_observations), as in batches and the online re-check.

Calibrated decision: every candidate is first scored on the category's calibration set (train
good only, its VLM calls count toward the training budget), its ``good_max`` threshold is stored
in score_calibrations, and the candidate is scored on dev, and later on holdout, with that
threshold. A false-alarm cap keeps a candidate whose dev good false-alarm rate exceeds it from
becoming the best; such a candidate is scored and listed with the reason. The search parent
(whose mistakes the next round rewrites) is the best, or the initial checklist while there is no
eligible best; when none is eligible the report says so (``no_best_reason``) and only the initial
checklist is checked on holdout.

Modules: ``spec`` (split resolution and the VLM budget), ``candidates`` (vetting, reward key,
mistakes), ``scoring`` (a candidate through BatchRunner), ``trainer`` (the loop) and
``reports`` (report files, history and terminal summary).
"""

from src.services.evaluation.prompt_training.candidates import (
    NO_ELIGIBLE_BEST,
    REJECT_BUDGET,
    REJECT_CALIBRATION,
    REJECT_DUPLICATE,
    REJECT_EMPTY,
    beats,
    collect_mistakes,
    false_alarm_excess,
    is_wrong,
    no_best_reason,
    reward_key,
    vet_checklist,
)
from src.services.evaluation.prompt_training.reports import (
    checked_training_id,
    format_candidate_line,
    format_training_summary,
    list_training_reports,
    new_training_id,
    read_training_report,
    summarize_training,
    training_events_path,
    training_finished_payload,
    training_report_path,
    write_training_report,
)
from src.services.evaluation.prompt_training.scoring import (
    PHASE_CALIBRATION,
    PHASE_DEV,
    PHASE_HOLDOUT,
    PHASE_PATCHCORE,
)
from src.services.evaluation.prompt_training.spec import (
    resolve_training_calibration,
    resolve_training_split,
    with_checklist,
)
from src.services.evaluation.prompt_training.trainer import (
    STOP_BUDGET,
    STOP_CANCELLED,
    STOP_ERROR,
    STOP_PATIENCE,
    STOP_PERFECT,
    STOP_ROUNDS,
    EmitTraining,
    PromptTrainer,
)

__all__ = [
    "NO_ELIGIBLE_BEST",
    "PHASE_CALIBRATION",
    "PHASE_DEV",
    "PHASE_HOLDOUT",
    "PHASE_PATCHCORE",
    "REJECT_BUDGET",
    "REJECT_CALIBRATION",
    "REJECT_DUPLICATE",
    "REJECT_EMPTY",
    "STOP_BUDGET",
    "STOP_CANCELLED",
    "STOP_ERROR",
    "STOP_PATIENCE",
    "STOP_PERFECT",
    "STOP_ROUNDS",
    "EmitTraining",
    "PromptTrainer",
    "beats",
    "checked_training_id",
    "collect_mistakes",
    "false_alarm_excess",
    "format_candidate_line",
    "format_training_summary",
    "is_wrong",
    "list_training_reports",
    "new_training_id",
    "no_best_reason",
    "read_training_report",
    "resolve_training_calibration",
    "resolve_training_split",
    "reward_key",
    "summarize_training",
    "training_events_path",
    "training_finished_payload",
    "training_report_path",
    "vet_checklist",
    "with_checklist",
    "write_training_report",
]
