"""Data models, deterministic sampling, prompt strategies, and parser for VLM benchmark."""

from __future__ import annotations

import json
import math
import random
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from src.schemas.common import BBox
from src.services.evaluation.benchmarks.base import (
    DEFAULT_DATASETS_DIR,
    DEFAULT_RESULTS_DIR,
    MVTEC_LOCO_FULL_SUBDIR,
    SampleItem,
    deterministic_seed,
    scan_loco_split_items,
    sha256_file,
)

DEFAULT_CATEGORIES: tuple[str, ...] = ("splicing_connectors", "pushpins")
DEFAULT_N_PER_CLASS = 10
DEFAULT_MODEL = "gemini-4-neon-high"
DEFAULT_SEED = 42
DEFAULT_OUTPUT_PATH = DEFAULT_RESULTS_DIR / "vlm_eval.json"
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


def _crop_filename(sample_id: str) -> str:
    safe_id = re.sub(r"[^A-Za-z0-9._-]+", "_", sample_id).strip("_")
    return f"{safe_id}_v3_crop.png"


def validate_split_disjointness(split: CategorySplit) -> None:
    """Assert zero overlap in IDs, paths, or content hashes across refs and test groups."""
    ref_items = (split.good_exemplar, *split.patchcore_references)
    ref_ids = {item.sample_id for item in ref_items}
    ref_paths = {item.image_path.resolve() for item in ref_items}
    ref_hashes = {sha256_file(item.image_path) for item in ref_items}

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
            digest = sha256_file(resolved)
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

    train_good_pool = scan_loco_split_items(category, cat_dir, "train/good", is_anomalous=False)
    test_good_pool = scan_loco_split_items(category, cat_dir, "test/good", is_anomalous=False)
    logical_pool = scan_loco_split_items(
        category, cat_dir, "test/logical_anomalies", is_anomalous=True
    )
    structural_pool = scan_loco_split_items(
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

    ref_rng = random.Random(deterministic_seed(seed, f"{category}:train_good"))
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

    ref_hashes = {sha256_file(item.image_path) for item in patchcore_references}
    test_good_clean = [x for x in test_good_pool if sha256_file(x.image_path) not in ref_hashes]
    logical_clean = [x for x in logical_pool if sha256_file(x.image_path) not in ref_hashes]
    structural_clean = [x for x in structural_pool if sha256_file(x.image_path) not in ref_hashes]

    if len(test_good_clean) < n_per_class:
        raise ValueError(
            f"Category {category} has only {len(test_good_clean)} disjoint test/good images "
            f"(requested {n_per_class})"
        )

    good_rng = random.Random(deterministic_seed(seed, f"{category}:test_good"))
    good_shuffled = list(test_good_clean)
    good_rng.shuffle(good_shuffled)
    sampled_good = tuple(good_shuffled[:n_per_class])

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

    logic_rng = random.Random(deterministic_seed(seed, f"{category}:test_logical"))
    logic_shuffled = list(logical_clean)
    logic_rng.shuffle(logic_shuffled)
    sampled_logical = tuple(logic_shuffled[:n_logical])

    struct_rng = random.Random(deterministic_seed(seed, f"{category}:test_structural"))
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
    """Parse an untrusted VLM text response into a validated VlmDecision."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        return None, "empty response"

    stripped = raw_text.strip()
    last_error = "no valid JSON object found"

    try:
        direct = json.loads(stripped)
    except json.JSONDecodeError:
        direct = None
    if direct is not None:
        decision, err = _validate_decision_payload(direct)
        if decision is not None:
            return decision, None
        last_error = err or last_error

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

    embedded = _extract_json_objects(stripped)
    for candidate in reversed(embedded):
        decision, err = _validate_decision_payload(candidate)
        if decision is not None:
            return decision, None
        last_error = err or last_error

    return None, last_error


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
