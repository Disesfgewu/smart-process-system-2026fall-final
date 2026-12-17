"""No-DB regression checks of the real chat/evaluation execution boundaries."""
import asyncio
import json
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.db.models import EvalTask
from app.services.eval_checks import load_task_definitions


def test_sync_preserves_code_order_and_ids_with_duplicate_prompts(monkeypatch, tmp_path):
    from app.services import eval_tasks
    definitions = load_task_definitions()
    source = tmp_path / "tasks.json"
    source.write_text(json.dumps(list(reversed(definitions))), encoding="utf-8")
    rows = []
    class MemorySession:
        def execute(self, statement):
            assert "ORDER BY eval_task.task_id ASC" in str(statement)
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: list(rows)))
        def add(self, row):
            row.task_id = 100 + len(rows) * 2  # Noncontiguous IDs are not task codes.
            rows.append(row)
        def flush(self):
            pass
    monkeypatch.setattr(eval_tasks, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(eval_tasks, "_TASKS_FILE", source)
    monkeypatch.setattr(eval_tasks, "_ensure_eval_images", lambda: None)
    monkeypatch.setattr(eval_tasks, "register_uploaded_image", lambda *_: SimpleNamespace(image_id=1))
    monkeypatch.setattr(eval_tasks, "commit_and_log", lambda *_: None)
    db = MemorySession()
    assert eval_tasks.sync_eval_tasks(db) == dict(inserted=40, updated=0)
    ids = [row.task_id for row in rows]
    assert eval_tasks.sync_eval_tasks(db) == dict(inserted=0, updated=40)
    assert [row.task_id for row in rows] == ids
    assert [(row.prompt, row.task_type, row.expected_tools) for row in rows] == [
        (meta["prompt"], meta["task_type"], meta["expected_tools"]) for meta in definitions]


@pytest.mark.parametrize("codes", [list(range(1, 40)), [1] * 40, list(range(2, 42))])
def test_invalid_suite_codes_are_rejected(tmp_path, codes):
    source = tmp_path / "tasks.json"
    source.write_text(json.dumps([dict(task_code=f"A{i:02d}") for i in codes]))
    with pytest.raises(ValueError, match="A01..A40"):
        load_task_definitions(source)


def test_evaluation_passes_each_tasks_own_metadata_and_reloads_prompt(monkeypatch):
    from app.services import evaluation
    definitions = load_task_definitions()
    tasks = [EvalTask(task_id=100 + i * 2, prompt=meta["prompt"], image_id=1,
                      task_type=meta["task_type"], expected_tools=meta["expected_tools"])
             for i, meta in enumerate(definitions)]
    answers, graded, prepared, results, errors = [], [], [], [], []
    db = SimpleNamespace(
        execute=lambda stmt: SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: tasks)),
        get=lambda model, key: SimpleNamespace(finished_at=None), add=results.append,
    )
    monkeypatch.setattr(evaluation, "build_chat_api_config", lambda *_: (1, "model", {}))
    monkeypatch.setattr(evaluation, "ensure_embedding_env", lambda: None)
    monkeypatch.setattr(evaluation, "create_mcp_server", lambda **_: None)
    monkeypatch.setattr(evaluation, "commit_and_log", lambda *_: None)
    monkeypatch.setattr(evaluation, "cleanup_eval_task_outputs", lambda *_: None)
    monkeypatch.setattr(evaluation, "AppLlmAuditBridge", lambda: None)
    monkeypatch.setattr(evaluation, "log_event", lambda *_: None)
    monkeypatch.setattr(evaluation, "log_error", lambda *args: errors.append(args))
    monkeypatch.setattr(evaluation, "load_system_prompt", lambda: f"revision-{len(answers)}")
    class Bridge:
        def __init__(self, _):
            pass
        async def build_agent_tools(self):
            return []
    class Client:
        def __init__(self, **_):
            pass
        async def ask(self, **kwargs):
            answers.append(kwargs)
            return dict(status="ok", answer="完成")
        async def aclose(self):
            pass
    @contextmanager
    def fixture(_factory, meta):
        prepared.append(meta["task_code"])
        meta = deepcopy(meta)
        meta["prompt"] = meta["prompt"].replace("{candidate_id}", "77")
        yield meta
    def grade(task, steps, answer, status, *, task_meta):
        graded.append(task_meta)
        assert task_meta["task_code"] == definitions[tasks.index(task)]["task_code"]
        return True, True
    monkeypatch.setattr(evaluation, "InProcessMCPBridge", Bridge)
    monkeypatch.setattr(evaluation, "AgentClient", Client)
    monkeypatch.setattr(evaluation, "prepare_eval_task_fixture", fixture)
    monkeypatch.setattr(evaluation, "evaluate_task_outcome", grade)
    asyncio.run(evaluation._run_eval_suite(lambda: nullcontext(db), run_id=1,
                                          model_id=1, model_name="test", with_skills=True))
    assert not errors and len(results) == len(graded) == len(answers) == 40
    assert prepared == [f"A{i:02d}" for i in range(1, 41)]
    for index in [3, 27, 33, 36, 40]:
        assert graded[index - 1] == definitions[index - 1]
    assert [a["systemPrompt"] for a in answers] == [f"revision-{i}" for i in range(40)]
    assert all('"check"' not in a["userPrompt"] and '"fixture"' not in a["userPrompt"] for a in answers)
    assert "candidate_id=77" in answers[21]["userPrompt"]
    assert "48" not in answers[21]["userPrompt"] and "併入" not in answers[21]["userPrompt"]


def test_chat_reloads_markdown_each_turn(monkeypatch, tmp_path):
    from app.agent import client, prompt
    from app.services import chat
    directory = tmp_path / "prompts"
    directory.mkdir()
    for name in ("01_role_and_rules.md", "02_handover_and_caveats.md", "03_tool_policy.md"):
        (directory / name).write_text(name, encoding="utf-8")
    monkeypatch.setattr(prompt, "PROJECT_ROOT", tmp_path)
    captured = []
    monkeypatch.setattr(client, "resolve_active_chat_model", lambda _: (1, "model", {}))
    monkeypatch.setattr(client, "collect_turn_context", lambda *_: (None, [], None, []))
    monkeypatch.setattr(client, "ensure_embedding_env", lambda: None)
    monkeypatch.setattr(client, "create_mcp_server", lambda **_: None)
    monkeypatch.setattr(client, "AppLlmAuditBridge", lambda: None)
    monkeypatch.setattr(client, "log_event", lambda *_, **__: None)
    monkeypatch.setattr(client.chat_event_bus, "publish", lambda *_: None)
    monkeypatch.setattr(client, "create_assistant_message_service", lambda *_, **__: {
        "message_id": 2, "created_at": "now", "inspection_id": None})
    class Bridge:
        def __init__(self, _):
            pass
        async def build_agent_tools(self):
            return []
    class Client:
        def __init__(self, **_):
            pass
        async def ask(self, **kwargs):
            captured.append(kwargs)
            return dict(status="ok", answer="完成")
        async def aclose(self):
            pass
    monkeypatch.setattr(client, "InProcessMCPBridge", Bridge)
    monkeypatch.setattr(client, "AgentClient", Client)
    async def run():
        return await client.run_agent_turn(lambda: nullcontext(None), conversation_id=1,
            user_message_id=1, user_content="請幫我檢查", image_id=None, request_id="test")
    assert asyncio.run(run())["status"] == "done"
    (directory / "02_handover_and_caveats.md").write_text("更新點交規則", encoding="utf-8")
    assert asyncio.run(run())["status"] == "done"
    assert captured[0]["systemPrompt"] != captured[1]["systemPrompt"] == chat.load_chat_system_prompt()
    assert "更新點交規則" in captured[1]["systemPrompt"]
    assert captured[0]["userPrompt"] == captured[1]["userPrompt"]


@pytest.mark.parametrize("condition", ["missing", "empty", "incomplete"])
def test_missing_or_empty_system_rules_fail_closed(monkeypatch, tmp_path, condition):
    from app.agent import prompt
    directory = tmp_path / "prompts"
    directory.mkdir()
    monkeypatch.setattr(prompt, "PROJECT_ROOT", tmp_path)
    if condition != "missing":
        for name in ("01_role_and_rules.md", "02_handover_and_caveats.md", "03_tool_policy.md"):
            (directory / name).write_text("rule", encoding="utf-8")
        if condition == "empty":
            (directory / "02_handover_and_caveats.md").write_text(" ", encoding="utf-8")
        else:
            (directory / "02_handover_and_caveats.md").unlink()
    with pytest.raises(ValueError if condition == "empty" else FileNotFoundError):
        prompt.load_system_prompt()


@pytest.mark.parametrize("find_mode", ["all", "class", "example"])
@pytest.mark.parametrize("reuse_detection_vector", [True, False])
def test_locate_and_add_sample_share_tight_masked_crop(
    monkeypatch, tmp_path, find_mode, reuse_detection_vector,
):
    import numpy as np
    import torch
    from PIL import Image
    from unittest.mock import Mock
    from app.db.models import Detection, Inspection, PartClass, SampleImage, UploadedImage
    from app.services import inspection, model_activation, sample_ops
    from app.vision import embed
    from app.vision.locate import LocatedBox

    pixels = np.full((120, 160, 3), 220, dtype=np.uint8)
    pixels[45:65, 60:100] = (180, 90, 30)
    pixels[50:60, 70:80] = (30, 180, 90)
    Image.fromarray(pixels).save(tmp_path / "scene.png")
    mask = np.zeros((120, 160), dtype=bool)
    mask[45:65, 60:100] = True
    Image.fromarray(mask.astype(np.uint8) * 255).save(tmp_path / "mask.png")
    box = LocatedBox(10, 10, 140, 100, 0.9)
    rows, model_inputs = [], []
    tight_spy = Mock(wraps=embed.tight_crop_foreground)

    class MemorySession:
        def get(self, model, key):
            if model is PartClass:
                return SimpleNamespace(status="active")
            if model is UploadedImage:
                return SimpleNamespace(file_path="scene.png")
            if model is Inspection:
                return next(row for row in rows if isinstance(row, Inspection))
            if model is Detection:
                return next(row for row in rows if isinstance(row, Detection))
            if reuse_detection_vector:
                return next((row for row in rows if isinstance(row, det_tbl)), None)
            return None

        def add(self, row):
            if isinstance(row, (Inspection, Detection, SampleImage)):
                attr = {Inspection: "inspection_id", Detection: "detection_id", SampleImage: "sample_id"}
                setattr(row, attr[type(row)], 1)
            rows.append(row)

        def flush(self):
            pass

    sample_tbl, _, det_tbl = inspection.get_vector_models("dinov2_vits14")
    db = MemorySession()
    for module in (inspection, sample_ops):
        monkeypatch.setattr(module, "get_settings", lambda: SimpleNamespace(data_path=tmp_path))
        monkeypatch.setattr(module, "get_active_image_model_name", lambda _: "dinov2_vits14")
        monkeypatch.setattr(module, "commit_and_log", lambda *_: None)
        monkeypatch.setattr(module, "log_event", lambda *_: None)
    monkeypatch.setattr(model_activation, "is_image_recompute_in_progress", lambda: False)
    monkeypatch.setattr(inspection, "tight_crop_foreground", tight_spy)
    all_locator = Mock(side_effect=lambda image, **_: ([box], image))
    example_locator = Mock(side_effect=lambda image, *_, **__: ([box], image))
    reference = Mock(return_value=([Image.new("RGB", (40, 40))], np.array([1., 0., 0.]), 0.1))
    monkeypatch.setattr(inspection, "locate_all", all_locator)
    monkeypatch.setattr(inspection, "locate_by_examples", example_locator)
    monkeypatch.setattr(inspection, "resolve_confirm_ref", reference)
    monkeypatch.setattr(inspection, "segment_boxes", lambda *_, **__: [(mask, "mask.png")])

    def capture_transform(image):
        model_inputs.append(image.copy())
        return torch.from_numpy(np.asarray(image).copy()).float().permute(2, 0, 1)

    # Keep the real embedding path, including pad_to_square; replace only model/transform.
    monkeypatch.setattr(embed, "_TRANSFORM", capture_transform)
    monkeypatch.setattr(embed, "get_dinov2", lambda _: lambda batch: batch.mean(dim=(2, 3)))
    monkeypatch.setattr(embed, "get_device", lambda: torch.device("cpu"))
    monkeypatch.setattr(embed, "log_event", lambda *_: None)
    monkeypatch.setattr(sample_ops, "recompute_class_prototype", lambda *_: (0.9, 1))
    result = inspection.locate_parts_service(
        db, 1, find_mode=find_mode, class_id=7, example_bbox=(60, 45, 40, 20),
    )
    assert result["count"] == 1
    assert all_locator.call_count == (find_mode == "all")
    assert example_locator.call_count == reference.call_count == (find_mode != "all")
    tight_spy.assert_called_once()
    assert tight_spy.call_args.kwargs == {"thr": 25, "margin": 0.05}
    assert tight_spy.call_args.args[0].size == (140, 100)
    assert tight_spy.call_args.args[0].getpixel((0, 0)) == (0, 0, 0)
    sample_ops.add_detection_sample_service(db, 1, 7)
    sample = next(row for row in rows if isinstance(row, SampleImage))
    with Image.open(tmp_path / sample.file_path) as saved:
        assert saved.size == model_inputs[0].size == (42, 42)
        np.testing.assert_array_equal(saved, model_inputs[0])
        assert saved.getpixel((1, 11)) == (180, 90, 30)
        assert saved.getpixel((11, 16)) == (30, 180, 90)
        recomputed = embed.extract_embedding(saved, model_name="dinov2_vits14")
    assert len(model_inputs) == (2 if reuse_detection_vector else 3)
    for image in model_inputs:
        np.testing.assert_array_equal(image, model_inputs[0])
    stored = next(row for row in rows if isinstance(row, sample_tbl))
    detected = next(row for row in rows if isinstance(row, det_tbl))
    np.testing.assert_allclose(stored.embedding, detected.embedding, atol=1e-6)
    np.testing.assert_allclose(stored.embedding, recomputed, atol=1e-6)
