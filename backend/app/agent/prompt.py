"""問助理系統提示與多輪對話上下文組裝（SPEC 第 6.5 節）。"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import PROJECT_ROOT
from app.db.models import Candidate, CandidateImage, Detection, Inspection, Message


def load_system_prompt(prompts_dir: Path | None = None) -> str:
    """每次依檔名順序讀取系統規則；缺檔或空白時拒絕以不完整規則執行。"""
    directory = prompts_dir if prompts_dir is not None else PROJECT_ROOT / "prompts"
    paths = sorted(directory.glob("[0-9][0-9]_*.md"))
    if not paths:
        raise FileNotFoundError(f"No system prompt Markdown files in {directory}")
    required = {"01_role_and_rules.md", "02_handover_and_caveats.md", "03_tool_policy.md"}
    if prompts_dir is None and not required.issubset(p.name for p in paths):
        raise FileNotFoundError(f"Missing required system prompt modules in {directory}")
    blocks = [path.read_text(encoding="utf-8").strip() for path in paths]
    if not all(blocks):
        raise ValueError(f"Empty system prompt module in {directory}")
    return "\n\n".join(blocks)


SYSTEM_PROMPT_ZH_TW = load_system_prompt()


def collect_turn_context(
    db: Session, conversation_id: int, current_message_id: int, attached_image_id: int | None
) -> tuple[int | None, list[tuple[str, str, int | None]], int | None, list[int]]:
    """彙整同對話最近訊息、可用照片編號、最近檢驗編號與待審候選編號。"""
    prior_msgs = (
        db.execute(
            select(Message)
            .where(Message.conversation_id == conversation_id, Message.message_id < current_message_id)
            .order_by(Message.message_id.desc())
            .limit(6)
        )
        .scalars()
        .all()
    )
    prior_msgs.reverse()
    recent_turns = [(str(m.role), str(m.content), int(m.image_id) if m.image_id is not None else None) for m in prior_msgs]
    eff_image_id = attached_image_id
    if eff_image_id is None:
        for m in reversed(prior_msgs):
            if m.image_id is not None:
                eff_image_id = int(m.image_id)
                break

    prior_ids = [int(m.message_id) for m in prior_msgs]
    latest_insp_id: int | None = None
    pending_cands: list[int] = []
    if prior_ids:
        latest_insp_id = db.execute(
            select(Inspection.inspection_id)
            .where(Inspection.message_id.in_(prior_ids))
            .order_by(Inspection.inspection_id.desc())
            .limit(1)
        ).scalar_one_or_none()
        if latest_insp_id is not None:
            cids = (
                db.execute(
                    select(Candidate.candidate_id)
                    .join(CandidateImage, CandidateImage.candidate_id == Candidate.candidate_id)
                    .join(Detection, Detection.detection_id == CandidateImage.detection_id)
                    .where(Detection.inspection_id == int(latest_insp_id), Candidate.status == "pending")
                    .order_by(Candidate.candidate_id.asc())
                )
                .scalars()
                .all()
            )
            pending_cands = list(dict.fromkeys(int(c) for c in cids))
    return eff_image_id, recent_turns, latest_insp_id, pending_cands


def build_conversation_prompt(
    *,
    current_message: str,
    image_id: int | None,
    recent_turns: Sequence[tuple[str, str, int | None]],
    latest_inspection_id: int | None,
    pending_candidate_ids: Sequence[int],
) -> str:
    """組合對話紀錄與目前圖片／檢驗／候選編號，讓多輪追蹤請求可直接取得編號。"""
    # 以下僅組裝結構化對話狀態與使用者資料；行為規則統一由 prompts/*.md 載入。
    blocks: list[str] = []

    if recent_turns:
        lines: list[str] = []
        for role, content, msg_img_id in recent_turns:
            speaker = "使用者" if role == "user" else "助理"
            img_tag = f"（附帶照片編號 image_id={msg_img_id}）" if msg_img_id is not None else ""
            lines.append(f"{speaker}{img_tag}：{content}")
        blocks.append("[先前對話]\n" + "\n".join(lines))

    state_lines: list[str] = []
    if image_id is not None:
        state_lines.append(f"- 目前可使用的照片編號 image_id = {image_id}")
    if latest_inspection_id is not None:
        state_lines.append(f"- 最近一次場景檢驗編號 inspection_id = {latest_inspection_id}")
    if pending_candidate_ids:
        joined = ", ".join(str(cid) for cid in pending_candidate_ids)
        state_lines.append(f"- 目前待處理的新零件候選編號 candidate_id = [{joined}]")
    if state_lines:
        blocks.append("[目前對話可用的編號]\n" + "\n".join(state_lines))

    if image_id is not None:
        blocks.append(f"[本則提問（已附上照片 image_id={image_id}）]\n{current_message}")
    else:
        blocks.append(f"[本則提問]\n{current_message}")

    return "\n\n".join(blocks)
