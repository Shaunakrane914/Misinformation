"""Pure projection helper for social/video feed leads.

Social and video feed leads remain separate from qualified full-article
citations, factual verdicts, financial scores, and threat accusations.
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List

from backend.services.research.temporal_guard import temporal_guard

SOCIAL_CHANNELS = frozenset({"reddit", "twitter", "youtube", "instagram"})


def is_local_zero_auth_social_enabled() -> bool:
    return os.getenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "false").strip().lower() in {"1", "true", "yes"}


def _get(obj: Any, name: str, default: Any = None) -> Any:
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


def collect_social_signals(research_res: Any, *, existing_urls: set[str] | None = None) -> List[Dict[str, Any]]:
    """Collect deduplicated, newest-first social/video leads from research candidates."""
    if research_res is None:
        return []
    candidates = _get(research_res, "candidates", []) or []
    local_enabled = is_local_zero_auth_social_enabled()
    seen_urls = set(existing_urls or ())
    seen_titles: set[str] = set()
    signals: List[Dict[str, Any]] = []

    for item in candidates:
        channel = str(_get(item, "channel", "") or "").strip().lower()
        if channel not in SOCIAL_CHANNELS:
            continue
        meta = dict(_get(item, "metadata", {}) or {})
        depth = str(_get(item, "content_depth", "") or "").upper()
        if not local_enabled and not meta.get("is_social_index_lead") and not meta.get("social_discovery"):
            continue
        url = str(_get(item, "canonical_url", "") or _get(item, "url", "") or "").strip()
        if not url or url in seen_urls:
            continue
        title = str(_get(item, "title", "") or "").strip()[:220]
        if not title:
            continue
        norm_title = re.sub(r"[\W_]", "", title.casefold()[:80]) or url
        if meta.get("social_discovery"):
            norm_title = channel + ":" + norm_title
        if norm_title in seen_titles:
            continue
        seen_urls.add(url)
        seen_titles.add(norm_title)

        role = "COMMENTARY" if channel == "youtube" else "COMMUNITY"
        tier = "TIER_3_AGGREGATE" if meta.get("is_social_index_lead") else ("TIER_3" if channel == "youtube" else "TIER_4")
        default_disclosure = (
            "YouTube video metadata via yt-dlp; transcript was not acquired."
            if channel == "youtube" and not meta.get("is_social_index_lead")
            else "Indexed public feed lead via Google News RSS; full post/thread body was not acquired."
        )
        meta.setdefault("honest_disclosure", default_disclosure)
        meta.setdefault("virality_measured", False)
        meta["content_depth"] = depth or meta.get("content_depth") or "FEED_ENTRY_SUMMARY"
        published = str(_get(item, "published_at", "") or _get(item, "published", "") or "")
        signals.append({
            "evidence_id": str(_get(item, "id", "") or _get(item, "evidence_id", "")),
            "platform": channel,
            "channel": channel,
            "source": str(_get(item, "source_name", "") or _get(item, "source", "") or channel.title()),
            "title": title,
            "content": str(_get(item, "content", "") or _get(item, "snippet", "") or title)[:4000],
            "snippet": str(_get(item, "snippet", "") or title)[:300],
            "url": url,
            "canonical_url": url,
            "author": "" if meta.get("social_discovery") else str(_get(item, "source_name", "") or _get(item, "author", "") or ""),
            "published_at": published,
            "source_role": role,
            "source_tier": tier,
            "source_group_id": str(_get(item, "independence_group", "") or channel),
            "retrieval_method": str(_get(item, "native_backend_id", "") or "agent_reach"),
            "selection_decision": "SOCIAL_LEAD",
            "selection_reason": ("OFFICIAL_API_PREVIEW" if meta.get("social_discovery") == "official_api" else
                                 "PUBLIC_SEARCH_PREVIEW" if meta.get("social_discovery") else "ZERO_AUTH_LOCAL_SOCIAL_DISCOVERY"),
            "metadata": meta,
        })

    def _newest_key(row: Dict[str, Any]):
        dt = temporal_guard.normalize_timestamp(row.get("published_at") or "")
        return (1 if dt is not None else 0, dt.timestamp() if dt is not None else 0.0)

    signals.sort(key=_newest_key, reverse=True)
    return signals
