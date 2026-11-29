"""Reasoner strategies: protocol and meter, rule and LLM reasoners, prompts, proxy, factory.

Modules: ``base`` (Reasoner protocol, VisualCheckMeter, visual-check constants), ``wording``
(verdict labels and evidence lines shared by every reasoner), ``rule`` (RuleReasoner),
``prompts`` (every LLM prompt builder; the observation cache keys depend on their text),
``llm`` (LlmReasoner; reply parsing lives in ``src.services.llm.vlm_response``),
``switchable`` (SwitchableReasoner, pin_reasoner) and ``factory`` (get_reasoner).
"""

from src.services.llm.reasoner.base import (
    VISUAL_CHECK_ERROR_CHARS,
    VISUAL_CHECK_MAX_REQUESTS,
    VISUAL_CHECK_PROMPT_VERSION,
    Reasoner,
    VisualCheckMeter,
    metered_visual_check,
    reasoner_identity,
)
from src.services.llm.reasoner.factory import get_reasoner
from src.services.llm.reasoner.llm import LlmReasoner
from src.services.llm.reasoner.prompts import (
    build_answer_prompt,
    build_checklist_proposal_prompt,
    build_describe_defect_prompt,
    build_visual_check_prompt,
)
from src.services.llm.reasoner.rule import RuleReasoner
from src.services.llm.reasoner.switchable import (
    ReasonerClosedError,
    SwitchableReasoner,
    pin_reasoner,
)
from src.services.llm.reasoner.wording import describe_visual_evidence

__all__ = [
    "VISUAL_CHECK_ERROR_CHARS",
    "VISUAL_CHECK_MAX_REQUESTS",
    "VISUAL_CHECK_PROMPT_VERSION",
    "LlmReasoner",
    "Reasoner",
    "ReasonerClosedError",
    "RuleReasoner",
    "SwitchableReasoner",
    "VisualCheckMeter",
    "build_answer_prompt",
    "build_checklist_proposal_prompt",
    "build_describe_defect_prompt",
    "build_visual_check_prompt",
    "describe_visual_evidence",
    "get_reasoner",
    "metered_visual_check",
    "pin_reasoner",
    "reasoner_identity",
]
