from types import SimpleNamespace

import numpy as np

from backend.agents import research_agent
from backend.services.research import passage_retrieval
from backend.services.research.passage_records import captured_passages
from backend.services.research.research_models import EvidenceItem


def capture(identity, body):
    item = EvidenceItem(
        id=identity, canonical_url=f"https://example.org/{identity}",
        content=body, relevant_excerpt=body, content_depth="FULL_ARTICLE",
        metadata={"layer2_eligible": True},
    )
    item.metadata["passages"] = captured_passages(item, "fact_check", "Acme")
    assert item.metadata["passages"]
    return item


def test_claim_agent_uses_exact_ranked_passages_and_keeps_full_corpus(monkeypatch):
    approved = capture("approved", "Acme opened a new office in April and hired staff for its retail division.\n\n"
                       "Acme recalled the blue kettle after regulators reported a heating defect.")
    blocked = capture("blocked", "Acme recalled the blue kettle after a source reported a separate failure.")
    broken = capture("broken", "Acme recalled the blue kettle after inspectors found a heating defect.")
    broken.metadata["passages"][0]["start"] += 1
    items = [blocked, broken, approved]
    research = SimpleNamespace(
        investigated_sources=items, evidence=items, primary_sources=[],
        contradictions=[], findings=[], source_graph={}, telemetry={},
        retrieval_trace={}, channel_status={}, research_corpus={"evidence": "retained"},
    )
    monkeypatch.setenv("AEGIS_CLAIM_RAG_MODE", "hybrid")
    monkeypatch.setattr(research_agent.research_engine, "investigate", lambda request: research)
    monkeypatch.setattr(passage_retrieval.source_registry, "model_decision",
                        lambda url, page: {"eligible": url != blocked.canonical_url})
    monkeypatch.setattr(passage_retrieval, "_dense_scores", lambda query, texts: None)
    prompts = []

    def record_prompt(prompt):
        prompts.append(prompt)
        return "{}"

    monkeypatch.setattr(research_agent.gemini_service, "generate_text", record_prompt)
    result = research_agent.ResearchAgent().gather_evidence_structured("Did Acme recall the blue kettle?")

    exact = approved.metadata["passages"][1]
    assert len(prompts) == 1
    assert exact["text"] in prompts[0]
    assert exact["passage_id"] in prompts[0]
    assert f'"start": {exact["start"]}' in prompts[0]
    assert "retail division" not in prompts[0]
    assert "separate failure" not in prompts[0]
    assert "inspectors" not in prompts[0]
    assert result["context_retrieval"]["method"] == "bm25"
    assert result["context_retrieval"]["fallback"] == "DENSE_UNAVAILABLE_OR_BUSY"
    assert result["context_retrieval"]["selected_passage_ids"] == [exact["passage_id"]]
    assert len(result["investigated_sources"]) == 3
    assert result["research_corpus"] == {"evidence": "retained"}


def test_hybrid_retrieves_paraphrase_without_lexical_match(monkeypatch):
    unrelated = capture("unrelated", "The museum announced guided tours starting next month for local residents.")
    relevant = capture("relevant", "The manufacturer withdrew faulty appliances from stores after finding fire hazards.")
    monkeypatch.setattr(passage_retrieval.source_registry, "model_decision",
                        lambda url, page: {"eligible": True})
    monkeypatch.setattr(passage_retrieval, "_dense_scores", lambda query, texts: np.array([0.1, 0.8]))

    passages, trace = passage_retrieval.retrieve_claim_passages("kettle recall", [unrelated, relevant], "hybrid")

    assert passages[0]["evidence_id"] == relevant.id
    assert trace["method"] == "bm25_dense_rrf"


def test_cascade_reranks_late_excerpt_from_long_capture(monkeypatch):
    filler = "The publisher reported on separate infrastructure projects under the council's annual budget. "
    target = "Acme recalled the blue electric kettle after confirming that its heating element could short circuit."
    following = "The notice confirmed it was limited to batches shipped to Canada."
    body = filler * 240 + target + " " + following
    article = EvidenceItem(
        id="long-article", canonical_url="https://example.org/long-article",
        content=body, relevant_excerpt=filler.strip(), content_depth="FULL_ARTICLE",
        metadata={"layer2_eligible": True},
    )
    monkeypatch.setattr(passage_retrieval.source_registry, "model_decision",
                        lambda url, page: {"eligible": True})
    monkeypatch.setattr(passage_retrieval, "_dense_scores",
                        lambda query, texts: np.array([0.1 if target in text else 0.2 for text in texts]))
    monkeypatch.setattr(passage_retrieval, "_cross_scores",
                        lambda query, texts: np.array([0.9 if target in text else 0.1 for text in texts]))

    passages, trace = passage_retrieval.retrieve_claim_passages("Acme electric kettle recall", [article], "cascade")

    selected, = passages
    assert selected["start"] > 20_000
    assert target in selected["text"]
    assert following in selected["text"]
    assert body[selected["start"]:selected["end"]] == selected["text"]
    assert trace["method"] == "dense_cross_encoder"
