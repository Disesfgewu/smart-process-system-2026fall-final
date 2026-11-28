"""LLM service package: Reasoner strategies, factory, and lazy CliLlmRouter export."""

from src.services.llm.reasoner import (
    LlmReasoner,
    Reasoner,
    RuleReasoner,
    SwitchableReasoner,
    get_reasoner,
)

__all__ = [
    "LlmReasoner",
    "Reasoner",
    "RuleReasoner",
    "SwitchableReasoner",
    "get_reasoner",
]
