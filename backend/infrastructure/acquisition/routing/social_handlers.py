"""
Aegis Protocol — Phase 6.8: Reddit and X Social Acquisition Handlers
====================================================================
Integrates:
1. Direct permalink / explicit entity fetching (status permalink, subreddit, handle)
2. Phase 6.8 Entity-to-Social-Source Resolution (Wikidata X handles & Sector/Regional Subreddits)
3. Zero-auth public mirrors (FxTwitter, Subreddit RSS with sunset governance)
4. Scoped search discovery for concrete tweet status IDs
5. Honest, strictly validated search index fallback (strictly rejects non-platform URLs)
"""

from __future__ import annotations

import html
import logging
import math
import os
import re
import urllib.parse
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Dict, List, Optional, TYPE_CHECKING

from backend.services.agent_reach.channels import EvidenceFragment, RetrievalMode
from backend.services.agent_reach.native.source_discovery import (
    TWITTER_RESERVED_PATHS,
    SourceDiscoveryResult,
    discover_sources_from_search,
    extract_reddit_source,
    extract_x_source,
    generate_discovery_queries,
)
from backend.infrastructure.acquisition.resolution import entity_social_resolver
from backend.infrastructure.acquisition.network.budget import remaining_timeout
from backend.infrastructure.acquisition.network.http import ProviderHTTPError

if TYPE_CHECKING:
    from backend.infrastructure.acquisition.routing.router import NativeRouter

logger = logging.getLogger(__name__)

_SOCIAL_INDEX_SPECS: Dict[str, Dict[str, Any]] = {
    "reddit": {
        "site_expr": "site:reddit.com",
        "allowed_hosts": ("reddit.com", "old.reddit.com", "redd.it"),
        "source_role": "COMMUNITY",
        "default_name": "Reddit",
    },
    "twitter": {
        "site_expr": "(site:x.com OR site:twitter.com)",
        "allowed_hosts": ("x.com", "twitter.com", "mobile.twitter.com"),
        "source_role": "COMMUNITY",
        "default_name": "X",
    },
    "youtube": {
        "site_expr": "site:youtube.com",
        "allowed_hosts": ("youtube.com", "youtu.be", "m.youtube.com"),
        "source_role": "COMMENTARY",
        "default_name": "YouTube",
    },
}


def is_local_zero_auth_social_enabled() -> bool:
    return os.getenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "false").strip().lower() in {"1", "true", "yes"}


def _parse_feed_ts(value: str) -> float:
    if not value:
        return 0.0
    try:
        dt = parsedate_to_datetime(value)
        return dt.timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0.0


_QUERY_STOPWORDS = frozenset({
    "the", "is", "are", "was", "were", "be", "been", "being", "in", "on", "at",
    "of", "to", "for", "and", "or", "an", "has", "have", "had", "that", "this",
    "with", "from", "by", "as", "it", "its", "not", "all", "will", "would",
    "can", "could", "should", "since", "into", "about", "over", "after", "before",
    "said", "says", "reported", "reportedly", "alleged", "allegedly",
})


def _prepare_social_query(raw_query: str) -> tuple[str, List[str]]:
    """Strip exchange ticker/planner boilerplate suffixes and extract content tokens."""
    cleaned = re.sub(r"\s*\([A-Z0-9._-]{1,18}\)\s*$", "", (raw_query or "").strip())
    cleaned = re.sub(r"\s+\b(?:investor|hardware|community)\s+discussion\b\s*$", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s+r/[A-Za-z0-9_]+\s*$", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    raw_tokens = [tok for tok in re.findall(r"[^\W_]+", cleaned.casefold()) if len(tok) >= 2]
    content_tokens = list(dict.fromkeys(tok for tok in raw_tokens if tok not in _QUERY_STOPWORDS))
    tokens = content_tokens or raw_tokens
    if len(tokens) > 8:
        search_terms = " ".join(tokens[:8])
    else:
        search_terms = cleaned
    return search_terms, tokens


def fetch_google_news_social_index(
    platform: str,
    query: str,
    limit: int = 8,
    query_id: str = "",
    query_class: str = "",
    query_text: str = "",
    rss_reader: Optional[Callable[..., Dict[str, Any]]] = None,
) -> List[EvidenceFragment]:
    """Fetch dated social/video feed leads from Google News RSS with strict host validation."""
    spec = _SOCIAL_INDEX_SPECS.get(platform.lower().strip())
    clean_query, query_tokens = _prepare_social_query(query)
    if not spec or not clean_query or rss_reader is None:
        return []
    encoded = urllib.parse.quote_plus(f"{spec['site_expr']} {clean_query}")
    url = f"https://news.google.com/rss/search?q={encoded}&hl=en-IN&gl=IN&ceid=IN:en"
    result = rss_reader(url, limit=max(limit * 8, 50))
    items = result.get("items") or []
    transport = result.get("transport") or {}

    allowed_hosts = spec["allowed_hosts"]
    min_matches = len(query_tokens) if len(query_tokens) <= 4 else max(3, math.ceil(len(query_tokens) * 0.5))
    seen_titles = set()
    fragments: List[EvidenceFragment] = []
    for entry in items:
        source_url = str(entry.get("publisher_source_url") or entry.get("source_url") or "").strip()
        try:
            parsed = urllib.parse.urlsplit(source_url)
            host = (parsed.hostname or "").lower().rstrip(".")
        except ValueError:
            continue
        if parsed.scheme not in {"http", "https"} or not host:
            continue
        if not any(host == d or host.endswith(f".{d}") for d in allowed_hosts):
            continue
        title = html.unescape(str(entry.get("title") or "")).encode("utf-8", "replace").decode("utf-8").strip()
        link = str(entry.get("link") or "").strip()
        if not title or not link:
            continue
        raw_summary = re.sub(r"<[^>]+>", " ", html.unescape(str(entry.get("summary") or "")))
        snippet = re.sub(r"\s+", " ", raw_summary).encode("utf-8", "replace").decode("utf-8").strip()[:280] or title
        hay = f"{title} {snippet}".casefold()
        if query_tokens and sum(1 for tok in query_tokens if tok in hay) < min_matches:
            continue
        norm_title = re.sub(r"[^a-z0-9]", "", title.lower()[:80])
        if norm_title in seen_titles:
            continue
        seen_titles.add(norm_title)
        published = str(entry.get("published") or "").strip()
        source_name = str(entry.get("publisher_name") or entry.get("source_title") or spec["default_name"]).strip()
        fragments.append(EvidenceFragment(
            platform=platform,
            title=title[:220],
            content=f"{title}\n\n{snippet}" if snippet != title else title,
            url=link,
            author=source_name,
            published=published,
            snippet=snippet,
            score=50.0,
            retrieval_method="google_news_rss_social_index",
            channel_name=platform,
            content_depth="FEED_ENTRY_SUMMARY",
            query_id=query_id,
            query_class=query_class,
            query_text=query_text or clean_query,
            retrieval_mode=RetrievalMode.RSS_FEED.value,
            native_backend_id="google-news-rss-social-index",
            is_authenticated=False,
            raw_metadata={
                "source_tier": "TIER_3_AGGREGATE",
                "source_role": spec["source_role"],
                "publisher_source_url": source_url,
                "indexed_platform_host": host,
                "is_social_index_lead": True,
                "is_direct_platform_url": False,
                "virality_measured": False,
                "honest_disclosure": "Indexed public feed lead via Google News RSS; full post/thread body was not acquired.",
                "transport": dict(transport),
            },
        ))
    fragments.sort(key=lambda f: _parse_feed_ts(f.published), reverse=True)
    return fragments[:limit] if limit else fragments


class SocialChannelHandlers:
    """Own platform-aware discovery -> resolution -> mirror -> strict search-index fallback policy."""

    def __init__(self, router: "NativeRouter") -> None:
        self.router = router

    def execute(
        self,
        platform: str,
        query: str,
        limit: int,
        query_id: str,
        query_class: str,
        query_text: str,
        telemetry: Dict[str, Any],
        **kwargs: Any,
    ) -> List[EvidenceFragment]:
        if platform == "reddit":
            return self._execute_reddit(query, limit, query_id, query_class, query_text, telemetry, kwargs)
        return self._execute_twitter(query, limit, query_id, query_class, query_text, telemetry, kwargs)

    def _execute_reddit(self, query: str, limit: int, query_id: str, query_class: str, query_text: str, telemetry: Dict[str, Any], context: Dict[str, Any]) -> List[EvidenceFragment]:
        fragments: List[EvidenceFragment] = []

        if str(context.get("operation", "search")).lower() == "comments":
            # A comment operation must never return the submission itself or
            # silently turn into unrelated subreddit/entity search.
            source = extract_reddit_source(query.strip(), query=query.strip())
            post_id = (source.parent_id if source and source.source_type == "comment" else
                       source.external_id if source and source.source_type == "post" else "")
            if not post_id and re.fullmatch(r"[a-z0-9]{1,12}", query.strip(), re.I):
                post_id = query.strip()
            if not post_id:
                telemetry.update(status="FAILED", error="reddit.comments requires an explicit thread URL or post ID")
                return []
            if not self.router.use_arctic_shift:
                telemetry.update(status="DEGRADED", error="Configured comment backend is disabled")
                return []
            fragments = self.router._fetch_arctic_shift_comments(post_id, limit, query_id, query_class, query_text)
            self._annotate(fragments, "direct_input", "bounded_comments", post_id)
            if fragments:
                self._mark_mirror_success(fragments, "reddit", "arctic_shift", telemetry)
            else:
                telemetry.update(status="DEGRADED", error="No inspectable comments returned by configured backend")
            return fragments[:limit] if limit else []

        # 1. Direct input parsing (explicit r/<subname> or reddit.com post URL)
        source = extract_reddit_source(query.strip(), query=query.strip())
        if source:
            fragments = self._fetch_direct_reddit(source, limit, query_id, query_class, query_text)
            if fragments:
                backend = fragments[0].native_backend_id if fragments else "reddit-rss"
                self._mark_mirror_success(fragments, "reddit", backend, telemetry)

        # 2. Explicit keyword pattern (e.g. "r/wallstreetbets" or "post 1x1ve6y")
        if not fragments:
            fragments = self._fetch_explicit_reddit_query(query, limit, query_id, query_class, query_text)
            if fragments:
                backend = fragments[0].native_backend_id if fragments else "reddit-rss"
                self._mark_mirror_success(fragments, "reddit", backend, telemetry)

        # 2b. Zero-auth local keyword mode: avoid dead sunset RSS (404/429), 500 Arctic Shift,
        # Wikidata lookups, and Bing fallback wasting the shared discovery HTTP budget.
        if not fragments and is_local_zero_auth_social_enabled():
            local_frags = self._local_social_index("reddit", query, limit, query_id, query_class, query_text, telemetry)
            if not local_frags:
                telemetry.setdefault("status", "DEGRADED")
                telemetry.setdefault("backend", "google-news-rss-social-index")
                telemetry.setdefault("fallback_reason", "ZERO_AUTH_LOCAL_SOCIAL_EMPTY")
            return local_frags

        # 3. Phase 6.8: Entity-to-Subreddit Community Resolution
        if not fragments:
            resolution = entity_social_resolver.resolve(query)
            dep_info = resolution.rss_deprecation_info
            telemetry.update(
                resolved_entity=resolution.normalized_entity,
                entity_sector=resolution.sector,
                subreddit_candidate_count=len(resolution.subreddit_candidates),
                rss_deprecation_info=dep_info,
            )

            is_rss_active = dep_info.get("rss_active", True)
            telemetry["rss_active"] = is_rss_active
            telemetry["rss_status"] = dep_info.get("rss_status", "OPERATIONAL" if is_rss_active else "DISABLED_VIA_FEATURE_FLAG")
            if is_rss_active and resolution.subreddit_candidates:
                target_fetch = max(limit or 15, 20)
                for sub_cand in resolution.subreddit_candidates:
                    remaining_timeout()
                    try:
                        raw_entries = self.router._fetch_reddit_subreddit_rss(
                            sub_cand.subreddit, limit=target_fetch,
                            query_id=query_id, query_class=query_class, query_text=query_text
                        )
                        if raw_entries:
                            for entry in raw_entries:
                                entry.raw_metadata["relevance_weight"] = sub_cand.relevance_weight
                                entry.raw_metadata["community_category"] = sub_cand.category
                            ranked_entries = entity_social_resolver.subreddit_resolver.filter_and_rank_posts(
                                raw_entries, query, entity_name=resolution.normalized_entity
                            )
                            for p in ranked_entries:
                                p.content_depth = "FEED_ENTRY_SUMMARY"
                                p.raw_metadata.update(
                                    resolved_entity=resolution.normalized_entity,
                                    candidate_subreddit=sub_cand.subreddit,
                                    community_category=sub_cand.category,
                                    relevance_weight=sub_cand.relevance_weight,
                                    rss_sunset_warning=dep_info.get("rss_sunset_announced"),
                                )
                                self._annotate([p], "entity_subreddit_resolution", "feed_summary", sub_cand.subreddit)
                                if not any(f.url == p.url for f in fragments):
                                    fragments.append(p)
                                if len(fragments) >= (limit or 15):
                                    break
                    except ProviderHTTPError as e_http:
                        if (
                            is_local_zero_auth_social_enabled()
                            and e_http.status_code not in {401, 403}
                        ):
                            telemetry["resolution_rss_http_status"] = e_http.status_code
                            logger.debug(f"[SocialHandlers] Subreddit RSS degraded ({e_http.status_code}) for r/{sub_cand.subreddit}; continuing local fallback.")
                        else:
                            raise  # Access denials (401/403) and non-local runs must not activate an alternate reader.
                    except Exception as e_sub:
                        from backend.services.research.source_registry import SourcePermissionError
                        if isinstance(e_sub, SourcePermissionError):
                            raise
                        logger.debug(f"[SocialHandlers] Subreddit resolution attempt for r/{sub_cand.subreddit}: {e_sub}")
                    if len(fragments) >= (limit or 15):
                        break

                if fragments:
                    self._mark_mirror_success(fragments, "reddit", "reddit-rss", telemetry)
                    telemetry.update(discovered_from="entity_subreddit_resolution", mirror_result="SUCCESS")
                    return fragments[:limit] if limit else fragments
                else:
                    telemetry["resolution_rss_result"] = "NO_RELEVANT_FEED_POSTS"
            else:
                telemetry["resolution_rss_result"] = "RSS_DEPRECATED_OR_DISABLED"

        # 4. Search Discovery via Arctic Shift mirror (if reachable)
        if not fragments and self.router.use_arctic_shift and self.router.use_social_url_discovery:
            candidates = self._discover(query, "reddit", query_id, query_class, query_text, telemetry, context, limit=limit)
            post_ids = [candidate.external_id for candidate in candidates if candidate.source_type == "post" and candidate.external_id]
            if post_ids:
                telemetry.update(selected_source_url=candidates[0].canonical_url, selected_external_id=post_ids[0], mirror_attempted=True, mirror_provider="arctic_shift")
                fragments = self.router._fetch_arctic_shift_posts_batch(post_ids, query_id, query_class, query_text)
                if fragments:
                    comments = self.router._fetch_arctic_shift_comments(post_ids[0], 3, query_id, query_class, query_text)
                    fragments.extend(comments)
                    self._annotate(fragments, "search_url_discovery", "full_submission_plus_comments" if comments else "full_submission")
                    self._mark_mirror_success(fragments, "reddit", "arctic_shift", telemetry)
                    telemetry.update(discovered_from="search_url_discovery", mirror_result="SUCCESS")
                else:
                    telemetry["mirror_result"] = "FALLBACK"

        if fragments:
            return fragments[:limit] if limit else fragments

        # 5. Fast zero-auth local Google News RSS social index (strict host validation)
        if is_local_zero_auth_social_enabled():
            local_frags = self._local_social_index("reddit", query, limit, query_id, query_class, query_text, telemetry)
            if local_frags:
                return local_frags

        # 6. Strict Verified Web Index Fallback
        return self._indexed_fallback("reddit", query, limit, query_id, query_class, query_text, telemetry)

    def _fetch_direct_reddit(self, source, limit, query_id, query_class, query_text):
        if source.source_type == "comment" and source.parent_id:
            if not self.router.use_arctic_shift:
                return []
            post = self.router._fetch_arctic_shift_post(source.parent_id)
            comments = self.router._fetch_arctic_shift_comments(source.parent_id, limit, query_id, query_class, query_text)
            fragments = ([post] if post else []) + comments
            self._annotate(fragments, "direct_input", "full_submission_plus_comments", source.external_id)
            return fragments
        if source.source_type == "post" and source.external_id:
            if not self.router.use_arctic_shift:
                return []
            post = self.router._fetch_arctic_shift_post(source.external_id)
            if not post:
                return []
            comments = self.router._fetch_arctic_shift_comments(source.external_id, 3, query_id, query_class, query_text)
            fragments = [post] + comments
            self._annotate(fragments, "direct_input", "full_submission_plus_comments" if comments else "full_submission", source.external_id)
            return fragments
        if source.source_type == "subreddit" and source.subreddit:
            # First try public Subreddit RSS feed (zero auth, open syndication)
            rss_frags = self.router._fetch_reddit_subreddit_rss(source.subreddit, limit or 25, query_id, query_class, query_text)
            if rss_frags:
                self._annotate(rss_frags, "direct_input", "subreddit_feed", source.subreddit)
                return rss_frags
            if self.router.use_arctic_shift:
                fragments = self.router._fetch_arctic_shift_search("", source.subreddit, "", limit, query_id, query_class, query_text)
                self._annotate(fragments, "direct_input", "subreddit_feed")
                return fragments
        return []

    def _fetch_explicit_reddit_query(self, query, limit, query_id, query_class, query_text):
        match = re.search(r"(?:comments(?:\s+for\s+|\s+in\s+|:\s*)|^post\s+)([a-z0-9]+)", query.strip(), re.IGNORECASE)
        if match:
            if not self.router.use_arctic_shift:
                return []
            post_id = match.group(1)
            if query.lower().startswith("post "):
                post = self.router._fetch_arctic_shift_post(post_id)
                fragments = ([post] if post else []) + self.router._fetch_arctic_shift_comments(post_id, limit, query_id, query_class, query_text)
                completeness = "full_submission_plus_comments"
            else:
                fragments = self.router._fetch_arctic_shift_comments(post_id, limit, query_id, query_class, query_text)
                completeness = "comments"
            self._annotate(fragments, "direct_input", completeness, post_id)
            return fragments
        subreddit = re.fullmatch(r"r/([A-Za-z0-9_]+)", query.strip())
        if subreddit:
            rss_frags = self.router._fetch_reddit_subreddit_rss(subreddit.group(1), limit or 25, query_id, query_class, query_text)
            if rss_frags:
                self._annotate(rss_frags, "direct_input", "subreddit_feed", subreddit.group(1))
                return rss_frags
            if self.router.use_arctic_shift:
                fragments = self.router._fetch_arctic_shift_search("", subreddit.group(1), "", limit, query_id, query_class, query_text)
                self._annotate(fragments, "direct_input", "subreddit_feed")
                return fragments
        return []

    def _execute_twitter(self, query: str, limit: int, query_id: str, query_class: str, query_text: str, telemetry: Dict[str, Any], context: Dict[str, Any]) -> List[EvidenceFragment]:
        fragments: List[EvidenceFragment] = []

        # 1. Direct input parsing (explicit status URL or @handle)
        source = extract_x_source(query.strip(), query=query.strip())
        if source and self.router.use_fxtwitter:
            fragment = self._fetch_x_source(source)
            if fragment:
                completeness = "profile" if source.source_type == "profile" else "full_status"
                self._annotate([fragment], "direct_input", completeness, source.external_id)
                fragments = [fragment]
                self._mark_mirror_success(fragments, "twitter", "fxtwitter", telemetry)

        # 2. Explicit handle query only (e.g. "@OpenAI").  A plain entity
        # name is not a handle assertion and must pass entity resolution first.
        if not fragments and self.router.use_fxtwitter:
            handle = re.fullmatch(r"@([A-Za-z0-9_]{1,15})", query.strip())
            if handle and handle.group(1).lower() not in TWITTER_RESERVED_PATHS:
                fragment = self.router._fetch_fxtwitter_profile(handle.group(1))
                if fragment:
                    fragment.content_depth = "PROFILE_METADATA"
                    self._annotate([fragment], "direct_input", "profile", handle.group(1))
                    fragments = [fragment]
                    self._mark_mirror_success(fragments, "twitter", "fxtwitter", telemetry)

        # 2b. Zero-auth local keyword mode: avoid slow Bing/FxTwitter timeout loops and fetch dated X leads.
        if not fragments and is_local_zero_auth_social_enabled() and not source and not re.fullmatch(r"@[A-Za-z0-9_]{1,15}", query.strip()):
            local_frags = self._local_social_index("twitter", query, limit, query_id, query_class, query_text, telemetry)
            if not local_frags:
                telemetry.setdefault("status", "DEGRADED")
                telemetry.setdefault("backend", "google-news-rss-social-index")
                telemetry.setdefault("fallback_reason", "ZERO_AUTH_LOCAL_SOCIAL_EMPTY")
            return local_frags

        # 3. Phase 6.8: Entity-to-Social-Source Resolution for X
        if not fragments and self.router.use_fxtwitter:
            resolution = entity_social_resolver.resolve(query)
            telemetry.update(
                resolved_entity=resolution.normalized_entity,
                entity_sector=resolution.sector,
                x_candidate_count=len(resolution.x_candidates),
            )
            for cand in resolution.x_candidates:
                prof_frag = self.router._fetch_fxtwitter_profile(cand.handle)
                if prof_frag and prof_frag.content:
                    actual_handle = (prof_frag.author or "").strip().lstrip("@")
                    if actual_handle and actual_handle.lower() != cand.handle.lower():
                        telemetry.setdefault("identity_rejections", []).append({
                            "requested_entity": resolution.normalized_entity,
                            "candidate_handle": cand.handle,
                            "actual_handle": actual_handle,
                            "reason": "ACQUIRED_ACCOUNT_MISMATCH",
                        })
                        continue
                    prof_frag.content_depth = "PROFILE_METADATA"
                    prof_frag.raw_metadata.update(
                        resolved_entity=resolution.normalized_entity,
                        relationship=cand.relationship,
                        confidence=cand.confidence,
                        verification_evidence=cand.verification_evidence,
                        verification_method=cand.verification_method,
                        entity_id=cand.entity_id,
                        official_website=cand.official_website,
                    )
                    self._annotate([prof_frag], "entity_resolution", "profile_metadata", cand.handle)
                    fragments.append(prof_frag)

                # Attempt discovery of concrete status permalinks for this verified handle
                try:
                    scoped_q = f"site:x.com/{cand.handle}/status"
                    status_frags = self.router._execute_web_search(scoped_q, 5, query_id, query_class, query_text)
                    for sf in status_frags:
                        m_stat = re.search(r"status/([0-9]{5,25})", sf.url)
                        if m_stat:
                            sid = m_stat.group(1)
                            st_frag = self.router._fetch_fxtwitter_status(cand.handle, sid)
                            if st_frag and st_frag.content:
                                st_frag.content_depth = "TWEET_STATUS"
                                st_frag.raw_metadata.update(
                                    resolved_entity=resolution.normalized_entity,
                                    handle=cand.handle,
                                    entity_id=cand.entity_id,
                                )
                                self._annotate([st_frag], "entity_status_discovery", "full_status", sid)
                                if not any(f.url == st_frag.url for f in fragments):
                                    fragments.append(st_frag)
                except Exception as e_status:
                    logger.debug(f"[SocialHandlers] Scoped status discovery notice for @{cand.handle}: {e_status}")

                if len(fragments) >= (limit or 10):
                    break

            if fragments:
                self._mark_mirror_success(fragments, "twitter", "fxtwitter", telemetry)
                telemetry.update(discovered_from="entity_resolution", mirror_result="SUCCESS")
                return fragments[:limit] if limit else fragments

        # 4. Search Discovery for Tweet Status URLs
        if not fragments and self.router.use_fxtwitter and self.router.use_social_url_discovery:
            target_limit = limit or 20
            candidates = self._discover(query, "twitter", query_id, query_class, query_text, telemetry, context, limit=target_limit)
            if candidates:
                telemetry.update(selected_source_url=candidates[0].canonical_url, selected_external_id=candidates[0].external_id, mirror_attempted=True, mirror_provider="fxtwitter")
                for candidate in candidates:
                    fragment = self._fetch_x_source(candidate)
                    if fragment and fragment.content:
                        completeness = "profile" if candidate.source_type == "profile" else "full_status"
                        self._annotate([fragment], "search_url_discovery", completeness, candidate.external_id)
                        fragments.append(fragment)
                        if len(fragments) >= (limit or 20):
                            break
                if fragments:
                    self._mark_mirror_success(fragments, "twitter", "fxtwitter", telemetry)
                    telemetry.update(discovered_from="search_url_discovery", mirror_result="SUCCESS")
                else:
                    telemetry["mirror_result"] = "FALLBACK"

        if fragments:
            return fragments[:limit] if limit else fragments

        # 5. Strict Verified Web Index Fallback
        return self._indexed_fallback("twitter", query, limit, query_id, query_class, query_text, telemetry)

    def _fetch_x_source(self, source) -> Optional[EvidenceFragment]:
        if source.source_type == "profile" and source.handle:
            return self.router._fetch_fxtwitter_profile(source.handle)
        if source.source_type == "status" and source.external_id:
            return self.router._fetch_fxtwitter_status(source.handle or "status", source.external_id)
        return None

    def _discover(self, query, platform, query_id, query_class, query_text, telemetry, context, limit: int = 10):
        candidates: List[SourceDiscoveryResult] = []
        candidate_urls: List[str] = []
        attempted = 0
        target_max = max(limit, int(os.getenv("AEGIS_DISCOVERY_MAX_CANDIDATES", "20")))
        for discovery_query in generate_discovery_queries(platform, query, entity=context.get("entity", ""), task_type=context.get("task_type", "SEARCH")):
            attempted += 1
            try:
                search_fragments = self.router._execute_web_search(discovery_query, min(target_max * 2, 40), query_id, query_class, query_text)
            except Exception:
                search_fragments = []
            candidate_urls.extend(fragment.url for fragment in search_fragments if fragment.url not in candidate_urls)
            for candidate in discover_sources_from_search(
                search_fragments, platform=platform, query=discovery_query,
                target_entity=context.get("entity", ""), target_topic=context.get("topic", ""),
                target_claim=context.get("claim", ""), task_type=context.get("task_type", "SEARCH"), max_candidates=target_max,
            ):
                if candidate.external_id and not any(existing.external_id == candidate.external_id for existing in candidates):
                    candidates.append(candidate)
            if len(candidates) >= target_max:
                break
        telemetry.update(
            discovery_attempted=True, discovery_engine="bing_search", queries_attempted=attempted,
            candidate_urls_count=len(candidate_urls), social_candidate_count=len(candidates),
        )
        telemetry["reddit_url_count" if platform == "reddit" else "x_status_url_count"] = len(candidates)
        if not candidates:
            telemetry.update(mirror_attempted=False, mirror_result="NO_VALID_URLS")
        return candidates

    def _local_social_index(self, platform, query, limit, query_id, query_class, query_text, telemetry):
        try:
            high_vol = os.getenv("AEGIS_LOCAL_HIGH_VOLUME", "false").strip().lower() in {"1", "true", "yes"}
            cap = 15 if high_vol else 5
            bounded_limit = min(int(limit or cap), cap)
            frags = fetch_google_news_social_index(
                platform, query, limit=bounded_limit,
                query_id=query_id, query_class=query_class, query_text=query_text,
                rss_reader=self.router.executor.execute_rss_read,
            )
        except Exception as exc:
            telemetry.update(local_social_index_error=type(exc).__name__)
            return []
        if frags:
            telemetry.update(
                status="SUCCESS",
                backend="google-news-rss-social-index",
                retrieval_mode=RetrievalMode.RSS_FEED.value,
                fallback_used=True,
                fallback_reason="ZERO_AUTH_LOCAL_SOCIAL_INDEX",
                authenticated=False,
                valid_social_urls_retained=len(frags),
            )
        return frags

    def _indexed_fallback(self, platform, query, limit, query_id, query_class, query_text, telemetry):
        """
        Execute search index fallback with strict platform-domain validation.
        Fails closed: if no valid platform-domain URLs exist, returns zero fragments
        and records DEGRADED/NO_VALID_PLATFORM_RESULTS. Never mislabels external sites as social.
        """
        if platform == "reddit":
            search_query, reason, label, method = f"site:reddit.com {query}", "ARCTIC_SHIFT_UNAVAILABLE", "Reddit", "reddit_web_index"
            allowed_domains = {"reddit.com", "old.reddit.com", "redd.it", "www.reddit.com"}
        else:
            search_query, reason, label, method = f"site:twitter.com OR site:x.com {query}", "FXTWITTER_SEARCH_INDEX_FALLBACK", "Twitter", "twitter_web_index"
            allowed_domains = {"twitter.com", "x.com", "mobile.twitter.com", "www.twitter.com", "www.x.com"}

        effective_limit = max(limit, 25) if limit else 25
        raw_fragments = self.router._execute_web_search(search_query, effective_limit, query_id, query_class, query_text)

        # STRICT CANONICAL HOSTNAME VALIDATION (URL parsing, not substring matching)
        platform_fragments = []
        for f in raw_fragments:
            try:
                parsed = urllib.parse.urlparse(f.url or "")
                host = parsed.netloc.lower().split(":")[0].strip()
                if not host:
                    continue
                if any(host == d or host.endswith(f".{d}") for d in allowed_domains):
                    platform_fragments.append(f)
            except Exception:
                continue

        # FAIL CLOSED: If no valid platform URLs exist, return 0 fragments
        if not platform_fragments:
            telemetry.update(
                status="DEGRADED",
                fallback_used=True,
                fallback_backend="Bing Search Index",
                fallback_reason="DEGRADED/NO_VALID_PLATFORM_RESULTS",
                retrieval_mode=RetrievalMode.WEB_SEARCH_INDEX.value,
                valid_social_urls_retained=0,
                off_platform_results_discarded=len(raw_fragments),
            )
            return []

        # Tag and return genuine platform fragments only
        fragments = platform_fragments
        self.router._tag_fragments(fragments, platform, "web_search", RetrievalMode.WEB_SEARCH_INDEX.value, "bing-search-index", reason, False)
        for fragment in fragments:
            fragment.platform = f"{label} (Web Index Fallback)"
            fragment.retrieval_method = method
            fragment.content_depth = "INDEX_SNIPPET"
            fragment.raw_metadata.update(
                source_tier="TIER_3_AGGREGATE",
                honest_disclosure="Public mirror returned no usable item; retrieved through a public search index",
                is_direct_platform_url=True,
            )
        telemetry.update(
            status="SUCCESS",
            fallback_used=True,
            fallback_backend="Bing Search Index",
            fallback_reason=reason,
            retrieval_mode=RetrievalMode.WEB_SEARCH_INDEX.value,
            valid_social_urls_retained=len(fragments),
        )

        return fragments[:limit] if limit else fragments

    def _mark_mirror_success(self, fragments, channel, backend, telemetry):
        self.router._tag_fragments(fragments, channel, channel, RetrievalMode.ZERO_AUTH_PUBLIC_MIRROR.value, backend, None, False)
        telemetry.update(status="SUCCESS", backend=backend, retrieval_mode=RetrievalMode.ZERO_AUTH_PUBLIC_MIRROR.value, authenticated=False)

    @staticmethod
    def _annotate(fragments, discovered_from, completeness, external_id=None):
        for fragment in fragments:
            fragment.raw_metadata["discovered_from"] = discovered_from
            fragment.raw_metadata["content_completeness"] = completeness
            if external_id:
                fragment.raw_metadata["external_id"] = external_id
