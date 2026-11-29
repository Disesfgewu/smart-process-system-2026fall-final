"""Job subprocesses: ``JobManager`` and the job kinds it supervises.

``JobManager`` runs `python -m src.main <job command> ...` subprocesses and streams their
events. One manager supervises every job kind (batch tests, prompt trainings, score calibrations).
A ``JobKind`` (Strategy, looked up in the ``JOB_KINDS`` registry) describes the subcommand,
its reports directory, and its report/event types. The API process never scores anything
itself (and so never imports torch): it spawns the job command without a shell in its own
process group, tails the JSONL events file it writes, and replays the events to SSE
subscribers. Only one job of any kind runs at a time; cancel terminates the whole process
group (SIGTERM, then SIGKILL after a grace period). Children inherit the API's current LLM
selection.

Modules: ``base`` (the ``JobKind`` Strategy interface and the in-memory job record),
``batch``, ``training`` and ``calibration`` (one module per job kind), and ``manager``
(``JobManager``: subprocess lifecycle, event tailing, SSE replay). ``JOB_KINDS`` is the
registry of the default kinds.
"""

from src.services.evaluation.jobs.base import JobConflictError, JobKind
from src.services.evaluation.jobs.batch import BatchJobKind
from src.services.evaluation.jobs.calibration import CalibrationJobKind
from src.services.evaluation.jobs.manager import (
    JOB_KINDS,
    CommandFactory,
    JobManager,
    SelectionProvider,
    default_batch_command,
)
from src.services.evaluation.jobs.training import TrainingJobKind

__all__ = [
    "JOB_KINDS",
    "BatchJobKind",
    "CalibrationJobKind",
    "CommandFactory",
    "JobConflictError",
    "JobKind",
    "JobManager",
    "SelectionProvider",
    "TrainingJobKind",
    "default_batch_command",
]
