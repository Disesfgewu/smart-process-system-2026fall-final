"""Arguments and spec validation shared by the job commands (same flag, same help)."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

from src.cli.base import spec_data

if TYPE_CHECKING:
    from pydantic import BaseModel


def add_dataset(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dataset", help="Catalog dataset name (default: mvtec-loco).")


def add_reference_policy(parser: argparse.ArgumentParser) -> None:
    from src.schemas.common import ReferencePolicy

    parser.add_argument(
        "--reference-policy", choices=[v.value for v in ReferencePolicy],
        help="Good image shown to the VLM: fixed or nearest (default: fixed).",
    )


def add_concurrency(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--concurrency", type=int, help="Parallel VLM calls (default: 1).")


def add_vlm_budget(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--max-vlm-calls", type=int, help="VLM call budget; the rest stay unscored."
    )
    add_concurrency(parser)


def add_generic(group: argparse._MutuallyExclusiveGroup) -> None:
    group.add_argument(
        "--generic", dest="checklist_generic", action="store_const", const=True,
        help="Built-in generic checklist: no skill, no defect exemplar.",
    )


def add_job_files(parser: argparse.ArgumentParser, spec_help: str) -> None:
    parser.add_argument("--spec-file", type=Path, help=spec_help)
    parser.add_argument("--events-file", type=Path, help="Append progress events as JSONL.")


def validated[S: BaseModel](
    model: type[S], args: argparse.Namespace, flags: tuple[str, ...], what: str
) -> S:
    """The spec model from --spec-file plus flags; a pydantic error becomes ValidationError."""
    import pydantic

    from src.core.errors import ValidationError

    try:
        return model.model_validate(spec_data(args, flags))
    except pydantic.ValidationError as exc:
        raise ValidationError(f"Invalid {what} spec: {exc}") from exc


__all__ = [
    "add_concurrency",
    "add_dataset",
    "add_generic",
    "add_job_files",
    "add_reference_policy",
    "add_vlm_budget",
    "validated",
]
