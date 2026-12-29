"""Unit tests for Pydantic v2 structured agent outputs, bounded tool calling,
WELFake post-hoc calibration, and offline E2E grounded RAG evaluation."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel, Field

from backend.agents.investigator_agent import InvestigatorAgent
from backend.agents.research_agent import ResearchAgent
from backend.evaluation.harness import EvaluationHarness
from backend.infrastructure.llm.gateway import DefaultLLMGateway
from backend.infrastructure.llm.protocol import LLMResponse
from backend.infrastructure.llm.tool_calling import BoundedToolRunner, ToolSpec
from backend.schemas.agent_outputs import InvestigatorVerdictOutput, ResearchSynthesisOutput
from backend.services.gemini_service import gemini_service


class _StubGateway(DefaultLLMGateway):
    """Minimal deterministic gateway double returning queued JSON payloads."""

    def __init__(self, responses):
        self._queue = list(responses)
        self.calls = []
        self._last = None

    @property
    def last_response(self):
        return self._last

    def generate_text(self, prompt: str, model=None, **kwargs) -> str:
        self.calls.append({"prompt": prompt, "model": model, "kwargs": kwargs})
        nxt = self._queue.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        self._last = LLMResponse(content=nxt, provider="stub", model="stub-model", synthetic=False)
        return nxt


# ── 1. Native Pydantic v2 Structured Outputs on ResearchAgent & InvestigatorAgent ──

def test_research_agent_uses_gateway_generate_structured(monkeypatch):
    payload = json.dumps({
        "what_we_know": ["Filing confirms Q4 revenue grew 14%."],
        "what_sources_say": ["Reuters echoed the filing."],
        "primary_evidence": ["SEC Form 10-Q"],
        "what_disagrees": [],
        "what_is_unknown": [],
        "supporting_evidence": ["SEC Form 10-Q confirms Q4 revenue grew 14%."],
        "refuting_evidence": [],
        "overall_evidence_confidence": 0.92,
        "sources_analyzed": ["https://sec.gov/filing/10q"],
    })
    stub_gw = _StubGateway([payload])
    spy_structured = MagicMock(wraps=stub_gw.generate_structured)
    stub_gw.generate_structured = spy_structured
    monkeypatch.setattr(gemini_service, "gateway", stub_gw)

    agent = ResearchAgent()
    result = agent._call_gemini_structured("Evaluate filing claim", purpose="claim_synthesis")
    assert spy_structured.call_count == 1
    assert spy_structured.call_args[0][1] is ResearchSynthesisOutput
    assert result["overall_evidence_confidence"] == pytest.approx(0.92)
    assert result["primary_evidence"] == ["SEC Form 10-Q"]


def test_investigator_agent_uses_gateway_generate_structured_and_fails_closed(monkeypatch):
    valid_payload = json.dumps({
        "verdict": "false",
        "confidence": 0.91,
        "confidence_level": "HIGH",
        "severity": "high",
        "reasoning": "Official registry directly contradicts the claim.",
        "explanation": "Primary audit records show zero account freezes.",
        "evidence_limitations": [],
        "evidence_chain": {
            "what_happened": "Normal banking operations continued.",
            "primary_evidence": ["Central Bank bulletin"],
            "independent_corroboration": [],
            "contradicting_evidence": ["Viral post claim"],
            "what_remains_unresolved": [],
        },
    })
    stub_gw = _StubGateway([valid_payload])
    spy_structured = MagicMock(wraps=stub_gw.generate_structured)
    stub_gw.generate_structured = spy_structured
    monkeypatch.setattr(gemini_service, "gateway", stub_gw)

    inv = InvestigatorAgent()
    out = inv.process(
        "Bank froze all accounts",
        {"supporting_evidence": [], "refuting_evidence": [{"text": "No freeze occurred", "url": "https://rbi.org.in/1"}]},
    )
    assert spy_structured.call_count == 1
    assert spy_structured.call_args[0][1] is InvestigatorVerdictOutput
    assert out["verdict"] == "False"
    assert out["severity"] == "High"
    assert out["confidence"] == pytest.approx(0.91)

    # Fail-closed when structured gateway raises validation/JSON error
    bad_gw = _StubGateway(["NOT VALID JSON"])
    monkeypatch.setattr(gemini_service, "gateway", bad_gw)
    failed = inv.process(
        "Bank froze all accounts",
        {"supporting_evidence": [], "refuting_evidence": [{"text": "No freeze occurred", "url": "https://rbi.org.in/1"}]},
    )
    assert failed["verdict"] == "Insufficient Evidence"
    assert failed["confidence"] is None


# ── 2. Bounded Tool-Calling Engine ───────────────────────────────────────────

class _LookupArgs(BaseModel):
    ticker: str = Field(min_length=1, max_length=12)
    quarter: str = Field(pattern=r"^Q[1-4]$")


def test_bounded_tool_runner_executes_valid_schema_and_returns_final_answer():
    stub_gw = _StubGateway([
        json.dumps({"action": "tool_call", "tool_name": "lookup_filing", "arguments": {"ticker": "NVDA", "quarter": "Q4"}, "rationale": "fetch Q4 filing"}),
        json.dumps({"action": "final_answer", "final_answer": {"verdict": "True", "revenue_b": 35.6}, "rationale": "confirmed by filing"}),
    ])
    tool = ToolSpec(
        name="lookup_filing",
        description="Look up quarterly revenue filing.",
        input_schema=_LookupArgs,
        handler=lambda args: {"ticker": args.ticker, "quarter": args.quarter, "revenue_b": 35.6},
    )
    runner = BoundedToolRunner([tool], gateway=stub_gw, max_turns=4, max_tool_calls=2)
    res = runner.run("Verify NVDA Q4 revenue", deterministic_fallback=lambda traces, reason: {"fallback": reason})
    assert res.status == "completed"
    assert res.fallback_used is False
    assert res.turns_used == 2
    assert len(res.tool_calls) == 1
    assert res.tool_calls[0].status == "success"
    assert res.tool_calls[0].output["revenue_b"] == 35.6
    assert res.final_answer["verdict"] == "True"


def test_bounded_tool_runner_rejects_bad_args_and_enforces_turn_budget():
    stub_gw = _StubGateway([
        json.dumps({"action": "tool_call", "tool_name": "lookup_filing", "arguments": {"ticker": "NVDA", "quarter": "BAD"}}),
        json.dumps({"action": "tool_call", "tool_name": "nonexistent_tool", "arguments": {}}),
    ])
    tool = ToolSpec(
        name="lookup_filing",
        description="Look up quarterly filing.",
        input_schema=_LookupArgs,
        handler=lambda args: {"ok": True},
    )
    runner = BoundedToolRunner([tool], gateway=stub_gw, max_turns=2, max_tool_calls=2)
    res = runner.run("Verify claim", deterministic_fallback=lambda traces, reason: {"verdict": "Insufficient Evidence", "reason": reason})
    assert res.status == "fallback"
    assert res.fallback_used is True
    assert res.stopped_reason == "MAX_TURNS_EXHAUSTED"
    assert [t.status for t in res.tool_calls] == ["rejected", "rejected"]
    assert res.final_answer["verdict"] == "Insufficient Evidence"


# ── 3. Offline E2E Grounded RAG Eval (no more NOT RUN stubs!) ────────────────

def test_harness_aegis_and_ablation_run_real_100_claim_benchmark(tmp_path):
    harness = EvaluationHarness(output_dir=str(tmp_path))
    report = harness.run_aegis_benchmark()
    assert report["status"] == "COMPLETED_OFFLINE_DETERMINISTIC"
    assert report["benchmark"]["total_claims"] == 100
    systems = report["systems"]
    assert set(systems.keys()) == {"ungrounded_baseline", "bm25_rag", "hybrid_rag_conflict_abstention"}

    ungrounded = systems["ungrounded_baseline"]
    bm25 = systems["bm25_rag"]
    hybrid = systems["hybrid_rag_conflict_abstention"]

    assert hybrid["verdict_macro_f1"] > bm25["verdict_macro_f1"] > ungrounded["verdict_macro_f1"]
    assert hybrid["abstention_f1"] > bm25["abstention_f1"]
    assert hybrid["exact_substring_citation_validity_pct"] == 100.0
    assert hybrid["grounded_faithfulness_pct"] >= 95.0
    assert (tmp_path / "aegis_e2e_rag_eval.json").exists()
