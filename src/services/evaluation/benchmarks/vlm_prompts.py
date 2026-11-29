"""Data models and prompt strategies for the VLM benchmark (sampling is in ``vlm_sampling``).

The reply-format contract and JSON parser live in src.services.llm.vlm_response.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from src.schemas.common import AnomalyKind, BBox
from src.schemas.dataset import SampleRecord
from src.services.datasets import ImageVariant, MvtecLocoAdapter
from src.services.evaluation.benchmarks.base import (
    DEFAULT_DATASETS_DIR,
    DEFAULT_RESULTS_DIR,
    MVTEC_LOCO_FULL_SUBDIR,
)
from src.services.llm.vlm_response import JSON_FORMAT_INSTRUCTION, RETRY_FORMAT_SUFFIX

DEFAULT_CATEGORIES: tuple[str, ...] = ("splicing_connectors", "pushpins")
DEFAULT_N_PER_CLASS = 10
DEFAULT_MODEL = "gemini-4-neon-high"
DEFAULT_SEED = 42
DEFAULT_OUTPUT_PATH = DEFAULT_RESULTS_DIR / "vlm_eval.json"
DEFAULT_PROVIDERS_CONFIG_PATH = Path("config/providers.json")
DEFAULT_PROVIDER = "agy"
DEFAULT_MVTEC_LOCO_DIR = DEFAULT_DATASETS_DIR / MVTEC_LOCO_FULL_SUBDIR
DEFAULT_TMP_DIR = Path("storage/tmp/vlm_eval")

PATCHCORE_NUM_REFERENCES = 16
PATCHCORE_THRESHOLD = 0.6
AGY_PRINT_TIMEOUT = "150s"
DEFAULT_CLI_TIMEOUT = 180.0
V3_CROP_TARGET_LONG_SIDE = 512
V3_CROP_MAX_SCALE = 4.0
UNPARSED_AUROC_SCORE = 0.5

# Official MVTec LOCO AD good-condition checklists (derived strictly from the
# official dataset specification of defect-free samples; zero test-image content).
CATEGORY_CHECKLISTS: dict[str, str] = {
    "splicing_connectors": (
        "1. 元件數量：畫面上必須恰好有 2 個面向彼此的接線連接器（左右各一），"
        "且兩者之間以恰好 1 條完整導線相連，不得缺少接頭、缺少導線或多出額外導線。\n"
        "2. 腳位數一致：左右兩個連接器的腳位（橘色夾片／插孔）數量必須相同，"
        "合法規格僅為 2 孔配 2 孔、3 孔配 3 孔或 5 孔配 5 孔。\n"
        "3. 線色與腳位數相符：導線顏色必須與連接器腳位數對應——"
        "2 孔連接器配黃色導線、3 孔連接器配藍色導線、5 孔連接器配紅色（紅橘色）導線。\n"
        "4. 接線槽位對齊：導線兩端必須接在左右兩個連接器相同順序位置的插孔上"
        "（兩端對稱／對應孔位），不得錯接不同位置的腳位。\n"
        "5. 外觀結構完整：連接器透明外殼、橘色夾片撥桿與導線本體必須完整無損，"
        "無破裂、剪斷、剝皮、變形、汙漬或異物附著。\n"
        "（註：本類別的良品包含 2 孔黃線、3 孔藍線、5 孔紅線三種合法規格；"
        "良品參考圖僅展示其中一種，只要待測圖符合上述所有規則即屬良品。）"
    ),
    "pushpins": (
        "1. 分隔格計數：透明塑膠收納盒共有 3 列 × 5 欄（共 15 個分隔格），"
        "每個分隔格內必須恰好放有 1 根黃色塑膠頭圖釘（不得有空格，"
        "也不得在同一格放入 2 根或以上），總計恰好 15 根。\n"
        "2. 單件結構完整：每根圖釘的黃色塑膠握柄與金屬針尖都必須完整無缺，"
        "無斷針、明顯彎折、缺角、裂痕、融毀或變色汙損。\n"
        "3. 盒體與潔淨度：收納盒與隔板結構完整，所有分隔格內不得出現碎屑、殘片或其他異物。\n"
        "（註：圖釘在各自格子內的擺放角度與位置可自由變化，不影響良品判定。）"
    ),
}

class EvalConfigName(StrEnum):
    """Supported VLM evaluation configurations."""

    V1 = "V1"
    V2 = "V2"
    V3 = "V3"


DEFAULT_CONFIGS: tuple[EvalConfigName, ...] = (
    EvalConfigName.V1,
    EvalConfigName.V2,
    EvalConfigName.V3,
)


@dataclass(frozen=True)
class CategorySplit:
    """Leak-free deterministic split of catalog records for one MVTec LOCO category."""

    category: str
    good_exemplar: SampleRecord
    patchcore_references: tuple[SampleRecord, ...]
    test_good: tuple[SampleRecord, ...]
    test_logical: tuple[SampleRecord, ...]
    test_structural: tuple[SampleRecord, ...]
    dataset_root: Path
    warnings: tuple[str, ...] = ()

    @property
    def test_samples(self) -> tuple[tuple[SampleRecord, AnomalyKind], ...]:
        return tuple(
            (item, item.anomaly_kind)
            for item in (*self.test_good, *self.test_logical, *self.test_structural)
        )

    def image_path(self, record: SampleRecord) -> Path:
        """Image file used for scoring (the resized_512 copy when present, as seeding does)."""
        return MvtecLocoAdapter(self.dataset_root).image_path(
            record.relative_path, ImageVariant.THUMB
        )


@dataclass(frozen=True)
class PatchCoreObservation:
    """PatchCore output on one test image, reused by standalone baseline and V3."""

    bbox: BBox | None
    score: float
    elapsed_sec: float
    crop_path: Path | None = None


@dataclass(frozen=True)
class SampleEvalRecord:
    """Per-sample evaluation outcome shared by V1/V2/V3 and PatchCore baseline."""

    sample_id: str
    image_path: str
    category: str
    anomaly_kind: AnomalyKind
    is_anomalous: bool
    predicted_defect: bool | None
    confidence: float | None
    anomaly_score: float
    unparsed: bool
    retries: int
    call_durations_sec: tuple[float, ...]
    reason: str | None
    raw_response: str | None
    raw_responses: tuple[str, ...]
    parse_error: str | None = None
    patchcore_score: float | None = None
    patchcore_bbox: dict[str, int] | None = None
    crop_path: str | None = None


@dataclass(frozen=True)
class MetricsSummary:
    """Aggregated evaluation metrics for one (category, config) pair."""

    category: str
    config: str
    n_samples: int
    n_good: int
    n_anomalous: int
    n_logical: int
    n_structural: int
    tp: int
    fp: int
    tn: int
    fn: int
    accuracy: float
    auroc: float | None
    logical_recall: float | None
    structural_recall: float | None
    unparsed: int
    total_calls: int
    sec_per_call: float
    sec_per_sample: float


def _crop_filename(sample_id: str) -> str:
    safe_id = re.sub(r"[^A-Za-z0-9._-]+", "_", sample_id).strip("_")
    return f"{safe_id}_v3_crop.png"


class PromptStrategy(Protocol):
    """Strategy interface for building prompts for one VLM experiment config."""

    name: EvalConfigName
    requires_patchcore: bool

    def build_prompt(
        self,
        sample: SampleRecord,
        split: CategorySplit,
        patchcore_obs: PatchCoreObservation | None = None,
        *,
        dry_run_crop_placeholder: str | None = None,
    ) -> str: ...


class PureVlmStrategy:
    """V1: Query image + minimal defect question only."""

    name = EvalConfigName.V1
    requires_patchcore = False

    def build_prompt(
        self,
        sample: SampleRecord,
        split: CategorySplit,
        patchcore_obs: PatchCoreObservation | None = None,
        *,
        dry_run_crop_placeholder: str | None = None,
    ) -> str:
        del patchcore_obs, dry_run_crop_placeholder
        return (
            f"請讀取這張待測影像：{split.image_path(sample).resolve()}\n\n"
            "這個工件有沒有瑕疵？\n\n"
            f"{JSON_FORMAT_INSTRUCTION}"
        )


class SkillChecklistVlmStrategy:
    """V2: Query image + 1 good reference image + fixed official category checklist."""

    name = EvalConfigName.V2
    requires_patchcore = False

    def build_prompt(
        self,
        sample: SampleRecord,
        split: CategorySplit,
        patchcore_obs: PatchCoreObservation | None = None,
        *,
        dry_run_crop_placeholder: str | None = None,
    ) -> str:
        del patchcore_obs, dry_run_crop_placeholder
        checklist = CATEGORY_CHECKLISTS[split.category]
        return (
            "請讀取以下兩張本機影像並執行品質檢驗：\n"
            f"1. 良品參考影像：{split.image_path(split.good_exemplar).resolve()}\n"
            f"2. 待測影像：{split.image_path(sample).resolve()}\n\n"
            f"請依據以下「{split.category}」官方良品檢核清單逐項檢查待測影像：\n"
            f"{checklist}\n\n"
            '若待測影像違反任一良品條件，請判定為瑕疵（"defect": true）；'
            '若全部符合，請判定為良品（"defect": false）。\n\n'
            f"{JSON_FORMAT_INSTRUCTION}"
        )


class PatchCoreVlmStrategy:
    """V3: Query image + enlarged PatchCore suspicious crop + fixed official checklist."""

    name = EvalConfigName.V3
    requires_patchcore = True

    def build_prompt(
        self,
        sample: SampleRecord,
        split: CategorySplit,
        patchcore_obs: PatchCoreObservation | None = None,
        *,
        dry_run_crop_placeholder: str | None = None,
    ) -> str:
        checklist = CATEGORY_CHECKLISTS[split.category]
        crop_display: str | None = None
        bbox_note = ""

        if dry_run_crop_placeholder is not None:
            crop_display = dry_run_crop_placeholder
            bbox_note = "（實跑時會附上 PatchCore 定位出的可疑區域座標與放大裁切圖）"
        elif patchcore_obs is not None and patchcore_obs.crop_path is not None:
            crop_display = str(patchcore_obs.crop_path.resolve())
            if patchcore_obs.bbox is not None:
                box = patchcore_obs.bbox
                bbox_note = (
                    f"（該裁切對應待測影像座標 x1={box.x1}, y1={box.y1}, "
                    f"x2={box.x2}, y2={box.y2}）"
                )

        if crop_display is not None:
            image_block = (
                "請讀取以下兩張本機影像並執行品質檢驗：\n"
                f"1. 待測完整影像：{split.image_path(sample).resolve()}\n"
                f"2. 視覺異常偵測器標出之最可疑區域放大裁切圖：{crop_display}{bbox_note}\n"
            )
        else:
            image_block = (
                "請讀取以下本機影像並執行品質檢驗（前級偵測器未輸出局部裁切框）：\n"
                f"1. 待測完整影像：{split.image_path(sample).resolve()}\n"
            )

        return (
            f"{image_block}\n"
            f"請依據以下「{split.category}」官方良品檢核清單逐項檢查待測影像，"
            "並同時結合完整影像與放大裁切區域仔細複核（注意：前級偵測器在良品上也會標出相對最可疑區域，"
            "且可能遺漏全域邏輯問題，請以完整檢核清單為最終判斷依據）：\n"
            f"{checklist}\n\n"
            '若待測影像違反任一良品條件，請判定為瑕疵（"defect": true）；'
            '若全部符合，請判定為良品（"defect": false）。\n\n'
            f"{JSON_FORMAT_INSTRUCTION}"
        )


CONFIG_STRATEGIES: dict[EvalConfigName, PromptStrategy] = {
    EvalConfigName.V1: PureVlmStrategy(),
    EvalConfigName.V2: SkillChecklistVlmStrategy(),
    EvalConfigName.V3: PatchCoreVlmStrategy(),
}


def render_dry_run(
    splits: Sequence[CategorySplit],
    configs: Sequence[EvalConfigName],
    *,
    model_name: str,
    seed: int,
    n_per_class: int,
    tmp_dir: Path = DEFAULT_TMP_DIR,
) -> str:
    """Render full dry-run preview (files, references, checklists, and full prompts)."""
    lines: list[str] = [
        "=== MVTec LOCO VLM Evaluation DRY RUN (no model calls) ===",
        f"model={model_name} | seed={seed} | n_per_class={n_per_class} | "
        f"configs={[c.value for c in configs]} | patchcore_threshold={PATCHCORE_THRESHOLD}",
        "",
    ]

    for split in splits:
        lines.append(f"## Category: {split.category}")
        for warning in split.warnings:
            lines.append(f"  [WARNING] {warning}")

        lines.append(
            f"  Good Exemplar (V2, from train/good): "
            f"{split.good_exemplar.sample_id} -> {split.image_path(split.good_exemplar)}"
        )
        lines.append(
            f"  PatchCore References ({len(split.patchcore_references)}, from train/good):"
        )
        for idx, ref in enumerate(split.patchcore_references, start=1):
            lines.append(f"    {idx:2d}. {ref.sample_id} -> {split.image_path(ref)}")

        lines.append(
            f"  Test Images (total={len(split.test_samples)}: "
            f"good={len(split.test_good)}, logical={len(split.test_logical)}, "
            f"structural={len(split.test_structural)}):"
        )
        for idx, (item, kind) in enumerate(split.test_samples, start=1):
            lines.append(
                f"    {idx:2d}. [{kind.value:10s}] {item.sample_id} -> {split.image_path(item)}"
            )

        lines.append("")
        lines.append(f"  Official Good-Condition Checklist ({split.category}):")
        for cl_line in CATEGORY_CHECKLISTS[split.category].splitlines():
            lines.append(f"    {cl_line}")
        lines.append("")

        preview_sample = split.test_samples[0][0]
        placeholder_path = Path(tmp_dir) / split.category / _crop_filename(preview_sample.sample_id)
        placeholder_crop = str(placeholder_path.resolve())
        for cfg in configs:
            strategy = CONFIG_STRATEGIES[cfg]
            prompt = strategy.build_prompt(
                preview_sample,
                split,
                dry_run_crop_placeholder=placeholder_crop if strategy.requires_patchcore else None,
            )
            lines.append(f"  --- Full Prompt Preview: {split.category} / {cfg.value} ---")
            lines.append(prompt)
            lines.append(f"  --- End Prompt: {split.category} / {cfg.value} ---")
            lines.append("")

    lines.append("--- Parse-Failure Retry Suffix (appended once if JSON parsing fails) ---")
    lines.append(RETRY_FORMAT_SUFFIX.strip())
    return "\n".join(lines)
