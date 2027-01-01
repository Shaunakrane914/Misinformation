"""Publisher discovery hints, not access grants or source-quality assertions.

Search selectors broaden the existing web route. They never supply an article
URL, override provider restrictions, or authenticate ownership/independence.
No dedicated third-party account, paid API, or credentials are introduced.
"""
from urllib.parse import urlsplit
import re


SOURCE_FAMILIES = {
    "india_reporting": ("thehindu.com", "theprint.in", "scroll.in", "indiatoday.in"),
    "india_business": ("financialexpress.com", "businesstoday.in", "thehindubusinessline.com", "cnbctv18.com"),
    "india_technology": ("inc42.com", "yourstory.com", "medianama.com", "gadgets360.com"),
    "public_health": ("cdc.gov", "nih.gov", "who.int", "icmr.gov.in"),
    "health_reporting": ("statnews.com", "bmj.com", "thelancet.com", "kffhealthnews.org"),
    "fact_checks": ("altnews.in", "factly.in", "factcheck.org", "politifact.com"),
    "elections_reporting": ("eci.gov.in", "prsindia.org", "sansad.in", "pib.gov.in"),
    "cyber_reporting": ("therecord.media", "thehackernews.com", "krebsonsecurity.com", "darkreading.com"),
    "incident_alerts": ("cert-in.org.in", "cisa.gov", "ncsc.gov.uk", "cyber.gov.au"),
    "energy_reporting": ("iea.org", "irena.org", "pv-magazine.com", "carbonbrief.org"),
    "chip_reporting": ("semiengineering.com", "tomshardware.com", "techpowerup.com", "eetimes.com"),
    "ai_research": ("arxiv.org", "spectrum.ieee.org", "technologyreview.com", "acm.org"),
    "cricket_reporting": ("espncricinfo.com", "cricbuzz.com", "icc-cricket.com", "bcci.tv"),
    "sport_reporting": ("olympics.com", "espn.com", "skysports.com", "sportstar.thehindu.com"),
    "film_reporting": ("hollywoodreporter.com", "indiewire.com", "screendaily.com", "thewrap.com"),
    "india_film": ("filmfare.com", "pinkvilla.com", "koimoi.com", "cinemaexpress.com"),
    "market_alerts": ("investor.gov", "finra.org", "sebi.gov.in", "rbi.org.in"),
    "india_safety": ("bis.gov.in", "fssai.gov.in", "consumeraffairs.gov.in", "cdsco.gov.in"),
    "general_reporting": ("reuters.com", "apnews.com", "bbc.com"),
    "financial_reporting": ("cnbc.com", "marketwatch.com", "business-standard.com"),
    "regional_reporting": ("theguardian.com", "dw.com", "aljazeera.com"),
    "technology_reporting": ("arstechnica.com", "techcrunch.com", "theverge.com"),
    "science_reporting": ("nature.com", "sciencedaily.com", "phys.org"),
    "consumer_safety": ("cpsc.gov", "recalls.gov", "gov.uk"),
    "enforcement_reports": ("justice.gov", "cbp.gov", "europol.europa.eu"),
    "consumer_protection": ("ftc.gov", "europa.eu", "accc.gov.au"),
}
DOMAIN_FAMILIES = {
    "financial": ("financial_reporting", "general_reporting", "regional_reporting"),
    "fact_check": ("fact_checks", "general_reporting", "regional_reporting"),
    "claims": ("fact_checks", "general_reporting", "regional_reporting"),
    "trending": ("technology_reporting", "science_reporting", "general_reporting"),
    "brand": ("enforcement_reports", "consumer_safety", "consumer_protection"),
    "personal": ("general_reporting", "technology_reporting", "regional_reporting"),
}

FAMILY_ANGLES = {
    "consumer_safety": r"recall|safety|defect|hazard",
    "enforcement_reports": r"counterfeit|enforcement|seizure|trademark|lawsuit",
    "consumer_protection": r"phishing|complaint|fraud|scam|refund",
    "science_reporting": r"research|study|scientific",
    "financial_reporting": r"earnings|financial|revenue|quarter",
}


def diversify_search_plan(rows, target, domain, limit, context=None):
    """Substitute bounded family searches for repeated generic channel queries.

    Validated source-plan actions retain their priority. Scoped queries inherit
    the task and temporal hints of an existing row, so a false-quote request
    cannot silently become a generic biography or a stale Trending search.
    Domains are discovery hints only; runtime web policy still governs reads.
    """
    rows = list(rows)
    if "site:" in target.casefold():
        return rows[:limit]
    families = DOMAIN_FAMILIES.get(domain, ())
    from backend.services.research.topic_context import infer_context
    context = context or infer_context(target, target, domain=domain)
    topics = set(context.topics)
    topical = {
        "cricket": ("cricket_reporting", "sport_reporting"),
        "sports": ("sport_reporting",),
        "bollywood": ("india_film", "film_reporting"),
        "regional_cinema": ("india_film",),
        "hollywood": ("film_reporting",),
        "film": ("film_reporting", "india_film"),
        "health": ("public_health", "health_reporting"),
        "politics": ("india_reporting", "elections_reporting"),
        "elections": ("elections_reporting", "india_reporting"),
        "false_quotes": ("fact_checks",),
        "viral_misinformation": ("fact_checks",),
        "synthetic_media": ("fact_checks", "technology_reporting"),
        "financial_misinformation": ("market_alerts", "financial_reporting"),
        "cybersecurity": ("incident_alerts", "cyber_reporting"),
        "semiconductors": ("chip_reporting", "technology_reporting"),
        "energy": ("energy_reporting", "science_reporting"),
        "technology": ("technology_reporting", "ai_research"),
        "research": ("science_reporting", "ai_research"),
        "finance": ("financial_reporting", "india_business"),
        "product_safety": ("consumer_safety", "india_safety"),
        "scams": ("consumer_protection", "fact_checks"),
    }
    if domain in {"trending", "personal", "claims", "fact_check", "financial"}:
        specific = [family for topic, group in topical.items() if topic in topics for family in group]
        if re.search(r"\b(?:viral claim|fact[ -]?check|viral hoax|debunked)\b", target, re.I):
            specific.insert(0, "fact_checks")
        if re.search(r"(?i)\b(india|indian|mumbai|delhi|bengaluru|nse|bse|inr)\b|₹|\.NS\b", target):
            specific.insert(0, "india_business" if domain == "financial" else
                            "india_technology" if "technology" in topics else "india_reporting")
        if domain in {"trending", "personal"}:
            families = ("general_reporting", "regional_reporting") if specific else ("general_reporting",)
        families = tuple(dict.fromkeys([*specific, *families]))
    if limit < 6 or not families:
        return rows[:limit]
    planned = [row for row in rows if row.get("source_plan_action_id")]
    ordinary = [row for row in rows if not row.get("source_plan_action_id")]
    templates, seen = [], set()
    for row in rows:
        text = row.get("query_text", "")
        if row.get("channel") not in {"web", "news", "rss"} or not text or text in seen:
            continue
        seen.add(text)
        if "site:" not in text.casefold():
            templates.append(row)
    reserve = min(len(families), max(0, limit - len(planned) - 2), 2 if limit < 10 else 3)
    if not templates or not reserve:
        return rows[:limit]
    selected = (planned + ordinary)[:limit - reserve]
    for index, family in enumerate(families[:reserve]):
        angle = FAMILY_ANGLES.get(family)
        # A recall authority hint should not accidentally inherit an unrelated
        # impersonation query merely because it occupied the next list index.
        # Select only existing user/task queries; never add an unrequested task.
        matching = [row for row in templates if angle and re.search(angle, row["query_text"], re.I)]
        template = matching[0] if matching else templates[index % len(templates)]
        # Existing user/site restrictions take precedence over our expansion.
        if "site:" in template["query_text"].casefold():
            continue
        selector = " OR ".join("site:" + host for host in SOURCE_FAMILIES[family])
        selected.append({**{key: value for key, value in template.items()
                            if key not in {"source_plan_action_id", "source_plan_action_ids"}},
                         "channel": "web", "query_id": "family_" + family,
                         "query_text": template["query_text"] + " (" + selector + ")",
                         "basis": "PUBLISHER_FAMILY_DISCOVERY_HINT", "source_family": family})
    # A skipped hint must not reduce the original request's search opportunity.
    for row in rows:
        if len(selected) >= limit:
            break
        if row not in selected:
            selected.append(row)
    hints = [row for row in selected if row.get("source_family")]
    base = [row for row in selected if not row.get("source_family")]
    insertion = min(len(base), len(planned) + 2)
    return (base[:insertion] + hints + base[insertion:])[:limit]


def publisher_host(url):
    """Observed host grouping only, not registrable ownership or corroboration."""
    try:
        host = (urlsplit(url or "").hostname or "").casefold()
        return host.removeprefix("www.")
    except ValueError:
        return ""
