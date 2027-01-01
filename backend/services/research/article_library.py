"""Bounded, permission-checked reading material, independent of verification."""
import hashlib
import html
import re
from contextvars import ContextVar
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit

current = ContextVar("article_library", default=None)
CHROME = re.compile(
    r"^(?:recommended (?:videos?|articles?|stories)|related (?:stories|articles)|"
    r"also read|advertisement|read more|skip to content|share this (?:story|article)|"
    r"accept all cookies|manage (?:your )?cookies|sign (?:in|up) (?:for|to) (?:our|the)|"
    r"subscribe (?:now|to our)|we use cookies (?:to|on)|follow us on|all rights reserved)"
    r"(?:\b.{0,160})?$", re.I)
WORDS = re.compile(r"[^\W_]+", re.UNICODE)
STOP = set("the a to of at is in on by an for after its from with new and as or news latest update updates".split())
TOPICS = {
    "Financials": r"\b(earnings|revenue|quarterly|profit|shares|dividend|funding)\b",
    "Products": r"\b(release|launch|launches|unveils|review|specifications|pricing)\b",
    "Policy": r"\b(regulators?|court|government|policy|legislation)\b",
    "Interviews": r"\b(interview|transcript|conversation)\b",
    "Background": r"\b(biography|history|profile|explainer)\b",
}


def digest(value):
    return hashlib.sha256(value.encode("utf8")).hexdigest()


def sentences(body):
    seen = set()
    for line in html.unescape(body).splitlines():
        line = re.sub(r"^(?:recommended videos?|advertisement|also read)\s*[:|–—-]?\s+(?=[A-Z])", "", line.strip(), flags=re.I)
        for part in re.split(r'(?<=[.!?।。])\s+(?=[A-Z0-9“"अ-ह])', " ".join(line.split())):
            if (len(part) < 38 or len(part) > 470 or part[-1] not in '.?!।。”"' or
                    CHROME.fullmatch(part) or re.search(r'<[^>]+>|https?://|[\w.+-]+@[\w.-]+', part)
                    or part.casefold() in seen):
                continue
            seen.add(part.casefold())
            yield part


def tokens(value):
    return set(WORDS.findall(value.casefold())) - STOP


def event_key(title, target):
    # Exact event anchors only. Preserve amounts, fiscal periods and negation.
    anchors = tokens(title) - tokens(target)
    numbers = re.findall(r"[$€₹$]?\d[\d,.]*%?", title)
    if len(anchors) < 4:
        return digest(title.casefold())
    return digest(" ".join(sorted(anchors)) + "|" + "|".join(numbers))


class Library:
    def __init__(self, initial=(), checkpoint=None, cancelled=None, identifier=None):
        self.rows = {row["id"]: row for row in initial}
        self.checkpoint = checkpoint
        self.cancelled = cancelled or (lambda: False)
        self.identifier = identifier
        self.failures = {}

    def capture(self, item, link, target):
        # link must come through harvesting._live_article and its excerpt gate.
        page = item.metadata.get("page_metadata") or {}
        parsed = urlsplit(item.canonical_url)
        pairs = [(k, v) for k, v in parse_qsl(parsed.query)
                 if k in {"id", "p", "article_id", "storyid"} and re.fullmatch(r"\d{1,16}", v)]
        url = urlsplit(link["url"])._replace(query=urlencode(sorted(pairs))).geturl()
        key = digest(url)
        if key in self.rows:
            return self.rows[key]
        title = html.unescape(link["title"])
        focus = tokens(target)
        passages = list(sentences(item.content))
        chosen = []
        for i in sorted(range(len(passages)), key=lambda n: (-len(focus & tokens(passages[n])), n)):
            if sum(len(passages[j]) for j in chosen) + len(passages[i]) <= 580:
                chosen.append(i)
            if len(chosen) == 4:
                break
        preview = [passages[j] for j in sorted(chosen)]
        fingerprint = digest(" ".join(passages).casefold() or item.content.casefold())
        event = event_key(title, target)
        duplicate = next((r["id"] for r in self.rows.values() if r["fingerprint"] == fingerprint), None)
        category = next((k for k, v in TOPICS.items() if re.search(v, title, re.I)), "Reporting")
        when = str(page.get("published_at") or page.get("date_published") or
                   getattr(item, "published_at", "") or "")[:40]
        now = datetime.now(timezone.utc)
        try:
            date = datetime.fromisoformat(when.replace("Z", "+00:00")).date()
            age = (now.date() - date).days
            recent = 0 <= age < 30
            when = date.isoformat() if age >= 0 else ""
        except ValueError:
            when, recent = "", False
        coverage = len(focus & tokens(title + " " + " ".join(preview))) / max(len(focus), 1)
        score = round(60 * coverage + 15 * bool(preview) + 10 * recent +
                      15 * bool(focus and focus <= tokens(title)))
        row = dict(link, title=title, id=key, url=url, published_at=when, collected_at=now.isoformat(),
                   category=category, language=str(page.get("language") or "")[:20],
                   passages=preview, fingerprint=fingerprint, duplicate_of=duplicate,
                   event_id=event, relevance=score, entity_coverage=round(coverage, 3),
                   author=str(page.get("author") or "")[:150], state="read" if preview else "metadata")
        self.rows[key] = row
        if self.checkpoint:
            self.checkpoint(row)
        return row

    def snapshot(self):
        items = list(self.rows.values())
        ranked = sorted((r for r in items if not r["duplicate_of"] and r["passages"] and
                         r["entity_coverage"] > 0), key=lambda r: (-r["relevance"], r["id"]))
        highlights, events, publishers = [], set(), set()
        for diverse in (True, False):
            for r in ranked:
                if len(highlights) >= 10 or r["event_id"] in events or (diverse and r["publisher"] in publishers):
                    continue
                highlights.append(r["id"])
                events.add(r["event_id"])
                publishers.add(r["publisher"])
        return {"version": 1, "items": items, "highlights": highlights, "unavailable": list(self.failures.values())}
