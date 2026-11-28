"""Evaluate VLM inspection configs (V1/V2/V3) vs PatchCore on MVTec LOCO (WO-020).

Compares three VLM configurations on fixed seeded MVTec LOCO splits:
- V1: Pure VLM (query image + minimal defect question).
- V2: VLM + Skill (query image + 1 good reference image + official category checklist).
- V3: PatchCore + VLM (PatchCore with 16 good references localizes the most suspicious
      region; query image + enlarged suspicious crop + official category checklist).

Also evaluates standalone PatchCore (threshold 0.6) on the exact same test images as a
baseline. Reuses ``CliLlmRouter`` (evoskill/llm.py), ``PatchCoreBackend`` and ``crop``
(evoskill/vision.py), and ``SampleItem`` / ``compute_auroc`` / ``verify_auroc_self_check``
(experiments/vision_backends.py).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import inspect
import io
import json
import logging
import math
import random
import re
import sys
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evoskill.config import write_atomic  # noqa: E402
from evoskill.domain import BBox  # noqa: E402
from evoskill.errors import BackendError  # noqa: E402
from evoskill.seed import _list_image_files  # noqa: E402
from evoskill.vision import PatchCoreBackend, VisionBackend, crop  # noqa: E402
from experiments.vision_backends import (  # noqa: E402
    DEFAULT_DATASETS_DIR,
    MVTEC_LOCO_FULL_SUBDIR,
    SampleItem,
    compute_auroc,
    verify_auroc_self_check,
)

logger = logging.getLogger("vlm_eval")

# --- Experiment constants ----------------------------------------------------

DEFAULT_CATEGORIES: tuple[str, ...] = ("splicing_connectors", "pushpins")
DEFAULT_N_PER_CLASS = 10
DEFAULT_MODEL = "gemini-4-neon-high"
DEFAULT_SEED = 42
DEFAULT_OUTPUT_PATH = Path("experiments/results/vlm_eval.json")
DEFAULT_MODELS_CONFIG_PATH = Path("config/models.agy.json")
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

JSON_FORMAT_INSTRUCTION = (
    "請勿修改任何檔案或執行 shell 指令，只需讀圖並判定。\n"
    "請只回覆一個 JSON 物件（不要加上其他說明文字或 markdown 程式碼圍欄），格式如下：\n"
    '{"defect": true 或 false, '
    '"confidence": 0.0 到 1.0 的數字（對上述 defect 判定的信心分數，越確定越接近 1.0；'
    '若判定為良品 defect=false 且非常確定，confidence 也應接近 1.0）, '
    '"reason": "簡短中文說明判定依據"}'
)

RETRY_FORMAT_SUFFIX = (
    "\n\n【格式修正重試】上一次回覆無法解析為合法 JSON 物件。"
    "請務必只輸出單一純 JSON 物件，不要任何 markdown 圍欄、前綴或後綴說明，"
    '必須包含鍵名與型別：{"defect": true|false, "confidence": 0.0..1.0, "reason": "..."}。'
)

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", flags=re.IGNORECASE)


# --- Single data model -------------------------------------------------------


class AnomalyKind(StrEnum):
    """Ground-truth subtype of an MVTec LOCO sample."""

    GOOD = "good"
    LOGICAL = "logical"
    STRUCTURAL = "structural"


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
    """Leak-free deterministic split for one MVTec LOCO category."""

    category: str
    good_exemplar: SampleItem
    patchcore_references: tuple[SampleItem, ...]
    test_good: tuple[SampleItem, ...]
    test_logical: tuple[SampleItem, ...]
    test_structural: tuple[SampleItem, ...]
    warnings: tuple[str, ...] = ()

    @property
    def test_samples(self) -> tuple[tuple[SampleItem, AnomalyKind], ...]:
        return (
            tuple((item, AnomalyKind.GOOD) for item in self.test_good)
            + tuple((item, AnomalyKind.LOGICAL) for item in self.test_logical)
            + tuple((item, AnomalyKind.STRUCTURAL) for item in self.test_structural)
        )


@dataclass(frozen=True)
class VlmDecision:
    """Validated JSON fields parsed from an untrusted VLM text response."""

    defect: bool
    confidence: float
    reason: str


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


# --- Sampling & leakage validation ------------------------------------------


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _category_seed(base_seed: int, key: str) -> int:
    digest = hashlib.sha256(f"{base_seed}:{key}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


def _resolve_split_dir(category_dir: Path, rel_dir: str) -> Path:
    """Prefer resized_512/<rel_dir> when populated, else fall back to <rel_dir>."""
    resized = category_dir / "resized_512" / rel_dir
    if _list_image_files(resized):
        return resized
    return category_dir / rel_dir


def _scan_split_items(
    category: str,
    category_dir: Path,
    rel_dir: str,
    *,
    is_anomalous: bool,
) -> list[SampleItem]:
    split_dir = _resolve_split_dir(category_dir, rel_dir)
    seen_hashes: set[str] = set()
    items: list[SampleItem] = []
    for img_path in _list_image_files(split_dir):
        digest = _sha256_file(img_path)
        if digest in seen_hashes:
            continue
        seen_hashes.add(digest)
        items.append(
            SampleItem(
                sample_id=f"{category}:{rel_dir}:{img_path.stem}",
                image_path=img_path.resolve(),
                is_anomalous=is_anomalous,
            )
        )
    return items


def validate_split_disjointness(split: CategorySplit) -> None:
    """Assert zero overlap in IDs, paths, or content hashes across refs and test groups."""
    ref_items = (split.good_exemplar, *split.patchcore_references)
    ref_ids = {item.sample_id for item in ref_items}
    ref_paths = {item.image_path.resolve() for item in ref_items}
    ref_hashes = {_sha256_file(item.image_path) for item in ref_items}

    groups: tuple[tuple[str, tuple[SampleItem, ...]], ...] = (
        ("test_good", split.test_good),
        ("test_logical", split.test_logical),
        ("test_structural", split.test_structural),
    )

    seen_test_ids: set[str] = set()
    seen_test_paths: set[Path] = set()
    seen_test_hashes: set[str] = set()

    for group_name, items in groups:
        for item in items:
            resolved = item.image_path.resolve()
            digest = _sha256_file(resolved)
            if item.sample_id in ref_ids or resolved in ref_paths or digest in ref_hashes:
                raise RuntimeError(
                    f"Data leakage in {split.category}: {group_name} sample "
                    f"{item.sample_id} overlaps train/good references"
                )
            if (
                item.sample_id in seen_test_ids
                or resolved in seen_test_paths
                or digest in seen_test_hashes
            ):
                raise RuntimeError(
                    f"Duplicate test sample detected in {split.category}: {item.sample_id}"
                )
            seen_test_ids.add(item.sample_id)
            seen_test_paths.add(resolved)
            seen_test_hashes.add(digest)


def sample_category_split(
    datasets_root: Path,
    category: str,
    *,
    n_per_class: int = DEFAULT_N_PER_CLASS,
    seed: int = DEFAULT_SEED,
    n_patchcore_refs: int = PATCHCORE_NUM_REFERENCES,
) -> CategorySplit:
    """Deterministically draw train/good references and balanced test images for one category."""
    if category not in CATEGORY_CHECKLISTS:
        raise ValueError(
            f"Unsupported category {category!r}; expected one of {tuple(CATEGORY_CHECKLISTS)}"
        )
    if n_per_class < 1:
        raise ValueError(f"n_per_class must be >= 1, got {n_per_class}")
    if n_patchcore_refs < 1:
        raise ValueError(f"n_patchcore_refs must be >= 1, got {n_patchcore_refs}")

    cat_dir = Path(datasets_root) / category
    if not cat_dir.is_dir():
        raise FileNotFoundError(f"MVTec LOCO category directory not found: {cat_dir}")

    train_good_pool = _scan_split_items(category, cat_dir, "train/good", is_anomalous=False)
    test_good_pool = _scan_split_items(category, cat_dir, "test/good", is_anomalous=False)
    logical_pool = _scan_split_items(
        category, cat_dir, "test/logical_anomalies", is_anomalous=True
    )
    structural_pool = _scan_split_items(
        category, cat_dir, "test/structural_anomalies", is_anomalous=True
    )

    if not train_good_pool:
        raise ValueError(f"Category {category} has no images in train/good under {cat_dir}")
    if len(test_good_pool) < n_per_class:
        raise ValueError(
            f"Category {category} has only {len(test_good_pool)} test/good images "
            f"(requested n_per_class={n_per_class})"
        )

    warnings: list[str] = []

    ref_rng = random.Random(_category_seed(seed, f"{category}:train_good"))
    shuffled_train = list(train_good_pool)
    ref_rng.shuffle(shuffled_train)
    ref_count = min(n_patchcore_refs, len(shuffled_train))
    if ref_count < n_patchcore_refs:
        warnings.append(
            f"{category}: train/good has only {len(shuffled_train)} images "
            f"(< target {n_patchcore_refs} PatchCore references)"
        )
    patchcore_references = tuple(shuffled_train[:ref_count])
    good_exemplar = patchcore_references[0]

    # Exclude any test image whose content hash matches the selected train/good references.
    ref_hashes = {_sha256_file(item.image_path) for item in patchcore_references}
    test_good_clean = [x for x in test_good_pool if _sha256_file(x.image_path) not in ref_hashes]
    logical_clean = [x for x in logical_pool if _sha256_file(x.image_path) not in ref_hashes]
    structural_clean = [x for x in structural_pool if _sha256_file(x.image_path) not in ref_hashes]

    if len(test_good_clean) < n_per_class:
        raise ValueError(
            f"Category {category} has only {len(test_good_clean)} disjoint test/good images "
            f"(requested {n_per_class})"
        )

    good_rng = random.Random(_category_seed(seed, f"{category}:test_good"))
    good_shuffled = list(test_good_clean)
    good_rng.shuffle(good_shuffled)
    sampled_good = tuple(good_shuffled[:n_per_class])

    # Split anomalies half-and-half between logical_anomalies and structural_anomalies.
    target_logical = n_per_class // 2
    target_structural = n_per_class - target_logical

    n_logical = min(len(logical_clean), target_logical)
    n_structural = min(len(structural_clean), target_structural)
    remaining = n_per_class - (n_logical + n_structural)

    if n_logical < target_logical:
        warnings.append(
            f"{category}: test/logical_anomalies has {len(logical_clean)} image(s) "
            f"(< target {target_logical}); filling remaining anomaly quota from "
            "test/structural_anomalies"
        )
    if n_structural < target_structural:
        warnings.append(
            f"{category}: test/structural_anomalies has {len(structural_clean)} image(s) "
            f"(< target {target_structural}); filling remaining anomaly quota from "
            "test/logical_anomalies"
        )

    if remaining > 0:
        extra_struct = min(len(structural_clean) - n_structural, remaining)
        n_structural += extra_struct
        remaining -= extra_struct
    if remaining > 0:
        extra_logic = min(len(logical_clean) - n_logical, remaining)
        n_logical += extra_logic
        remaining -= extra_logic
    if remaining > 0:
        raise ValueError(
            f"Category {category} has only {len(logical_clean) + len(structural_clean)} "
            f"anomalous test images total (requested n_per_class={n_per_class})"
        )

    logic_rng = random.Random(_category_seed(seed, f"{category}:test_logical"))
    logic_shuffled = list(logical_clean)
    logic_rng.shuffle(logic_shuffled)
    sampled_logical = tuple(logic_shuffled[:n_logical])

    struct_rng = random.Random(_category_seed(seed, f"{category}:test_structural"))
    struct_shuffled = list(structural_clean)
    struct_rng.shuffle(struct_shuffled)
    sampled_structural = tuple(struct_shuffled[:n_structural])

    split = CategorySplit(
        category=category,
        good_exemplar=good_exemplar,
        patchcore_references=patchcore_references,
        test_good=sampled_good,
        test_logical=sampled_logical,
        test_structural=sampled_structural,
        warnings=tuple(warnings),
    )
    validate_split_disjointness(split)
    return split


# --- Prompt strategies (Strategy + Registry) ---------------------------------


class PromptStrategy(Protocol):
    """Strategy interface for building prompts for one VLM experiment config."""

    name: EvalConfigName
    requires_patchcore: bool

    def build_prompt(
        self,
        sample: SampleItem,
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
        sample: SampleItem,
        split: CategorySplit,
        patchcore_obs: PatchCoreObservation | None = None,
        *,
        dry_run_crop_placeholder: str | None = None,
    ) -> str:
        del split, patchcore_obs, dry_run_crop_placeholder
        return (
            f"請讀取這張待測影像：{sample.image_path.resolve()}\n\n"
            "這個工件有沒有瑕疵？\n\n"
            f"{JSON_FORMAT_INSTRUCTION}"
        )


class SkillChecklistVlmStrategy:
    """V2: Query image + 1 good reference image + fixed official category checklist."""

    name = EvalConfigName.V2
    requires_patchcore = False

    def build_prompt(
        self,
        sample: SampleItem,
        split: CategorySplit,
        patchcore_obs: PatchCoreObservation | None = None,
        *,
        dry_run_crop_placeholder: str | None = None,
    ) -> str:
        del patchcore_obs, dry_run_crop_placeholder
        checklist = CATEGORY_CHECKLISTS[split.category]
        return (
            "請讀取以下兩張本機影像並執行品質檢驗：\n"
            f"1. 良品參考影像：{split.good_exemplar.image_path.resolve()}\n"
            f"2. 待測影像：{sample.image_path.resolve()}\n\n"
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
        sample: SampleItem,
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
                f"1. 待測完整影像：{sample.image_path.resolve()}\n"
                f"2. 視覺異常偵測器標出之最可疑區域放大裁切圖：{crop_display}{bbox_note}\n"
            )
        else:
            image_block = (
                "請讀取以下本機影像並執行品質檢驗（前級偵測器未輸出局部裁切框）：\n"
                f"1. 待測完整影像：{sample.image_path.resolve()}\n"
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


# --- Untrusted VLM JSON response parser --------------------------------------


def _validate_decision_payload(obj: Any) -> tuple[VlmDecision | None, str | None]:
    if not isinstance(obj, dict):
        return None, f"expected JSON object, got {type(obj).__name__}"

    if "defect" not in obj:
        return None, "missing required field 'defect'"
    raw_defect = obj["defect"]
    if not isinstance(raw_defect, bool):
        return None, f"field 'defect' must be boolean, got {type(raw_defect).__name__}"

    if "confidence" not in obj:
        return None, "missing required field 'confidence'"
    raw_conf = obj["confidence"]
    if isinstance(raw_conf, bool) or not isinstance(raw_conf, (int, float)):
        return None, f"field 'confidence' must be numeric, got {type(raw_conf).__name__}"
    conf = float(raw_conf)
    if not math.isfinite(conf) or conf < 0.0 or conf > 1.0:
        return None, f"field 'confidence' must be finite in [0, 1], got {raw_conf!r}"

    if "reason" not in obj:
        return None, "missing required field 'reason'"
    raw_reason = obj["reason"]
    if not isinstance(raw_reason, str):
        return None, f"field 'reason' must be string, got {type(raw_reason).__name__}"

    return VlmDecision(defect=raw_defect, confidence=conf, reason=raw_reason.strip()), None


def _extract_json_objects(text: str) -> list[Any]:
    """Safely scan text for JSON objects using stdlib JSONDecoder.raw_decode."""
    decoder = json.JSONDecoder()
    found: list[Any] = []
    pos = 0
    length = len(text)
    while pos < length:
        brace_idx = text.find("{", pos)
        if brace_idx == -1:
            break
        try:
            obj, end_idx = decoder.raw_decode(text, brace_idx)
        except json.JSONDecodeError:
            pos = brace_idx + 1
            continue
        found.append(obj)
        pos = max(end_idx, brace_idx + 1)
    return found


def parse_vlm_response(raw_text: str) -> tuple[VlmDecision | None, str | None]:
    """Parse an untrusted VLM text response into a validated VlmDecision.

    Accepts raw JSON, JSON inside ```json ... ``` code fences, or a JSON object
    surrounded by extra prose. Never executes any part of the response.
    """
    if not isinstance(raw_text, str) or not raw_text.strip():
        return None, "empty response"

    stripped = raw_text.strip()
    last_error = "no valid JSON object found"

    # 1. Exact JSON object
    try:
        direct = json.loads(stripped)
    except json.JSONDecodeError:
        direct = None
    if direct is not None:
        decision, err = _validate_decision_payload(direct)
        if decision is not None:
            return decision, None
        last_error = err or last_error

    # 2. Fenced ```json ... ``` or ``` ... ``` blocks
    for match in _CODE_FENCE_RE.finditer(stripped):
        block = match.group(1).strip()
        if not block:
            continue
        try:
            parsed_block = json.loads(block)
        except json.JSONDecodeError:
            candidates = _extract_json_objects(block)
        else:
            candidates = [parsed_block]
        for candidate in candidates:
            decision, err = _validate_decision_payload(candidate)
            if decision is not None:
                return decision, None
            last_error = err or last_error

    # 3. Embedded JSON object with leading/trailing prose (prefer last valid match)
    embedded = _extract_json_objects(stripped)
    for candidate in reversed(embedded):
        decision, err = _validate_decision_payload(candidate)
        if decision is not None:
            return decision, None
        last_error = err or last_error

    return None, last_error


# --- VLM client protocol & CliLlmRouter adapter ------------------------------


class VlmClient(Protocol):
    """Async interface for invoking a multimodal VLM on a text prompt containing image paths."""

    async def complete(self, prompt: str) -> str: ...

    async def aclose(self) -> None: ...


VlmCallable = Callable[[str], str | Awaitable[str]]


class CallableVlmClient:
    """Adapter turning any sync or async callable (prompt -> str) into a VlmClient."""

    def __init__(self, fn: VlmCallable) -> None:
        self._fn = fn

    async def complete(self, prompt: str) -> str:
        result = self._fn(prompt)
        if inspect.isawaitable(result):
            return str(await result)
        return str(result)

    async def aclose(self) -> None:
        return None


def _ensure_print_timeout(command: Sequence[str], print_timeout: str) -> list[str]:
    cmd = list(command)
    if not cmd or Path(cmd[0]).name != "agy" or "--print-timeout" in cmd:
        return cmd
    for flag in ("-p", "--print", "--prompt"):
        if flag in cmd:
            idx = cmd.index(flag)
            return [*cmd[:idx], "--print-timeout", print_timeout, *cmd[idx:]]
    return [*cmd, "--print-timeout", print_timeout]


def build_agy_router_config(
    models_config_path: Path,
    model_name: str,
    *,
    print_timeout: str = AGY_PRINT_TIMEOUT,
) -> list[dict[str, Any]]:
    """Build a single-model CliLlmRouter config derived from config/models.agy.json."""
    if not models_config_path.is_file():
        raise FileNotFoundError(f"Models config file not found: {models_config_path}")

    raw_entries = json.loads(models_config_path.read_text(encoding="utf-8"))
    if not isinstance(raw_entries, list) or not raw_entries:
        raise ValueError(f"Models config {models_config_path} must be a non-empty JSON list")

    selected: dict[str, Any] | None = None
    template_entry: dict[str, Any] | None = None
    for entry in raw_entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("protocol") == "cli" and template_entry is None:
            template_entry = dict(entry)
        if entry.get("modelName") == model_name:
            selected = dict(entry)
            break

    if selected is None:
        if template_entry is None:
            raise ValueError(f"No CLI model template found in {models_config_path}")
        selected = dict(template_entry)
        selected["modelName"] = model_name

    if selected.get("protocol") != "cli":
        raise ValueError(
            f"Model {model_name!r} in {models_config_path} must use protocol='cli', "
            f"got {selected.get('protocol')!r}"
        )

    raw_cmd = selected.get("command")
    if not isinstance(raw_cmd, list) or not raw_cmd:
        raise ValueError(f"Model {model_name!r} is missing a valid command list")

    selected["command"] = _ensure_print_timeout(raw_cmd, print_timeout)
    selected["timeout"] = max(float(selected.get("timeout", DEFAULT_CLI_TIMEOUT)), 180.0)
    return [selected]


class AgyCliVlmClient:
    """VlmClient backed by evoskill.llm.CliLlmRouter pinned to a single CLI model."""

    def __init__(
        self,
        model_name: str,
        *,
        models_config_path: Path = DEFAULT_MODELS_CONFIG_PATH,
        print_timeout: str = AGY_PRINT_TIMEOUT,
    ) -> None:
        # Lazy import avoids importing disesfgewuAgent native deps before PyTorch loads.
        from evoskill.llm import CliLlmRouter

        self._model_name = model_name
        config_entries = build_agy_router_config(
            models_config_path,
            model_name,
            print_timeout=print_timeout,
        )
        self._router = CliLlmRouter(config_entries, default_timeout=DEFAULT_CLI_TIMEOUT)

    async def complete(self, prompt: str) -> str:
        response = await self._router.connect(prompt, modelName=self._model_name)
        return response if isinstance(response, str) else str(response)

    async def aclose(self) -> None:
        await self._router.close()


# --- PatchCore helper & V3 enlarged crop -------------------------------------


def _crop_filename(sample_id: str) -> str:
    safe_id = re.sub(r"[^A-Za-z0-9._-]+", "_", sample_id).strip("_")
    return f"{safe_id}_v3_crop.png"


def prepare_v3_crop(
    query_path: Path,
    bbox: BBox,
    out_path: Path,
    *,
    target_long_side: int = V3_CROP_TARGET_LONG_SIDE,
    max_scale: float = V3_CROP_MAX_SCALE,
) -> Path:
    """Crop bbox via evoskill.vision.crop and enlarge for close-up VLM inspection."""
    crop(query_path, bbox, out_path)
    with Image.open(out_path) as cropped_img:
        rgb = cropped_img.convert("RGB")
        long_side = max(rgb.width, rgb.height)
        if long_side < target_long_side and long_side > 0:
            scale = min(max_scale, target_long_side / float(long_side))
            if scale > 1.0:
                new_w = max(1, round(rgb.width * scale))
                new_h = max(1, round(rgb.height * scale))
                enlarged = rgb.resize((new_w, new_h), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                enlarged.save(buf, format="PNG")
                write_atomic(out_path, buf.getvalue())
    return out_path.resolve()


def run_patchcore_for_split(
    split: CategorySplit,
    backend: VisionBackend,
    *,
    tmp_dir: Path,
    save_crops: bool,
) -> dict[str, PatchCoreObservation]:
    """Run PatchCore (with train/good references) on every test image in a category split."""
    if len(split.patchcore_references) < 2:
        raise ValueError(
            f"PatchCore requires at least 2 train/good references for {split.category}, "
            f"got {len(split.patchcore_references)}"
        )

    ref_paths = [ref.image_path for ref in split.patchcore_references]
    exemplar_path = split.good_exemplar.image_path
    observations: dict[str, PatchCoreObservation] = {}
    cat_crop_dir = Path(tmp_dir) / split.category

    for item, _ in split.test_samples:
        t0 = time.perf_counter()
        bbox, score = backend.locate(
            item.image_path,
            exemplar_path,
            threshold=0.0,
            references=ref_paths,
        )
        elapsed = time.perf_counter() - t0

        crop_path: Path | None = None
        if save_crops and bbox is not None:
            dest = cat_crop_dir / _crop_filename(item.sample_id)
            crop_path = prepare_v3_crop(item.image_path, bbox, dest)

        observations[item.sample_id] = PatchCoreObservation(
            bbox=bbox,
            score=float(score),
            elapsed_sec=float(elapsed),
            crop_path=crop_path,
        )
    return observations


def build_patchcore_baseline_records(
    split: CategorySplit,
    observations: dict[str, PatchCoreObservation],
    *,
    threshold: float = PATCHCORE_THRESHOLD,
) -> list[SampleEvalRecord]:
    """Convert PatchCore observations into unified SampleEvalRecord rows at threshold."""
    records: list[SampleEvalRecord] = []
    for item, kind in split.test_samples:
        obs = observations[item.sample_id]
        predicted = obs.score >= threshold
        records.append(
            SampleEvalRecord(
                sample_id=item.sample_id,
                image_path=str(item.image_path.resolve()),
                category=split.category,
                anomaly_kind=kind,
                is_anomalous=item.is_anomalous,
                predicted_defect=predicted,
                confidence=obs.score if predicted else (1.0 - obs.score),
                anomaly_score=obs.score,
                unparsed=False,
                retries=0,
                call_durations_sec=(round(obs.elapsed_sec, 6),),
                reason=f"patchcore_score={obs.score:.4f} (threshold={threshold:.2f})",
                raw_response=None,
                raw_responses=(),
                parse_error=None,
                patchcore_score=round(obs.score, 6),
                patchcore_bbox=obs.bbox.model_dump(mode="json") if obs.bbox is not None else None,
                crop_path=str(obs.crop_path) if obs.crop_path is not None else None,
            )
        )
    return records


# --- VLM single-sample execution & unified metrics ---------------------------


async def evaluate_vlm_sample(
    sample: SampleItem,
    anomaly_kind: AnomalyKind,
    split: CategorySplit,
    strategy: PromptStrategy,
    vlm_client: VlmClient,
    patchcore_obs: PatchCoreObservation | None = None,
) -> SampleEvalRecord:
    """Invoke VLM on one sample with at most 1 retry on JSON parse failure."""
    base_prompt = strategy.build_prompt(sample, split, patchcore_obs=patchcore_obs)
    prompts = (base_prompt, base_prompt + RETRY_FORMAT_SUFFIX)

    raw_responses: list[str] = []
    durations: list[float] = []
    decision: VlmDecision | None = None
    last_error: str | None = None

    for attempt_idx, prompt in enumerate(prompts):
        t0 = time.perf_counter()
        try:
            raw = await vlm_client.complete(prompt)
        except Exception as exc:
            elapsed = time.perf_counter() - t0
            durations.append(round(elapsed, 6))
            raw_responses.append(f"<ERROR: {type(exc).__name__}: {exc}>")
            last_error = f"vlm_call_failed: {exc}"
            logger.warning(
                "%s [%s] %s attempt %d failed: %s",
                split.category,
                strategy.name.value,
                sample.sample_id,
                attempt_idx + 1,
                exc,
            )
            continue

        elapsed = time.perf_counter() - t0
        durations.append(round(elapsed, 6))
        raw_responses.append(raw)

        parsed, err = parse_vlm_response(raw)
        if parsed is not None:
            decision = parsed
            last_error = None
            break

        last_error = err or "parse_error"
        logger.warning(
            "%s [%s] %s attempt %d parse failed (%s)",
            split.category,
            strategy.name.value,
            sample.sample_id,
            attempt_idx + 1,
            last_error,
        )

    retries = max(0, len(durations) - 1)
    pc_score = round(patchcore_obs.score, 6) if patchcore_obs is not None else None
    pc_bbox = (
        patchcore_obs.bbox.model_dump(mode="json")
        if patchcore_obs is not None and patchcore_obs.bbox is not None
        else None
    )
    crop_path_str = (
        str(patchcore_obs.crop_path)
        if patchcore_obs is not None and patchcore_obs.crop_path is not None
        else None
    )

    if decision is None:
        return SampleEvalRecord(
            sample_id=sample.sample_id,
            image_path=str(sample.image_path.resolve()),
            category=split.category,
            anomaly_kind=anomaly_kind,
            is_anomalous=sample.is_anomalous,
            predicted_defect=None,
            confidence=None,
            anomaly_score=UNPARSED_AUROC_SCORE,
            unparsed=True,
            retries=retries,
            call_durations_sec=tuple(durations),
            reason=None,
            raw_response=raw_responses[-1] if raw_responses else None,
            raw_responses=tuple(raw_responses),
            parse_error=last_error,
            patchcore_score=pc_score,
            patchcore_bbox=pc_bbox,
            crop_path=crop_path_str,
        )

    anomaly_score = decision.confidence if decision.defect else (1.0 - decision.confidence)
    return SampleEvalRecord(
        sample_id=sample.sample_id,
        image_path=str(sample.image_path.resolve()),
        category=split.category,
        anomaly_kind=anomaly_kind,
        is_anomalous=sample.is_anomalous,
        predicted_defect=decision.defect,
        confidence=round(decision.confidence, 6),
        anomaly_score=round(anomaly_score, 6),
        unparsed=False,
        retries=retries,
        call_durations_sec=tuple(durations),
        reason=decision.reason,
        raw_response=raw_responses[-1],
        raw_responses=tuple(raw_responses),
        parse_error=None,
        patchcore_score=pc_score,
        patchcore_bbox=pc_bbox,
        crop_path=crop_path_str,
    )


def compute_metrics(
    category: str,
    config: str,
    records: Sequence[SampleEvalRecord],
) -> MetricsSummary:
    """Compute accuracy, confusion counts, AUROC, subtype recalls, unparsed, and latency.

    Unparsed samples are never dropped: they are counted as errors (FP if ground truth is
    good, FN if ground truth is anomalous) and receive neutral score 0.5 for AUROC.
    """
    if not records:
        raise ValueError(f"Cannot compute metrics for {category}/{config}: empty records")

    tp = fp = tn = fn = 0
    n_good = n_logical = n_structural = 0
    tp_logical = tp_structural = 0
    unparsed_count = 0
    total_calls = 0
    total_sec = 0.0

    labels = np.empty(len(records), dtype=np.int64)
    scores = np.empty(len(records), dtype=np.float64)

    for idx, rec in enumerate(records):
        labels[idx] = 1 if rec.is_anomalous else 0
        scores[idx] = float(rec.anomaly_score)
        total_calls += len(rec.call_durations_sec)
        total_sec += sum(rec.call_durations_sec)

        if rec.anomaly_kind == AnomalyKind.GOOD:
            n_good += 1
        elif rec.anomaly_kind == AnomalyKind.LOGICAL:
            n_logical += 1
        elif rec.anomaly_kind == AnomalyKind.STRUCTURAL:
            n_structural += 1

        if rec.unparsed or rec.predicted_defect is None:
            unparsed_count += 1
            if rec.is_anomalous:
                fn += 1
            else:
                fp += 1
            continue

        if rec.is_anomalous and rec.predicted_defect:
            tp += 1
            if rec.anomaly_kind == AnomalyKind.LOGICAL:
                tp_logical += 1
            elif rec.anomaly_kind == AnomalyKind.STRUCTURAL:
                tp_structural += 1
        elif not rec.is_anomalous and rec.predicted_defect:
            fp += 1
        elif not rec.is_anomalous and not rec.predicted_defect:
            tn += 1
        else:
            fn += 1

    n_samples = len(records)
    n_anomalous = n_samples - n_good
    accuracy = (tp + tn) / float(n_samples)
    auroc = (
        round(float(compute_auroc(labels, scores)), 6)
        if n_good > 0 and n_anomalous > 0
        else None
    )
    logical_recall = round(tp_logical / float(n_logical), 6) if n_logical > 0 else None
    structural_recall = (
        round(tp_structural / float(n_structural), 6) if n_structural > 0 else None
    )
    sec_per_call = round(total_sec / float(total_calls), 6) if total_calls > 0 else 0.0
    sec_per_sample = round(total_sec / float(n_samples), 6)

    return MetricsSummary(
        category=category,
        config=config,
        n_samples=n_samples,
        n_good=n_good,
        n_anomalous=n_anomalous,
        n_logical=n_logical,
        n_structural=n_structural,
        tp=tp,
        fp=fp,
        tn=tn,
        fn=fn,
        accuracy=round(accuracy, 6),
        auroc=auroc,
        logical_recall=logical_recall,
        structural_recall=structural_recall,
        unparsed=unparsed_count,
        total_calls=total_calls,
        sec_per_call=sec_per_call,
        sec_per_sample=sec_per_sample,
    )


# --- Formatting & dry-run ----------------------------------------------------


def _fmt_opt_float(val: float | None, digits: int = 4) -> str:
    return f"{val:.{digits}f}" if val is not None else "N/A"


def format_summary_table(
    summaries: Sequence[MetricsSummary],
    patchcore_notes: dict[str, str] | None = None,
) -> str:
    """Format a compact fixed-width summary table for terminal output."""
    headers = (
        "Category",
        "Config",
        "Acc",
        "TP/FP/TN/FN",
        "AUROC",
        "LogRec",
        "StrRec",
        "Unp",
        "Sec/Call",
    )
    rows: list[tuple[str, ...]] = []
    for s in summaries:
        rows.append(
            (
                s.category,
                s.config,
                f"{s.accuracy:.4f}",
                f"{s.tp}/{s.fp}/{s.tn}/{s.fn}",
                _fmt_opt_float(s.auroc),
                _fmt_opt_float(s.logical_recall),
                _fmt_opt_float(s.structural_recall),
                str(s.unparsed),
                f"{s.sec_per_call:.2f}",
            )
        )

    widths = [
        max(len(h), *(len(row[col]) for row in rows)) if rows else len(h)
        for col, h in enumerate(headers)
    ]
    sep = "-+-".join("-" * w for w in widths)
    lines = [
        " | ".join(h.ljust(widths[i]) for i, h in enumerate(headers)),
        sep,
    ]
    for row in rows:
        lines.append(" | ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)))

    if patchcore_notes:
        for cat, note in patchcore_notes.items():
            lines.append(f"[Note] {cat} PatchCore baseline: {note}")
    return "\n".join(lines)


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
            f"{split.good_exemplar.sample_id} -> {split.good_exemplar.image_path}"
        )
        lines.append(
            f"  PatchCore References ({len(split.patchcore_references)}, from train/good):"
        )
        for idx, ref in enumerate(split.patchcore_references, start=1):
            lines.append(f"    {idx:2d}. {ref.sample_id} -> {ref.image_path}")

        lines.append(
            f"  Test Images (total={len(split.test_samples)}: "
            f"good={len(split.test_good)}, logical={len(split.test_logical)}, "
            f"structural={len(split.test_structural)}):"
        )
        for idx, (item, kind) in enumerate(split.test_samples, start=1):
            lines.append(
                f"    {idx:2d}. [{kind.value:10s}] {item.sample_id} -> {item.image_path}"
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


# --- Orchestration -----------------------------------------------------------


def _serialize_sample_item(item: SampleItem) -> dict[str, Any]:
    return {
        "sample_id": item.sample_id,
        "image_path": str(item.image_path.resolve()),
        "is_anomalous": item.is_anomalous,
    }


def _serialize_record(rec: SampleEvalRecord) -> dict[str, Any]:
    data = asdict(rec)
    data["anomaly_kind"] = rec.anomaly_kind.value
    data["call_durations_sec"] = list(rec.call_durations_sec)
    data["raw_responses"] = list(rec.raw_responses)
    return data


async def run_evaluation(
    *,
    categories: Sequence[str] = DEFAULT_CATEGORIES,
    n_per_class: int = DEFAULT_N_PER_CLASS,
    configs: Sequence[EvalConfigName] = DEFAULT_CONFIGS,
    model_name: str = DEFAULT_MODEL,
    seed: int = DEFAULT_SEED,
    output_path: Path | None = DEFAULT_OUTPUT_PATH,
    datasets_root: Path = DEFAULT_MVTEC_LOCO_DIR,
    models_config_path: Path = DEFAULT_MODELS_CONFIG_PATH,
    tmp_dir: Path = DEFAULT_TMP_DIR,
    vlm_client: VlmClient | VlmCallable | None = None,
    patchcore_backend: VisionBackend | None = None,
) -> dict[str, Any]:
    """Execute the full MVTec LOCO VLM evaluation and optionally write JSON output."""
    verify_auroc_self_check()
    t_start = time.perf_counter()

    splits = [
        sample_category_split(
            datasets_root,
            cat,
            n_per_class=n_per_class,
            seed=seed,
        )
        for cat in categories
    ]
    for split in splits:
        for warn in split.warnings:
            logger.warning("%s", warn)

    needs_v3 = EvalConfigName.V3 in configs
    resolved_pc_backend = patchcore_backend
    patchcore_unavailable_reason: str | None = None

    if resolved_pc_backend is None:
        try:
            resolved_pc_backend = PatchCoreBackend()
        except BackendError as exc:
            if needs_v3:
                raise
            patchcore_unavailable_reason = str(exc)
            logger.warning(
                "PatchCore standalone baseline skipped (not required for %s): %s",
                [c.value for c in configs],
                exc,
            )

    summaries: list[MetricsSummary] = []
    results_by_category: dict[str, dict[str, list[dict[str, Any]]]] = {
        split.category: {} for split in splits
    }
    patchcore_baseline_status: dict[str, dict[str, str]] = {}
    patchcore_notes: dict[str, str] = {}
    pc_obs_by_category: dict[str, dict[str, PatchCoreObservation]] = {}

    # Phase 1: Run PatchCore across all splits before initializing CliLlmRouter
    # (prevents native dylib load-order conflicts between PyTorch and CLI router deps).
    for split in splits:
        if resolved_pc_backend is not None:
            pc_observations = run_patchcore_for_split(
                split,
                resolved_pc_backend,
                tmp_dir=tmp_dir,
                save_crops=needs_v3,
            )
            pc_obs_by_category[split.category] = pc_observations
            pc_records = build_patchcore_baseline_records(
                split,
                pc_observations,
                threshold=PATCHCORE_THRESHOLD,
            )
            pc_summary = compute_metrics(split.category, "PatchCore", pc_records)
            summaries.append(pc_summary)
            results_by_category[split.category]["PatchCore"] = [
                _serialize_record(r) for r in pc_records
            ]
            patchcore_baseline_status[split.category] = {"status": "ok"}
            logger.info(
                "%s [PatchCore t=%.1f] acc=%.4f auroc=%s tp/fp/tn/fn=%d/%d/%d/%d",
                split.category,
                PATCHCORE_THRESHOLD,
                pc_summary.accuracy,
                _fmt_opt_float(pc_summary.auroc),
                pc_summary.tp,
                pc_summary.fp,
                pc_summary.tn,
                pc_summary.fn,
            )
        else:
            reason = patchcore_unavailable_reason or "PatchCore backend unavailable"
            patchcore_baseline_status[split.category] = {
                "status": "unavailable",
                "reason": reason,
            }
            patchcore_notes[split.category] = reason

    owns_vlm_client = vlm_client is None
    if vlm_client is None:
        client: VlmClient = AgyCliVlmClient(
            model_name,
            models_config_path=models_config_path,
        )
    elif callable(vlm_client):
        client = CallableVlmClient(vlm_client)
    else:
        client = vlm_client

    # Phase 2: Run VLM configurations across all splits.
    try:
        for split in splits:
            pc_observations = pc_obs_by_category.get(split.category)
            for cfg in configs:
                strategy = CONFIG_STRATEGIES[cfg]
                cfg_records: list[SampleEvalRecord] = []
                for item, kind in split.test_samples:
                    obs = (
                        pc_observations[item.sample_id]
                        if strategy.requires_patchcore and pc_observations is not None
                        else None
                    )
                    rec = await evaluate_vlm_sample(
                        item,
                        kind,
                        split,
                        strategy,
                        client,
                        patchcore_obs=obs,
                    )
                    cfg_records.append(rec)
                    logger.info(
                        "%s [%s] %s (%s) -> defect=%s conf=%s unparsed=%s (%.2fs)",
                        split.category,
                        cfg.value,
                        item.sample_id,
                        kind.value,
                        rec.predicted_defect,
                        rec.confidence,
                        rec.unparsed,
                        sum(rec.call_durations_sec),
                    )

                cfg_summary = compute_metrics(split.category, cfg.value, cfg_records)
                summaries.append(cfg_summary)
                results_by_category[split.category][cfg.value] = [
                    _serialize_record(r) for r in cfg_records
                ]
    finally:
        if owns_vlm_client:
            await client.aclose()

    total_wall = time.perf_counter() - t_start
    table_text = format_summary_table(summaries, patchcore_notes=patchcore_notes or None)

    payload: dict[str, Any] = {
        "metadata": {
            "experiment": "WO-020_M12a_mvtec_loco_vlm_eval",
            "timestamp_utc": datetime.now(UTC).isoformat(),
            "model": model_name,
            "seed": seed,
            "n_per_class": n_per_class,
            "categories": list(categories),
            "configs": [c.value for c in configs],
            "patchcore_num_references": PATCHCORE_NUM_REFERENCES,
            "patchcore_threshold": PATCHCORE_THRESHOLD,
            "auroc_self_check": "passed",
            "unparsed_handling": (
                "Retried once; remaining unparsed samples are kept (never dropped), "
                "counted as incorrect (FP for good, FN for anomalous), and assigned "
                f"neutral anomaly score {UNPARSED_AUROC_SCORE} for AUROC."
            ),
            "checklists": {cat: CATEGORY_CHECKLISTS[cat] for cat in categories},
            "total_wall_sec": round(total_wall, 3),
        },
        "splits": {
            split.category: {
                "good_exemplar": _serialize_sample_item(split.good_exemplar),
                "patchcore_references": [
                    _serialize_sample_item(r) for r in split.patchcore_references
                ],
                "test_good": [_serialize_sample_item(x) for x in split.test_good],
                "test_logical": [_serialize_sample_item(x) for x in split.test_logical],
                "test_structural": [_serialize_sample_item(x) for x in split.test_structural],
                "warnings": list(split.warnings),
            }
            for split in splits
        },
        "patchcore_baseline_status": patchcore_baseline_status,
        "summary": [asdict(s) for s in summaries],
        "table": table_text,
        "results": results_by_category,
    }

    if output_path is not None:
        write_atomic(
            output_path,
            (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
        )
        logger.info("Wrote VLM evaluation results to %s (total %.2fs)", output_path, total_wall)

    return payload


# --- CLI ---------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate VLM configurations (V1 pure, V2 + checklist, V3 + PatchCore crop) "
            "and standalone PatchCore on MVTec LOCO."
        )
    )
    parser.add_argument(
        "--categories",
        nargs="+",
        choices=DEFAULT_CATEGORIES,
        default=list(DEFAULT_CATEGORIES),
        help="MVTec LOCO categories to evaluate (default: splicing_connectors pushpins).",
    )
    parser.add_argument(
        "--n-per-class",
        type=int,
        default=DEFAULT_N_PER_CLASS,
        help="Test images per class (good vs anomalous, anomalies split 50/50; default: 10).",
    )
    parser.add_argument(
        "--configs",
        nargs="+",
        choices=[c.value for c in DEFAULT_CONFIGS],
        default=[c.value for c in DEFAULT_CONFIGS],
        help="VLM configurations to run (default: V1 V2 V3).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=DEFAULT_MODEL,
        help=f"CLI model name passed to agy (default: {DEFAULT_MODEL}).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"Deterministic random seed for sampling (default: {DEFAULT_SEED}).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Output JSON path (default: {DEFAULT_OUTPUT_PATH}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print sampled files, references, checklists, and full prompts without model calls.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.n_per_class < 1:
        parser.error("--n-per-class must be >= 1")

    selected_configs = tuple(EvalConfigName(c) for c in args.configs)

    if args.dry_run:
        verify_auroc_self_check()
        splits = [
            sample_category_split(
                DEFAULT_MVTEC_LOCO_DIR,
                cat,
                n_per_class=args.n_per_class,
                seed=args.seed,
            )
            for cat in args.categories
        ]
        print(
            render_dry_run(
                splits,
                selected_configs,
                model_name=args.model,
                seed=args.seed,
                n_per_class=args.n_per_class,
            )
        )
        return 0

    payload = asyncio.run(
        run_evaluation(
            categories=args.categories,
            n_per_class=args.n_per_class,
            configs=selected_configs,
            model_name=args.model,
            seed=args.seed,
            output_path=args.output,
        )
    )
    print(payload["table"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
