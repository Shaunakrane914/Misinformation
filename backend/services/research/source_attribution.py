"""Narrow checks of what a named publisher says about itself, never general entailment."""
import re
import time
from urllib.parse import urlsplit

from backend.infrastructure.acquisition.network.budget import acquisition_deadline

_LINK = re.compile(r'https?://[^\s<>"\x27]+', re.I)
_DESCRIPTION = re.compile(
    r'(?P<name>[a-z][a-z0-9-]{1,62}) describes itself as (?P<description>[^.!?\n]{8,220}?)'
    r'(?: on its about page)?(?: at)?[.?! ]*', re.I)


def split_source(text, explicit=None):
    """Keep the URL path case intact. Do not guess between competing targets."""
    matches = _LINK.findall(text)
    if len(matches) == 1:
        link = matches[0].rstrip(".,;!?)]")
        if len(link) <= 2048 and (not explicit or explicit.strip() == link):
            # Only detach a trailing citation, never rewrite an embedded subject.
            before, _, after = text.rpartition(link)
            if before.strip() and not after.strip(".,;!?)] "):
                cleaned = re.sub(r"(?:\s+(?:at|source:?|see))?\s*[\[(]?$", "", before, flags=re.I)
                if len(cleaned.strip()) >= 5:
                    return cleaned.strip(), link
    return text, explicit


def check_description(text, url):
    if not url:
        return None
    match = _DESCRIPTION.fullmatch(" ".join(text.split()))
    if not match:
        return None
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower().removeprefix("www.")
        if (parsed.scheme != "https" or parsed.username or parsed.password or parsed.port
                or parsed.query or parsed.fragment or parsed.path.rstrip("/").lower() != "/about"
                or host.split(".")[0] != match["name"].lower() or host.count(".") != 1):
            return None
    except ValueError:
        return None

    from backend.services.agent_reach import agent_reach_service
    try:
        with acquisition_deadline(time.monotonic() + 10):
            result = agent_reach_service.read(url, max_chars=50000)
    except Exception:
        return None
    if result.get("status") != "success" or result.get("url") != url:
        return None
    transport = result.get("transport") or {}
    final = transport.get("endpoint") or transport.get("final_url") or transport.get("final_endpoint") or url
    if final != url or any(hop != url for hop in transport.get("redirect_chain") or []) or result.get("fallback_used"):
        return None
    expected = (match["name"] + " is " + match["description"]).casefold()
    body = result.get("content") or result.get("markdown") or ""
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", body):
        quote = " ".join(sentence.split())
        if quote.removesuffix(".").casefold() == expected:
            return {"url": url, "text": quote, "source": host, "platform": "web",
                    "title": str(result.get("title") or host)}
    return None
