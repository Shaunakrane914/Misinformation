"""Deterministic scraping funnel and offset-grounded NLP showcase extractor.

Converts already-captured raw pool text into inspectable structured signals
(numbers/metrics, attributed quotes, dated events, co-occurring entities, and
optional Wikidata/Wikipedia entity background) without LLM calls or mutating
evidence qualification, verdicts, financial scores, or threat risk levels.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from datetime import datetime
from functools import lru_cache
from typing import Any, Dict, List, Optional

_BODY_TYPES = frozenset({"ARTICLE_BODY", "OFFICIAL_DOCUMENT", "COMMUNITY_POST", "STRUCTURED_PUBLIC_DATA"})
_STATUS_ORDER = {"QUALIFIED": 0, "DUPLICATE": 2, "REJECTED": 1, "PENDING": 3}
_TYPE_ORDER = {
    "ARTICLE_BODY": 0,
    "OFFICIAL_DOCUMENT": 0,
    "STRUCTURED_PUBLIC_DATA": 0,
    "COMMUNITY_POST": 1,
    "BACKGROUND_REFERENCE": 2,
    "BLOCKED_OR_FAILED": 3,
    "FEED_ENTRY": 4,
    "SOURCE_INDEX": 5,
    "DISCOVERY_LEAD": 6,
    "PUBLISHER_HOMEPAGE": 7,
}

_METRIC_RE = re.compile(
    r"(?:"
    r"(?:₹|Rs\.?|INR|USD|\$|€|£)\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:crore|cr|lakh|lakhs|million|billion|trillion|bn|mn|k|b|m))?"
    r"|\b\d[\d,]*(?:\.\d+)?\s?(?:crore|cr|lakh|lakhs|million|billion|trillion)\b"
    r"|\b\d[\d,]*(?:\.\d+)?\s?(?:%|(?:percent|per cent|percentage points?|bps)\b)"
    r"|\bQ[1-4]\s?FY\d{2,4}\b"
    r"|\bFY\d{2,4}\b"
    r")",
    re.I,
)

_QUOTE_RE = re.compile(r'["“]([^"“”\n]{20,240})["”]')
_SPEAKER_BEFORE_RE = re.compile(
    r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\s+(?:said|told|warned|announced|stated|wrote|claimed|argued|denied|noted|added)\b[^\"“]{0,25}$"
)
_SPEAKER_AFTER_RE = re.compile(
    r"^\s*[,—–-]?\s*(?:said|told|warned|announced|stated|wrote|claimed|argued|denied|noted)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})"
)

_MONTHS = (
    "January|February|March|April|May|June|July|August|September|October|November|December|"
    "Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"
)
_DATE_RE = re.compile(
    rf"(?:\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b\d{{1,2}}\s+(?:{_MONTHS})\.?\s+\d{{4}}\b|\b(?:{_MONTHS})\.?\s+\d{{1,2}},?\s+\d{{4}}\b|\b(?:{_MONTHS})\.?\s+\d{{4}}\b)",
    re.I,
)

_ENTITY_RE = re.compile(r"\b([A-Z][A-Za-z&.-]{1,22}(?:\s+[A-Z][A-Za-z&.-]{1,22}){0,2})\b")
_ENTITY_STOPWORDS = frozenset({
    "The", "This", "That", "These", "Those", "Earlier", "Later", "However", "Meanwhile",
    "According", "After", "Before", "While", "When", "Where", "What", "Which", "Their",
    "They", "There", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday",
    "Sunday", "January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December", "Read", "More", "Share", "Follow",
    "Click", "Sign", "Copyright", "All", "Rights", "Reserved", "Home", "News", "India",
    "United", "States", "English", "Video", "Watch", "Photo", "Image", "Source",
})


def _get(obj: Any, key: str, default: Any = None) -> Any:
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def _utf8_safe(value: str) -> str:
    return value.encode("utf-8", "replace").decode("utf-8")


def _context_window(text: str, start: int, end: int, radius: int = 90) -> str:
    left = max(0, start - radius)
    right = min(len(text), end + radius)
    snippet = re.sub(r"\s+", " ", text[left:right]).strip()
    return _utf8_safe(snippet[:240])


def _parse_date_sort(label: str) -> tuple[int, int, int]:
    clean = re.sub(r"[.,]", "", label.strip())
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y", "%B %Y", "%b %Y"):
        try:
            dt = datetime.strptime(clean, fmt)
            return (dt.year, dt.month, dt.day)
        except (ValueError, OSError, OverflowError):
            continue
    return (0, 0, 0)


def _local_showcase_enrichment_enabled() -> bool:
    return os.getenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "false").strip().lower() in {"1", "true", "yes"}


@lru_cache(maxsize=128)
def _lookup_wikidata_profile(clean_target: str) -> Optional[Dict[str, str]]:
    if not clean_target:
        return None
    try:
        from backend.infrastructure.acquisition.adapters.governance.wikidata_exec import WikidataExecutiveAdapter
        items = WikidataExecutiveAdapter().discover(clean_target, limit=1)
        if not items:
            return None
        top = items[0]
        meta = getattr(top, "metadata", {}) or {}
        qid = str(meta.get("qid") or meta.get("wikidata_id") or "")
        if not qid:
            m = re.search(r"(Q\d+)", str(getattr(top, "title", "")) + " " + str(getattr(top, "url", "")))
            qid = m.group(1) if m else ""
        return {
            "label": _utf8_safe(str(meta.get("label") or clean_target))[:120],
            "description": _utf8_safe(str(meta.get("description") or getattr(top, "snippet", "")))[:240],
            "qid": qid,
            "url": str(getattr(top, "canonical_url", "") or getattr(top, "url", "")),
            "source": "Wikidata",
        }
    except Exception:
        return None


def _clean_entity_target(target: str) -> str:
    cleaned = re.sub(r"\s*\([A-Z0-9._-]{1,18}\)\s*$", "", (target or "").strip())
    return re.sub(r"\s+", " ", cleaned).strip()


def _extract_entity_profile(sources: List[Dict[str, Any]], target: str) -> Optional[Dict[str, str]]:
    profile: Optional[Dict[str, str]] = None
    for row in sources:
        if row.get("source_type") == "BACKGROUND_REFERENCE":
            text = _utf8_safe(str(row.get("readable_text") or ""))
            summary = re.sub(r"\s+", " ", text).strip()[:320]
            if summary:
                profile = {
                    "label": _clean_entity_target(target) or str(row.get("title") or "")[:120],
                    "description": summary,
                    "qid": "",
                    "url": str(row.get("canonical_url") or row.get("source_url") or ""),
                    "source": str(row.get("publisher_host") or "Reference"),
                }
                break
    clean = _clean_entity_target(target)
    if _local_showcase_enrichment_enabled() and clean and len(clean.split()) <= 5:
        wd = _lookup_wikidata_profile(clean)
        if wd:
            if profile is None:
                profile = wd
            else:
                profile["qid"] = wd.get("qid", "")
                if not profile.get("description") and wd.get("description"):
                    profile["description"] = wd["description"]
    return profile


def _high_volume_enabled() -> bool:
    return os.getenv("AEGIS_LOCAL_HIGH_VOLUME", "false").strip().lower() in {"1", "true", "yes"}


def _extract_from_sources(sources: List[Dict[str, Any]], target: str) -> Dict[str, Any]:
    high_vol = _high_volume_enabled()
    max_readable = 100 if high_vol else 18
    max_chars_per_source = 60_000 if high_vol else 16_000
    max_metrics = 150 if high_vol else 24
    max_quotes = 80 if high_vol else 15
    max_dates = 100 if high_vol else 20
    max_entities = 60 if high_vol else 18
    metrics: List[Dict[str, Any]] = []
    quotes: List[Dict[str, Any]] = []
    dated_events: List[Dict[str, Any]] = []
    entity_counts: Counter[str] = Counter()
    seen_metrics = set()
    seen_quotes = set()
    seen_dates = set()

    target_norm = _clean_entity_target(target).casefold()
    target_tokens = {t for t in re.findall(r"[^\W_]+", target_norm) if len(t) >= 2}

    readable_rows = [
        r for r in sources
        if r.get("source_type") in (_BODY_TYPES | {"BACKGROUND_REFERENCE"})
        and str(r.get("readable_text") or "").strip()
    ][:max_readable]

    for row in readable_rows:
        text = _utf8_safe(str(row.get("readable_text") or ""))[:max_chars_per_source]
        url = str(row.get("canonical_url") or row.get("source_url") or "")
        host = str(row.get("publisher_host") or "")
        title = _utf8_safe(str(row.get("title") or ""))[:160]

        for m in _METRIC_RE.finditer(text):
            val = m.group(0).strip()
            key = (url, val.lower())
            if key in seen_metrics or len(metrics) >= max_metrics:
                continue
            seen_metrics.add(key)
            metrics.append({
                "value": val,
                "context": _context_window(text, m.start(), m.end()),
                "url": url,
                "host": host,
                "title": title,
                "start": m.start(),
                "end": m.end(),
                "extraction_method": "deterministic_regex_offset",
                "verified": False,
            })

        for q in _QUOTE_RE.finditer(text):
            quote_text = q.group(1).strip()
            if len(quote_text) < 20 or quote_text.lower() in seen_quotes or len(quotes) >= max_quotes:
                continue
            before = text[max(0, q.start() - 90):q.start()]
            after = text[q.end():min(len(text), q.end() + 70)]
            mb = _SPEAKER_BEFORE_RE.search(before)
            ma = _SPEAKER_AFTER_RE.search(after)
            speaker = (mb.group(1) if mb else (ma.group(1) if ma else "")).strip()
            if not speaker:
                continue
            seen_quotes.add(quote_text.lower())
            quotes.append({
                "quote": quote_text,
                "speaker": speaker,
                "url": url,
                "host": host,
                "title": title,
                "start": q.start(),
                "end": q.end(),
                "extraction_method": "deterministic_regex_offset",
                "verified": False,
            })

        for d in _DATE_RE.finditer(text):
            date_label = d.group(0).strip()
            ctx = _context_window(text, d.start(), d.end(), radius=95)
            dkey = (date_label.lower(), ctx[:50].lower())
            if dkey in seen_dates or len(dated_events) >= max_dates:
                continue
            seen_dates.add(dkey)
            dated_events.append({
                "date_label": date_label,
                "sort_ts": _parse_date_sort(date_label),
                "context": ctx,
                "url": url,
                "host": host,
                "title": title,
                "start": d.start(),
                "end": d.end(),
                "extraction_method": "deterministic_regex_offset",
                "verified": False,
            })

        for ent in _ENTITY_RE.finditer(text):
            phrase = ent.group(1).strip(" .,-")
            if len(phrase) < 3 or phrase in _ENTITY_STOPWORDS:
                continue
            words = phrase.split()
            if all(w in _ENTITY_STOPWORDS for w in words):
                continue
            pnorm = phrase.casefold()
            if pnorm == target_norm:
                continue
            if len(words) == 1 and pnorm in target_tokens:
                continue
            if len(words) >= 2 and all(w.casefold() in target_tokens for w in words):
                continue
            entity_counts[phrase] += 1

    dated_events.sort(key=lambda row: row["sort_ts"], reverse=True)
    for row in dated_events:
        row.pop("sort_ts", None)

    key_entities = [
        {"name": name, "count": count}
        for name, count in entity_counts.most_common(max_entities)
        if count >= 1
    ]
    return {
        "numbers_and_metrics": metrics,
        "attributed_quotes": quotes,
        "dated_events": dated_events,
        "key_entities": key_entities,
        "entity_profile": _extract_entity_profile(sources, target),
    }


def build_scrape_showcase(
    research_res: Any,
    *,
    target: str = "",
    domain: str = "general",
    social_signals: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build transparent scraping funnel, adapter waterfall, extracted intel, and raw source list."""
    corpus = _get(research_res, "research_corpus", None) or {}
    if hasattr(corpus, "to_dict"):
        corpus = corpus.to_dict()
    pool = corpus.get("raw_acquisition_pool") or {}
    pool_sources = list(pool.get("sources") or [])
    queries = list(corpus.get("queries") or [])
    telemetry = _get(research_res, "telemetry", None) or {}
    evidence = _get(research_res, "evidence", None) or []
    socials = list(social_signals or [])

    rejection_counts: Counter[str] = Counter()
    unique_hosts = set()
    pages_fetched = 0
    full_bodies = 0
    backgrounds = 0
    filtered_out = 0
    total_words = 0
    total_bytes = 0

    for s in pool_sources:
        host = str(s.get("publisher_host") or "").strip().lower()
        if host:
            unique_hosts.add(host)
        if int(s.get("read_attempts") or 0) > 0 or int(s.get("utf8_bytes") or 0) > 0:
            pages_fetched += 1
        stype = str(s.get("source_type") or "")
        if stype in _BODY_TYPES:
            full_bodies += 1
        elif stype == "BACKGROUND_REFERENCE":
            backgrounds += 1
        if s.get("qualification_status") == "REJECTED":
            filtered_out += 1
            for r in s.get("qualification_reasons") or []:
                rejection_counts[str(r)] += 1
        total_words += int(s.get("word_count") or 0)
        total_bytes += int(s.get("utf8_bytes") or 0)

    high_vol = _high_volume_enabled()
    ordered_sources = sorted(
        pool_sources,
        key=lambda s: (
            _STATUS_ORDER.get(str(s.get("qualification_status") or ""), 4),
            _TYPE_ORDER.get(str(s.get("source_type") or ""), 9),
            -int(s.get("word_count") or 0),
        ),
    )[:150 if high_vol else 60]

    preview_cap = 600 if high_vol else 420
    scraped_sources = []
    for s in ordered_sources:
        raw_preview = str(s.get("readable_text") or s.get("discovery_snippet") or "")
        preview = _utf8_safe(re.sub(r"\s+", " ", raw_preview).strip()[:preview_cap])
        scraped_sources.append({
            "source_id": str(s.get("source_id") or ""),
            "title": _utf8_safe(str(s.get("title") or "Untitled source"))[:200],
            "url": str(s.get("canonical_url") or s.get("source_url") or ""),
            "publisher_host": str(s.get("publisher_host") or ""),
            "source_type": str(s.get("source_type") or "UNKNOWN"),
            "content_depth": str(s.get("content_depth") or "UNKNOWN"),
            "acquisition_method": str(s.get("acquisition_method") or ""),
            "http_status": s.get("http_status"),
            "word_count": int(s.get("word_count") or 0),
            "utf8_bytes": int(s.get("utf8_bytes") or 0),
            "raw_capture_sha256": str(s.get("raw_capture_sha256") or ""),
            "qualification_status": str(s.get("qualification_status") or "PENDING"),
            "qualification_reasons": [str(r) for r in (s.get("qualification_reasons") or [])[:5]],
            "published_at": str(s.get("published_at") or ""),
            "extraction_status": str(s.get("extraction_status") or ""),
            "preview_excerpt": preview,
        })

    adapter_telemetry = [
        {
            "channel": str(q.get("channel") or "unknown"),
            "status": str(q.get("status") or "UNKNOWN"),
            "result_count_raw": int(q.get("result_count_raw") or 0),
            "result_count_normalized": int(q.get("result_count_normalized") or 0),
            "latency_ms": q.get("latency_ms"),
            "query_text": _utf8_safe(str(q.get("query_text") or ""))[:120],
        }
        for q in queries[:30]
        if isinstance(q, dict)
    ]

    funnel = {
        "queries_planned": len(queries),
        "queries_succeeded": sum(1 for q in queries if isinstance(q, dict) and q.get("status") == "SUCCESS"),
        "queries_failed": sum(1 for q in queries if isinstance(q, dict) and q.get("status") in {"FAILED", "TIMEOUT"}),
        "urls_discovered": len(pool_sources),
        "pages_fetched": pages_fetched,
        "full_bodies_extracted": full_bodies,
        "background_references": backgrounds,
        "social_video_leads": len(socials),
        "qualified_sources": len(evidence),
        "filtered_out_sources": filtered_out,
        "total_words_extracted": total_words,
        "total_bytes_captured": total_bytes,
        "unique_hosts": len(unique_hosts),
        "dossier_id": telemetry.get("dossier_id"),
        "payload_sha256": str(telemetry.get("payload_sha256") or ""),
        "rejection_breakdown": dict(rejection_counts.most_common(12)),
    }

    return {
        "domain": domain,
        "target": _utf8_safe(str(target or ""))[:200],
        "funnel": funnel,
        "adapter_telemetry": adapter_telemetry,
        "extracted_intel": _extract_from_sources(pool_sources, target),
        "scraped_sources": scraped_sources,
    }
