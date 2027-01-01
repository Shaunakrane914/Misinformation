"""
RSS Ingestion Service
Runs as an optional background task inside the FastAPI process.
Fetches financial/misinformation news from public Google News RSS feeds and
submits new headlines through ClaimIngestionAgent without double-inserting.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime
from urllib.parse import urlsplit
from typing import Dict, List, Optional, Set
from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException

import httpx

from backend.services.url_validator import validate_url_safe

logger = logging.getLogger(__name__)

RSS_FEEDS = [
    "https://news.google.com/rss/search?q=stock+market+crash+OR+bankruptcy+OR+fraud+OR+scandal&hl=en-IN&gl=IN&ceid=IN:en",
    "https://news.google.com/rss/search?q=misinformation+OR+fake+news+OR+hoax+OR+debunked&hl=en-US&gl=US&ceid=US:en",
    "https://news.google.com/rss/search?q=health+misinformation+OR+vaccine+misinformation+OR+medical+hoax&hl=en-US&gl=US&ceid=US:en",
]

# Optional direct publishers. Pair each feed with the expected article domain.
PUBLISHER_FEEDS = (
    ("https://timesofindia.indiatimes.com/rssfeedstopstories.cms", "timesofindia.indiatimes.com"),
    ("https://feeds.bbci.co.uk/news/rss.xml", "bbc.co.uk"),
    ("https://www.thehindu.com/feeder/default.rss", "thehindu.com"),
    ("https://www.cnbc.com/id/100727362/device/rss/rss.html", "cnbc.com"),
    ("https://www.indiatoday.in/rss/home", "indiatoday.in"),
    ("https://rss.nytimes.com/services/xml/rss/nyt/World.xml", "nytimes.com"),
    ("https://www.freepressjournal.in/stories.rss", "freepressjournal.in"),
    ("https://www.propublica.org/feeds/propublica/main", "propublica.org"),
)


def _publisher_items(url, domain):
    """One direct RSS request, at most two recent headlines. No body claims."""
    from backend.infrastructure.acquisition.network.http import fetch_public_http, decode_bounded_http_body
    from backend.services.research.source_registry import source_registry, source_body_scope
    from backend.services.research.temporal_guard import temporal_guard

    if (url, domain) not in PUBLISHER_FEEDS:
        return []
    with source_body_scope():
        response = fetch_public_http(url, max_redirects=0, max_attempts=1, timeout=5, max_bytes=MAX_FEED_BYTES)
    if response.status_code != 200:
        return []
    root = ET.fromstring(decode_bounded_http_body(response, max_bytes=MAX_FEED_BYTES))
    now = datetime.now(UTC)
    results = {}
    for entry in root.findall("./channel/item")[:60]:
        title = " ".join((entry.findtext("title") or "").split())[:400]
        link = (entry.findtext("link") or "").strip()
        if not title or len(link) > 1600 or "\\" in link or any(c.isspace() for c in link):
            continue
        try:
            parsed = urlsplit(link)
            host = (parsed.hostname or "").removeprefix("www.")
            if (parsed.scheme != "https" or "@" in parsed.netloc or parsed.port not in {None, 443}
                    or not (host == domain or domain == "bbc.co.uk" and host == "bbc.com")
                    or parsed.path in {"", "/"} or not source_registry.body_decision(link)["eligible"]):
                continue
            stamp = temporal_guard.normalize_timestamp(entry.findtext("pubDate"))
            if not stamp or not 0 <= (now - stamp).total_seconds() <= 48 * 3600:
                continue
            results[parsed._replace(fragment="").geturl()] = (stamp, title)
        except (TypeError, ValueError, OverflowError):
            continue
    ordered = sorted(results, key=lambda link: results[link][0], reverse=True)
    return [{"title": results[link][1], "link": link} for link in ordered[:min(2, max(0, MAX_ITEMS_PER_FEED))]]


INTERVAL_SECONDS = int(os.getenv("RSS_INTERVAL_SECONDS", "900"))
MAX_ITEMS_PER_FEED = int(os.getenv("RSS_MAX_ITEMS", "5"))
MAX_FEED_BYTES = 1_000_000

_active_tasks: Set[asyncio.Task] = set()
_worker_sem: Optional[asyncio.Semaphore] = None


def _get_worker_sem() -> asyncio.Semaphore:
    global _worker_sem
    if _worker_sem is None:
        _worker_sem = asyncio.Semaphore(2)
    return _worker_sem


def _parse_rss(xml_text: str) -> List[Dict[str, str]]:
    """Parse RSS XML and return bounded list of {title, link} dicts."""
    items: List[Dict[str, str]] = []
    try:
        root = ET.fromstring(xml_text)
        for item in root.findall(".//item"):
            title_el = item.find("title")
            link_el = item.find("link")
            if title_el is not None and title_el.text:
                items.append({
                    "title": title_el.text.strip(),
                    "link": link_el.text.strip() if link_el is not None and link_el.text else "",
                })
    except (ET.ParseError, DefusedXmlException) as e:
        logger.warning(f"[RSS] XML parse error: {e}")
    return items[:MAX_ITEMS_PER_FEED]


async def _fetch_feed(client: httpx.AsyncClient, url: str) -> List[Dict[str, str]]:
    safe, reason = validate_url_safe(url)
    if not safe:
        logger.warning(f"[RSS] Blocked unsafe feed URL: {reason}")
        return []
    try:
        async with client.stream("GET", url, timeout=15.0, follow_redirects=False) as response:
            response.raise_for_status()
            chunks: List[bytes] = []
            total = 0
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > MAX_FEED_BYTES:
                    logger.warning(f"[RSS] Feed exceeded {MAX_FEED_BYTES} byte cap: {url[:60]}")
                    break
                chunks.append(chunk)
            return _parse_rss(b"".join(chunks).decode("utf-8", errors="replace"))
    except Exception as e:
        logger.warning(f"[RSS] Failed to fetch {url[:60]}: {type(e).__name__}: {e}")
        return []


async def _submit_claim(_client: Optional[httpx.AsyncClient], title: str, link: str) -> bool:
    """Ingest a single headline via ClaimIngestionAgent (deduplicated) and dispatch worker."""
    from backend.agents.claim_ingestion_agent import ClaimIngestionAgent

    try:
        agent = ClaimIngestionAgent()
        result = await asyncio.to_thread(agent.ingest, claim_text=title, source_url=link)
        if not result.get("is_new", False):
            logger.debug(f"[RSS] Duplicate skipped: {title[:60]}")
            return False

        claim_id = str(result["claim_id"])
        logger.info(f"[RSS] Ingested new claim {claim_id}: {title[:70]}")

        task = asyncio.create_task(_run_worker(claim_id), name=f"rss-claim-{claim_id[:8]}")
        _active_tasks.add(task)
        task.add_done_callback(_active_tasks.discard)
        return True

    except Exception as e:
        logger.error(f"[RSS] Error submitting claim '{title[:60]}': {type(e).__name__}: {e}")
        return False


async def _run_worker(claim_id: str) -> None:
    """Run the async claim worker under bounded concurrency."""
    sem = _get_worker_sem()
    async with sem:
        try:
            from backend.workers.claim_worker import process_claim
            await process_claim(claim_id)
        except Exception as e:
            logger.error(f"[RSS] Worker error for {claim_id}: {type(e).__name__}: {e}")


async def rss_ingestion_loop() -> None:
    """Background loop fetching RSS feeds and submitting new claims every INTERVAL_SECONDS."""
    logger.info(f"[RSS] Ingestion loop started — interval={INTERVAL_SECONDS}s, feeds={len(RSS_FEEDS)}")
    direct = os.getenv("AEGIS_PUBLISHER_RSS", "false").lower() in {"1", "true", "yes"}
    cursor = 0
    await asyncio.sleep(30)

    try:
        while True:
            logger.info("[RSS] Starting ingestion cycle...")
            submitted = 0
            skipped = 0

            # Rotate one Indian and one international source each cycle. Do
            # not grow the headline queue when the optional feeds are enabled.
            remaining = max(0, MAX_ITEMS_PER_FEED) * len(RSS_FEEDS)
            batches = []
            if direct:
                for url, domain in PUBLISHER_FEEDS[cursor:cursor + 2]:
                    try:
                        batches.append(await asyncio.to_thread(_publisher_items, url, domain))
                    except Exception as error:
                        logger.warning("[RSS] Publisher unavailable %s (%s)", domain, type(error).__name__)
                cursor = (cursor + 2) % len(PUBLISHER_FEEDS)
            async with httpx.AsyncClient(headers={"User-Agent": "AegisProtocol/1.0"}) as client:
                for feed_url in RSS_FEEDS:
                    items = await _fetch_feed(client, feed_url)
                    logger.info(f"[RSS] Feed returned {len(items)} items: {feed_url[:60]}...")
                    batches.append(items)
                seen = set()
                for items in batches:
                    for item in items:
                        key = item["title"].casefold()
                        if not remaining or key in seen:
                            continue
                        remaining -= 1
                        seen.add(key)
                        ok = await _submit_claim(client, item["title"], item["link"])
                        if ok:
                            submitted += 1
                        else:
                            skipped += 1
                        await asyncio.sleep(2)

            logger.info(f"[RSS] Cycle complete — submitted={submitted} skipped(dup)={skipped}")
            await asyncio.sleep(INTERVAL_SECONDS)
    finally:
        for task in tuple(_active_tasks):
            task.cancel()
        if _active_tasks:
            await asyncio.gather(*tuple(_active_tasks), return_exceptions=True)
            _active_tasks.clear()
