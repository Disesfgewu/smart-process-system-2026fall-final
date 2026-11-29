"""LlmReasoner: the CliLlmRouter-backed reasoner (prompts and reply parsing live elsewhere)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from src.core.errors import BackendError, ValidationError
from src.db.models import InspectionAnswer
from src.schemas.inspection import SensorSummary, VisualCheckRequest, VisualCheckResult
from src.schemas.llm import LlmSelection, ModelIdentity
from src.schemas.training import ChecklistProposalRequest
from src.services.llm.reasoner.base import VISUAL_CHECK_MAX_REQUESTS, current_visual_check_meter
from src.services.llm.reasoner.prompts import (
    build_answer_prompt,
    build_checklist_proposal_prompt,
    build_describe_defect_prompt,
    build_visual_check_prompt,
)
from src.services.llm.vlm_response import (
    CHECKLIST_RETRY_FORMAT_SUFFIX,
    RETRY_FORMAT_SUFFIX,
    parse_checklist_proposals,
    parse_vlm_response,
)

if TYPE_CHECKING:
    from src.services.llm.providers import ProviderRegistry
    from src.services.llm.router import CliLlmRouter

logger = logging.getLogger(__name__)


class LlmReasoner:
    """LLM-backed reasoner using CliLlmRouter; raises BackendError on failure."""

    def __init__(
        self,
        router: CliLlmRouter,
        model_name: str | None = None,
        priority: str = "",
        identity: ModelIdentity | None = None,
    ) -> None:
        self._router = router
        self._model_name = model_name
        self._priority = priority
        self._identity = identity

    @property
    def identity(self) -> ModelIdentity | None:
        return self._identity

    @property
    def backend(self) -> str:
        protocol = self._router.last_protocol
        if protocol is None:
            if self._model_name:
                api = self._router.getApi(self._model_name)
                protocol = api.get("protocol", "openai") if api else "api"
            else:
                return self._router.backend
        return "cli" if protocol == "cli" else "api"

    @classmethod
    def from_selection(
        cls, registry: ProviderRegistry, selection: LlmSelection
    ) -> LlmReasoner:
        """Build a reasoner whose router holds the selection's complex and simple models."""
        from src.services.llm.router import CliLlmRouter

        return cls(
            CliLlmRouter(registry.router_config(selection), priority="taskComplex"),
            identity=registry.identity(selection),
        )

    async def aclose(self) -> None:
        await self._router.close()

    async def _complete(self, prompt: str, *, is_complex: bool) -> str:
        try:
            response = await self._router.connect(
                prompt,
                modelName=self._model_name,
                priority=self._priority,
                isComplex=is_complex,
            )
        except BackendError:
            raise
        except Exception as exc:
            logger.error("LLM reasoning failed: %s", exc)
            raise BackendError(f"LLM reasoning failed: {exc}") from exc

        text = response.strip() if isinstance(response, str) else ""
        if not text:
            raise BackendError("LLM router returned an empty response")
        return text

    async def describe_defect(
        self,
        defect_name: str,
        description: str,
        summary: SensorSummary,
    ) -> str:
        prompt = build_describe_defect_prompt(defect_name, description, summary)
        return await self._complete(prompt, is_complex=True)

    async def compose_answer(self, answer: InspectionAnswer) -> str:
        return await self._complete(build_answer_prompt(answer), is_complex=False)

    async def visual_check(self, request: VisualCheckRequest) -> VisualCheckResult | None:
        """Ask once, re-ask once on an unparseable reply (within the caller's meter cap)."""
        meter = current_visual_check_meter()
        if meter is not None:
            meter.metered = True
        try:
            base_prompt = build_visual_check_prompt(request)
        except ValidationError as exc:
            logger.warning(
                "VLM visual_check for skill %s refused unsafe input: %s",
                request.skill_name,
                exc,
            )
            return None
        prompts = (base_prompt, base_prompt + RETRY_FORMAT_SUFFIX)[
            : meter.max_requests if meter is not None else VISUAL_CHECK_MAX_REQUESTS
        ]
        last_error = "no attempt"
        for attempt, prompt in enumerate(prompts, start=1):
            if meter is not None:
                meter.sent += 1
            try:
                raw = await self._complete(prompt, is_complex=True)
            except Exception as exc:  # BackendError, timeouts, transport errors: no opinion
                logger.warning(
                    "VLM visual_check for skill %s failed on attempt %d (%s): %s",
                    request.skill_name,
                    attempt,
                    type(exc).__name__,
                    exc,
                )
                if meter is not None:
                    meter.fail(exc)
                return None
            decision, err = parse_vlm_response(raw, backend=self.backend)
            if decision is not None:
                return decision
            last_error = err or "parse_error"
            logger.warning(
                "VLM visual_check for skill %s attempt %d unparseable (%s); raw=%r",
                request.skill_name,
                attempt,
                last_error,
                raw[:500],
            )
        logger.warning(
            "VLM visual_check for skill %s gave no valid JSON after %d attempt(s) (%s)",
            request.skill_name,
            len(prompts),
            last_error,
        )
        return None

    async def propose_checklists(self, request: ChecklistProposalRequest) -> list[str]:
        """Ask the tier-3 model for k rewrites; re-ask once on an unparseable reply."""
        base_prompt = build_checklist_proposal_prompt(request)
        prompts = (base_prompt, base_prompt + CHECKLIST_RETRY_FORMAT_SUFFIX)
        last_error = "no attempt"
        for attempt, prompt in enumerate(prompts, start=1):
            try:
                raw = await self._complete(prompt, is_complex=True)
            except Exception as exc:  # BackendError, timeouts, transport errors: no proposals
                logger.warning(
                    "propose_checklists for skill %s failed on attempt %d (%s): %s",
                    request.skill_name,
                    attempt,
                    type(exc).__name__,
                    exc,
                )
                return []
            proposals, err = parse_checklist_proposals(raw)
            if proposals is not None:
                return proposals[: request.k]
            last_error = err or "parse_error"
            logger.warning(
                "propose_checklists for skill %s attempt %d unparseable (%s); raw=%r",
                request.skill_name,
                attempt,
                last_error,
                raw[:500],
            )
        logger.warning(
            "propose_checklists for skill %s gave no JSON array after retry (%s)",
            request.skill_name,
            last_error,
        )
        return []
