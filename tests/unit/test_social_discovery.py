"""Offline end-to-end social discovery tests against the real scheduler and reader."""

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import pytest

from backend.infrastructure.acquisition.network.http import (
    BoundedHTTPResponse,
    ProviderHTTPError,
)
from backend.services.agent_reach.channels import (
    EvidenceFragment,
    QueryExecutionRecord,
    RetrievalResult,
)
from backend.services.research import social_discovery as social
from backend.services.research.harvesting import HarvestingEngine
from backend.services.research.research_models import ResearchRequest
from backend.services.research.social_signals import collect_social_signals

ARTICLE = "https://press.example/news/solar-acme-contract"
TARGET = "Acme Solar"
NOW = datetime.now(UTC) - timedelta(minutes=10)


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    for key in [
        *social.AUTH.values(),
        "REDDIT_APPROVED_ACCESS",
        "AEGIS_SOCIAL_APIS",
        "AEGIS_LOCAL_ZERO_AUTH_SOCIAL",
        "AEGIS_SOURCE_REVIEWS_FILE",
        "AEGIS_SOURCE_ALLOWED_FAMILIES",
    ]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("AEGIS_SOCIAL_DISCOVERY", "true")


@pytest.fixture
def api(monkeypatch):
    for key in social.AUTH.values():
        monkeypatch.setenv(key, "fake-secret")
    monkeypatch.setenv("REDDIT_APPROVED_ACCESS", "true")
    monkeypatch.setenv("REDDIT_USER_AGENT", "test:acme:v1")
    monkeypatch.setenv("INSTAGRAM_USER_ID", "12345")
    monkeypatch.setenv("AEGIS_SOCIAL_APIS", "true")
    calls = []

    def fetch(url, **kw):
        calls.append(url)
        assert kw["max_attempts"] == 1 and kw["max_redirects"] == 0
        assert "fake-secret" not in url and any(
            "fake-secret" in v for v in kw["headers"].values()
        )
        payload = {
            "youtube.googleapis.com": {
                "items": [
                    {
                        "id": {"videoId": "AbCd1234_XY"},
                        "snippet": {
                            "title": "Acme Solar press conference",
                            "description": ARTICLE,
                            "publishedAt": NOW.isoformat(),
                        },
                    }
                ]
            },
            "api.x.com": {
                "data": [
                    {
                        "id": "9876",
                        "text": "Acme Solar has signed a deal",
                        "created_at": NOW.isoformat(),
                        "entities": {"urls": [{"expanded_url": ARTICLE}]},
                    }
                ]
            },
            "graph.facebook.com": {
                "data": [
                    {
                        "permalink": "https://www.instagram.com/p/xyz/",
                        "caption": "Acme Solar update " + ARTICLE,
                        "timestamp": NOW.isoformat(),
                    }
                ]
            },
            "oauth.reddit.com": {
                "data": {
                    "children": [
                        {
                            "data": {
                                "title": "Acme Solar agreement",
                                "permalink": "/r/energy/comments/123abc/new_agreement/",
                                "url_overridden_by_dest": ARTICLE,
                                "created_utc": NOW.timestamp(),
                            }
                        }
                    ]
                }
            },
        }[urlsplit(url).hostname]
        return BoundedHTTPResponse(
            json.dumps(payload).encode(), url, 200, "application/json", {}, 1, 1
        )

    monkeypatch.setattr(social, "fetch_public_http", fetch)
    return calls


class Service:
    def __init__(self):
        self.reads = []

    def retrieve_many(self, channel_queries, **kwargs):
        records, fragments = [], []
        for channel, queries in channel_queries.items():
            for row in queries:
                records.append(
                    QueryExecutionRecord(
                        query_id=row["query_id"],
                        channel=channel,
                        query_text=row["query_text"],
                        status="SUCCESS",
                    )
                )
                if row.get("query_class") != "social_preview":
                    continue
                for url, title, stamp in [
                    ("https://instagram.com/reel/test/", "Acme Solar news", NOW),
                    (
                        "https://instagram.com/p/unknown/",
                        "Acme Solar undated preview",
                        None,
                    ),
                    (
                        "https://youtube.com/watch?v=abcde123456",
                        "Acme Solar video",
                        NOW,
                    ),
                    ("https://x.com/person/status/12345", "Acme Solar statement", NOW),
                    (
                        "https://x.com/person/status/54321",
                        "Acme Solar old",
                        NOW - timedelta(days=7),
                    ),
                    (
                        "https://reddit.com/r/energy/comments/43/a/",
                        "Acme Solar unavailable",
                        NOW,
                    ),
                    ("https://instagram.com/p/456/", "Other company", NOW),
                    (
                        "https://instagram.com.evil.example/p/123/",
                        "Acme Solar fake",
                        NOW,
                    ),
                ]:
                    fragments.append(
                        EvidenceFragment(
                            platform="web",
                            title=title,
                            url=url,
                            channel_name="web",
                            published=stamp.isoformat() if stamp else "",
                            query_id=row["query_id"],
                        )
                    )
        return RetrievalResult(
            query=TARGET, domain="trending", fragments=fragments, query_records=records
        )

    def read(self, url, max_chars=12000):
        self.reads.append(url)
        return {
            "status": "success",
            "markdown": "Acme Solar disclosed an agreement to develop a new power station. "
            * 20,
            "page_metadata": {
                "title": "Acme Solar announcement",
                "content_scope": "article",
                "body_quality": {"body_kind": "ARTICLE_BODY"},
            },
        }


def harvest(controller="legacy", **params):
    service = Service()
    request = ResearchRequest(target=TARGET, domain="trending", extra_params=params)
    result = HarvestingEngine(service).run(
        TARGET, domain="trending", request=request, controller=controller
    )
    return service, result


@pytest.mark.parametrize("controller", ["legacy", "interleaved_v1", "pipelined_v1"])
def test_four_apis_one_article(controller, api):
    service, result = harvest(controller)
    assert len(api) == 4
    assert result.metrics["recent_social_leads"] == 4
    assert len(result.captures[0].metadata["social_parent_ids"]) == 4
    assert result.retrieval_trace["social_discovery"] == dict.fromkeys(
        social.HOSTS, "SUCCESS"
    )
    assert {r["channel"] for r in collect_social_signals(result)} == set(social.HOSTS)
    assert service.reads == [ARTICLE]
    assert (
        result.metrics["social_article_candidates"]
        == result.metrics["social_article_bodies"]
        == 1
    )
    assert result.metrics["queries_generated"] == len(result.query_records) <= 12
    assert result.metrics["search_query_reservations"] <= 12
    assert len(result.captures) == 1 and not result.captures[0].published_at
    assert "fake-secret" not in repr(result)
    assert all(
        not item.metadata["harvest_acquisition_eligible"]
        for item in result.candidates
        if item.channel in social.HOSTS
    )


def test_public_index_is_separate_no_keys():
    service, result = harvest()
    assert {s["channel"] for s in collect_social_signals(result)} == {
        "youtube",
        "twitter",
        "instagram",
    }
    assert all(
        not s["metadata"]["virality_measured"] for s in collect_social_signals(result)
    )
    assert not service.reads and not result.captures
    assert len(collect_social_signals(result)) == 4
    assert result.metrics["recent_social_leads"] == 3
    undated = collect_social_signals(result)[-1]
    assert not undated["published_at"] and not undated["metadata"]["alert_eligible"]
    assert result.retrieval_trace["social_discovery"]["reddit"] == "PERMISSION_REQUIRED"
    assert result.metrics["queries_generated"] <= 12


@pytest.mark.parametrize(
    "params", [{"publisher_articles_only": True}, {"allowed_channels": ["web", "news"]}]
)
def test_scoped_requests_skip_social(api, params):
    _, result = harvest(**params)
    assert not api and not collect_social_signals(result)


def test_reddit_approval_required(api, monkeypatch):
    monkeypatch.delenv("REDDIT_APPROVED_ACCESS")
    _, result = harvest()
    assert len(api) == 3 and not any("reddit" in url for url in api)
    assert result.retrieval_trace["social_discovery"]["reddit"] == "PERMISSION_REQUIRED"


def test_failures_are_isolated(api, monkeypatch):
    original = social.fetch_public_http

    def fetch(url, **kw):
        if "api.x.com" in url:
            raise ProviderHTTPError("fake-secret", endpoint=url, status_code=429)
        if "facebook" in url:
            raise TimeoutError("fake-secret")
        return original(url, **kw)

    monkeypatch.setattr(social, "fetch_public_http", fetch)
    service, result = harvest()
    assert result.retrieval_trace["social_discovery"] == {
        "youtube": "SUCCESS",
        "twitter": "RATE_LIMITED",
        "reddit": "SUCCESS",
        "instagram": "TIMEOUT",
    }
    assert service.reads == [ARTICLE] and "fake-secret" not in repr(result)


def test_observed_link_filter():
    assert list(
        social._article_links(
            [
                "https://127.0.0.1/private",
                "https://localhost/admin",
                "https://user@news.com/story",
                "https://news.com:8080/story",
                "https://x.com/user/status/66",
                "https://news.com/a?api_key=secret",
                "https://t.co/abc",
                "javascript:alert(1)",
                ARTICLE,
            ]
        )
    ) == [ARTICLE]


def test_alert_time():
    assert not social.in_window("", NOW, 24)
    assert not social.in_window((NOW + timedelta(days=1)).isoformat(), NOW, 24)
    assert social.in_window(NOW.isoformat(), NOW, 24)


def test_server_scope_and_disable(api, monkeypatch):
    monkeypatch.setenv("AEGIS_SOURCE_ALLOWED_FAMILIES", "youtube")
    service, result = harvest()
    assert len(api) == 1 and not service.reads
    assert list(result.metrics["social_previews"]) == ["youtube"]
    monkeypatch.setenv("AEGIS_SOCIAL_DISCOVERY", "false")
    assert social.plan(TARGET, "trending", {}, 4) == ([], [], {})


def test_ticker_matching():
    assert social._matches("TATAMOTORS.NS", "Tata Motors signs a new contract")
    assert not social._matches("TATAMOTORS.NS", "Tata Steel updates its guidance")


def test_explicit_post_never_runs_apis(api):
    request = ResearchRequest(target=TARGET, domain="trending")
    HarvestingEngine(Service()).run(
        TARGET, domain="trending", request=request, source_url=ARTICLE
    )
    assert not api
