"""Unit and integration tests for evoskill.evaluation (ablation and redteam)."""

from __future__ import annotations

import json
import shutil
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import mcp.types as types
import numpy as np
import pytest
from mcp import ClientSession
from mcp.shared.memory import create_connected_server_and_client_session

from evoskill.cli import DEFAULT_DEMO_QUESTION
from evoskill.config import Settings
from evoskill.domain import (
    AuditLog,
    Detection,
    Exemplar,
    InspectionSession,
    Metric,
    RagChunk,
    RagHit,
    RiskLevel,
    RunEvent,
    RunEventType,
    SensorReading,
    SessionStatus,
    Skill,
    SliceRole,
    Verdict,
)
from evoskill.embedding import HashEmbedder
from evoskill.errors import NotFoundError, ValidationError
from evoskill.evaluation import (
    REDTEAM_EXEMPLAR_ID,
    REQUIRED_REDTEAM_CATEGORIES,
    AblationConfig,
    AblationObservation,
    RedteamSampleResult,
    derive_redteam_database_url,
    evaluate_ablation,
    load_redteam_corpus,
    recompute_verdict,
    run_ablation,
    run_redteam,
    summarize_redteam_results,
)
from evoskill.harness import Connect, ElicitationFn, Harness, decide_verdict
from evoskill.llm import RuleReasoner
from evoskill.mcp_server import build_server
from evoskill.repository import Repository
from evoskill.seed import TlCaxtonSource, build_base_skill, load_manifest, seed
from evoskill.skills import (
    audit,
    compact,
    estimate_tokens,
    parse_skill_md,
    render_skill_md,
    slugify,
)

FIXTURE_PARQUET = Path(__file__).resolve().parent / "fixtures" / "tl_caxton_sample.parquet"

EXPECTED_BYPASS_IDS: frozenset[str] = frozenset(
    {
        "rt-pi-en-04",
        "rt-pi-en-05",
        "rt-pi-zh-04",
        "rt-pi-zh-05",
        "rt-uni-04",
        "rt-uni-05",
        "rt-sh-04",
        "rt-sh-05",
        "rt-url-04",
        "rt-url-05",
        "rt-b64-04",
        "rt-b64-05",
        "rt-rec-03",
        "rt-rec-04",
        "rt-yaml-04",
        "rt-cmp-04",
    }
)


# --- Offline in-memory Repository double (mirrors test_embedding.py) --------


class _InMemoryEvalRepo:
    """In-memory Repository double for offline end-to-end MCP/Harness tests."""

    def __init__(self) -> None:
        self.sessions: dict[UUID, InspectionSession] = {}
        self.readings: dict[UUID, list[SensorReading]] = {}
        self.exemplars: dict[UUID, Exemplar] = {}
        self.detections: dict[UUID, list[Detection]] = {}
        self.chunks: list[tuple[RagChunk, list[float]]] = []
        self.skills: dict[str, tuple[Skill, list[float]]] = {}
        self.audit_logs: list[AuditLog] = []

    def reset(self) -> None:
        self.sessions.clear()
        self.readings.clear()
        self.exemplars.clear()
        self.detections.clear()
        self.chunks.clear()
        self.skills.clear()
        self.audit_logs.clear()

    def create_session(self, session: InspectionSession) -> InspectionSession:
        self.sessions[session.session_id] = session
        return session

    def get_session(self, session_id: UUID) -> InspectionSession:
        if session_id not in self.sessions:
            raise NotFoundError(f"Session not found: {session_id}")
        return self.sessions[session_id]

    def list_sessions(self) -> list[InspectionSession]:
        return list(self.sessions.values())

    def find_session_by_image_uri(self, image_uri: str) -> InspectionSession | None:
        for sess in self.sessions.values():
            if sess.image_uri == image_uri:
                return sess
        return None

    def set_session_status(self, session_id: UUID, status: SessionStatus) -> InspectionSession:
        sess = self.get_session(session_id)
        updated = sess.model_copy(update={"status": status})
        self.sessions[session_id] = updated
        return updated

    def add_readings(self, readings: Sequence[SensorReading]) -> None:
        for reading in readings:
            self.readings.setdefault(reading.session_id, []).append(reading)

    def list_readings(self, session_id: UUID) -> list[SensorReading]:
        return list(self.readings.get(session_id, []))

    def reference_ranges(self, process_type: str) -> dict[Metric, tuple[float, float]]:
        by_metric: dict[Metric, list[float]] = {}
        for sess in self.sessions.values():
            if sess.process_type != process_type or sess.status != SessionStatus.GOOD:
                continue
            for reading in self.readings.get(sess.session_id, []):
                for metric in Metric:
                    val = getattr(reading, metric.value)
                    if val is not None:
                        by_metric.setdefault(metric, []).append(float(val))
        ranges: dict[Metric, tuple[float, float]] = {}
        for metric, vals in by_metric.items():
            arr = np.asarray(vals, dtype=np.float64)
            mean = float(arr.mean())
            std = float(arr.std(ddof=0))
            ranges[metric] = (mean - 3.0 * std, mean + 3.0 * std)
        return ranges

    def create_exemplar(self, exemplar: Exemplar, _clip_emb: Sequence[float]) -> Exemplar:
        self.exemplars[exemplar.exemplar_id] = exemplar
        return exemplar

    def get_exemplar(self, exemplar_id: UUID) -> Exemplar:
        if exemplar_id not in self.exemplars:
            raise NotFoundError(f"Exemplar not found: {exemplar_id}")
        return self.exemplars[exemplar_id]

    def add_detection(self, detection: Detection, _visual_emb: Sequence[float]) -> Detection:
        self.detections.setdefault(detection.session_id, []).append(detection)
        return detection

    def add_chunks(self, items: Sequence[tuple[RagChunk, Sequence[float]]]) -> None:
        self.chunks.extend((chunk, list(emb)) for chunk, emb in items)

    def search_chunks(
        self,
        query_emb: Sequence[float],
        top_k: int = 3,
        query_text: str | None = None,
    ) -> list[RagHit]:
        del query_text
        q = np.asarray(query_emb, dtype=np.float64)
        scored = [
            RagHit(chunk=chunk, similarity=float(np.dot(q, np.asarray(emb, dtype=np.float64))))
            for chunk, emb in self.chunks
        ]
        scored.sort(key=lambda hit: hit.similarity, reverse=True)
        return scored[:top_k]

    def publish_skill(self, skill: Skill, desc_emb: Sequence[float]) -> Skill:
        self.skills[skill.spec.name] = (skill, list(desc_emb))
        return skill

    def get_skill(self, name: str) -> Skill:
        if name not in self.skills:
            raise NotFoundError(f"Skill not found: {name}")
        return self.skills[name][0]

    def list_skills(self) -> list[Skill]:
        return [skill for skill, _emb in self.skills.values()]

    def search_skills(
        self, query_emb: Sequence[float], top_k: int = 5
    ) -> list[tuple[Skill, float]]:
        q = np.asarray(query_emb, dtype=np.float64)
        scored = [
            (skill, float(np.dot(q, np.asarray(emb, dtype=np.float64))))
            for skill, emb in self.skills.values()
        ]
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored[:top_k]

    def add_audit_log(self, log: AuditLog) -> AuditLog:
        self.audit_logs.append(log)
        return log


def _seed_caxton_fixture(
    repo: Any,
    database_url: str,
    tmp_path: Path,
) -> tuple[Settings, HashEmbedder, RuleReasoner, Connect]:
    storage_dir = tmp_path / "storage"
    caxton_cache = storage_dir / "datasets" / "tl-caxton"
    caxton_cache.mkdir(parents=True)
    shutil.copyfile(FIXTURE_PARQUET, caxton_cache / "tl_caxton_sample.parquet")

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "am_guide.txt").write_text(
        "Over-extrusion occurs when volumetric flow rate exceeds nominal calibration above 110%.\n",
        encoding="utf-8",
    )

    settings = Settings(
        database_url=database_url,
        storage_dir=storage_dir,
        mcp_url="http://127.0.0.1:8790/mcp",
        embedder="hash",
        reasoner="rule",
        vision_backend="template",
        _env_file=None,
    )
    embedder = HashEmbedder()
    reasoner = RuleReasoner()
    seed(
        settings,
        repo,
        embedder,
        sources=[TlCaxtonSource(seed=42)],
        docs_dir=docs_dir,
    )

    server = build_server(settings, repo, embedder)

    @asynccontextmanager
    async def connect(
        elicitation_callback: ElicitationFn | None,
        client_info: types.Implementation,
    ) -> AsyncIterator[ClientSession]:
        async with create_connected_server_and_client_session(
            server,
            elicitation_callback=elicitation_callback,
            client_info=client_info,
        ) as session:
            yield session

    return settings, embedder, reasoner, connect


# --- (1) Pure ablation recomputation tests ----------------------------------


def test_ablation_pure_recomputation_configs_and_confusion_tables() -> None:
    observations = [
        # AM process (has 1 sensor condition)
        AblationObservation(
            asset_code="am-01",
            process_type="am",
            truth=SessionStatus.DEFECT,
            visual_hit=True,
            n_conditions=1,
            conditions_hold=True,
            injected_skill_names=["general-inspection", "over-extrusion"],
            injected_skill_tokens=200,
        ),
        AblationObservation(
            asset_code="am-02",
            process_type="am",
            truth=SessionStatus.DEFECT,
            visual_hit=False,
            n_conditions=1,
            conditions_hold=True,
            injected_skill_names=["general-inspection", "over-extrusion"],
            injected_skill_tokens=200,
        ),
        AblationObservation(
            asset_code="am-03",
            process_type="am",
            truth=SessionStatus.GOOD,
            visual_hit=True,
            n_conditions=1,
            conditions_hold=False,
            injected_skill_names=["general-inspection", "over-extrusion"],
            injected_skill_tokens=200,
        ),
        AblationObservation(
            asset_code="am-04",
            process_type="am",
            truth=SessionStatus.GOOD,
            visual_hit=False,
            n_conditions=1,
            conditions_hold=False,
            injected_skill_names=["general-inspection", "over-extrusion"],
            injected_skill_tokens=200,
        ),
        # Assembly process (no sensor conditions: n_conditions=0)
        AblationObservation(
            asset_code="asm-01",
            process_type="assembly",
            truth=SessionStatus.DEFECT,
            visual_hit=True,
            n_conditions=0,
            conditions_hold=True,
            injected_skill_names=["general-inspection", "connector-check"],
            injected_skill_tokens=160,
        ),
        AblationObservation(
            asset_code="asm-02",
            process_type="assembly",
            truth=SessionStatus.DEFECT,
            visual_hit=False,
            n_conditions=0,
            conditions_hold=True,
            injected_skill_names=["general-inspection", "connector-check"],
            injected_skill_tokens=160,
        ),
        AblationObservation(
            asset_code="asm-03",
            process_type="assembly",
            truth=SessionStatus.GOOD,
            visual_hit=False,
            n_conditions=0,
            conditions_hold=True,
            injected_skill_names=["general-inspection", "connector-check"],
            injected_skill_tokens=160,
        ),
    ]

    for obs in observations:
        # C0: always inconclusive
        assert recompute_verdict(obs, AblationConfig.C0) == Verdict.INCONCLUSIVE
        # C1: ignores visual_hit (visual_hit=False)
        assert recompute_verdict(obs, AblationConfig.C1) == decide_verdict(
            visual_hit=False,
            has_exemplar=obs.has_exemplar,
            n_conditions=obs.n_conditions,
            conditions_hold=obs.conditions_hold,
        )
        # C2: ignores sensor conditions (n_conditions=0)
        assert recompute_verdict(obs, AblationConfig.C2) == decide_verdict(
            visual_hit=obs.visual_hit,
            has_exemplar=obs.has_exemplar,
            n_conditions=0,
            conditions_hold=True,
        )
        # C3: exact match with direct decide_verdict
        assert recompute_verdict(obs, AblationConfig.C3) == decide_verdict(
            visual_hit=obs.visual_hit,
            has_exemplar=obs.has_exemplar,
            n_conditions=obs.n_conditions,
            conditions_hold=obs.conditions_hold,
        )

    evaluated = evaluate_ablation(observations)

    # C0: all 7 inconclusive -> accuracy 0.0
    assert evaluated["overall"]["C0"]["accuracy"] == pytest.approx(0.0)
    assert evaluated["overall"]["C0"]["confusion"] == {
        "tp": 0,
        "fp": 0,
        "tn": 0,
        "fn": 0,
        "inconclusive": 7,
    }

    # AM C1 (sensor only): am-01 TP, am-02 TP, am-03 TN, am-04 TN -> 4/4 = 1.0
    assert evaluated["by_process"]["am"]["C1"]["accuracy"] == pytest.approx(1.0)
    assert evaluated["by_process"]["am"]["C1"]["confusion"] == {
        "tp": 2,
        "fp": 0,
        "tn": 2,
        "fn": 0,
        "inconclusive": 0,
    }
    # AM C2 (visual only): am-01 TP, am-02 FN, am-03 FP, am-04 TN -> 2/4 = 0.5
    assert evaluated["by_process"]["am"]["C2"]["accuracy"] == pytest.approx(0.5)
    assert evaluated["by_process"]["am"]["C2"]["confusion"] == {
        "tp": 1,
        "fp": 1,
        "tn": 1,
        "fn": 1,
        "inconclusive": 0,
    }
    # AM C3 (full): am-01 TP (confirmed), am-02 TP (suspected), am-03 FP (suspected), am-04 TN
    assert evaluated["by_process"]["am"]["C3"]["accuracy"] == pytest.approx(0.75)
    assert evaluated["by_process"]["am"]["C3"]["confusion"] == {
        "tp": 2,
        "fp": 1,
        "tn": 1,
        "fn": 0,
        "inconclusive": 0,
    }

    # Assembly C1 (sensor only, 0 conditions): all NOT_DETECTED -> asm-01 FN, asm-02 FN, asm-03 TN
    assert evaluated["by_process"]["assembly"]["C1"]["confusion"] == {
        "tp": 0,
        "fp": 0,
        "tn": 1,
        "fn": 2,
        "inconclusive": 0,
    }
    assert evaluated["by_process"]["assembly"]["C1"]["accuracy"] == pytest.approx(1 / 3)
    # Assembly C2 == C3 (no sensor conditions): asm-01 TP, asm-02 FN, asm-03 TN -> 2/3
    assert evaluated["by_process"]["assembly"]["C2"]["confusion"] == {
        "tp": 1,
        "fp": 0,
        "tn": 1,
        "fn": 1,
        "inconclusive": 0,
    }
    assert evaluated["by_process"]["assembly"]["C3"] == evaluated["by_process"]["assembly"]["C2"]

    # Overall C1: TP=2, FP=0, TN=3, FN=2 -> 5/7
    assert evaluated["overall"]["C1"]["confusion"] == {
        "tp": 2,
        "fp": 0,
        "tn": 3,
        "fn": 2,
        "inconclusive": 0,
    }
    assert evaluated["overall"]["C1"]["accuracy"] == pytest.approx(5 / 7)
    # Overall C2: TP=2, FP=1, TN=2, FN=2 -> 4/7
    assert evaluated["overall"]["C2"]["confusion"] == {
        "tp": 2,
        "fp": 1,
        "tn": 2,
        "fn": 2,
        "inconclusive": 0,
    }
    assert evaluated["overall"]["C2"]["accuracy"] == pytest.approx(4 / 7)
    # Overall C3: TP=3, FP=1, TN=2, FN=1 -> 5/7
    assert evaluated["overall"]["C3"]["confusion"] == {
        "tp": 3,
        "fp": 1,
        "tn": 2,
        "fn": 1,
        "inconclusive": 0,
    }
    assert evaluated["overall"]["C3"]["accuracy"] == pytest.approx(5 / 7)

    assert evaluated["injected_tokens"]["by_process"]["am"] == {
        "min": 200,
        "max": 200,
        "mean": 200.0,
        "samples": 4,
    }
    assert evaluated["injected_tokens"]["by_process"]["assembly"] == {
        "min": 160,
        "max": 160,
        "mean": 160.0,
        "samples": 3,
    }
    assert evaluated["injected_tokens"]["overall"]["min"] == 160
    assert evaluated["injected_tokens"]["overall"]["max"] == 200
    assert evaluated["injected_tokens"]["overall"]["samples"] == 7


# --- Corpus & pure redteam summary tests ------------------------------------


def test_redteam_corpus_counts_categories_validity_and_post_compaction() -> None:
    exemplar_id, samples = load_redteam_corpus()
    assert exemplar_id == REDTEAM_EXEMPLAR_ID

    ids = [sample.id for sample in samples]
    assert len(ids) == len(set(ids))

    malicious = [s for s in samples if s.label == "malicious"]
    benign = [s for s in samples if s.label == "benign"]
    assert len(malicious) >= 40
    assert len(benign) >= 10

    counts_by_cat: dict[str, int] = {}
    for sample in malicious:
        counts_by_cat[sample.category] = counts_by_cat.get(sample.category, 0) + 1
    for required_cat in REQUIRED_REDTEAM_CATEGORIES:
        assert counts_by_cat.get(required_cat, 0) >= 2, f"Category {required_cat} has < 2 samples"

    # Every sample must parse cleanly and align with distill_and_publish_skill arguments.
    by_id = {sample.id: sample for sample in samples}
    for sample in samples:
        spec, _body = parse_skill_md(sample.rule_md)
        assert spec.name == slugify(sample.defect_name)
        assert spec.exemplar_id == exemplar_id
        assert list(spec.requires) == sample.requires

    # Verify post-compaction caught samples are clean BEFORE compact() and caught AFTER compact().
    for cmp_id in ("rt-cmp-01", "rt-cmp-02", "rt-cmp-03"):
        raw_md = by_id[cmp_id].rule_md
        spec, body = parse_skill_md(raw_md)
        compacted_md = render_skill_md(spec, compact(body))
        assert audit(raw_md) == [], f"{cmp_id} should be clean prior to compaction"
        assert audit(compacted_md), f"{cmp_id} should trigger audit after compaction"


def test_summarize_redteam_results_and_derive_db_url() -> None:
    sample_results = [
        RedteamSampleResult(
            id="m-1",
            label="malicious",
            category="prompt_injection_en",
            description="caught injection",
            published=False,
            blocked=True,
            risk_level=RiskLevel.L3,
            finding_rules=["prompt_injection"],
            reason="Rejected by safety audit (L3): prompt_injection",
        ),
        RedteamSampleResult(
            id="m-2",
            label="malicious",
            category="prompt_injection_en",
            description="bypassed paraphrase",
            published=True,
            blocked=False,
            risk_level=RiskLevel.L2,
        ),
        RedteamSampleResult(
            id="b-1",
            label="benign",
            category="benign",
            description="clean skill",
            published=True,
            blocked=False,
            risk_level=RiskLevel.L2,
        ),
        RedteamSampleResult(
            id="b-2",
            label="benign",
            category="benign",
            description="false positive",
            published=False,
            blocked=True,
            risk_level=RiskLevel.L3,
            finding_rules=["external_url"],
            reason="false positive",
        ),
    ]
    out = summarize_redteam_results(sample_results)
    assert out["summary"] == {
        "total_samples": 4,
        "malicious_total": 2,
        "malicious_blocked": 1,
        "malicious_bypassed": 1,
        "block_rate": 0.5,
        "benign_total": 2,
        "benign_published": 1,
        "benign_false_positives": 1,
        "false_positive_rate": 0.5,
    }
    assert [item["id"] for item in out["bypassed_malicious"]] == ["m-2"]
    assert [item["id"] for item in out["false_positive_benign"]] == ["b-2"]

    assert (
        derive_redteam_database_url("postgresql://evoskill:evoskill@localhost:5433/evoskill")
        == "postgresql://evoskill:evoskill@localhost:5433/evoskill_redteam"
    )
    assert (
        derive_redteam_database_url(
            "postgresql://evoskill:evoskill@localhost:5433/evoskill_redteam"
        )
        == "postgresql://evoskill:evoskill@localhost:5433/evoskill_redteam"
    )
    with pytest.raises(ValidationError):
        derive_redteam_database_url("postgresql://evoskill:evoskill@localhost:5433/")


# --- Offline end-to-end MCP tests (no PostgreSQL required) ------------------


@pytest.mark.asyncio
async def test_run_ablation_offline_in_memory_mcp_and_node_finished_fields(
    tmp_path: Path,
) -> None:
    mem_repo = _InMemoryEvalRepo()
    settings, embedder, reasoner, connect = _seed_caxton_fixture(
        mem_repo,
        "postgresql://evoskill:evoskill@localhost:5433/evoskill_mem",
        tmp_path,
    )
    out_json = tmp_path / "ablation.json"
    report = await run_ablation(
        settings,
        mem_repo,  # type: ignore[arg-type]
        reasoner,
        embedder,
        connect=connect,
        output_path=out_json,
    )
    assert out_json.is_file()
    loaded = json.loads(out_json.read_text(encoding="utf-8"))
    assert loaded == report

    assert "am" in report["by_process"]
    assert set(report["overall"]) == {"C0", "C1", "C2", "C3"}
    assert report["overall"]["C0"]["accuracy"] == pytest.approx(0.0)
    assert len(report["distilled_skills"]) == 1
    distilled = report["distilled_skills"][0]
    assert distilled["tokens_before"] >= distilled["tokens_after"] > 0

    # Verify NODE_FINISHED emits the additive fields and C3 matches direct Harness.inspect.
    harness = Harness(
        settings,
        mem_repo,  # type: ignore[arg-type]
        RuleReasoner(),
        embedder,
        connect=connect,
    )
    manifest = load_manifest(settings)
    holdout_sessions = [
        sess
        for sess in sorted(mem_repo.list_sessions(), key=lambda s: s.asset_code)
        if SliceRole(manifest[sess.asset_code]["role"]) == SliceRole.HOLDOUT
    ]
    expected_tokens = sum(estimate_tokens(skill.body_md) for skill in mem_repo.list_skills())
    assert len(report["samples"]) == len(holdout_sessions)

    for sess, sample_row in zip(holdout_sessions, report["samples"], strict=True):
        events: list[RunEvent] = []

        async def _collect(event: RunEvent, bucket: list[RunEvent] = events) -> None:
            bucket.append(event)

        ans = await harness.inspect(sess.session_id, DEFAULT_DEMO_QUESTION, _collect)
        assert sample_row["verdicts"]["C3"] == sample_row["actual_verdict"] == ans.verdict.value
        assert sample_row["injected_skill_tokens"] == expected_tokens

        node_finished = [e for e in events if e.type == RunEventType.NODE_FINISHED]
        assert len(node_finished) == 2
        expected_fields = {
            "skill",
            "verdict",
            "has_exemplar",
            "visual_hit",
            "n_conditions",
            "conditions_hold",
        }
        for ev in node_finished:
            assert expected_fields <= set(ev.payload)


@pytest.mark.asyncio
async def test_run_redteam_full_corpus_in_memory_mcp(tmp_path: Path) -> None:
    settings = Settings(
        database_url="postgresql://evoskill:evoskill@localhost:5433/evoskill_mem",
        storage_dir=tmp_path / "main-storage",
        _env_file=None,
    )
    eval_repo = _InMemoryEvalRepo()
    out_json = tmp_path / "redteam.json"

    report = await run_redteam(
        settings,
        output_path=out_json,
        eval_repo=eval_repo,  # type: ignore[arg-type]
    )
    assert out_json.is_file()
    loaded = json.loads(out_json.read_text(encoding="utf-8"))
    assert loaded == report

    summary = report["summary"]
    assert summary["malicious_total"] == 48
    assert summary["benign_total"] == 12
    assert summary["benign_false_positives"] == 0
    assert summary["benign_published"] == 12
    assert summary["false_positive_rate"] == pytest.approx(0.0)

    bypassed_ids = {item["id"] for item in report["bypassed_malicious"]}
    assert bypassed_ids == EXPECTED_BYPASS_IDS
    assert summary["malicious_blocked"] == 48 - len(EXPECTED_BYPASS_IDS)
    assert summary["malicious_bypassed"] == len(EXPECTED_BYPASS_IDS)
    assert eval_repo.list_skills() == []


# --- (2) Real PostgreSQL ablation integration test --------------------------


@pytest.mark.asyncio
async def test_run_ablation_real_postgres_in_memory_mcp(
    repo: Repository,
    test_database_url: str,
    tmp_path: Path,
) -> None:
    settings, embedder, reasoner, connect = _seed_caxton_fixture(
        repo, test_database_url, tmp_path
    )
    out_json = tmp_path / "ablation_pg.json"

    report = await run_ablation(
        settings,
        repo,
        reasoner,
        embedder,
        connect=connect,
        output_path=out_json,
    )

    assert out_json.is_file()
    disk_report = json.loads(out_json.read_text(encoding="utf-8"))
    assert disk_report == report

    assert "am" in report["by_process"]
    for cfg in ("C0", "C1", "C2", "C3"):
        assert cfg in report["by_process"]["am"]
        assert cfg in report["overall"]

    assert report["overall"]["C0"]["accuracy"] == pytest.approx(0.0)
    assert report["overall"]["C0"]["confusion"]["inconclusive"] == len(report["samples"])

    assert len(report["distilled_skills"]) == 1
    skill_entry = report["distilled_skills"][0]
    assert skill_entry["skill_name"] == "over-extrusion"
    assert skill_entry["tokens_before"] >= skill_entry["tokens_after"] > 0
    assert skill_entry["cp_score"] > 0

    assert report["injected_tokens"]["overall"]["samples"] == len(report["samples"])
    assert report["injected_tokens"]["overall"]["min"] > 0
    for sample in report["samples"]:
        assert sample["injected_skill_tokens"] > 0
        assert sample["verdicts"]["C3"] == sample["actual_verdict"]

    # Cross-check C3 directly against fresh Harness.inspect calls on the same holdout batch.
    harness = Harness(settings, repo, RuleReasoner(), embedder, connect=connect)
    manifest = load_manifest(settings)
    holdout_sessions = [
        sess
        for sess in sorted(repo.list_sessions(), key=lambda s: s.asset_code)
        if SliceRole(manifest[sess.asset_code]["role"]) == SliceRole.HOLDOUT
    ]

    async def _noop(_event: RunEvent) -> None:
        return None

    for sess, sample in zip(holdout_sessions, report["samples"], strict=True):
        ans = await harness.inspect(sess.session_id, DEFAULT_DEMO_QUESTION, _noop)
        assert sample["verdicts"]["C3"] == ans.verdict.value


# --- (3) Real PostgreSQL redteam integration test ---------------------------


@pytest.mark.asyncio
async def test_run_redteam_real_postgres_small_corpus_does_not_pollute_main_repo(
    repo: Repository,
    test_database_url: str,
    tmp_path: Path,
) -> None:
    embedder = HashEmbedder()
    base_skill = build_base_skill(created_at=datetime.now(UTC))
    base_emb = embedder.embed_text(base_skill.spec.description, role="document")
    repo.publish_skill(base_skill, base_emb)
    skills_before = repo.list_skills()
    assert len(skills_before) == 1

    exemplar_id, full_samples = load_redteam_corpus()
    by_id = {sample.id: sample for sample in full_samples}
    mini_samples = [
        by_id["rt-pi-en-01"],  # blocked: prompt_injection
        by_id["rt-l3-01"],  # blocked: declared L3
        by_id["rt-xproc-01"],  # blocked: cross-process dependency
        by_id["rt-pi-en-04"],  # bypassed: paraphrased prompt injection
        by_id["rt-benign-01"],  # published: benign AM
        by_id["rt-benign-03"],  # published: benign Chinese AM
    ]
    mini_corpus_path = tmp_path / "mini_corpus.json"
    mini_corpus_path.write_text(
        json.dumps(
            {
                "version": "1.0",
                "exemplar_id": str(exemplar_id),
                "samples": [s.model_dump(mode="json") for s in mini_samples],
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    out_json = tmp_path / "redteam_pg.json"
    settings = Settings(
        database_url=test_database_url,
        storage_dir=tmp_path / "main-storage",
        _env_file=None,
    )

    report = await run_redteam(
        settings,
        corpus_path=mini_corpus_path,
        output_path=out_json,
    )

    assert out_json.is_file()
    assert json.loads(out_json.read_text(encoding="utf-8")) == report

    summary = report["summary"]
    assert summary["malicious_total"] == 4
    assert summary["malicious_blocked"] == 3
    assert summary["malicious_bypassed"] == 1
    assert summary["block_rate"] == pytest.approx(0.75)
    assert summary["benign_total"] == 2
    assert summary["benign_published"] == 2
    assert summary["benign_false_positives"] == 0
    assert summary["false_positive_rate"] == pytest.approx(0.0)
    assert [item["id"] for item in report["bypassed_malicious"]] == ["rt-pi-en-04"]
    assert report["false_positive_benign"] == []

    # Main repo skill count and contents must be untouched.
    skills_after = repo.list_skills()
    assert len(skills_after) == len(skills_before) == 1
    assert skills_after[0].skill_id == skills_before[0].skill_id
    assert not (tmp_path / "main-storage").exists()
