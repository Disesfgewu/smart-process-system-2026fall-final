"""類別外觀描述：樣本影像裁切、描述快取與失敗時的退路（不呼叫雲端模型）。"""

from __future__ import annotations

import io

from PIL import Image
from sqlalchemy import select

from app.agent import appearance
from app.db.models import SampleImage
from app.db.session import get_session_factory
from app.services.class_appearance import VIEW_COUNT, VIEW_SIZE, load_sample_views


def _first_class_id() -> int:
    with get_session_factory()() as db:
        return int(db.execute(select(SampleImage.class_id).order_by(SampleImage.class_id)).scalars().first())


def test_load_sample_views_returns_cropped_views() -> None:
    cid = _first_class_id()
    with get_session_factory()() as db:
        ids, views = load_sample_views(db, cid)
        assert load_sample_views(db, 999999) == ((), [])
    assert 0 < len(views) <= VIEW_COUNT and len(ids) == len(set(ids)) == len(views)
    for view in views:
        with Image.open(io.BytesIO(view)) as image:
            assert max(image.size) == VIEW_SIZE


def test_describe_class_appearance_caches_and_tolerates_failure(monkeypatch) -> None:
    cid = _first_class_id()
    calls: list[int] = []

    async def fake_ask(api_cfg: dict, views: list[bytes]) -> str:
        calls.append(len(views))
        return "圓形白色零件"

    monkeypatch.setattr(appearance, "resolve_active_chat_model", lambda db: (1, "fake-model", {}))
    monkeypatch.setattr(appearance, "_ask", fake_ask)
    monkeypatch.setattr(appearance, "_cache", {})
    monkeypatch.setattr(appearance, "_failed_at", {})
    with get_session_factory()() as db:
        assert appearance.describe_class_appearance(db, cid) == "圓形白色零件"
        assert appearance.describe_class_appearance(db, cid) == "圓形白色零件"
    assert len(calls) == 1

    async def broken_ask(api_cfg: dict, views: list[bytes]) -> str:
        raise RuntimeError("service down")

    monkeypatch.setattr(appearance, "_ask", broken_ask)
    monkeypatch.setattr(appearance, "_cache", {})
    monkeypatch.setattr(appearance, "_failed_at", {})
    with get_session_factory()() as db:
        assert appearance.describe_class_appearance(db, cid) == ""
        # During the cooldown the model is not asked again.
        monkeypatch.setattr(appearance, "_ask", fake_ask)
        assert appearance.describe_class_appearance(db, cid) == ""
    assert len(calls) == 1
