"""Offline regressions for the public reader to verifier handoff."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.services.research.source_attribution import check_description, split_source
from backend.services.agent_reach import agent_reach_service
from backend.agents.research_agent import ResearchAgent

URL = "https://openai.com/about/"
CLAIM = "OpenAI describes itself as an AI research and deployment company on its About page"
QUOTE = "OpenAI is an AI research and deployment company."


def test_case_sensitive_source():
    url = "https://www.isro.gov.in/ISRO_EN/Release.html"
    assert split_source("Check this source: " + url + ".") == ("Check this", url)
    assert split_source("Check this at " + URL + ".", url)[1] == url
    assert split_source("Compare " + URL + " and " + url)[1] is None


def test_exact_attribution(monkeypatch):
    read = Mock(return_value={"status": "success", "url": URL, "content": "About us\n" + QUOTE,
                              "transport": {"endpoint": URL, "redirect_chain": [URL]}})
    monkeypatch.setattr(agent_reach_service, "read", read)
    text, link = split_source(CLAIM + " at " + URL + ".")
    assert check_description(text, link)["text"] == QUOTE
    read.assert_called_once()
    assert check_description(QUOTE, URL) is None
    assert check_description(text, "https://openai.com.example.org/about/") is None
    assert check_description(text, URL + "?q=mirror") is None
    read.return_value["transport"]["redirect_chain"].append("https://other.example/")
    assert check_description(text, link) is None
    read.return_value["transport"]["redirect_chain"].pop()
    read.return_value["content"] = "It is false that " + QUOTE
    assert check_description(text, link) is None
    read.return_value.update(content=QUOTE, status="failed")
    assert check_description(text, link) is None


def test_no_invented_source_or_offset():
    doc = SimpleNamespace(canonical_url=URL, content=QUOTE, metadata={
        "passages": [{"passage_id": "unrelated", "text": "Another sentence."}]})
    ground = ResearchAgent._ground_stance_entries
    assert not ground([{"url": "https://elsewhere.org", "text": QUOTE}], [doc])
    assert not ground(["OpenAI is a retail company."], [doc])
    assert ground([QUOTE], [doc])[0]["passage_id"] is None
    doc.content_depth = "SNIPPET"
    assert not ground([QUOTE], [doc])
    doc.content_depth = "FULL_ARTICLE"
    doc.metadata["evidentiary_use"] = "DISCOVERY_ONLY"
    assert not ground([QUOTE], [doc])


def test_route_uses_the_same_capture(monkeypatch):
    from backend.api import claims
    monkeypatch.setattr(agent_reach_service, "read", Mock(return_value={
        "status": "success", "url": URL, "content": QUOTE}))
    monkeypatch.setattr(claims, "db", Mock(get_claim_by_id=Mock(return_value={"id": "example"}),
                                        get_claim_research_funnel=Mock(return_value=None)))
    monkeypatch.setattr(claims, "get_claim_ingestion_agent", lambda: Mock(
        ingest=Mock(return_value={"claim_id": "example", "normalized_text": CLAIM.lower()}),
        decompose_claim=Mock(return_value=[])))
    monkeypatch.setattr(claims.replay_ledger, "record_investigation", lambda **kw: "sample")
    monkeypatch.setattr("backend.services.investigation_history.record_result_sync", lambda response: response)
    monkeypatch.setattr(claims, "get_research_agent", lambda: SimpleNamespace(
        gather_evidence_structured=lambda *a, **kw: pytest.fail("unexpected second discovery")))
    data = claims.verify_claim_sync(claims.ClaimVerifyRequest(claim_text=CLAIM + " at " + URL + "."))
    assert data["verification_status"] == "SOURCE_ATTRIBUTION"
    assert data["verdict"] == "TRUE"
    assert data["supporting_evidence"][0]["text"] == QUOTE
    assert data["unified_report"]["evidence"]["independent"][0]["url"] == URL
    assert QUOTE in data["unified_report"]["summary"]


@pytest.mark.parametrize("claimed,expected", [("2025", True), ("2024", False)])
def test_date_is_from_event_not_publication(monkeypatch, claimed, expected):
    from backend.services.research.source_attribution import check_landing_date
    url = "https://www.isro.gov.in/Example.html"
    content = ("Published 7 June 2026.\nThe Example-9 mission consisted of a rover and a lander. "
               "The lander soft-landed on 4 March 2025 at the north pole on the Moon.")
    read = Mock(return_value={"status": "success", "url": url, "content": content})
    monkeypatch.setattr(agent_reach_service, "read", read)
    claim = f"Did India's Example-9 land on the Moon on 4 March {claimed}? Show me the original ISRO source."
    answer = check_landing_date(claim, url)
    assert answer["matches"] is expected
    assert answer["observed"] == "2025-03-04"
    assert "2026" not in answer["text"]
    assert check_landing_date(claim.replace("Example-9", "Example-8"), url) is None
    assert check_landing_date(claim.replace("the Moon", "Mars"), url) is None
    assert check_landing_date(claim.replace("land on", "not land on"), url) is None
    assert check_landing_date(claim, "https://www.isro.gov.in.example.net/") is None
    read.return_value["content"] = content + " Example-9 landed on the Moon on 5 March 2025."
    assert check_landing_date(claim, url) is None
    read.return_value["content"] = "The lander soft-landed on 4 March 2025 on the Moon."
    assert check_landing_date(claim, url) is None


def test_agency_dates_are_not_precomputed(monkeypatch):
    from backend.services.research.source_attribution import check_landing_date
    def capture(url, **kwargs):
        return {"status": "success", "url": url, "content": "Chandrayaan-3 landed on the Moon on July 1, 2030."}
    monkeypatch.setattr(agent_reach_service, "read", capture)
    answer = check_landing_date("Chandrayaan-3 landed on the Moon on 1 July 2030.", None)
    assert answer["matches"] and answer["source_selection"] == "curated agency record"
    monkeypatch.setattr(agent_reach_service, "read", lambda *a, **kw: {"status": "failed"})
    assert check_landing_date("Chandrayaan-3 landed on the Moon on 1 July 2030.", None) is None
