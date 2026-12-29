"""Wave 1 TDD Regression Suite: Epistemic Safety, Live LLM Governance,
Refutation Preservation, RAG Abstention, Licence Expiry & Grounding Invariants.
"""

from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.agents import research_agent
from backend.agents.investigator_agent import InvestigatorAgent
from backend.core.settings import Settings
from backend.infrastructure.llm import advisory_policy
from backend.infrastructure.llm.advisory_policy import MODEL, advisory_run, investigation_scope
from backend.infrastructure.llm.gateway import DefaultLLMGateway
from backend.infrastructure.llm.providers.gemini import GeminiProvider
from backend.infrastructure.llm.providers.groq import GroqProvider
from backend.services.claim_intelligence.assessment import assessment_engine
from backend.services.claim_intelligence.models import (
    AtomicClaim,
    DeceptiveFramingType,
    EpistemicOutcome,
    EvidenceLink,
    StanceType,
)
from backend.services.claim_intelligence.stance_analysis import stance_analyzer
from backend.services.research.proposition_grounding import evaluate_grounded_claim, relation
from backend.services.research.research_models import EvidenceItem


def _debunk_research_result():
    who = EvidenceItem(
        id="ev_who_debunk",
        canonical_url="https://www.who.int/emergencies/diseases/novel-coronavirus-2019/advice-for-public/myth-busters",
        title="WHO Mythbusters: Drinking bleach does NOT cure COVID-19",
        source_name="World Health Organization",
        source_domain="who.int",
        channel="web",
        source_role="PRIMARY",
        source_tier="TIER_1",
        content_depth="FULL_ARTICLE",
        content="WHO Mythbusters explicitly confirmed that drinking boiled bleach does not cure COVID-19 and is dangerous.",
        relevant_excerpt="WHO Mythbusters explicitly confirmed that drinking boiled bleach does not cure COVID-19 and is dangerous.",
        metadata={"layer2_eligible": True},
    )
    reuters = EvidenceItem(
        id="ev_reuters_debunk",
        canonical_url="https://www.reuters.com/fact-check/bleach-does-not-cure-covid",
        title="Fact Check: Drinking bleach does not cure COVID-19",
        source_name="Reuters",
        source_domain="reuters.com",
        channel="news",
        source_role="SECONDARY",
        source_tier="TIER_2",
        content_depth="FULL_ARTICLE",
        content="Reuters Fact Check debunked social media rumors claiming drinking boiled bleach cures COVID-19 within 24 hours.",
        relevant_excerpt="Reuters Fact Check debunked social media rumors claiming drinking boiled bleach cures COVID-19 within 24 hours.",
        metadata={"layer2_eligible": True},
    )
    items = [who, reuters]
    return SimpleNamespace(
        investigated_sources=items,
        evidence=items,
        primary_sources=[who],
        contradictions=[],
        findings=[],
        source_graph={},
        telemetry={},
        retrieval_trace={},
        channel_status={},
        research_corpus={},
    )


def test_live_llm_outage_fails_closed_never_confirms_debunk(monkeypatch):
    """P0-001: LLM failure/policy rejection on debunked rumor must NEVER certify TRUE (0.88)."""
    monkeypatch.setenv("AEGIS_CLAIM_RAG_MODE", "off")
    monkeypatch.setattr(research_agent.research_engine, "investigate", lambda req: _debunk_research_result())

    def fail_live(*args, **kwargs):
        raise advisory_policy.AdvisoryPolicyError("Live AI disabled")

    monkeypatch.setattr(research_agent.gemini_service, "generate_text", fail_live)
    monkeypatch.setattr("backend.agents.investigator_agent.gemini_service.generate_text", fail_live)

    claim = "World Health Organization announced drinking boiled bleach cures COVID-19 within 24 hours."
    ev = research_agent.ResearchAgent().gather_evidence_structured(claim)

    assert ev["status"] == "SYNTHESIS_UNAVAILABLE"
    assert ev["supporting_evidence"] == []
    assert ev["overall_evidence_confidence"] is None
    assert len(ev.get("unclassified_evidence", [])) == 2

    verdict = InvestigatorAgent().process(claim, ev)
    assert verdict["verdict"] in ("Insufficient Evidence", "Unverified")
    assert verdict["verdict"] != "True"
    assert verdict["confidence"] is None


def test_llm_debunk_preserves_refuting_evidence_without_supporting_overwrite(monkeypatch):
    """P0-002: When LLM refutes claim, supporting_evidence stays [] and refuting_evidence retains source dicts."""
    monkeypatch.setenv("AEGIS_CLAIM_RAG_MODE", "off")
    monkeypatch.setattr(research_agent.research_engine, "investigate", lambda req: _debunk_research_result())

    llm_reply = json.dumps({
        "what_we_know": ["WHO explicitly states drinking bleach does not cure COVID-19."],
        "what_sources_say": ["Reuters Fact Check debunked the bleach cure rumor."],
        "primary_evidence": ["WHO Mythbusters official guidance"],
        "what_disagrees": ["Both WHO and Reuters directly refute the claim."],
        "what_is_unknown": [],
        "supporting_evidence": [],
        "refuting_evidence": [
            "WHO Mythbusters explicitly confirmed that drinking boiled bleach does not cure COVID-19 and is dangerous.",
            "Reuters Fact Check debunked social media rumors claiming drinking boiled bleach cures COVID-19 within 24 hours.",
        ],
        "overall_evidence_confidence": 0.02,
        "sources_analyzed": ["who.int", "reuters.com"],
    })
    monkeypatch.setattr(research_agent.gemini_service, "generate_text", lambda *a, **kw: llm_reply)

    ev = research_agent.ResearchAgent().gather_evidence_structured(
        "World Health Organization announced drinking boiled bleach cures COVID-19 within 24 hours."
    )
    assert ev["supporting_evidence"] == []
    assert len(ev["refuting_evidence"]) == 2
    assert all(isinstance(r, dict) and str(r.get("url", "")).startswith("https://") for r in ev["refuting_evidence"])


def test_rag_no_eligible_passages_abstains_strictly(monkeypatch):
    """P0-009: In RAG mode, 0 eligible passages must abstain (never fall through to 0.85)."""
    monkeypatch.setenv("AEGIS_CLAIM_RAG_MODE", "lexical")
    monkeypatch.setattr(research_agent.research_engine, "investigate", lambda req: _debunk_research_result())
    monkeypatch.setattr(
        "backend.services.research.passage_retrieval.source_registry.model_decision",
        lambda url, page: {"eligible": False},
    )

    ev = research_agent.ResearchAgent().gather_evidence_structured("Does bleach cure COVID-19?")
    assert ev["status"] == "NO_GROUNDED_EVIDENCE"
    assert ev["supporting_evidence"] == []
    assert ev["overall_evidence_confidence"] == 0.0
    assert ev["context_retrieval"]["status"] == "NO_ELIGIBLE_PASSAGES"


def test_source_licence_reviews_not_imminently_expiring():
    """P0-009: Ensure approved public licence reviews have at least 30 days runway beyond 2026-12-25."""
    path = Path("backend/services/research/source_public_licence_reviews.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    floor_dt = datetime(2027, 2, 1, tzinfo=timezone.utc)
    for family, review in data["reviews"].items():
        if review.get("decision") == "APPROVED":
            expires = datetime.fromisoformat(review["expires_at"].replace("Z", "+00:00"))
            assert expires >= floor_dt, f"Licence review '{family}' expires too soon: {review['expires_at']}"


def test_claim_purposes_permitted_and_provider_failover_recovers_after_429(monkeypatch, tmp_path):
    """P0-001 & P1-008: Claim purposes permitted; Gemini 429 cleanly fails over to Groq in same scope."""
    assert "claim_synthesis" in advisory_policy.PURPOSES
    assert "claim_stance_nli" in advisory_policy.PURPOSES

    def fake_post(url, *args, **kwargs):
        if "googleapis.com" in url:
            return SimpleNamespace(
                status_code=429,
                headers={},
                text="quota exceeded",
                json=lambda: {"error": {"details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "120s"}]}},
            )
        return SimpleNamespace(
            status_code=200,
            headers={},
            text="ok",
            json=lambda: {
                "choices": [{"message": {"content": '{"status": "ok_from_groq"}'}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
            },
        )

    monkeypatch.setattr("requests.post", fake_post)
    settings = Settings(environment="development", aegis_mock_llm=False, gemini_api_keys=["fake-gemini"])
    gemini = GeminiProvider(settings)
    groq = GroqProvider(settings, api_key="fake-groq")
    gateway = DefaultLLMGateway(settings_instance=settings, gemini_provider=gemini, groq_provider=groq)
    gateway.mock_mode = False

    with advisory_run(verified_models=[MODEL], database=tmp_path / "failover.db"), investigation_scope("inv-failover"):
        out = gateway.generate_text("Evaluate claim JSON", model=MODEL, purpose="claim_synthesis")

    assert "ok_from_groq" in out
    assert gateway.last_response is not None
    assert gateway.last_response.provider == "groq"


def test_fda_non_occurrence_not_misclassified_as_corporate_denial():
    """P1-007: Official FDA notice stating 'no recall' must NOT be tagged is_corporate_denial=True."""
    claim = AtomicClaim.create(
        raw_allegation="Acme Medical recalled all heart monitors today.",
        target_entity="Acme Medical",
        predicate="recalled",
        temporal_scope="today",
    )
    passage = "The U.S. FDA confirmed there is no recall of Acme Medical heart monitors on file."
    link = stance_analyzer.evaluate_passage(
        claim=claim,
        passage_text=passage,
        source_id="src_fda",
        source_url="https://www.fda.gov/medical-devices/safety-communications/acme-update",
        publisher="FDA",
        full_source_text=passage,
        primary_source=True,
    )
    assert link.stance == StanceType.CONTRADICTS
    assert link.is_corporate_denial is False


def test_primary_temporal_mismatch_reaches_misleading_context():
    """P1-007: Primary historical record mismatching 'today' reaches MISLEADING_CONTEXT."""
    claim = AtomicClaim.create(
        raw_allegation="Company X recalled all its products today due to contamination.",
        target_entity="Company X",
        predicate="recalled",
        temporal_scope="today",
    )
    hist_link = EvidenceLink.create(
        claim_id=claim.claim_id,
        source_id="src_fda_2021",
        source_url="https://www.fda.gov/safety/recalls/2021-company-x",
        publisher="FDA",
        passage_text="In 2021, Company X conducted a voluntary recall of lot #44.",
        passage_offsets=(0, 60),
        stance=StanceType.MENTIONS,
        confidence=0.80,
        rationale="Primary archival recall from 2021 does not match 'today'.",
        temporal_match=False,
    )
    hist_link.primary_source = True
    item = assessment_engine.assess_claim(claim=claim, evidence_links=[hist_link])
    assert item.verdict == EpistemicOutcome.MISLEADING_CONTEXT
    assert DeceptiveFramingType.OUT_OF_CONTEXT_MEDIA in item.deceptive_framing_flags
    assert item.confidence >= 0.70


def test_proposition_grounding_svo_inversion_blocked_and_corporate_blog_does_not_refute():
    """P1-007: Reversed SVO acquisition must not return SUPPORT; corporate blog denial must not REFUTE."""
    ev_rev = EvidenceItem(
        id="ev_rev",
        canonical_url="https://www.reuters.com/business/rivian-acquires-tesla-2026",
        title="Rivian acquired Tesla in 2026",
        source_name="Reuters",
        content="Official filings show Rivian acquired Tesla in 2026 in an all-stock deal.",
        relevant_excerpt="Official filings show Rivian acquired Tesla in 2026 in an all-stock deal.",
        content_depth="FULL_ARTICLE",
        retrieval_status="SUCCESS",
        selection_decision="ACCEPTED",
    )
    alignment, _ = relation("Tesla acquired Rivian in 2026", "Tesla", ev_rev)
    assert alignment != "SUPPORT", f"SVO role inversion wrongly returned {alignment}"

    # Single self-interested corporate blog denial
    corp_blog = EvidenceItem(
        id="ev_corp_blog",
        canonical_url="https://blog.acmecorp.com/news/no-recall-statement",
        title="Acme Corp Blog: Rumors are false",
        source_name="Acme Corp",
        source_domain="acmecorp.com",
        source_role="CORPORATE_PR",
        source_tier="TIER_2",
        primary_source=True,
        official_source=False,
        content="Acme Corp strongly denies rumors and states there is no recall of Acme Corp batteries.",
        relevant_excerpt="Acme Corp strongly denies rumors and states there is no recall of Acme Corp batteries.",
        content_depth="FULL_ARTICLE",
        retrieval_status="SUCCESS",
        selection_decision="ACCEPTED",
    )
    claim_obj = SimpleNamespace(
        claim_text="Acme Corp recalled batteries due to fire risk",
        entity="Acme Corp",
        supporting_evidence_ids=[],
        contradicting_evidence_ids=[],
        evidence_citations=[],
        verdict="UNVERIFIED",
        confidence=0.0,
        rationale="",
    )
    out = evaluate_grounded_claim(claim_obj, [corp_blog])
    assert out.verdict != "REFUTED", "Single self-interested corporate PR denial must not REFUTE claim"


def test_investigator_conflict_tie_fails_closed_when_llm_unavailable(monkeypatch):
    """Scenario 13: 1-vs-1 conflict with LLM unavailable must NOT emit Misleading (0.65)."""
    def fail_llm(*args, **kwargs):
        raise RuntimeError("LLM unavailable")

    monkeypatch.setattr("backend.agents.investigator_agent.gemini_service.generate_text", fail_llm)
    ev = {
        "supporting_evidence": [{"url": "https://a.example/1", "text": "Source A supports"}],
        "refuting_evidence": [{"url": "https://b.example/2", "text": "Source B refutes"}],
        "primary_evidence": [],
        "what_disagrees": ["Sources conflict"],
        "what_is_unknown": [],
    }
    res = InvestigatorAgent().process("Did Event X occur?", ev)
    assert res["verdict"] in ("Unverified", "Insufficient Evidence")
    assert res["verdict"] != "Misleading"
    assert res["confidence"] is None
