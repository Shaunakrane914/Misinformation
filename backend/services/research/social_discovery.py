"""Public search previews and authorized social APIs. No platform HTML fetching."""

from __future__ import annotations

import html
import itertools
import json
import os
import re
import time
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlencode, urlsplit

from backend.infrastructure.acquisition.network.budget import (
    acquisition_deadline,
    public_request_phase,
    remaining_timeout,
)
from backend.infrastructure.acquisition.network.http import (
    ProviderHTTPError,
    decode_bounded_http_body,
    fetch_public_http,
)
from backend.services.agent_reach.channels import QueryExecutionRecord
from backend.services.research.research_models import EvidenceItem
from backend.services.research.source_registry import source_registry
from backend.services.research.temporal_guard import temporal_guard

HOSTS = {
    "youtube": ("youtube.com", "youtu.be"),
    "twitter": ("x.com", "twitter.com"),
    "instagram": ("instagram.com",),
    "reddit": ("reddit.com", "redd.it"),
}
LABELS = {
    "youtube": "YouTube",
    "twitter": "X",
    "instagram": "Instagram",
    "reddit": "Reddit",
}
AUTH = {
    "youtube": "YOUTUBE_API_KEY",
    "twitter": "X_BEARER_TOKEN",
    "instagram": "INSTAGRAM_ACCESS_TOKEN",
    "reddit": "REDDIT_ACCESS_TOKEN",
}
MAX_BYTES = 512_000


def _enabled(name, default="false"):
    return os.getenv(name, default).strip().lower() in {"true", "1", "yes"}


def _host_platform(host):
    for channel, domains in HOSTS.items():
        if any(host == d or host.endswith("." + d) for d in domains):
            return channel
    return None


def _public_parts(url):
    # Lexical screen only. The guarded article reader still validates DNS and redirects.
    try:
        if (
            not isinstance(url, str)
            or len(url) > 1600
            or "\\" in url
            or re.search(r"[\x00-\x20\x7f]", url)
        ):
            return None
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (
            parts.scheme != "https"
            or parts.port not in {None, 443}
            or "@" in parts.netloc
            or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,63}", host)
            or host.endswith((".local", ".internal", ".localhost", ".test", ".invalid"))
        ):
            return None
        return parts
    except (ValueError, TypeError):
        pass
    return None


def post_channel(url):
    parts = _public_parts(url)
    if not parts:
        return None
    host = (
        parts.hostname.removeprefix("www.").removeprefix("m.").removeprefix("mobile.")
    )
    path = parts.path
    if host in {"x.com", "twitter.com"} and re.fullmatch(
        r"/(?:\w+|i/web)/status/\d+/?", path
    ):
        return "twitter"
    if host == "instagram.com" and re.fullmatch(r"/(?:p|reel|tv)/[\w-]+/?", path):
        return "instagram"
    if host == "reddit.com" and re.match(
        r"^/(?:r/[\w]+/)?comments/[a-z0-9]+(?:/|$)", path
    ):
        return "reddit"
    if host == "youtube.com" and (
        (
            path == "/watch"
            and re.fullmatch(r"[\w-]{11}", parse_qs(parts.query).get("v", [""])[0])
        )
        or re.fullmatch(r"/(?:shorts|live)/[\w-]{11}/?", path)
    ):
        return "youtube"
    if host == "youtu.be" and re.fullmatch(r"/[\w-]{11}/?", path):
        return "youtube"
    return None


def _matches(target, text):
    target = re.sub(r"\.(?:NS|BSE|NSE|BO)\b", "", target, flags=re.IGNORECASE)
    words = set(re.findall(r"[^\W_]+", target.casefold())) - {
        "a",
        "the",
        "of",
        "for",
        "is",
        "to",
        "on",
        "did",
        "has",
        "in",
        "was",
        "and",
    }
    seen = set(re.findall(r"[^\W_]+", text.casefold()))
    if len(words) == 1 and len(next(iter(words))) >= 6:
        tokens = re.findall(r"[^\W_]+", text.casefold())
        if any(a + b in words for a, b in itertools.pairwise(tokens)):
            return True
    return bool(words) and len(words & seen) >= min(
        len(words), max(2, (len(words) + 1) // 2)
    )


def plan(target, domain, params, slots):
    """Return bounded official routes, public index targets, and explicit skip states."""
    api, index, states = [], [], {}
    if (
        domain
        not in {"trending", "financial", "personal", "brand", "fact_check", "claims"}
        or params.get("publisher_articles_only")
        or not target.strip()
        or re.search(r"(?i)(?:https?://|\bsite:)", target)
        or not _enabled("AEGIS_SOCIAL_DISCOVERY", "true")
    ):
        return api, index, states
    channels = params.get("allowed_channels")
    families = {
        v.strip()
        for v in os.getenv("AEGIS_SOURCE_ALLOWED_FAMILIES", "").split(",")
        if v.strip()
    }
    for channel in HOSTS:
        family = "x" if channel == "twitter" else channel
        if (
            channels is not None and channel not in channels and family not in channels
        ) or (families and family not in families):
            states[channel] = "OUT_OF_SCOPE"
            continue
        if channel == "reddit" and not _enabled("REDDIT_APPROVED_ACCESS"):
            states[channel] = "PERMISSION_REQUIRED"
            continue
        if (
            family in source_registry.by_id
            and not source_registry.assess(family)["eligible_for_bounded_probe"]
        ):
            states[channel] = "SOURCE_POLICY_BLOCKED"
            continue
        configured = bool(os.getenv(AUTH[channel], "").strip())
        if channel == "instagram":
            configured &= bool(
                re.fullmatch(r"[0-9]{1,30}", os.getenv("INSTAGRAM_USER_ID", ""))
            )
        if channel == "reddit":
            configured &= bool(os.getenv("REDDIT_USER_AGENT", "").strip())
        if configured and _enabled("AEGIS_SOCIAL_APIS"):
            if len(api) < slots:
                api.append(channel)
                states[channel] = "API_PLANNED"
            else:
                states[channel] = "QUERY_LIMIT"
        elif channels is None or "web" in channels:
            index.append(channel)
            states[channel] = "INDEX_ONLY"
        else:
            states[channel] = "API_NOT_CONFIGURED"
    return api, index, states


def with_index_query(rows, target, index):
    """Replace one repeated broad search. Never evict a planned or task-specific route."""
    if (
        not index
        or len(rows) < 5
        or any(row.get("basis") == "PUBLIC_SOCIAL_INDEX" for row in rows)
    ):
        return rows
    safe = [
        i
        for i, row in enumerate(rows)
        if row.get("basis") == "DETERMINISTIC_OBJECTIVE"
        and not row.get("source_plan_action_id")
        and not row.get("specialist_task")
        and not row.get("source_family")
        and "site:" not in row["query_text"].lower()
    ]
    if len(safe) < 2:
        return rows
    selector = " OR ".join("site:" + HOSTS[c][0] for c in index)
    result = list(rows)
    result.pop(safe[-1])
    result.insert(
        min(2, len(result)),
        {
            "channel": "web",
            "query_class": "social_preview",
            "operation": "search",
            "basis": "PUBLIC_SOCIAL_INDEX",
            "query_text": f"{target[:160]} ({selector})",
        },
    )
    return result


def mark_preview(item, target, channels):
    """Reclassify direct post hits before the page reader sees them."""
    channel = post_channel(item.canonical_url)
    if (
        not channel
        or channel not in channels
        or not _matches(target, item.title + " " + item.snippet)
    ):
        return False
    item.channel = channel
    item.source_name = LABELS[channel]
    item.content_depth = "VIDEO_METADATA" if channel == "youtube" else "SOCIAL_POST"
    item.content = item.relevant_excerpt = ""
    item.primary_source = item.official_source = False
    item.source_role, item.source_tier = "DISCOVERY", "TIER_4"
    item.metadata.update(
        social_discovery="public_search",
        is_social_index_lead=True,
        virality_measured=False,
        read_success=False,
        layer2_eligible=False,
        honest_disclosure="Public search preview only. Original post or video not retrieved.",
    )
    return True


def _endpoint(channel, target, limit):
    token = os.environ[AUTH[channel]].strip()
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    if channel == "reddit":
        headers["User-Agent"] = os.environ["REDDIT_USER_AGENT"].strip()
        url = "https://oauth.reddit.com/search"
        params = {
            "q": target,
            "sort": "new",
            "type": "link",
            "limit": limit,
            "raw_json": 1,
        }
    elif channel == "twitter":
        url = "https://api.x.com/2/tweets/search/recent"
        params = {
            "query": " ".join(re.findall(r"[\w]+", target)) + " -is:retweet",
            "tweet.fields": "created_at,entities",
            "max_results": max(10, limit),
        }
    elif channel == "youtube":
        url = "https://youtube.googleapis.com/youtube/v3/search"
        headers = {"X-Goog-Api-Key": token, "Accept": "application/json"}
        params = {
            "q": target,
            "part": "snippet",
            "type": "video",
            "order": "date",
            "maxResults": limit,
        }
    else:
        # Business account tags are a scoped alert feed, never global keyword search.
        user = os.environ["INSTAGRAM_USER_ID"]
        if not re.fullmatch(r"[0-9]{1,30}", user):
            raise ValueError("Invalid account")
        url = f"https://graph.facebook.com/v27.0/{user}/tags"
        params = {"fields": "id,caption,permalink,timestamp", "limit": limit}
    return url + "?" + urlencode(params), headers


def _decode(channel, row):
    links = []
    if channel == "youtube":
        data = row["snippet"]
        url = "https://www.youtube.com/watch?v=" + row["id"]["videoId"]
        title, text, stamp = (
            data["title"],
            data.get("description", ""),
            data["publishedAt"],
        )
    elif channel == "reddit":
        data = row["data"]
        url = "https://www.reddit.com" + data["permalink"]
        title, text = data["title"], data.get("selftext", "")
        stamp = datetime.fromtimestamp(float(data["created_utc"]), UTC).isoformat()
        links.append(data.get("url_overridden_by_dest") or data.get("url"))
    elif channel == "twitter":
        url = "https://x.com/i/status/" + row["id"]
        text, stamp = row["text"], row["created_at"]
        title = text[:220]
        links.extend(
            u.get("expanded_url")
            for u in row.get("entities", {}).get("urls", [])
            if isinstance(u, dict)
        )
    else:
        url, text, stamp = row["permalink"], row["caption"], row["timestamp"]
        title = text[:220]
    text, title = html.unescape(text[:3000]), html.unescape(title[:220])
    links.extend(re.findall(r'https://[^\s<>"\]]+', text))
    return url, title, text, stamp, links


def _article_links(links):
    for url in links:
        if not isinstance(url, str):
            continue
        url = url.rstrip(".,);!?")
        p = _public_parts(url)
        if (
            not p
            or _host_platform(p.hostname)
            or p.hostname in {"t.co", "bit.ly", "tinyurl.com"}
            or p.path in {"", "/"}
            or re.search(
                r"(?i)(?:token|secret|signature|api[_-]?key|password|auth)=", p.query
            )
        ):
            continue
        url = p._replace(fragment="").geturl()
        yield url
        return


def in_window(stamp, reference, hours):
    when = temporal_guard.normalize_timestamp(stamp)
    if when is None:
        return not hours
    if hours is None:
        hours = 48
    return when <= reference and (
        hours <= 0 or (reference - when).total_seconds() <= hours * 3600
    )


def fetch_signals(channel, target, limit, reference, hours):
    url, headers = _endpoint(channel, target[:180], limit)
    response = fetch_public_http(
        url,
        headers=headers,
        timeout=remaining_timeout(3.0),
        max_bytes=MAX_BYTES,
        max_redirects=0,
        max_attempts=1,
    )
    if response.status_code != 200:
        raise ProviderHTTPError(
            "Social API unavailable", endpoint="", status_code=response.status_code
        )
    data = json.loads(decode_bounded_http_body(response, max_bytes=MAX_BYTES))
    if (
        not isinstance(data, dict)
        or data.get("error")
        or (data.get("errors") and not data.get("data"))
    ):
        raise ValueError("Provider error")
    if channel == "reddit":
        rows = data["data"]["children"]
    elif channel == "youtube":
        rows = data["items"]
    elif channel == "twitter" and data.get("meta", {}).get("result_count") == 0:
        rows = []
    else:
        rows = data["data"]
    if not isinstance(rows, list):
        raise TypeError("Unexpected response")
    results, seen = [], set()
    for row in rows[: max(10, limit)]:
        try:
            url, title, text, stamp, links = _decode(channel, row)
            when = temporal_guard.normalize_timestamp(stamp)
            if (
                post_channel(url) != channel
                or url in seen
                or not title.strip()
                or not _matches(target, title + " " + text)
                or not when
                or not in_window(stamp, reference, hours)
            ):
                continue
            item = EvidenceItem(
                id="",
                channel=channel,
                canonical_url=url,
                title=title,
                snippet=text[:400],
                published_at=when.isoformat(),
                source_name=LABELS[channel],
                query_id="social_" + channel,
                query_class="social_api",
                query_text=target,
                content_depth="VIDEO_METADATA"
                if channel == "youtube"
                else "SOCIAL_POST",
                native_backend_id=channel + "_official_api",
                is_authenticated=True,
                source_role="DISCOVERY",
                source_tier="TIER_4",
                metadata={
                    "social_discovery": "official_api",
                    "virality_measured": False,
                    "layer2_eligible": False,
                    "read_success": False,
                    "honest_disclosure": "Official API preview only. No article, transcript or independent verification.",
                },
            )
            results.append((item, list(_article_links(links))))
            seen.add(url)
        except (
            KeyError,
            TypeError,
            ValueError,
            OverflowError,
            OSError,
            AttributeError,
        ):
            continue
        if len(results) >= limit:
            break
    return len(rows), results


def run_apis(channels, target, profile, deadline, reference, hours, service, output):
    """One bounded call per configured service, charged to the investigation."""
    end = min(deadline, time.monotonic() + 7)
    for channel in channels:
        record = QueryExecutionRecord(
            query_id="social_" + channel,
            channel=channel,
            query_text=target,
            query_class="social_api",
            phase="harvesting",
            provider_started=False,
        )
        output.query_records.append(record)
        output.channel_queries.setdefault(channel, []).append(
            {
                "query_id": record.query_id,
                "query_text": target,
                "query_class": "social_api",
            }
        )
        started = time.monotonic()
        results = []
        try:
            with public_request_phase("discovery"), acquisition_deadline(end):
                service.reserve_search(1)
                record.provider_started = True
                count, results = fetch_signals(
                    channel, target, profile.results_per_query, reference, hours
                )
                record.result_count_raw = count
                record.status = "SUCCESS" if results else "EMPTY"
        except ProviderHTTPError as exc:
            record.status = {
                401: "AUTH_REQUIRED",
                403: "ACCESS_DENIED",
                429: "RATE_LIMITED",
            }.get(exc.status_code, "FAILED")
        except TimeoutError:
            record.status = "TIMEOUT"
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            OSError,
            RuntimeError,
            RecursionError,
        ):
            # No provider payloads, headers, or exception text in report telemetry.
            record.status = "FAILED"
        record.latency_ms = round((time.monotonic() - started) * 1000)
        record.result_count_normalized = len(results)
        output.retrieval_trace["social_discovery"][channel] = record.status
        yield channel, results
