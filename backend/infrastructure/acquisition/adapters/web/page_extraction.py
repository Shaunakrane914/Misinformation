"""Bounded observations from a fetched HTML page, never verified claims.

The caller owns the already-fetched, SSRF-validated document. Links and
publisher-declared JSON-LD are retained for inspection only; this module
neither follows them nor promotes them to independent corroboration.
"""

from __future__ import annotations

import json
import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit


try:
    import lxml  # noqa: F401
    _BS_PARSER = "lxml"
except ImportError:
    _BS_PARSER = "html.parser"

_CORRECTION_PATTERN = re.compile(
    r"\b(?:correction|editor['’]s note|updated on|retracted|retraction|withdrawn|clarification|corrigendum|erratum)\b",
    re.I,
)
_DECLARED_FIELDS = ("@type", "headline", "datePublished", "dateModified", "description")
_ARTICLE_TYPES = {"Article", "NewsArticle", "ReportageNewsArticle", "AnalysisNewsArticle", "BlogPosting", "ScholarlyArticle"}

# Retain leads for subject-aware ranking without enlarging any request/read
# budget. Dense newsroom menus must not consume the entire pre-ranking pool.
MAX_OBSERVED_LINKS = 600
MAX_OBSERVED_ANCHORS = 3000


def extract_reader_markdown(raw: str) -> dict:
    """Select an observed reader heading before the caller's display cap.

    Reader envelopes can put thousands of navigation characters before an
    article. Only a unique explicit heading matching the declared title permits
    skipping that preamble. No keyword-based sentence removal, inferred main
    body, or fabricated metadata. Keep a bounded raw capture and source hash.
    """
    result = {"text": raw, "page_metadata": {}, "raw_capture": {
        "text": raw[:100_000], "truncated": len(raw) > 100_000,
        "selection_method": "READER_MARKDOWN_OBSERVED",
        "source_text_chars": len(raw),
        "source_text_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
    }}
    marker = re.search(r"(?m)^Markdown Content:\s*\r?$", raw)
    if not marker:
        return result
    header = raw[:marker.start()]
    title_match = re.search(r"(?m)^Title: ([^\r\n]+)", header)
    if not title_match:
        return result
    title = title_match.group(1).strip()
    published = re.search(r"(?m)^Published Time: ([^\r\n]+)", header)
    start = marker.end()
    matches = []
    # Both ATX (#) and setext (underlined) headings are structural observations.
    headings = re.finditer(r"(?m)^(?:#{1,2}[ \t]+([^\r\n]+)|([^\r\n]+)\r?\n[=-]{3,}[ \t]*$)", raw[start:])
    normalize = lambda value: re.sub(r"\s+", " ", value.strip().strip("#* _")).casefold()
    for heading in headings:
        if normalize(heading.group(1) or heading.group(2)) == normalize(title):
            matches.append(start + heading.start())
    scope = "reader_body_unscoped"
    if len(matches) == 1:
        start = matches[0]
        scope = "reader_heading_match"
    result["text"] = raw[start:].strip()
    result["page_metadata"] = {"title": title[:500], "content_scope": scope,
                               "reader_declared_metadata_verified": False,
                               "reader_source_start": start}
    # Reader indexes still contain observed document links. Preserve them
    # before display truncation, as leads only; never infer body dates or trust.
    links, seen = [], set()
    for match in re.finditer(r"(?<!!)\[([^\]\r\n]{0,300})\]\((https?://[^\s)]+)\)", raw[marker.end():][:100_000]):
        url = _http_link("", match.group(2))
        if not url or url in seen:
            continue
        seen.add(url)
        row = {"url": url, "text": match.group(1)[:160],
               "verification": "UNVERIFIED_READER_LINK"}
        parsed = urlsplit(url)
        if (re.search(r"(?:^|/)search(?:-results)?/?$", parsed.path, re.I)
                and set(parse_qs(parsed.query)) & {"q", "s", "query", "search"}):
            row.update(kind="FEED_INDEX", basis="OBSERVED_READER_GET_SEARCH_LINK")
            if not row['text']:
                row['text'] = 'Observed publisher search results'
        links.append(row)
        if len(links) >= MAX_OBSERVED_ANCHORS:
            break
    links.sort(key=document_link_priority)
    result["page_metadata"]["observed_links"] = links[:MAX_OBSERVED_LINKS]
    if published:
        result["page_metadata"]["published"] = published.group(1).strip()[:100]
    result["raw_capture"]["selection_method"] = scope.upper()
    return result


def document_link_priority(link):
    """Prefer observed result/release documents over navigation and ratio indexes."""
    text, url = str(link.get("text") or ""), str(link.get("url") or "")
    # Compact issuer releases should get a read opportunity before large
    # auditor/financial statement bundles, without relaxing the byte limit.
    if re.search(r"press[-_. ]release|earnings[-_. ]release", text + " " + url, re.I):
        return -1
    if re.search(r"results for .*quarter|quarter.*ended|earnings.release|quarterly-results/.+/q[1-4]", text + " " + url, re.I):
        return 0
    if re.search(r"press.release|financial.statements|annual.report", text, re.I):
        return 1
    if re.search(r"quarter|results|filing|earnings|report|profit-loss|balance-sheet", text + " " + url, re.I):
        return 2
    return 3


def _publisher_fallback(soup, main):
    """Parse already acquired markup only. Reject ambiguous cards and hidden content."""
    if len(soup.find_all("h1", limit=2)) != 1 or soup.find("article"):
        return None
    markup = str(main or soup.body or soup)
    if len(markup) > 1_000_000:
        return None
    # Many newsrooms use generated classes. Look for stable data attributes or
    # one sustained prose block on a page explicitly described as an article.
    from bs4 import BeautifulSoup
    from scrapling import Selector
    from lxml.etree import ParserError, XMLSyntaxError
    try:
        doc = Selector(markup, huge_tree=False, adaptive=False)
    except (ValueError, ParserError, XMLSyntaxError):
        return None
    candidates = doc.css(
        '[data-testid="article-body"], [data-testid="story-body"], [data-component="article-body"], '
        '[data-module="ArticleBody"], [data-qa="article-body"], [data-type="article-body"], '
        '[data-article-body], .article__body, .article__content, .story__body, .post__body, '
        '.caas-body, .story-details, .articlebodycontent, .articleBody, #articleBody, #story-body'
    )
    if not candidates and soup.select_one('meta[property="og:type"][content="article"]'):
        candidates = doc.xpath("//div[count(p) >= 3] | //section[count(p) >= 3]")
    if len(candidates) != 1:
        return None
    node = candidates[0]
    if node.xpath("ancestor-or-self::*[@hidden or @aria-hidden='true' or self::nav or self::footer or self::aside or self::form or self::template]"):
        return None
    if node.css("article, form, [itemtype*='ItemList']"):
        return None
    block = BeautifulSoup(node.html_content, _BS_PARSER)
    for part in list(block.select("script, style, noscript, template, nav, footer, [hidden], [aria-hidden=true]")):
        if part.parent is not None:
            part.decompose()
    words = [len(p.get_text(" ", strip=True).split()) for p in block.find_all("p", limit=500)]
    if sum(n >= 12 for n in words) < 2 or sum(words) < 60:
        return None
    if _body_quality(block, "", "publisher_article_container")["link_text_ratio"] >= 0.2:
        return None
    return block.body or block


def _semantic_root(soup):
    """Use the same source scope for text and linked-document observations."""
    explicit = soup.select('[itemprop="articleBody"]')
    if len(explicit) == 1:
        return explicit[0], "article_body"
    main = soup.find("main") or soup.find(attrs={"role": "main"})
    articles = (main or soup).find_all("article")
    if len(articles) == 1 and (main is None or len(articles[0].get_text()) >= len(main.get_text()) * 0.5):
        return articles[0], "article"
    # Common static publishing containers are structural observations. Require
    # a unique container with paragraphs so a list of story cards cannot win.
    containers = (main or soup).select('.article-body, .article-content, .story-body, .story-content, .story-main-content, .entry-content, .post-content, .field--name-body, .artText, .article_body, .storyContent, .articleWrap, #contentdata, .content_wrapper, .article_content, .story_detail, .entry-body, .td-post-content, .article-txt, .art-content')
    containers = [node for node in containers if len(node.find_all("p")) >= 2]
    containers = [node for node in containers if not any(parent in containers for parent in node.parents)]
    if len(containers) == 1:
        return containers[0], "publisher_article_container"
    # WordPress themes may use an explicit hentry document with an inner
    # .entry body instead of <article>. Require one document and one heading;
    # an archive containing several story cards must never select one at random.
    entries = (main or soup).select('.hentry')
    if len(entries) == 1 and len(soup.find_all('h1')) == 1:
        bodies = entries[0].select('.entry')
        if len(bodies) == 1 and len(bodies[0].find_all('p')) >= 2:
            return bodies[0], "publisher_article_container"
    fallback = _publisher_fallback(soup, main)
    if fallback is not None:
        return fallback, "scrapling_article_container"
    if main is not None:
        return main, "main"
    return soup.body or soup, "body_fallback"


def extract_readable_page(soup) -> dict:
    """Select semantic document text without rewriting propositions.

    No network or model work. The separate raw text retains visible boilerplate
    for diagnosis. Only structural chrome is excluded; words such as 'scam',
    'not', 'correction' or 'cookie' never trigger prose deletion. Body fallback
    is explicitly weaker than an article/main selection, not full coverage.
    """
    from bs4 import BeautifulSoup

    declarations = _declared_json_ld(soup)
    original = BeautifulSoup(str(soup), _BS_PARSER)
    for node in original.select("script, style, noscript, template"):
        node.decompose()
    raw = " ".join(original.stripped_strings)
    # A collection page must keep all its stories; never pick a random card.
    root, scope = _semantic_root(original)
    for node in list(root.select(
        'nav, footer, script, style, noscript, template, form, button, input, select, svg, '
        '[role="navigation"], [role="contentinfo"], [role="search"], [hidden], [aria-hidden="true"]'
    )):
        if node.parent is not None:
            node.decompose()
    if scope == "body_fallback":
        # Strip top-level site chrome headers that do not contain the article's h1.
        for hdr in list(root.find_all("header")):
            if hdr.parent is not None and hdr.find("h1") is None:
                hdr.decompose()
    # Preserve headers/bylines, asides/corrections, table rows and inline
    # negation. Blank lines are presentation boundaries, never summarization.
    for node in list(root.find_all(("p", "h1", "h2", "h3", "h4", "li", "tr", "pre", "blockquote", "figcaption"))):
        node.insert_before("\n\n")
        node.insert_after("\n\n")
    blocks = [" ".join(part.split()) for part in re.split(r"\n\s*\n", root.get_text(" "))]
    text = "\n\n".join(block for block in blocks if block)
    method = "SCRAPLING_PUBLISHER_TEXT" if scope == "scrapling_article_container" else "DOM_SEMANTIC_TEXT"
    # Some legitimately accessible static pages expose the complete article
    # body in JSON-LD but only a short DOM shell. A description/headline never
    # substitutes for body text. Ambiguous distinct declarations are not used.
    declared_article = any(node.get("@type") in _ARTICLE_TYPES for node in declarations)
    prelim_quality = _body_quality(root, text, scope, declared_article=declared_article)
    bodies = list(dict.fromkeys(node["articleBody"] for node in declarations if node.get("articleBody")))
    if (len(bodies) == 1 and len(bodies[0].split()) >= 40
            and ((len(text.split()) < 80 and len(bodies[0].split()) > len(text.split()) * 2)
                 or (scope == "body_fallback" and prelim_quality["body_kind"] == "UNCLASSIFIED_PAGE"))):
        body = BeautifulSoup(bodies[0], _BS_PARSER)
        for hidden in body.select("script, style, noscript, template"):
            hidden.decompose()
        for node in body.find_all(("p", "h1", "h2", "h3", "li", "tr", "blockquote")):
            node.insert_before("\n\n")
            node.insert_after("\n\n")
        text = "\n\n".join(" ".join(value.split()) for value in re.split(r"\n\s*\n", body.get_text(" ")) if value.strip())
        scope, method = "declared_article_body", "PUBLISHER_JSONLD_ARTICLE_BODY"
    structure = observe_text_structure(text, [_text(node, 6000) for node in root.find_all(("h1", "h2", "h3", "h4"), limit=100)])
    speech = observe_published_address(soup, root, text, scope)
    language = str((soup.find('html') or {}).get('lang') or '')[:35]
    licences = list(dict.fromkeys(str(node.get('href')) for node in soup.select('a[rel~="license"], link[rel~="license"]')
                                  if str(node.get('href') or '').startswith('https://creativecommons.org/licenses/')))[:4]
    # A generic copyright notice is an observation, not an article-specific
    # exception to the separately reviewed source-use policy. Explicit reuse
    # exceptions and third-party-content reservations still require review.
    rights_notice = bool(re.search(r'\ball rights reserved\b', raw, re.I))
    rights_exception = bool(re.search(r'\b(?:not covered by (?:the |this )?(?:creative commons|licen[sc]e)|republished with permission)\b', raw, re.I)
        or re.search(r'\bthird.party (?:content|text|material|article).{0,180}\ball rights reserved\b', raw, re.I))
    return {"raw_text": raw, "text": text, **structure, "content_scope": scope,
            **({'published_address': speech} if speech else {}),
            **({'language': language, 'language_basis': 'CAPTURED_HTML_LANG'} if language else {}),
            **({'licence_urls': licences} if licences else {}),
            **({'rights_exception_observed': True} if rights_exception else {}),
            **({'rights_notice_observed': True} if rights_notice else {}),
            "selection_method": method, "extraction_method": method,
            "readable_word_count": len(text.split()), "readable_character_count": len(text),
            "readable_text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "body_quality": _body_quality(root, text, scope, declared_article=any(
                node.get("@type") in _ARTICLE_TYPES for node in declarations))}


def observe_published_address(soup, root, text, scope):
    """Bind a publisher's explicit author + editorial speech introduction.

    Title/name presence alone cannot attribute prose. Require one author, one
    editorial note explicitly identifying that author as the speaker of the
    following address, and a substantive body after that note. This retains
    source observations, not authenticated identity or independent truth.
    """
    if scope not in {'article_body', 'article', 'publisher_article_container', 'scrapling_article_container'}:
        return None
    authors = soup.select('.story-author-name, [rel="author"], [itemprop="author"] [itemprop="name"]')
    authors = list(dict.fromkeys(node.get_text(' ', strip=True) for node in authors))
    notes = root.select('aside.editors-note')
    if len(authors) != 1 or len(notes) != 1 or not re.fullmatch(r"[^\W\d_]+(?:[ .'-]+[^\W\d_]+){1,5}", authors[0]):
        return None
    paragraphs = notes[0].find_all('p', recursive=False)
    if len(paragraphs) != 1:
        return None
    intro = paragraphs[0].get_text(' ', strip=True)
    if (len(intro) > 1000 or not re.match(r'^' + re.escape(authors[0]) + r'\b', intro, re.I)
            or not re.search(r'\b(?:she|he|they|'+re.escape(authors[0])+r')\s+delivered the following (?:address|speech)\b', intro, re.I)
            or re.search(r'\b(?:excerpt|abridged|adapted|fictional|fabricated)\b', intro, re.I)):
        return None
    offset = text.find(intro)
    if offset < 0 or text.find(intro, offset + 1) >= 0:
        return None
    start = offset + len(intro)
    while start < len(text) and text[start].isspace():
        start += 1
    if len(text[start:].split()) < 100:
        return None
    if root.select('article.story-card') or re.search(r"(?m)^[A-Z][\w.'-]+(?:[ \t]+[A-Z][\w.'-]+){1,4}:\s", text[start:]):
        return None  # A mixed document or explicit second speaker needs turn boundaries.
    return {'speaker': authors[0], 'start': start, 'end': len(text),
            'intro_start': offset, 'intro_end': offset + len(intro),
            'source_text_sha256': hashlib.sha256(text.encode('utf-8')).hexdigest(),
            'basis': 'OBSERVED_AUTHOR_AND_EDITORIAL_ADDRESS_INTRODUCTION', 'identity_authenticated': False}


def _body_quality(root, text, scope, *, declared_article=False):
    """Observable extraction characteristics, not relevance or truth scores."""
    prose = [node.get_text(" ", strip=True) for node in root.find_all(("p", "blockquote"), limit=500)]
    link_chars = sum(len(node.get_text(" ", strip=True)) for node in root.find_all("a", limit=1000))
    total = max(1, len(root.get_text(" ", strip=True)))
    density = min(1.0, link_chars / total)
    article_scope = (scope in {"article", "article_body", "publisher_article_container", "scrapling_article_container", "declared_article_body"}
                     or (scope in {"main", "body_fallback"} and declared_article))
    # JSON-LD scope supplies an explicit body, not DOM paragraphs. The label
    # still describes an extraction observation, not acquired evidence quality.
    substantive = ((len(prose) >= 2 and sum(len(p.split()) >= 12 for p in prose) >= 2 and density < 0.35)
                   or scope == "declared_article_body")
    return {"paragraph_count": len(prose), "link_text_ratio": round(density, 4),
            "body_kind": "ARTICLE_BODY" if article_scope and substantive else "UNCLASSIFIED_PAGE",
            "basis": "OBSERVED_DOCUMENT_STRUCTURE", "evidence_qualified": False}


def observe_anchored_article_body(text, page):
    """Recover bounded prose spans when a page lacks an article DOM container.

    This consumes only an already-acquired capture and its exact observed
    heading offsets. A unique title heading, adjacent explicit byline/publication
    label and at least three substantial prose paragraphs are required. It does
    not infer the publisher's truth, publication timestamp or whole-page scope.
    Original text is never rewritten and unrelated story headings stop selection.
    """
    if not isinstance(page, dict) or page.get("content_scope") != "body_fallback" or not isinstance(text, str) or len(text) > 100_000:
        return None
    title = page.get("title")
    if not isinstance(title, str) or len(title.strip()) < 20:
        return None
    normalize = lambda value: " ".join(value.split()).casefold()
    headings = [row for row in page.get("text_blocks", []) if isinstance(row, dict)
                and row.get("role") == "HEADING" and type(row.get("start")) is int
                and type(row.get("end")) is int and 0 <= row["start"] < row["end"] <= len(text)]
    anchors = [row for row in headings if normalize(text[row["start"]:row["end"]]) == normalize(title)]
    if len(anchors) != 1:
        return None
    heading = anchors[0]
    blocks = list(re.finditer(r"\S[^\n]*(?:\n(?!\s*\n)[^\n]+)*", text[heading["end"]:]))
    if not blocks:
        return None
    byline = blocks[0]
    byline_text = byline.group().strip()
    _has_date_token = bool(re.search(
        r"\b(?:20\d{2}|Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b",
        byline_text, re.I,
    ))
    _explicit_byline = bool(re.fullmatch(
        r"(?:(?:Authored|Written)\s+)?By\s+.{2,100}?\s+(?:[|·]\s*)?(?:Published|Posted)\s*:.+",
        byline_text, re.I,
    ))
    _editorial_date_byline = bool(
        re.fullmatch(
            r"(?:[A-Z][a-z]+(?:\s+[A-Z]?[a-z]+){0,3}\s+(?:Desk|Bureau|Reporter|Correspondent|Team|Staff|Editor|News|Service)|[A-Z][a-z]+\s+[A-Z][a-z]+)\s*[,|·/-]?\s*"
            r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2},?\s+20\d{2}"
            r"(?:\s*(?:[/|·,-]|at)\s*\d{1,2}:\d{2}(?:\s*(?:AM|PM))?(?:\s+[A-Z]{2,5})?)?",
            byline_text, re.I,
        )
        and not re.search(r"\b(?:navigation|recommended|related|menu|more stories|read more)\b", byline_text, re.I)
    )
    if len(byline_text) > 300 or not _has_date_token or not (_explicit_byline or _editorial_date_byline):
        return None
    byline_end = heading["end"] + byline.end()
    # A bounded partial article is preferable to silently swallowing a sidebar
    # or a second story. Short photo labels do not interrupt the initial prose.
    heading_starts = {row["start"] for row in headings}
    prose_starts = [byline_end + row.start()
        for row in re.finditer(r"\S[^\n]*(?:\n(?!\s*\n)[^\n]+)*", text[byline_end:byline_end + 6000])
        if byline_end + row.start() not in heading_starts and len(row.group().split()) >= 12
        and re.search(r"[.!?][\"'’”]?$", row.group().rstrip())]
    first_prose = min(prose_starts, default=len(text))
    section_label = re.compile(r"^(?:related(?: stories| articles| news)?|more(?: stories| articles| news)?|read more|recommended(?: stories| articles)?|navigation|latest news)\s*[:|—-]?$", re.I)
    boundaries = [row["start"] for row in headings if row["start"] >= byline_end
                  and (row["start"] > first_prose or len(text[row["start"]:row["end"]]) >= 40
                       or section_label.fullmatch(text[row["start"]:row["end"]].strip()))]
    stop = min([len(text), byline_end + 6000, *boundaries])
    spans = []
    heading_starts = {row["start"] for row in headings}
    for match in re.finditer(r"\S[^\n]*(?:\n(?!\s*\n)[^\n]+)*", text[byline_end:stop]):
        value = match.group().rstrip()
        start = byline_end + match.start()
        if (start in heading_starts or len(value.split()) < 12
                or not re.search(r"[.!?][\"'’”]?$", value)
                or re.match(r"(?:Also read|Read more|Related(?: stories| articles)?|Recommended)\s*(?:[|:—-]|$)", value, re.I)):
            continue
        spans.append({"start": start, "end": start + len(value)})
    if len(spans) < 3 or sum(len(text[row["start"]:row["end"]].split()) for row in spans) < 80:
        return None
    return {"basis": "OBSERVED_CAPTURED_TITLE_BYLINE_PROSE_SPANS", "scope": "PARTIAL_ARTICLE_SPANS",
            "source_text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "title_heading": dict(heading), "byline_start": heading["end"] + byline.start(),
            "byline_end": byline_end, "spans": spans, "selection_end": stop,
            "publication_timestamp_inferred": False, "evidence_qualified": False}


def recovered_span_allowed(text, page, start, end):
    """Apply one exact captured-body boundary to all downstream consumers."""
    if (isinstance(page, dict) and isinstance(text, str)
            and type(start) is int and type(end) is int):
        blocks = page.get('text_blocks')
        for row in (blocks if isinstance(blocks, list) else [])[:100]:
            if (isinstance(row, dict) and row.get('role') == 'RELATED_LINK'
                    and type(row.get('start')) is int and type(row.get('end')) is int
                    and 0 <= row['start'] < row['end'] <= len(text)
                    and start < row['end'] and end > row['start']):
                return False  # A related headline remains a lead, never body evidence.
    if not isinstance(page, dict) or "article_body_recovery" not in page:
        return True
    recovery = page["article_body_recovery"]
    if (not isinstance(recovery, dict) or not isinstance(text, str)
            or type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text)
            or recovery.get("basis") != "OBSERVED_CAPTURED_TITLE_BYLINE_PROSE_SPANS"
            or recovery.get("source_text_sha256") != hashlib.sha256(text.encode("utf-8")).hexdigest()
            or not isinstance(recovery.get("spans"), list)):
        return False
    return any(type(row.get("start")) is int and type(row.get("end")) is int
        and 0 <= row["start"] <= start < end <= row["end"] <= len(text)
        for row in recovery["spans"][:50] if isinstance(row, dict))


def observe_text_structure(text, headings=()):
    """Exact captured spans, never inferred publication or effective dates."""
    blocks, dates = [], []
    known = {" ".join(value.split()) for value in (headings if isinstance(headings, (list, tuple)) else ()) if isinstance(value, str)}
    date_line = re.compile(r"^(?:(?:Published|Posted|Updated|Last updated)\s*:?\s*)?(?:(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+)?(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+20\d{2}(?:\s+\d{1,2}:\d{2}\s*(?:AM|PM)?(?:\s+[A-Z]{2,5})?)?$", re.I)
    for index, match in enumerate(re.finditer(r"\S[^\n]*(?:\n(?!\s*\n)[^\n]+)*", text)):
        value = match.group().rstrip()
        if " ".join(value.split()) in known and len(blocks) < 100:
            blocks.append({"start": match.start(), "end": match.start() + len(value), "role": "HEADING"})
        if index < 12 and len(dates) < 4 and date_line.fullmatch(value):
            meaning = ("DECLARED_PUBLICATION_LABEL" if re.match(r"Published|Posted", value, re.I) else
                       "DECLARED_UPDATE_LABEL" if re.match(r"Updated|Last updated", value, re.I) else "UNSPECIFIED_DATE_LABEL")
            dates.append({"text": value, "start": match.start(), "end": match.start() + len(value),
                "meaning": meaning, "independently_verified": False})
    return {"text_blocks": blocks, "date_observations": dates}


def observe_related_link_spans(text, page):
    """Retain exact link-label spans in an explicitly observed related widget.

    This preserves navigation structure through the raw pool without copying
    arbitrary page metadata or treating a linked headline as article prose.
    """
    if not isinstance(text, str) or not isinstance(page, dict):
        return []
    links, blocks = page.get('observed_links'), page.get('text_blocks')
    links = links if isinstance(links, list) else []
    blocks = blocks if isinstance(blocks, list) else []
    labels = {row.get('text') for row in links[:MAX_OBSERVED_LINKS]
              if isinstance(row, dict) and isinstance(row.get('text'), str) and row['text']}
    headings = {row.get('start') for row in blocks[:100]
                if isinstance(row, dict) and row.get('role') == 'HEADING' and type(row.get('start')) is int}
    spans, remaining = [], 0
    for match in re.finditer(r'\S[^\n]*(?:\n(?!\s*\n)[^\n]+)*', text):
        value = match.group().rstrip()
        if value in {'Related Stories', 'Related Articles'} and match.start() in headings:
            remaining = 6
        elif remaining and value in labels:
            spans.append({'start': match.start(), 'end': match.start() + len(value), 'role': 'RELATED_LINK'})
            remaining -= 1
            if len(spans) >= 30:
                break
        else:
            remaining = 0
    return spans


def _text(node, limit: int) -> str:
    return node.get_text(" ", strip=True)[:limit]


def _http_link(base_url: str, href: str) -> str:
    if len(href) > 1000:
        return ""
    try:
        parsed = urlsplit(urljoin(base_url, href.strip()))
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            return ""
        if parsed.username or parsed.password:
            return ""
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, ""))[:1000]
    except ValueError:
        return ""


def _declared_json_ld(soup) -> list[dict[str, str]]:
    declarations: list[dict[str, str]] = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}, limit=6):
        source = script.string or script.get_text()
        if not source or len(source) > 150_000:
            continue
        try:
            decoded = json.loads(source)
        except (TypeError, ValueError):
            continue
        nodes = decoded if isinstance(decoded, list) else [decoded]
        visited = 0
        while nodes and visited < 40:
            node = nodes.pop(0)
            visited += 1
            if not isinstance(node, dict):
                continue
            graph = node.get("@graph")
            if isinstance(graph, list):
                nodes.extend(graph[:30])
            for key in ("mainEntity", "mainEntityOfPage"):
                if isinstance(node.get(key), dict):
                    nodes.append(node[key])
            for candidate in [node]:
                if not isinstance(candidate, dict):
                    continue
                def _utf8_safe(value: str) -> str:
                    return value.encode("utf-8", "replace").decode("utf-8")

                observation = {
                    key: _utf8_safe(str(candidate[key]))[:300]
                    for key in _DECLARED_FIELDS
                    if isinstance(candidate.get(key), str) and candidate[key].strip()
                }
                author = candidate.get("author")
                if isinstance(author, dict) and isinstance(author.get("name"), str):
                    observation["author_name"] = _utf8_safe(author["name"])[:200]
                types = candidate.get("@type", [])
                types = [types] if isinstance(types, str) else types if isinstance(types, list) else []
                article_types = [value for value in types if value in _ARTICLE_TYPES]
                if article_types:
                    observation["@type"] = article_types[0]
                    if isinstance(candidate.get("articleBody"), str):
                        clean_body = _utf8_safe(candidate["articleBody"])
                        observation["articleBody"] = clean_body[:100_000]
                        observation["articleBody_truncated"] = len(clean_body) > 100_000
                    publisher = candidate.get("publisher")
                    if isinstance(publisher, dict) and isinstance(publisher.get("name"), str):
                        observation["publisher_name"] = _utf8_safe(publisher["name"])[:200]
                    observation["declaration_basis"] = "PUBLISHER_JSONLD_UNVERIFIED"
                if observation:
                    declarations.append(observation)
                if len(declarations) >= 12:
                    return declarations
    return declarations


def _declared_open_graph(soup) -> dict:
    og: dict[str, str] = {}
    for tag in soup.find_all("meta", limit=50):
        prop = str(tag.get("property") or "")
        name = str(tag.get("name") or "")
        content = tag.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        val = content.strip()[:500]
        if prop == "og:description" or name == "description":
            og.setdefault("og_description", val)
        elif prop == "og:site_name":
            og["site_name"] = val
        elif prop == "og:type":
            og["og_type"] = val
        elif name == "twitter:creator":
            og["twitter_creator"] = val
        elif name == "twitter:site":
            og["twitter_site"] = val
        elif prop == "article:section":
            og["article_section"] = val
    return og


def _publication_observations(soup, declarations):
    observations = []
    for node in soup.find_all("meta", limit=200):
        field = str(node.get("property") or node.get("name") or node.get("itemprop") or "")
        if field in {"article:published_time", "og:published_time", "citation_publication_date", "datePublished", "publish-date", "DC.date.issued"} and node.get("content"):
            observations.append({"value": str(node["content"])[:100], "source": "HTML_META:" + field})
    for node in soup.find_all("time", limit=30):
        if node.get("itemprop") == "datePublished" and node.get("datetime"):
            observations.append({"value": str(node["datetime"])[:100], "source": "HTML_TIME:datePublished"})
    for declaration in declarations:
        if declaration.get("@type") in _ARTICLE_TYPES and declaration.get("datePublished"):
            observations.append({"value": declaration["datePublished"][:100], "source": "JSONLD:datePublished"})
    if not observations:
        # One original story header, explicitly labeled PUBLISHED, supplies a
        # calendar date only. Ignore sidebar time elements and update labels;
        # never invent a timezone for its publisher-local datetime.
        headers = soup.select('article > .row .story-header')
        if len(headers) == 1 and len(headers[0].find_all('h1')) == 1:
            labels = headers[0].select('.story-published-info')
            if len(labels) == 1 and re.match(r'^PUBLISHED\b', labels[0].get_text(' ', strip=True), re.I):
                times = labels[0].select('time[datetime]')
                if len(times) == 1:
                    try:
                        day = datetime.strptime(times[0].get_text(' ', strip=True), '%B %d, %Y').date().isoformat()
                        if str(times[0]['datetime'])[:10] == day:
                            observations.append({'value': day, 'source': 'HTML_PUBLISHED_HEADER:calendar_date'})
                    except ValueError:
                        pass
    if not observations:
        # Observed newsroom layout: one article title, a sibling date and a
        # substantive sibling body. Do not promote arbitrary date lines,
        # related-card dates, update labels or footer clocks to publication.
        articles = soup.select('.article')
        if len(articles) == 1:
            article = articles[0]
            headings = article.select('h1.article-title')
            dates = article.select('.article-date')
            bodies = article.select('.article-body')
            if (len(headings) == len(dates) == len(bodies) == 1
                    and all(node.parent is article for node in [headings[0], dates[0], bodies[0]])
                    and len(bodies[0].find_all('p')) >= 2):
                children = list(article.children)
                value = dates[0].get_text(' ', strip=True)
                if (children.index(headings[0]) < children.index(dates[0]) < children.index(bodies[0])
                        and re.fullmatch(r'[A-Z][a-z]+ \d{1,2}, \d{4}', value)):
                    try:
                        day = datetime.strptime(value, '%B %d, %Y').date().isoformat()
                        observations.append({'value': day, 'source': 'HTML_ARTICLE_HEADER:article-date'})
                    except ValueError:
                        pass
    if not observations:
        articles = soup.find_all('article', limit=3)
        if len(articles) == 1 and len(articles[0].find_all('p')) >= 2:
            times = [
                t for t in articles[0].find_all('time', limit=8)
                if t.get('datetime') and not t.find_parent(('aside', 'footer', 'nav'))
                and re.match(r'^20\d\d-\d{2}-\d{2}', str(t.get('datetime')).strip())
            ]
            if len(times) == 1:
                observations.append({'value': str(times[0]['datetime']).strip()[:100], 'source': 'HTML_ARTICLE_TIME:datetime'})
    if not observations:
        next_dates = set()
        for script in soup.find_all('script', limit=40):
            if str(script.get('type') or '').lower() == 'application/ld+json':
                continue
            raw_script = script.string or script.get_text() or ''
            if 'publicationDateText' not in raw_script:
                continue
            for m in re.finditer(
                r'\\?"publicationDateText\\?"\s*:\s*\\?"([A-Z][a-z]+ \d{1,2}, 20\d\d)\\?"\s*,\s*\\?"pageType\\?"\s*:\s*\\?"Article\\?"',
                raw_script,
            ):
                try:
                    next_dates.add(datetime.strptime(m.group(1), '%B %d, %Y').date().isoformat())
                except ValueError:
                    pass
        if len(next_dates) == 1:
            observations.append({'value': next(iter(next_dates)), 'source': 'HTML_NEXT_DATA:publicationDateText'})
    return observations[:12]


def _publication_identity(value):
    """Normalize equivalent ISO timezone spellings, without inventing a zone."""
    val = value.strip()
    try:
        parsed = datetime.fromisoformat(val.replace("Z", "+00:00"))
        if parsed.tzinfo:
            parsed = parsed.astimezone(timezone.utc)
        return parsed.isoformat()
    except (ValueError, TypeError):
        pass
    m = re.match(r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})\s*([A-Za-z_]+/[A-Za-z_]+)$", val)
    if m:
        dt_str, tz_name = m.groups()
        try:
            from zoneinfo import ZoneInfo
            parsed = datetime.fromisoformat(dt_str).replace(tzinfo=ZoneInfo(tz_name)).astimezone(timezone.utc)
            return parsed.isoformat()
        except Exception:
            pass
    return val


def extract_observed_page_details(soup, endpoint: str) -> dict:
    """Extract small source-context samples from article/main, or body fallback."""
    root, content_scope = _semantic_root(soup)
    if root is None:
        return {"content_scope": "UNAVAILABLE", "observed_links": [], "tables": [],
                "quotations": [], "media_captions": [], "potential_corrections": [],
                "declared_structured_data": _declared_json_ld(soup),
                "declared_open_graph": _declared_open_graph(soup)}
    origin = (urlsplit(endpoint).hostname or "").lower()
    links: list[dict] = []
    by_url: dict[str, dict] = {}
    for anchor in root.find_all("a", href=True, limit=MAX_OBSERVED_ANCHORS):
        if anchor.find_parent(("nav", "footer")) or anchor.find_parent(attrs={"role": "navigation"}):
            continue
        href = _http_link(endpoint, str(anchor.get("href") or ""))
        if not href:
            continue
        text = _text(anchor, 160)
        if href in by_url:
            # Search cards commonly put an image-only anchor before the
            # headline anchor for the same URL. Keep the observed headline,
            # rather than freezing its first empty label into every child.
            if text and not by_url[href]["text"]:
                by_url[href]["text"] = text
            continue
        row = {
            "url": href,
            "text": text,
            "external_domain": (urlsplit(href).hostname or "").lower() != origin,
            "verification": "UNVERIFIED_PAGE_LINK",
        }
        links.append(row)
        by_url[href] = row
    # Document links often follow a large issuer menu. Preserve observed text
    # and URLs, but prioritize substantive documents within this bounded sample
    # rather than spending every slot on Home/Careers/contact links.
    links.sort(key=document_link_priority)
    links = links[:MAX_OBSERVED_LINKS]
    # Keep a separate, small navigation-discovery sample. These are hub leads,
    # not article text or verified ownership. A bounded same-publisher reader
    # may inspect them; never inject navigation into extracted body passages.
    discovery_links = []
    for node in soup.find_all("link", href=True, limit=100):
        rel = node.get("rel", [])
        if node.get("type", "").lower() in {"application/rss+xml", "application/atom+xml"} or "sitemap" in rel:
            href = _http_link(endpoint, str(node["href"]))
            if href:
                discovery_links.append({"url": href, "text": str(node.get("title") or "Observed publisher discovery index")[:160],
                                        "kind": "FEED_INDEX", "basis": "HTML_LINK_DECLARATION"})
        if len(discovery_links) >= 6:
            break
    for anchor in soup.select('nav a[href], footer a[href], [role="navigation"] a[href]')[:200]:
        title = _text(anchor, 160)
        href = _http_link(endpoint, str(anchor.get("href") or ""))
        if href and re.search(r"investor|financial results|newsroom|press releases|\bnews\b|\barchive\b|\bblog\b|scam|fraud alert|\brss\b|sitemap", title, re.I):
            discovery_links.append({"url": href, "text": title, "verification": "UNVERIFIED_NAVIGATION_LINK"})
        if len(discovery_links) >= 16:
            break
    tables = []
    for table in root.find_all("table", limit=3):
        rows = []
        for row in table.find_all("tr", limit=10):
            cells = row.find_all(("th", "td"), limit=6)
            if cells:
                rows.append([_text(cell, 120) for cell in cells])
        if rows:
            tables.append(rows)
    corrections = []
    search_forms = []
    for form in soup.find_all("form", limit=20):
        if str(form.get("method", "get")).lower() != "get":
            continue
        field = next((node for node in form.find_all("input", limit=15)
                      if node.get("name") in {"s", "q", "search", "query"} and node.get("type", "text").lower() in {"text", "search"}), None)
        action = _http_link(endpoint, str(form.get("action") or endpoint))
        if field is not None and action and (urlsplit(action).hostname or "").lower() == origin:
            search_forms.append({"action": action, "parameter": field["name"], "basis": "OBSERVED_PUBLIC_GET_FORM"})
        if len(search_forms) >= 1:
            break
    for node in root.find_all(("p", "aside"), limit=300):
        value = _text(node, 500)
        if _CORRECTION_PATTERN.search(value):
            corrections.append(value)
        if len(corrections) >= 3:
            break
    declarations = _declared_json_ld(soup)
    dates = _publication_observations(soup, declarations)
    result = {
        "content_scope": content_scope,
        "observed_links": links,
        "discovery_links": discovery_links,
        "search_forms": search_forms,
        "tables": tables,
        "quotations": [_text(node, 500) for node in root.find_all("blockquote", limit=5)],
        "media_captions": [_text(node, 300) for node in root.find_all("figcaption", limit=5)],
        "potential_corrections": corrections,
        "has_correction_or_retraction": bool(corrections),
        "declared_structured_data": declarations,
        "declared_open_graph": _declared_open_graph(soup),
        "publication_observations": dates,
        "parsed_html_sha256": hashlib.sha256(str(soup).encode("utf-8")).hexdigest(),
    }
    unique_dates = list(dict.fromkeys(row["value"] for row in dates))
    identities = {_publication_identity(value) for value in unique_dates}
    if unique_dates and len(identities) == 1:
        result["published"] = unique_dates[0]
        result["publication_time_source"] = ";".join(dict.fromkeys(row["source"] for row in dates))
    elif len(unique_dates) > 1:
        parsed_dts = []
        for v in identities:
            try:
                p = datetime.fromisoformat(v.replace("Z", "+00:00"))
                if p.tzinfo:
                    p = p.astimezone(timezone.utc)
                parsed_dts.append(p)
            except Exception:
                pass
        # A naive local declaration has no observed offset. Comparing it to an
        # aware timestamp raises TypeError; assigning UTC would invent metadata.
        # Keep the conflict and readable body instead of failing the whole read.
        comparable = len({p.tzinfo is not None for p in parsed_dts}) == 1
        if len(parsed_dts) == len(identities) and len(parsed_dts) >= 2 and comparable:
            if (max(parsed_dts) - min(parsed_dts)).total_seconds() <= 3 * 3600:
                result["published"] = unique_dates[0]
                result["publication_time_source"] = ";".join(dict.fromkeys(row["source"] for row in dates))
            else:
                result["publication_metadata_conflict"] = True
        else:
            result["publication_metadata_conflict"] = True
    headlines = list(dict.fromkeys(row["headline"] for row in declarations if row.get("@type") in _ARTICLE_TYPES and row.get("headline")))
    if len(headlines) == 1 and not soup.find("title"):
        result["title"] = headlines[0]
        result["title_source"] = "JSONLD:headline"
    return result
