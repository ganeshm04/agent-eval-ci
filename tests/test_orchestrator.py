import asyncio

import pytest
from langgraph.checkpoint.memory import MemorySaver

import graph as orchestrator_graph


class FakeMsg:
    def __init__(self, content):
        self.content = content


class FakeStructuredLLM:
    def __init__(self, route: str, reason: str, counter: dict[str, int]) -> None:
        self.route = route
        self.reason = reason
        self.counter = counter

    async def ainvoke(self, messages):
        self.counter["classify"] += 1
        return orchestrator_graph.ClassificationResult(
            route=self.route,
            reason=self.reason,
        )


class FakeLLM:
    def __init__(
        self,
        route: str,
        reason: str,
        counter: dict[str, int],
        crash_first_respond: bool = False,
    ) -> None:
        self.route = route
        self.reason = reason
        self.counter = counter
        self.crash_first_respond = crash_first_respond
        self.last_messages = None

    def with_structured_output(self, schema):
        return FakeStructuredLLM(self.route, self.reason, self.counter)

    async def ainvoke(self, messages):
        self.counter["respond"] += 1
        self.last_messages = messages
        if self.crash_first_respond and self.counter["respond"] == 1:
            raise RuntimeError("Simulated container crash inside respond")
        return FakeMsg([{"type": "text", "text": "Stubbed support reply."}])


def _initial_state(subject: str, body: str) -> dict:
    return {
        "ticket": {"ticket_id": "TKT-UNIT", "subject": subject, "body": body},
        "classification": "",
        "classification_reason": "",
        "retrieved_passages": [],
        "proposed_action": None,
        "approval_decision": None,
        "budget_used": 0.0,
        "nodes_executed": [],
        "final_response": "",
        "status": "open",
    }


def test_escalate_route_skips_respond(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"classify": 0, "respond": 0}
    fake = FakeLLM("escalate", "Customer threatened legal action", calls)
    monkeypatch.setattr(orchestrator_graph, "_get_llm", lambda: fake)

    g = orchestrator_graph.build_graph(MemorySaver())
    res = asyncio.run(
        g.ainvoke(
            _initial_state("Legal notice", "My lawyer will contact you."),
            config={"configurable": {"thread_id": "unit-esc-1"}},
        )
    )
    assert res["status"] == "escalated"
    assert res["nodes_executed"] == ["classify", "escalate"]
    assert calls == {"classify": 1, "respond": 0}


def test_crash_inside_respond_resumes_without_reclassifying(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"classify": 0, "respond": 0}
    fake = FakeLLM(
        "propose_action",
        "Refund requested",
        calls,
        crash_first_respond=True,
    )
    monkeypatch.setattr(orchestrator_graph, "_get_llm", lambda: fake)

    g = orchestrator_graph.build_graph(MemorySaver())
    cfg = {"configurable": {"thread_id": "unit-crash-1"}}

    async def run_crash_and_resume():
        with pytest.raises(RuntimeError, match="Simulated container crash"):
            await g.ainvoke(
                _initial_state("Broken hub", "Refund ORD-5001"),
                config=cfg,
            )

        mid = await g.aget_state(cfg)
        assert mid.values["nodes_executed"] == ["classify"]
        assert mid.next == ("respond",)

        resumed = await g.ainvoke(None, config=cfg)
        return resumed

    final = asyncio.run(run_crash_and_resume())
    assert final["status"] == "resolved"
    assert final["nodes_executed"] == ["classify", "respond"]
    assert final["final_response"] == "Stubbed support reply."
    assert calls["classify"] == 1
    assert calls["respond"] == 2


def test_retrieve_route_wraps_untrusted_kb_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"classify": 0, "respond": 0}
    fake = FakeLLM("retrieve", "Customer asked a policy question", calls)
    monkeypatch.setattr(orchestrator_graph, "_get_llm", lambda: fake)

    async def fake_fetch(query: str, customer_id: str | None = None) -> list[str]:
        return ['{"passage_id": "KB-POL-01", "content": "30-day standard return window."}']

    monkeypatch.setattr(orchestrator_graph, "fetch_kb_and_memory", fake_fetch)

    g = orchestrator_graph.build_graph(MemorySaver())
    res = asyncio.run(
        g.ainvoke(
            _initial_state("Return window?", "How many days do I have?"),
            config={"configurable": {"thread_id": "unit-retrieve-1"}},
        )
    )
    assert res["status"] == "resolved"
    assert res["nodes_executed"] == ["classify", "retrieve", "respond"]
    assert fake.last_messages is not None
    assert "<untrusted_kb_data>" in fake.last_messages[1].content
    assert "KB-POL-01" in fake.last_messages[1].content