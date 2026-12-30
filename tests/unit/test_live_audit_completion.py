"""TDD regression suite for Aegis Protocol Interviewer Audit completion."""
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

from bs4 import BeautifulSoup

from backend.infrastructure.acquisition.adapters.expanded_catalog import (
    get_expanded_adapters,
    read_expanded_url,
)
from backend.infrastructure.acquisition.adapters.web.page_extraction import (
    extract_observed_page_details,
)
from backend.services.agent_reach import agent_reach_service
from backend.services.agent_reach.channels import FetchedDocument
from backend.services.research.body_context import reconcile_captured_context
from backend.services.research.research_models import EvidenceItem
from backend.services.research.source_attribution import (
    check_description,
    check_landing_date,
    split_source,
)


def test_utm_tracking_params_preserved_in_attribution_and_landing_date(monkeypatch):
    isro_clean = "https://www.isro.gov.in/ISRO_EN/Release_of_Chandrayaan-3_science_data_to_the_Scientific_Community.html"
    isro_utm = isro_clean + "?utm_source=chatgpt.com"
    isro_body = (
        "The Chandrayaan-3 mission consisted of a lander and a rover. "
        "The lander soft-landed on August 23, 2023 at the south polar region on the Moon."
    )

    def fake_read(url, **kwargs):
        return {
            "status": "success",
            "url": url,
            "content": isro_body if "isro.gov.in" in url else "OpenAI is an AI research and deployment company.",
            "transport": {"endpoint": url, "redirect_chain": [url]},
        }

    monkeypatch.setattr(agent_reach_service, "read", fake_read)

    ans = check_landing_date(
        "Did India's Chandrayaan-3 land on the Moon on 23 August 2023? Show me the original ISRO source.",
        isro_utm,
    )
    assert ans is not None and ans["matches"] is True and ans["observed"] == "2023-08-23"

    about_utm = "https://openai.com/about/?utm_source=chatgpt.com&utm_medium=referral"
    claim, link = split_source(
        "OpenAI describes itself as an AI research and deployment company on its About page at " + about_utm + "."
    )
    desc = check_description(claim, link)
    assert desc is not None and desc["text"] == "OpenAI is an AI research and deployment company."
    # Non-tracking query parameters must remain rejected
    assert check_description(claim, "https://openai.com/about/?q=mirror") is None
    assert check_landing_date("Chandrayaan-3 landed on the Moon on 23 August 2023.", isro_clean + "?mirror=1") is None


def test_expanded_catalog_preserves_feed_index_for_newswire_rss_urls(monkeypatch):
    # Feed URLs on newswire domains should either defer to NativeExecutor (return None)
    # or return FEED_INDEX with observed_links — never HTML body_fallback with 0 links.
    rss_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel><title>Hindustan Times India</title>'
        '<item><title>DRDO test-fires advanced Pinaka guided rocket</title>'
        '<link>https://www.hindustantimes.com/india-news/drdo-pinaka-101.html</link>'
        '<pubDate>Wed, 30 Dec 2026 01:08:31 +0530</pubDate>'
        '<description>Defence Ministry calls it a major milestone.</description></item>'
        '</channel></rss>'
    )
    feed_url = "https://www.hindustantimes.com/feeds/rss/india-news/rssfeed.xml"
    result = read_expanded_url(feed_url, max_chars=20000)
    assert result is None or (
        result.get("status") == "success"
        and (result.get("page_metadata") or {}).get("content_scope") == "FEED_INDEX"
        and len((result.get("page_metadata") or {}).get("observed_links") or []) == 1
    )

    # Even if a non-.xml URL on a newswire host returns XML bytes via adapter.acquire,
    # read_expanded_url must parse it via discovery_document as FEED_INDEX.
    adapter = get_expanded_adapters()["news_wires"]
    non_feed_path_url = "https://www.hindustantimes.com/india-news/latest-stream"
    monkeypatch.setattr(
        adapter,
        "acquire",
        lambda *a, **k: FetchedDocument(url=non_feed_path_url, status="SUCCESS", raw_content=rss_xml),
    )
    xml_res = read_expanded_url(non_feed_path_url, max_chars=20000)
    assert xml_res is not None and xml_res["status"] == "success"
    assert xml_res["page_metadata"]["content_scope"] == "FEED_INDEX"
    assert xml_res["page_metadata"]["observed_links"][0]["url"] == "https://www.hindustantimes.com/india-news/drdo-pinaka-101.html"
    assert xml_res["page_metadata"]["observed_links"][0]["published"] == "Wed, 30 Dec 2026 01:08:31 +0530"


def test_nextjs_structured_article_date_and_header_time_extracted():
    nextjs_html = (
        '<html><head><title>Animating worlds | OpenAI</title></head><body>'
        '<main><article><h1>Animating worlds</h1>'
        '<p>We are sharing a deeper preview of how artists can use our models to create editable animations.</p>'
        '<p>Advances in coding and generative tools allow creators to iterate rapidly on complex scenes.</p>'
        '</article></main>'
        '<script>self.__next_f.push([1,"{\\"slug\\":\\"index/animating-worlds\\",'
        '\\"publicationDateText\\":\\"December 23, 2026\\",\\"pageType\\":\\"Article\\",'
        '\\"pageTitle\\":\\"Animating worlds\\"}"])</script></body></html>'
    )
    soup = BeautifulSoup(nextjs_html, "html.parser")
    page = extract_observed_page_details(soup, "https://openai.com/index/animating-worlds/")
    assert page.get("published") == "2026-12-23"

    item = EvidenceItem(
        id="oa-1",
        canonical_url="https://openai.com/index/animating-worlds/",
        title="Animating worlds",
        content="We are sharing a deeper preview of how artists can use our models.",
        published_at="Wed, 23 Dec 2026 00:00:00 GMT",
        metadata={"read_success": True, "temporal_required": True, "page_metadata": page},
    )
    reconcile_captured_context(item)
    assert item.published_at == "2026-12-23"

    # Also verify single <article> header <time datetime="..."> without itemprop
    time_html = (
        '<html><body><article><header><h1>New AI Safety Benchmark</h1>'
        '<time datetime="2026-12-28T14:30:00Z">Dec 28, 2026</time></header>'
        '<p>Researchers released an updated benchmark evaluating model reliability across multi-step tasks.</p>'
        '<p>The evaluation covers citation accuracy and abstention under missing evidence.</p>'
        '</article></body></html>'
    )
    page2 = extract_observed_page_details(BeautifulSoup(time_html, "html.parser"), "https://example.org/news/ai-benchmark")
    assert page2.get("published") == "2026-12-28T14:30:00Z"


def test_trending_recency_suffix_stripped_from_search_queries_and_discovery_feeds_routed(monkeypatch):
    from backend.services.agent_reach.source_planner import PUBLISHER_FEEDS, SourcePlanningEngine

    planner = SourcePlanningEngine()
    monkeypatch.setattr(planner, "_is_executable", lambda *args: True)

    oa_actions = planner._deterministic_actions("OpenAI past 7 days", "OpenAI", "general", "trending", {"web", "rss", "news"})
    oa_searches = [a.query for a in oa_actions if a.operation == "search"]
    assert oa_searches and all("past 7 days" not in q.lower() for q in oa_searches)
    assert PUBLISHER_FEEDS["openai"] in {a.query for a in oa_actions if a.operation == "read"}

    in_actions = planner._deterministic_actions(
        "What's trending in India? past 7 days", "Trending in India", "general", "trending", {"web", "rss", "news"}
    )
    in_reads = {a.query for a in in_actions if a.operation == "read"}
    assert PUBLISHER_FEEDS["indianexpress"] in in_reads
    assert PUBLISHER_FEEDS["thehindu"] in in_reads
    assert PUBLISHER_FEEDS["bbc_india"] in in_reads
    assert PUBLISHER_FEEDS["firstpost_india"] in in_reads
    in_searches = [a.query for a in in_actions if a.operation == "search"]
    assert in_searches and all("past 7 days" not in q.lower() and "what's trending" not in q.lower() for q in in_searches)

    from backend.services.research.source_registry import source_registry
    in_plan = planner.plan("What's trending in India? past 7 days", entity="Trending in India", domain="trending", agent="trending")
    admitted_rss = [q["query_text"] for q in in_plan.to_channel_queries().get("rss", [])]
    assert admitted_rss and all(source_registry.body_decision(u)["eligible"] for u in admitted_rss)

    ai_plan = planner.plan("What's trending in AI? past 7 days", entity="Trending in Ai", domain="trending", agent="trending")
    admitted_ai_rss = [q["query_text"] for q in ai_plan.to_channel_queries().get("rss", [])]
    assert admitted_ai_rss and all(source_registry.body_decision(u)["eligible"] for u in admitted_ai_rss)


def test_trending_discovery_mode_admits_regional_feed_articles_and_passages():
    from backend.infrastructure.acquisition.adapters.web.discovery_document import discovery_document
    from backend.services.research.passage_extractor import PassageExtractor
    from backend.services.research.passage_records import captured_passages
    from backend.services.research.publisher_links import observed_publisher_articles

    rss_xml = (
        '<rss version="2.0"><channel><title>BBC News India</title>'
        '<item><title>DRDO test-fires advanced Pinaka long-range guided rocket off Odisha coast</title>'
        '<link>https://www.bbc.co.uk/news/articles/c68jj8vmkvpko</link>'
        '<pubDate>Wed, 30 Dec 2026 01:08:31 GMT</pubDate>'
        '<description>Defence Ministry calls the flight trial a major milestone.</description></item>'
        '<item><title>External ad link</title>'
        '<link>https://other.example/promo</link>'
        '<pubDate>Wed, 30 Dec 2026 01:08:31 GMT</pubDate></item>'
        '</channel></rss>'
    )
    feed_page = discovery_document(rss_xml, "https://feeds.bbci.co.uk/news/world/asia/india/rss.xml")
    parent = EvidenceItem(
        id="feed-bbc-in",
        canonical_url="https://feeds.bbci.co.uk/news/world/asia/india/rss.xml",
        query_class="specialist_topic_reporting",
        metadata={"read_success": True, "page_metadata": feed_page},
    )
    audit = []
    children = observed_publisher_articles(parent, "trending", audit, "Trending in India", max_children=6)
    assert len(children) == 1
    assert children[0].canonical_url == "https://www.bbc.co.uk/news/articles/c68jj8vmkvpko"
    assert any(r["discard_reason"] == "DIFFERENT_PUBLISHER" for r in audit)

    body = (
        "The Defence Research and Development Organisation (DRDO) on Tuesday successfully test-fired "
        "an advanced version of the Pinaka long-range guided rocket from the Integrated Test Range at Chandipur.\n\n"
        "Union Defence Minister Rajnath Singh congratulated the project scientists and stated that the "
        "indigenous system strengthens artillery capabilities across multiple operational theatres."
    )
    article = EvidenceItem(
        id="art-hindu-1",
        canonical_url="https://www.thehindu.com/news/national/drdo-pinaka-rocket/article71869039.ece",
        title="DRDO test-fires advanced Pinaka long-range guided rocket off Odisha coast",
        content=body,
        content_depth="FULL_ARTICLE",
        published_at="2026-12-30T01:08:31+05:30",
        metadata={
            "read_success": True,
            "layer2_eligible": True,
            "temporal_required": True,
            "temporal_eligible": True,
            "page_metadata": {"body_kind": "ARTICLE_BODY", "body_quality": {"body_kind": "ARTICLE_BODY"}},
        },
    )
    extracted = PassageExtractor().extract_passages([article], target_name="Trending in India", domain="trending")
    assert extracted[0].extraction_status == "SUCCESS"
    assert "DRDO" in extracted[0].relevant_excerpt

    passages = captured_passages(article, domain="trending", target="Trending in India")
    assert any(p["relevance"] == "DIRECTLY_RELEVANT" for p in passages)


def test_scout_classifies_net_income_xbrl_and_plans_issuer_feed(monkeypatch):
    from backend.services.agent_reach.source_planner import PUBLISHER_FEEDS, SourcePlanningEngine
    from backend.services.research.passage_records import classify_passage

    xbrl_line = (
        "Apple Inc. | NET_INCOME | NetIncomeLoss | 2025-09-28 to 2026-09-26 | "
        "132175000000 USD | 10-K | 0000320193-26-000026 | filed 2026-11-03 | JSON /units/USD/340/val"
    )
    assert classify_passage(xbrl_line, domain="financial") == "FINANCIAL_STATEMENT"

    planner = SourcePlanningEngine()
    monkeypatch.setattr(planner, "_is_executable", lambda *args: True)
    actions = planner._deterministic_actions(
        "AAPL latest earnings release, investor relations and regulatory filings",
        "Apple Inc. (AAPL)",
        "financial_integrity",
        "scout",
        {"web", "rss", "news", "sec_edgar"},
    )
    reads = {a.query for a in actions if a.operation == "read"}
    assert PUBLISHER_FEEDS["apple"] in reads
    assert any(a.channel == "sec_edgar" for a in actions)


def test_brandshield_classifies_complaints_defects_and_recalls_as_task_passages():
    from backend.services.report_builder import ReportBuilder
    from backend.services.research.passage_records import classify_passage

    complaint_text = (
        "A Rs 80,000 Samsung Galaxy S24 developed persistent network problems within nine months "
        "and remained at a service centre; the consumer disputes commission ordered a Rs 48,000 refund "
        "after multiple unresolved customer complaints."
    )
    defect_text = (
        "Several early buyers reported defective grainy OLED displays and overheating battery warnings "
        "on Samsung Galaxy S24 Ultra handsets during charging."
    )
    assert classify_passage(complaint_text, domain="brand") in {
        "CUSTOMER_COMPLAINT", "REPORTED_INCIDENT", "PRODUCT_SAFETY_REPORT"
    }
    assert classify_passage(defect_text, domain="brand") in {
        "CUSTOMER_COMPLAINT", "REPORTED_INCIDENT", "PRODUCT_SAFETY_REPORT"
    }

    item = EvidenceItem(
        id="bs-art-1",
        canonical_url="https://www.livemint.com/technology/samsung-galaxy-s24-consumer-panel-payout.html",
        title="Samsung Galaxy S24 network defect leads to consumer commission refund order",
        content=complaint_text + "\n\n" + defect_text,
        content_depth="FULL_ARTICLE",
        source_role="SECONDARY",
        source_tier="TIER_1",
        published_at="2026-12-20T10:00:00Z",
        metadata={
            "read_success": True,
            "layer2_eligible": True,
            "page_metadata": {"body_kind": "ARTICLE_BODY", "body_quality": {"body_kind": "ARTICLE_BODY"}},
        },
    )
    from backend.services.research.evidence_workbench import select_source_passages
    selected, acct = select_source_passages(
        item, [(3.0, complaint_text), (2.5, defect_text)], complaint_text, "brand", target="Samsung Galaxy S24"
    )
    item.metadata["evidence_passages"] = selected
    item.metadata["evidence_passage_accounting"] = acct

    report = ReportBuilder.from_brandshield_result(
        query="Samsung Galaxy S24",
        brand_data={"brand": "Samsung Galaxy S24", "evidence": [item.to_dict()]},
    )
    ans = report.processing_notes.get("task_answer") or {}
    assert ans.get("task_passages", 0) >= 1
    assert len(ans.get("observations") or []) >= 1


def test_personal_watch_attributes_single_quoted_press_quotations():
    from backend.services.research.passage_records import public_statement_attribution, quotation_span

    body = (
        "Former India Test captain Virat Kohli reflected on his leadership tenure during a media interaction in Mumbai.\n\n"
        "Virat Kohli said, 'In my mind, I have already achieved what I wanted to as a leader during my Test captaincy.'\n\n"
        "'Saw myself in the mirror and was ashamed of my fitness,' Kohli said while describing his 2012 turnaround."
    )
    p1 = "Virat Kohli said, 'In my mind, I have already achieved what I wanted to as a leader during my Test captaincy.'"
    p2 = "'Saw myself in the mirror and was ashamed of my fitness,' Kohli said while describing his 2012 turnaround."
    item = EvidenceItem(
        id="pw-vk-1",
        canonical_url="https://www.news18.com/cricketnext/virat-kohli-interview.html",
        title="Virat Kohli interview on leadership and fitness",
        content=body,
        content_depth="FULL_ARTICLE",
        query_class="public_statement_discovery",
        metadata={
            "read_success": True,
            "layer2_eligible": True,
            "page_metadata": {"body_kind": "ARTICLE_BODY", "body_quality": {"body_kind": "ARTICLE_BODY"}},
        },
    )
    assert public_statement_attribution(item, p1, "Virat Kohli") == "REPORTED_QUOTATION"
    assert public_statement_attribution(item, p2, "Virat Kohli") == "REPORTED_QUOTATION_SURNAME_IN_CAPTURE"
    span = quotation_span(p1, "Virat Kohli", body.find(p1))
    assert span is not None and "achieved what I wanted" in span["text"]


def test_jsonld_article_body_rescues_link_dense_body_fallback():
    import json
    from backend.infrastructure.acquisition.adapters.web.page_extraction import extract_readable_page

    article_body = (
        "Owners of Samsung's Galaxy S24 Ultra have reported battery-related problems after a recent security update. "
        "Complaints posted on forums say the update led to significant battery drain and overheating during charging. "
        "Users described handsets dropping from 85 percent to 5 percent within two hours of screen time."
    )
    sidebar_links = "".join(
        f'<p><a href="https://publisher.example/story-{i}">Related technology story headline number {i} with long link text</a></p>'
        for i in range(20)
    )
    ld = {
        "@context": "https://schema.org",
        "@type": "NewsArticle",
        "headline": "Samsung Galaxy S24 Ultra users report battery drain complaints",
        "datePublished": "2026-07-30T16:11:38+05:30",
        "articleBody": article_body,
    }
    html = (
        f'<html><head><script type="application/ld+json">{json.dumps(ld)}</script></head>'
        f'<body><div class="story-shell"><h1>Samsung Galaxy S24 Ultra users report battery drain complaints</h1>'
        f'<p>{article_body}</p></div><div class="sidebar">{sidebar_links}</div></body></html>'
    )
    res = extract_readable_page(BeautifulSoup(html, "html.parser"))
    assert res["selection_method"] == "PUBLISHER_JSONLD_ARTICLE_BODY"
    assert res["body_quality"]["body_kind"] == "ARTICLE_BODY"
    assert "significant battery drain" in res["text"]


def test_bing_news_rss_strips_quotes_and_unwraps_publisher_urls(monkeypatch):
    from backend.services.agent_reach_scraper import AgentReachScraper

    captured_urls = []

    def fake_read_feed(self, url):
        captured_urls.append(url)
        if "bing.com/news/search" in url and "%22" not in url and "+OR+" not in url:
            return {
                "entries": [
                    {
                        "title": "Samsung Galaxy users complain of battery drain and overheating",
                        "link": "http://www.bing.com/news/apiclick.aspx?ref=FexRss&url=https%3a%2f%2fmashable.com%2ftech%2fsamsung-galaxy-s24-battery-overheating&mkt=en-in",
                        "published": "Wed, 30 Jul 2026 10:00:00 GMT",
                        "summary": "<p>Galaxy S24 owners reported overheating and rapid battery drain.</p>",
                    }
                ]
            }
        return {"entries": []}

    monkeypatch.setattr(AgentReachScraper, "_read_feed", fake_read_feed)
    scraper = AgentReachScraper()
    rows = scraper.search_web('"Samsung Galaxy S24" complaints OR defect', limit=4)
    assert len(rows) == 1
    assert rows[0]["url"] == "https://mashable.com/tech/samsung-galaxy-s24-battery-overheating"
    assert any("bing.com/news/search" in u and "%22" not in u for u in captured_urls)


def test_personal_watch_surfaces_cited_deepfake_and_statement_passages():
    from backend.services.report_builder import ReportBuilder
    from backend.services.research.evidence_workbench import select_source_passages

    deepfake_p = (
        "A viral video circulating on social media falsely shows cricketer Virat Kohli promoting "
        "an online betting application; fact-checkers confirmed the clip is an AI-generated deepfake scam."
    )
    item = EvidenceItem(
        id="pw-df-1",
        canonical_url="https://www.news18.com/tech/beware-viral-video-featuring-virat-kohli-is-a-deepfake-8786881.html",
        title="Beware! Viral video featuring Virat Kohli in betting app ad is a deepfake",
        content=deepfake_p,
        content_depth="FULL_ARTICLE",
        source_role="SECONDARY",
        source_tier="TIER_1",
        published_at="2026-11-10T12:00:00Z",
        metadata={
            "read_success": True,
            "layer2_eligible": True,
            "page_metadata": {"body_kind": "ARTICLE_BODY", "body_quality": {"body_kind": "ARTICLE_BODY"}},
        },
    )
    selected, acct = select_source_passages(
        item, [(3.0, deepfake_p)], deepfake_p, "personal", target="Virat Kohli"
    )
    item.metadata["evidence_passages"] = selected
    item.metadata["evidence_passage_accounting"] = acct

    entity_report = ReportBuilder.from_personal_result(
        query="Virat Kohli",
        personal_data={"target": "Virat Kohli", "evidence": [item.to_dict()]},
    )
    ans = entity_report.processing_notes.get("task_answer") or {}
    assert ans.get("task_passages", 0) >= 1
    assert len(ans.get("observations") or []) >= 1

    statement_only_report = ReportBuilder.from_personal_result(
        query="Virat Kohli public statements",
        personal_data={"target": "Virat Kohli", "evidence": [item.to_dict()]},
    )
    ans_stmt = statement_only_report.processing_notes.get("task_answer") or {}
    assert ans_stmt.get("task_passages", 0) == 0



