"""Multiple publisher layouts, with no external fetches."""

import pytest
from bs4 import BeautifulSoup

from backend.infrastructure.acquisition.adapters.web.page_extraction import (
    extract_observed_page_details,
    extract_readable_page,
)
from backend.services.agent_reach.channels import (
    CandidateSource,
    FetchedDocument,
    RetrievalRequest,
)
from backend.services.agent_reach.native.adapters.web import WebAdapter
from backend.services.research.source_diversity import (
    SOURCE_FAMILIES,
    diversify_search_plan,
)

PROSE = (
    "The company signed an agreement on Monday, but its board has not approved the acquisition. "
    "The parties expect a regulatory review before the transaction can proceed."
)
BODY = f"<p>{PROSE}</p>" * 3 + '<a href="/filing">Filing</a><p hidden>unpublished</p>'
OUTER = '<h1>Company update</h1><div>RELATED STORIES</div><a href="/promoted">Promo</a>'


@pytest.mark.parametrize(
    "attrs",
    [
        'data-testid="article-body"',
        'data-testid="story-body"',
        'data-module="ArticleBody"',
        'data-qa="article-body"',
        'data-type="article-body"',
        'class="article__body"',
        'class="caas-body"',
        'id="story-body"',
        'class="story__body"',
        'data-article-body="1"',
    ],
)
def test_publisher_scope(attrs):
    soup = BeautifulSoup(OUTER + f"<div {attrs}>{BODY}</div>", "lxml")
    page = extract_readable_page(soup)
    assert page["extraction_method"] == "SCRAPLING_PUBLISHER_TEXT"
    assert page["body_quality"]["body_kind"] == "ARTICLE_BODY"
    assert page["text"].count(PROSE) == 3
    assert (
        "RELATED STORIES" in page["raw_text"] and "RELATED STORIES" not in page["text"]
    )
    assert "unpublished" not in page["text"]
    meta = extract_observed_page_details(soup, "https://press.example/post")
    assert [a["url"] for a in meta["observed_links"]] == [
        "https://press.example/filing"
    ]


def test_generated_class_and_declared_article():
    doc = (
        '<meta property="og:type" content="article">'
        + OUTER
        + f'<div class="unknown_345">{BODY}</div>'
    )
    page = extract_readable_page(BeautifulSoup(doc, "lxml"))
    assert page["extraction_method"] == "SCRAPLING_PUBLISHER_TEXT"


@pytest.mark.parametrize(
    "body",
    [
        f'<div class="caas-body">{BODY}</div>' * 2,
        f'<aside><div class="caas-body">{BODY}</div></aside>',
        f'<div hidden><div class="caas-body">{BODY}</div></div>',
        '<div class="caas-body"><p>Tiny teaser</p></div>',
        f'<div class="caas-body"><a href="/x">{BODY}</a></div>',
        f'<div class="caas-body"><form>{BODY}</form></div>',
    ],
)
def test_ambiguous_or_hidden_is_not_promoted(body):
    page = extract_readable_page(BeautifulSoup(OUTER + body, "lxml"))
    assert page["extraction_method"] != "SCRAPLING_PUBLISHER_TEXT"
    assert page["body_quality"]["body_kind"] != "ARTICLE_BODY"


def test_shared_web_adapter_reads_past_old_cutoff():
    html = (
        "<title>News</title><article><nav>Ignore menu</nav>"
        + f"<p>{PROSE}</p>" * 130
        + "</article>"
    )
    doc = FetchedDocument(url="https://press.example/article", raw_content=html)
    (fragment,) = WebAdapter().normalize(doc, CandidateSource(), RetrievalRequest())
    assert len(fragment.content) == 20000
    assert (
        fragment.raw_metadata["adapter_truncated"]
        and fragment.content_depth == "PARTIAL_CONTENT"
    )
    assert "Ignore menu" not in fragment.content


@pytest.mark.parametrize(
    ("target", "family"),
    [
        ("India software", "india_technology"),
        ("cricket match", "cricket_reporting"),
        ("clinical medicine", "public_health"),
        ("solar battery", "energy_reporting"),
        ("semiconductor shortages", "chip_reporting"),
        ("viral claim", "fact_checks"),
        ("data breach", "incident_alerts"),
        ("Mumbai business news", "india_reporting"),
    ],
)
def test_targeted_domains_only(target, family):
    rows = [{"channel": "web", "query_text": f"{target} news {i}"} for i in range(12)]
    result = diversify_search_plan(rows, target, "trending", 10)
    assert len(result) <= 10
    assert any(row.get("source_family") == family for row in result)
    hosts = [host for group in SOURCE_FAMILIES.values() for host in group]
    assert len(set(hosts)) == len(hosts) == 96
