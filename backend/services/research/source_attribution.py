"""Check narrowly scoped assertions against fresh public source text."""
from datetime import datetime
import re
import time
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from backend.infrastructure.acquisition.network.budget import acquisition_deadline

_LINK = re.compile(r'https?://[^\s<>"\x27]+', re.I)
_TRACKING_PARAMS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "fbclid", "gclid", "mc_cid", "mc_eid",
})


def _strip_tracking_query(url):
    if not url:
        return url
    try:
        parsed = urlsplit(url)
        if not parsed.query:
            return url
        pairs = parse_qsl(parsed.query, keep_blank_values=True)
        if pairs and all(k.lower() in _TRACKING_PARAMS for k, _ in pairs):
            return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", parsed.fragment))
    except ValueError:
        pass
    return url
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
    url = _strip_tracking_query(url)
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

    result = _capture(url)
    if not result:
        return None
    expected = (match["name"] + " is " + match["description"]).casefold()
    body = result.get("content") or result.get("markdown") or ""
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", body):
        quote = " ".join(sentence.split())
        if quote.removesuffix(".").casefold() == expected:
            return {"url": url, "text": quote, "source": host, "platform": "web",
                    "title": str(result.get("title") or host)}
    return None


def _capture(url):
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
    return result


# Discovery seeds are public documents, never cached answers. No date is
# inferred from a URL, publication timestamp, search snippet or title.
_MISSION_RECORDS = {
    "chandrayaan-3": "https://www.isro.gov.in/ISRO_EN/Release_of_Chandrayaan-3_science_data_to_the_Scientific_Community.html",
}
_AGENCIES = {"www.isro.gov.in", "www.nasa.gov", "science.nasa.gov", "www.esa.int"}
_DATE = r"(?:\d{1,2} [A-Za-z]{3,9} \d{4}|[A-Za-z]{3,9} \d{1,2},? \d{4})"
_LANDING = re.compile(
    r"(?:did )?(?:(?P<country>India['’]s) )?(?P<mission>[a-z][a-z0-9]{2,30}[- ]\d{1,3})"
    r"(?: mission)? (?:soft[- ])?land(?:ed)? on (?:the )?(?P<body>Moon|Mars) on (?P<date>" + _DATE + r")"
    r"[?.!]*(?: show me the original (?P<agency>ISRO|NASA|ESA) source[.!]?)?", re.I)


def _calendar_date(value):
    for fmt in ("%d %B %Y", "%B %d %Y", "%d %b %Y", "%b %d %Y"):
        try:
            return datetime.strptime(value.replace(",", ""), fmt).date()
        except ValueError:
            continue
    return None


def check_landing_date(claim, source_url):
    """Require a named mission, destination and a unique, completed landing."""
    match = _LANDING.fullmatch(" ".join(claim.split()))
    if not match:
        return None
    subject = match["mission"].casefold().replace(" ", "-")
    expected = _calendar_date(match["date"])
    url = _strip_tracking_query(source_url) or _MISSION_RECORDS.get(subject)
    if not expected or not url:
        return None
    try:
        parsed = urlsplit(url)
        host = parsed.netloc.lower()
        if (parsed.scheme != "https" or host not in _AGENCIES or parsed.query or parsed.fragment
                or (match["country"] and host != "www.isro.gov.in")
                or (match["agency"] and match["agency"].casefold() not in host.split("."))):
            return None
    except ValueError:
        return None
    result = _capture(url)
    if not result:
        return None
    sentences = re.split(r"(?<=[.!?])\s+|\n+", result.get("content") or result.get("markdown") or "")
    name = re.escape(subject).replace(r"\-", r"[- ]")
    destination = re.escape(match["body"])
    event = re.compile(
        r"(?:the )?(?:" + name + r"(?: mission| lander)?|(?P<anaphor>lander)) "
        r"(?:successfully )?(?:soft[- ])?landed on (?:"
        r"(?:the )?" + destination + r" on (?P<after>" + _DATE + r")|"
        r"(?P<before>" + _DATE + r")(?: at [a-z -]{1,65})? on (?:the )?" + destination + r")\.", re.I)
    observations = {}
    for i, raw in enumerate(sentences):
        sentence = " ".join(raw.split())
        found = event.fullmatch(sentence)
        if not found:
            continue
        if found["anaphor"]:
            previous = " ".join(sentences[i-1].split()) if i else ""
            if not re.fullmatch(r"(?:the )?" + name + r" mission consisted of [a-z ,()-]*\blander\b[a-z ,()-]*\.",
                                previous, re.I):
                continue
            sentence = previous + " " + sentence
        observed = _calendar_date(found["after"] or found["before"])
        if observed and len(sentence) <= 500:
            observations[observed] = sentence
    if len(observations) != 1:
        return None
    actual, quote = next(iter(observations.items()))
    return {"url": url, "source": host, "text": quote, "platform": "web",
            "title": result.get("title") or host, "matches": expected == actual,
            "observed": actual.isoformat(), "requested": expected.isoformat(),
            "source_selection": "supplied" if source_url else "curated agency record"}
