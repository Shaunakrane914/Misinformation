"""Aegis Protocol — Global & Regional Newswire Platform Adapter.

High-throughput specialized adapter for tier-1 news organizations:
- Reuters & Reuters Wire
- Associated Press (AP)
- BBC News (World, Business, Technology)
- CNN (Top, World, Technology)
- Bloomberg
- The Guardian (World, Business, Technology)
- New York Times (World, Business, Technology)
- Washington Post
- Wall Street Journal (World, Business)
- CNBC (Business, World)
- Financial Times
- Al Jazeera
- France 24
- Deutsche Welle (DW)
- Euronews
- The Independent
- The Telegraph
- Press Information Bureau (PIB India)
- The Hindu (National, Business)
- Indian Express
- NDTV (Top, Profit)
- Times of India & Indiatimes (Top, India, Tech)
- Hindustan Times
- India Today
- Zee News & News18
- Livemint & Business Standard
- The Print & The Wire & Scroll
- ANI News
- Moneycontrol & Economic Times
"""

import logging
import re
import urllib.parse
from typing import Any, Dict, List, Optional

from backend.infrastructure.acquisition.adapters.expansion_safety import GuardedExpansionAdapter as PlatformAdapter
from backend.infrastructure.acquisition.adapters.news.feed_discovery import UniversalFeedDiscovery
from backend.infrastructure.acquisition.adapters.expansion_safety import safe_fetch as fetch_public_http
from backend.services.agent_reach.channels import (
    CandidateSource,
    ContentDepth,
    EvidenceFragment,
    FetchedDocument,
    RetrievalMode,
    RetrievalRequest,
)
from backend.services.url_validator import validate_url_safe

logger = logging.getLogger(__name__)


class NewswireAdapter(PlatformAdapter):
    """Acquires and normalizes newswire dispatches, live broadcasts, and official press releases."""

    NEWSWIRE_DOMAINS = {
        "reuters.com": "reuters",
        "reutersagency.com": "reuters",
        "apnews.com": "associated_press",
        "bbc.com": "bbc",
        "bbc.co.uk": "bbc",
        "bbci.co.uk": "bbc",
        "cnn.com": "cnn",
        "bloomberg.com": "bloomberg",
        "theguardian.com": "the_guardian",
        "nytimes.com": "nytimes",
        "washingtonpost.com": "washington_post",
        "wsj.com": "wall_street_journal",
        "dj.com": "wall_street_journal",
        "ft.com": "financial_times",
        "cnbc.com": "cnbc",
        "aljazeera.com": "al_jazeera",
        "nbcnews.com": "nbc_news",
        "cbsnews.com": "cbs_news",
        "abcnews.go.com": "abc_news",
        "sky.com": "sky_news",
        "france24.com": "france24",
        "dw.com": "deutsche_welle",
        "euronews.com": "euronews",
        "independent.co.uk": "independent",
        "telegraph.co.uk": "telegraph",
        "thehindu.com": "the_hindu",
        "indianexpress.com": "indian_express",
        "ndtv.com": "ndtv",
        "timesofindia.indiatimes.com": "times_of_india",
        "indiatimes.com": "indiatimes",
        "hindustantimes.com": "hindustan_times",
        "indiatoday.in": "india_today",
        "zeenews.india.com": "zee_news",
        "news18.com": "news18",
        "livemint.com": "livemint",
        "business-standard.com": "business_standard",
        "moneycontrol.com": "moneycontrol",
        "economictimes.indiatimes.com": "economic_times",
        "theprint.in": "the_print",
        "thewire.in": "the_wire",
        "scroll.in": "scroll_in",
        "deccanherald.com": "deccan_herald",
        "aninews.in": "ani",
        "pib.gov.in": "pib_india",
        "ddnews.gov.in": "dd_news",
        "google.com": "google_news",
        "news.google.com": "google_news",
        "bing.com": "bing_news",
    }

    OFFICIAL_FEEDS = {
        # Direct publisher feeds observed in the IDE-checkout repair. The old
        # Reuters endpoint is gone and the PIB endpoint returns an HTML index.
        # Keep the original three-feed bound and existing reader/access policy.
        "bbc_world": "https://feeds.bbci.co.uk/news/world/rss.xml",
        "bbc_business": "https://feeds.bbci.co.uk/news/business/rss.xml",
        "bbc_technology": "https://feeds.bbci.co.uk/news/technology/rss.xml",
    }
    FEED_SECTIONS = {
        'bbc_world': 'world',
        'bbc_business': 'business',
        'bbc_technology': 'technology',
    }
    CATEGORY_QUERIES = {
        'world': {'world', 'world news', 'international news'},
        'business': {'business', 'business news', 'finance', 'finance news'},
        'technology': {'technology', 'technology news', 'tech', 'tech news'},
    }
    MAX_FEEDS_PER_DISCOVER = 3

    @property
    def platform(self) -> str:
        return "news"

    @property
    def backend_id(self) -> str:
        return "newswire_wire_engine"

    def can_handle(self, candidate: CandidateSource) -> bool:
        url = (candidate.canonical_url or candidate.url).lower()
        if candidate.platform.lower() in ("news", "newswire", "pib", "reuters", "ap", "bbc", "cnn", "ndtv"):
            return True
        return any(d in url for d in self.NEWSWIRE_DOMAINS)

    def discover(self, query: str, limit: int = 5) -> List[CandidateSource]:
        """Discover live newswire stories matching the query via official feeds."""
        candidates: List[CandidateSource] = []
        seen = set()
        clean_q = ' '.join(re.findall(r'\w+', query.casefold()))
        if not clean_q or limit <= 0:
            return candidates
        section = next((name for name, labels in self.CATEGORY_QUERIES.items() if clean_q in labels), None)
        category_words = {word for labels in self.CATEGORY_QUERIES.values() for label in labels for word in label.split()}
        tokens = {word for word in clean_q.split() if len(word) > 2}
        meaningful = tokens - category_words - {'latest', 'updates', 'update', 'the', 'and', 'for', 'about'}
        feeds = sorted(self.OFFICIAL_FEEDS.items(),
                       key=lambda row: self.FEED_SECTIONS.get(row[0]) != section if section else False)

        total_feed_entries = 0
        for wire_name, feed_url in feeds[:self.MAX_FEEDS_PER_DISCOVER]:
            if len(candidates) >= limit:
                break
            try:
                resp = fetch_public_http(feed_url, timeout=3.5)
                if resp.status_code == 200:
                    frags = UniversalFeedDiscovery.parse_feed_content(
                        resp.body.decode("utf-8", errors="replace"),
                        feed_url,
                        limit=20,
                    )
                    total_feed_entries += len(frags)
                    for f in frags:
                        identity = (f.url or '').split('#', 1)[0]
                        if not identity or identity in seen:
                            continue
                        text_to_match = set(re.findall(r'\w+', f"{f.title} {f.snippet}".casefold()))
                        topic_section = section and self.FEED_SECTIONS.get(wire_name) == section
                        # A technology section contains AI/device reports that
                        # need not repeat 'technology' in each headline. This
                        # permits reading leads only, never evidence acceptance.
                        # Names/other terms cannot pass on the section word alone.
                        token_match = (bool(meaningful) and meaningful <= text_to_match if not section
                                       else bool(tokens & text_to_match))
                        if topic_section or token_match:
                            seen.add(identity)
                            candidates.append(
                                CandidateSource(
                                    url=f.url,
                                    platform="news",
                                    title=f.title,
                                    snippet=f.snippet,
                                    search_engine=f"{wire_name}_wire",
                                    metadata={
                                        "wire": wire_name,
                                        "feed_url": feed_url,
                                        "publisher_section": self.FEED_SECTIONS.get(wire_name),
                                        "discovery_match_basis": 'PUBLISHER_TOPIC_SECTION' if topic_section else 'TITLE_OR_SNIPPET_TOKENS',
                                        "discovery_only": True,
                                        "linked_article_retrieved": False,
                                        "publication_time_basis": "PUBLISHER_FEED_DECLARATION",
                                        "published": f.published,
                                        "author": f.author,
                                        "full_content": f.content,
                                    },
                                )
                            )
                            if len(candidates) >= limit:
                                break
            except Exception as exc:
                logger.debug(f"[NewswireAdapter] Discovery error for {wire_name}: {type(exc).__name__}")

        # Direct static feeds preserve the 3-feed BBC bound; only fall back to
        # paced host-validated wire RSS search when all direct feeds returned 0
        # entries or AEGIS_WIRE_RSS_SEARCH_FALLBACK is explicitly enabled.
        import os
        wire_search_enabled = os.getenv("AEGIS_WIRE_RSS_SEARCH_FALLBACK", "").strip().lower() in {"1", "true", "yes"}
        if len(candidates) < limit and meaningful and not section and (total_feed_entries == 0 or wire_search_enabled):
            candidates.extend(self._discover_wire_rss_search(query, meaningful, seen, limit=limit - len(candidates)))

        return candidates

    def _discover_wire_rss_search(self, query: str, meaningful: set[str], seen: set[str], limit: int = 3) -> List[CandidateSource]:
        import feedparser
        site_filter = "(site:reuters.com OR site:apnews.com OR site:bbc.com OR site:thehindu.com OR site:indianexpress.com)"
        url = (
            "https://news.google.com/rss/search?q="
            + urllib.parse.quote_plus(f"{site_filter} {query.strip()}")
            + "&hl=en-US&gl=US&ceid=US:en"
        )
        results: List[CandidateSource] = []
        allowed_hosts = {d for d in self.NEWSWIRE_DOMAINS if d not in {"google.com", "news.google.com", "bing.com"}}
        try:
            resp = fetch_public_http(url, timeout=4.0, max_bytes=500_000)
            if resp.status_code != 200:
                return []
            feed = feedparser.parse(resp.body)
            for entry in feed.get("entries", []):
                src = entry.get("source") or {}
                src_href = str(src.get("href") or "") if isinstance(src, dict) else ""
                src_host = (urllib.parse.urlsplit(src_href).hostname or "").lower().rstrip(".")
                if not src_host or not any(src_host == d or src_host.endswith("." + d) for d in allowed_hosts):
                    continue
                link = str(entry.get("link") or "").strip()
                title = str(entry.get("title") or "").strip()
                if not link or not title or link in seen:
                    continue
                words = set(re.findall(r"\w+", title.casefold()))
                if not (meaningful <= words):
                    continue
                seen.add(link)
                pub_name = str(src.get("title") or src_host) if isinstance(src, dict) else src_host
                results.append(
                    CandidateSource(
                        url=link,
                        platform="news",
                        title=title,
                        snippet=title,
                        search_engine="wire_rss_index",
                        metadata={
                            "wire": pub_name,
                            "publisher_source_url": src_href,
                            "discovery_match_basis": "HOST_VALIDATED_WIRE_RSS",
                            "discovery_only": True,
                            "linked_article_retrieved": False,
                            "publication_time_basis": "INDEXED_WIRE_RSS_DECLARATION",
                            "published": str(entry.get("published") or ""),
                            "author": pub_name,
                        },
                    )
                )
                if len(results) >= limit:
                    break
        except Exception as exc:
            logger.debug("[NewswireAdapter] Wire RSS index fallback error: %s", type(exc).__name__)
        return results

    def acquire(self, candidate: CandidateSource, request: RetrievalRequest) -> FetchedDocument:
        target_url = candidate.canonical_url or candidate.url
        is_safe, reason = validate_url_safe(target_url)
        if not is_safe:
            return FetchedDocument(
                url=target_url,
                status="BLOCKED",
                backend_id=self.backend_id,
                retrieval_mode=RetrievalMode.WEB_READER.value,
                failure_reason=f"SSRF policy blocked URL: {reason}",
            )

        # Feed text is discovery context. Acquire the actual linked document.
        try:
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 AegisAgentReach/3.0",
                "Accept": "text/html,application/xhtml+xml,application/xml,application/rss+xml;q=0.9,*/*;q=0.8",
            }
            resp = fetch_public_http(target_url, headers=headers, timeout=5.0, max_bytes=1_000_000)
            body_str = resp.body.decode("utf-8", errors="replace")
            return FetchedDocument(
                url=target_url,
                status="SUCCESS" if resp.status_code == 200 else "FAILED",
                backend_id=self.backend_id,
                retrieval_mode=RetrievalMode.WEB_READER.value,
                raw_content=body_str,
                latency_ms=resp.latency_ms,
            )
        except Exception as exc:
            return FetchedDocument(
                url=target_url,
                status="FAILED",
                backend_id=self.backend_id,
                retrieval_mode=RetrievalMode.WEB_READER.value,
                failure_reason=type(exc).__name__,
            )

    def normalize(
        self,
        document: FetchedDocument,
        candidate: CandidateSource,
        request: RetrievalRequest,
    ) -> List[EvidenceFragment]:
        if document.status != "SUCCESS":
            return []

        raw = document.raw_content
        # Extract title and body text
        title = candidate.title or "Newswire Dispatch"
        title_match = re.search(r'<title[^>]*>(.*?)</title>', raw, re.IGNORECASE)
        if title_match and title == "Newswire Dispatch":
            title = re.sub(r'\s+', ' ', title_match.group(1)).strip()

        # Clean HTML tags
        clean_text = re.sub(r'<[^>]+>', ' ', raw)
        clean_text = re.sub(r'\s+', ' ', clean_text).strip()[:4000]
        snippet = candidate.snippet or clean_text[:250]

        wire_name = candidate.metadata.get("wire") or "newswire"
        is_official = any(k in document.url for k in ("pib", "reuters", "apnews", "bbc"))

        return [
            EvidenceFragment(
                platform="news",
                title=title,
                content=clean_text,
                url=document.url,
                author=candidate.metadata.get("author") or wire_name.upper(),
                published=candidate.metadata.get("published", ""),
                snippet=snippet,
                score=88.0 if is_official else 80.0,
                content_depth=ContentDepth.FULL_ARTICLE.value if len(clean_text) > 800 else ContentDepth.PARTIAL_CONTENT.value,
                retrieval_mode=document.retrieval_mode or RetrievalMode.WEB_READER.value,
                native_backend_id=self.backend_id,
                channel_name="news",
                raw_metadata={
                    "wire": wire_name,
                    "is_official_wire": is_official,
                },
            )
        ]
