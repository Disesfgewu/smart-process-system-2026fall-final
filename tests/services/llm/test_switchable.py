"""SwitchableReasoner: delegation, switching, closing the old instance, in-flight safety."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import pytest

from src.core.errors import ValidationError
from src.schemas.common import Verdict
from src.schemas.inspection import SensorSummary, VisualCheckRequest, VisualCheckResult
from src.schemas.llm import LlmSelection
from src.services.llm import LlmReasoner, SwitchableReasoner
from src.services.llm.providers import ProviderRegistry
from src.services.llm.reasoner import ReasonerClosedError
from tests.services.llm.test_llm import _sample_answer

REPO_ROOT = Path(__file__).resolve().parents[3]

SONNET = LlmSelection(provider="claude", complex_model="sonnet", simple_model="haiku", effort="low")
OPUS = LlmSelection(provider="claude", complex_model="opus", simple_model="haiku", effort="high")


class _FakeReasoner:
    """Records calls; ``gate`` (if set) blocks every call until released."""

    def __init__(self, selection: LlmSelection, gate: asyncio.Event | None = None) -> None:
        self.selection = selection
        self.gate = gate
        self.calls: list[str] = []
        self.closed = 0
        self.started = asyncio.Event()

    @property
    def backend(self) -> str:
        return f"cli:{self.selection.complex_model}"

    async def _wait(self, name: str) -> str:
        self.calls.append(name)
        self.started.set()
        if self.gate is not None:
            await self.gate.wait()
        if self.closed:
            raise RuntimeError("called after close")
        return f"{name}@{self.selection.complex_model}"

    async def describe_defect(self, defect_name: str, description: str, summary: object) -> str:
        return await self._wait("describe_defect")

    async def compose_answer(self, answer: object) -> str:
        return await self._wait("compose_answer")

    async def visual_check(self, request: object) -> VisualCheckResult | None:
        await self._wait("visual_check")
        return VisualCheckResult(
            defect=True, confidence=0.9, reason=self.selection.complex_model, backend="cli"
        )

    async def aclose(self) -> None:
        self.closed += 1


class _Factory:
    def __init__(self) -> None:
        self.built: list[_FakeReasoner] = []
        self.gates: dict[str, asyncio.Event] = {}

    def __call__(self, selection: LlmSelection) -> _FakeReasoner:
        if selection.complex_model == "broken":
            raise ValidationError("cannot build")
        reasoner = _FakeReasoner(selection, self.gates.get(selection.complex_model))
        self.built.append(reasoner)
        return reasoner


def _visual_request(tmp_path: Path) -> VisualCheckRequest:
    img = tmp_path / "q.png"
    img.write_bytes(b"x")
    return VisualCheckRequest(
        skill_name="s", checklist="c", query_path=img, exemplar_path=img, reference_path=None
    )


@pytest.mark.asyncio
async def test_delegates_every_reasoner_method(tmp_path: Path) -> None:
    factory = _Factory()
    proxy = SwitchableReasoner(factory, SONNET)
    current = factory.built[0]
    assert proxy.selection == SONNET and proxy.current is current
    assert proxy.backend == "cli:sonnet"
    summary = SensorSummary(session_id="00000000-0000-0000-0000-000000000000", n_readings=0,
                            metrics=[])
    assert await proxy.describe_defect("d", "x", summary) == "describe_defect@sonnet"
    assert await proxy.compose_answer(_sample_answer(Verdict.NOT_DETECTED)) == (
        "compose_answer@sonnet"
    )
    result = await proxy.visual_check(_visual_request(tmp_path))
    assert result is not None and result.reason == "sonnet"
    assert current.calls == ["describe_defect", "compose_answer", "visual_check"]
    await proxy.aclose()
    assert current.closed == 1
    await proxy.aclose()
    assert current.closed == 1  # idempotent


@pytest.mark.asyncio
async def test_switch_routes_new_calls_to_new_instance_and_closes_old() -> None:
    factory = _Factory()
    proxy = SwitchableReasoner(factory, SONNET)
    old = factory.built[0]
    await proxy.switch(OPUS)
    new = factory.built[1]
    assert old.closed == 1 and new.closed == 0
    assert proxy.selection == OPUS and proxy.current is new
    assert await proxy.compose_answer(_sample_answer(Verdict.NOT_DETECTED)) == (
        "compose_answer@opus"
    )
    assert old.calls == [] and new.calls == ["compose_answer"]
    await proxy.aclose()
    assert new.closed == 1


@pytest.mark.asyncio
async def test_in_flight_call_finishes_on_old_instance_then_it_is_closed() -> None:
    factory = _Factory()
    gate = asyncio.Event()
    factory.gates["sonnet"] = gate
    proxy = SwitchableReasoner(factory, SONNET)
    old = factory.built[0]

    in_flight = asyncio.create_task(proxy.compose_answer(_sample_answer(Verdict.NOT_DETECTED)))
    await asyncio.wait_for(old.started.wait(), timeout=5)
    await proxy.switch(OPUS)
    assert old.closed == 0, "old instance must stay open while a call is running on it"

    after = await proxy.compose_answer(_sample_answer(Verdict.NOT_DETECTED))
    assert after == "compose_answer@opus"

    gate.set()
    assert await asyncio.wait_for(in_flight, timeout=5) == "compose_answer@sonnet"
    assert old.closed == 1
    await proxy.aclose()


@pytest.mark.asyncio
async def test_failed_switch_keeps_current_instance() -> None:
    factory = _Factory()
    proxy = SwitchableReasoner(factory, SONNET)
    with pytest.raises(ValidationError):
        await proxy.switch(SONNET.model_copy(update={"complex_model": "broken"}))
    assert proxy.selection == SONNET and factory.built[0].closed == 0
    await proxy.aclose()


def test_switches_from_many_threads_close_every_replaced_instance() -> None:
    factory = _Factory()
    proxy = SwitchableReasoner(factory, SONNET)
    selections = [SONNET, OPUS] * 10

    def _worker(selection: LlmSelection) -> None:
        asyncio.run(proxy.switch(selection))

    threads = [threading.Thread(target=_worker, args=(s,)) for s in selections]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    current = proxy.current
    assert len(factory.built) == 1 + len(selections)
    assert all(r.closed == 1 for r in factory.built if r is not current)
    assert current.closed == 0  # type: ignore[attr-defined]
    asyncio.run(proxy.aclose())
    assert current.closed == 1  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_llm_reasoner_from_selection_uses_registry_models(tmp_path: Path) -> None:
    registry = ProviderRegistry.load(
        REPO_ROOT / "config" / "providers.json", storage_dir=tmp_path
    )
    reasoner = LlmReasoner.from_selection(registry, SONNET)
    assert reasoner.backend == "cli"
    router = reasoner._router
    assert set(router._api["models"]) == {"sonnet", "haiku"}
    assert router._getPriorityList("x", isComplex=True)[0] == "sonnet"
    assert router._getPriorityList("x", isComplex=False)[0] == "haiku"
    await reasoner.aclose()


@pytest.mark.asyncio
async def test_container_llm_reasoner_is_switchable_over_its_registry(tmp_path: Path) -> None:
    from src.core.container import Container
    from tests.helpers import make_settings

    container = Container(
        make_settings(
            tmp_path,
            reasoner="llm",
            providers_config=REPO_ROOT / "config" / "providers.json",
            llm_selection_file=tmp_path / "llm_selection.json",
        )
    )
    reasoner = container.reasoner
    assert isinstance(reasoner, SwitchableReasoner)
    assert reasoner.selection == container.provider_registry.default_selection()
    await container.aclose()


@pytest.mark.asyncio
async def test_pin_keeps_one_instance_across_a_switch() -> None:
    factory = _Factory()
    proxy = SwitchableReasoner(factory, SONNET)
    old = factory.built[0]
    async with proxy.pin() as pinned:
        assert pinned is old
        await proxy.switch(OPUS)
        assert old.closed == 0, "a pinned instance stays open after it is switched out"
        assert await pinned.compose_answer(_sample_answer(Verdict.NOT_DETECTED)) == (
            "compose_answer@sonnet"
        )
        async with proxy.pin() as later:
            assert later is factory.built[1]
    assert old.closed == 1
    await proxy.aclose()


@pytest.mark.asyncio
async def test_closed_proxy_rejects_calls_pins_and_switches(tmp_path: Path) -> None:
    factory = _Factory()
    proxy = SwitchableReasoner(factory, SONNET)
    await proxy.aclose()
    assert proxy.closed and factory.built[0].closed == 1
    with pytest.raises(ReasonerClosedError):
        await proxy.compose_answer(_sample_answer(Verdict.NOT_DETECTED))
    with pytest.raises(ReasonerClosedError):
        await proxy.visual_check(_visual_request(tmp_path))
    with pytest.raises(ReasonerClosedError):
        async with proxy.pin():
            pass
    with pytest.raises(ReasonerClosedError):
        await proxy.switch(OPUS)
    assert len(factory.built) == 1  # nothing was built after close
    assert factory.built[0].calls == []


def test_aclose_during_switch_build_leaves_no_open_instance() -> None:
    class _ClosingFactory(_Factory):
        """Closes the proxy from another thread while the OPUS instance is being built."""

        proxy: SwitchableReasoner | None = None

        def __call__(self, selection: LlmSelection) -> _FakeReasoner:
            if selection.complex_model == "opus" and self.proxy is not None:
                closer = threading.Thread(target=lambda: asyncio.run(self.proxy.aclose()))
                closer.start()
                closer.join()
            return super().__call__(selection)

    factory = _ClosingFactory()
    proxy = SwitchableReasoner(factory, SONNET)
    factory.proxy = proxy

    async def _go() -> None:
        with pytest.raises(ReasonerClosedError):
            await proxy.switch(OPUS)
        with pytest.raises(ReasonerClosedError):
            await proxy.compose_answer(_sample_answer(Verdict.NOT_DETECTED))

    asyncio.run(_go())
    assert len(factory.built) == 2
    assert all(r.closed == 1 for r in factory.built), "no instance may be left open"
    assert all(r.calls == [] for r in factory.built)


def test_concurrent_switches_and_close_leave_every_instance_closed() -> None:
    factory = _Factory()
    proxy = SwitchableReasoner(factory, SONNET)

    def _switch(selection: LlmSelection) -> None:
        try:
            asyncio.run(proxy.switch(selection))
        except ReasonerClosedError:
            pass

    threads = [threading.Thread(target=_switch, args=(s,)) for s in [SONNET, OPUS] * 10]
    threads.insert(10, threading.Thread(target=lambda: asyncio.run(proxy.aclose())))
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert proxy.closed
    assert all(r.closed == 1 for r in factory.built)
