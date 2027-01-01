"""Admit validated document/feed locators to the existing bounded reader."""
import hashlib
from urllib.parse import urlsplit

from backend.services.research.research_models import EvidenceItem


def planned_source_reads(plan, allowed_channels=None):
    """Planning is a read opportunity, never permission or article evidence.

    Only the planner's admitted, identical, validated web/rss READ actions enter
    this lane. The reader rechecks permissions, robots, DNS and all request caps.
    """
    if plan is None:
        return []
    actions = {action.action_id: action for action in plan.actions}
    blocked = {row.get('action_id') for row in plan.runtime_decisions
               if row.get('decision') in {'EXCLUDE', 'DEFER_TEMPORARY'}}
    result, seen = [], set()
    for channel, rows in plan.to_channel_queries().items():
        if channel not in {'web', 'rss'} or allowed_channels is not None and channel not in allowed_channels:
            continue
        for row in rows:
            action = actions.get(row.get('query_id'))
            if (not action or action.action_id in blocked or action.validation_status != 'VALID'
                    or action.operation != 'read' or (channel, row.get('operation'), row.get('query_text'), row.get('query_class')) !=
                    (action.channel, action.operation, action.query, action.source_category)):
                continue
            try:
                url = urlsplit(action.query)
                if url.scheme not in {'https', 'http'} or not url.hostname or url.username or url.password:
                    continue
            except ValueError:
                continue
            if action.query in seen:
                continue
            seen.add(action.query)
            result.append(EvidenceItem(id='planned_' + hashlib.sha256(action.query.encode()).hexdigest()[:16],
                canonical_url=action.query, title='Planned source document', channel=channel,
                query_id=action.action_id, query_class=action.source_category, query_text=plan.claim,
                content_depth='METADATA', source_domain=url.hostname,
                metadata={'source_plan_action_id': action.action_id,
                    'source_kind': 'VALIDATED_PLANNED_SOURCE_READ', 'source_family': action.source_family,
                    **({'discovery_kind': 'FEED_INDEX'} if channel == 'rss' or action.source_category == 'issuer_documents' else {}),
                    'publisher_basis': 'VALIDATED_SOURCE_PLAN_READ',
                    'planned_source_read': True, 'planning_is_not_evidence': True}))
            if len(result) >= 2:
                return result
    return result


def complementary_feeds(target, domain, topics, seeds, allowed_channels=None):
    """Small public feed rotation from the existing publisher directory.

    A feed is a discovery index, never a citation. The secured reader enforces
    the same permission, robots, DNS and network checks for every locator.
    """
    import re
    from backend.services.agent_reach.source_planner import PUBLISHER_FEEDS
    from backend.services.research.source_registry import source_registry
    if (allowed_channels is not None and 'rss' not in allowed_channels) or 'site:' in target.lower():
        return []
    if re.search(r'\b(india|indian|bengaluru|delhi|mumbai|kolkata|pune|chennai|kerala)\b', target, re.I) or (
            set(topics) & {'cricket', 'bollywood', 'regional_cinema'}):
        routes = ('indianexpress', 'hindustantimes', 'indiatoday', 'bbc_india', 'timesofindia', 'thehindu')
    elif set(topics) & {'technology', 'research', 'cybersecurity','semiconductors'} or re.search(
            r'\b(?:ai|chips?|technology|artificial intelligence|llms?|semiconductors?|software|smartphones?)\b', target, re.I):
        routes = ('verge', 'techcrunch', 'bbc_technology', 'guardian_world')
    elif domain in {'financial','brand'}:
        routes = ('bbc_business', 'prnewswire', 'verge', 'techcrunch')
    else:
        routes = ('guardian_world', 'bbc_world', 'aljazeera', 'techcrunch')
    seen = {urlsplit(seed.canonical_url).hostname for seed in seeds}
    result = []
    for key in routes:
        url = PUBLISHER_FEEDS[key]
        host = urlsplit(url).hostname
        if host in seen or not source_registry.body_decision(url)['eligible']:
            continue
        seen.add(host)
        result.append(EvidenceItem(id='feed_' + key, canonical_url=url, title='Publisher index',
            channel='rss', query_class='publisher_index', query_text=target, content_depth='METADATA',
            source_domain=host, metadata={'publisher_basis':'PUBLIC_FEED_DIRECTORY', 'publisher_hop':0,
            'discovery_kind':'FEED_INDEX', 'planning_is_not_evidence':True, 'authority_scope':'DISCOVERY_ONLY'}))
        if len(result) == 4:
            break
    return result
