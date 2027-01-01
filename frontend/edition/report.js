// One normalized read-only projection for Brief, the index and Trace.
// Never merge on a shared headline/domain or promote a preview into evidence.
export const list = (input) => (Array.isArray(input) ? input.filter(Boolean) : []);
export const plain = (input) => (typeof input === 'string' ? input.trim() : '');
const time = (input) => Date.parse(input) || 0;
const eligible = (row) =>
  row &&
  row.raw.extraction?.evidentiary_use !== 'DISCOVERY_ONLY' &&
  row.raw.evidentiary_use !== 'DISCOVERY_ONLY';
export const newest = (a, b) => time(b.date) - time(a.date);
export function dateLabel(value) {
  if (!plain(value)) return 'Undated';
  if (!time(value) || !value.includes(':')) return value;
  return (
    new Date(value).toLocaleString('en-GB', {
      day: 'numeric',
      month: 'short',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      timeZone: 'UTC',
    }) + ' UTC'
  );
}
export function safeUrl(value) {
  try {
    const url = new URL(value);
    if (['http:', 'https:'].includes(url.protocol) && !url.username && !url.password) return url.href;
  } catch {}
  return '';
}
const platformNames = new Map([
  ['twitter', 'X'], ['x', 'X'], ['reddit', 'Reddit'], ['youtube', 'YouTube'], ['instagram', 'Instagram'],
]);
function discussionInfo(raw) {
  const channel = plain(raw.platform || raw.channel).toLowerCase();
  const platform = platformNames.get(channel) || channel || 'Other';
  const meta = raw.metadata || {};
  const dated = Number.isFinite(Date.parse(raw.published_at || raw.timestamp || raw.published));
  const recent = dated && meta.alert_status === 'RECENT_LEAD' && meta.alert_eligible === true;
  const status = !dated ? 'Undated' : recent ? 'Recent lead'
    : meta.alert_status === 'HISTORICAL_DISCUSSION' ? 'Earlier discussion' : 'Discussion';
  return { platform, status, disclosure: plain(meta.honest_disclosure) };
}
function item(raw, kind, parent) {
  const r = typeof raw === 'string' ? { text: raw } : raw;
  const url = safeUrl(r.url || r.source_url || r.canonical_url || parent?.url);
  const publisher =
    plain(r.publisher_host) ||
    plain(r.publisher) ||
    plain(r.source?.name) ||
    plain(r.source?.publisher) ||
    plain(r.source?.domain) ||
    plain(r.source) ||
    parent?.publisher ||
    (url && new URL(url).hostname) ||
    plain(r.platform) ||
    'Unknown publisher';
  const text =
    plain(r.text) ||
    plain(r.passage) ||
    plain(r.statement) ||
    plain(r.relevant_excerpt) ||
    plain(r.snippet) ||
    plain(r.summary) ||
    plain(r.preview_excerpt) ||
    plain(r.content);
  const title =
    plain(r.title) ||
    plain(r.source_title) ||
    parent?.title ||
    text.split('\n')[0].slice(0, 150) ||
    publisher;
  return {
    raw: r,
    id: r.evidence_id || r.source_id || r.id,
    kind,
    publisher,
    title,
    url,
    text,
    date: plain(r.published_at) || plain(r.timestamp) || plain(r.published) || parent?.date || '',
    passages: [],
  };
}
const verdicts = new Map([
  ['TRUE', 'Supported by the returned evidence.'],
  ['SUPPORTED', 'Supported by the returned evidence.'],
  ['FALSE', 'Contradicted by the returned evidence.'],
  ['REFUTED', 'Contradicted by the returned evidence.'],
  ['MISLEADING', 'The context changes the claim.'],
  ['PARTIALLY_TRUE', 'Only part of the claim is supported.'],
  ['UNVERIFIED', 'The claim remains unverified.'],
  ['INSUFFICIENT_EVIDENCE', 'Too little evidence to assess this claim.'],
]);
export function project(data, mode, query) {
  const r = data.unified_report || data;
  const agent = r._meta?.agent || mode;
  const answer = r.processing_notes?.task_answer || {};
  const intelligence = r.agent_intelligence || {};
  const collections = new Map();
  const records = [];
  const add = (rows, kind) => list(rows).forEach((row) => records.push(item(row, kind)));
  add(r.evidence?.primary, 'Primary record');
  add(r.evidence?.independent, 'Other coverage');
  add(r.evidence?.community, 'Community');
  if (!records.length) add(data.evidence, 'Record');
  if (!records.length && !data.supporting_evidence?.length && !data.refuting_evidence?.length)
    add(data.sources, 'Source');
  const supporting = list(data.supporting_evidence).map((x) => item(x, 'Supporting evidence'));
  const contrary = list(data.refuting_evidence).map((x) => item(x, 'Contrary evidence'));
  const other = [...supporting, ...contrary];
  if (!records.length) records.push(...other);
  else if (other.length) collections.set('Claim evidence', other);
  const byId = new Map();
  for (const row of records) {
    if (row.id) byId.set(row.id, byId.has(row.id) ? null : row);
  }
  const passages = list(r.evidence_workbench?.passages).map((p) => {
    const parent = byId.get(p.evidence_id);
    const row = item(p, 'Published passage', parent);
    if (parent) parent.passages.push(row);
    return row;
  });
  const excerpts = [];
  for (const row of records) {
    const extraction = row.raw.extraction;
    if (extraction?.evidentiary_use === 'DISCOVERY_ONLY') continue;
    for (const p of list(extraction?.evidence_passages)) {
      if (!row.id || p.evidence_id !== row.id || !plain(p.text)) continue;
      const part = item(p, 'Source excerpt', row);
      excerpts.push(part);
      if (!row.passages.some((x) => x.raw.passage_id === p.passage_id && x.text === part.text))
        row.passages.push(part);
    }
  }
  for(const record of records){
    record.passages.sort((a,b)=>(a.raw.start??Infinity)-(b.raw.start??Infinity));
  }
  const put = (name, items) => {
    if (items.length) collections.set(name, items);
  };
  const extra = (name, items) =>
    put(
      name,
      list(items).map((x) => item(x, name)),
    );
  const reported = list(intelligence.recent_developments ?? data.recent_developments)
    .map((x) => {
      const parent = byId.get(x.evidence_id);
      const row = item(x, 'Reported item', parent);
      if (parent) row.passages = parent.passages;
      return row;
    })
    .sort(newest);
  records.sort(newest);
  collections.set('Records', records);
  put('Passages', passages);
  put('Source excerpts', excerpts);
  put('Reported items', reported);
  extra('Competitive context', intelligence.competitive_context ?? data.competitive_context);
  extra('Findings', r.finding_details?.length ? r.finding_details : r.findings);
  extra('Leads', r.discovery);
  const discussion = list(r.social_signals ?? data.social_signals).map(raw => ({
    ...item(raw, 'Discussion'), social: discussionInfo(raw),
  })).sort(newest);
  put('Discussion', discussion);
  extra('Previews', (r.scrape_showcase ?? data.scrape_showcase)?.scraped_sources);
  extra('Background', [
    ...list(intelligence.reference_background?.sources),
    ...list(intelligence.historical_background?.sources),
  ]);
  const all = [...new Set([...collections.values()].flat())];
  all.forEach((row, index) => (row.key = index));
  const observation = list(answer.observations).find((p) => p.passage_id && p.evidence_id);
  const cited =
    observation &&
    passages.find((p) => p.id === observation.evidence_id && p.raw.passage_id === observation.passage_id);
  const claim = list(r.allegation_matrix)[0];
  const resolve = (link) =>
    passages.find((p) => p.id === link.source_id && p.text === plain(link.passage_text));
  const challenge = contrary[0] || list(claim?.contradicting_links).map(resolve).find(Boolean);
  const topic = ['topic', 'trending'].includes(agent);
  const linked = (row) => eligible(row) && (!byId.has(row.id) || eligible(byId.get(row.id)));
  const usable = [...records, ...passages, ...other].filter(linked);
  const lead =
    (topic && reported.find((x) => time(x.date) && eligible(byId.get(x.id)) && eligible(x))) ||
    (linked(cited) && cited) ||
    supporting.find(linked) ||
    (linked(challenge) && challenge) ||
    passages.find(linked) ||
    records.find(linked);
  const inspectable = usable.some((x) => x.url && (x.text || x.passages.some((p) => linked(p) && p.text)));
  const saved = r._meta?.history_status === 'SAVED' && /^[\da-f-]{36}$/i.test(r._meta.investigation_id || '');
  const acquisition = r.processing_notes?.acquisition;
  const verification = data.verification_status || r.verification_status;
  const failed = (r.investigation_status || acquisition?.status) === 'ACQUISITION_FAILED';
  const verdict = plain(data.verdict || data.claim?.verdict).toUpperCase();
  const label = verdicts.get(verdict);
  const summary =
    plain(answer.summary) || plain(data.explanation) || plain(data.reasoning) || plain(r.summary);
  const gaps = list(answer.gaps).map(plain).filter(Boolean);
  let headline = label || 'Research findings';
  let detail = summary;
  if (mode === 'demo') {
    headline = r.summary;
    detail = gaps[0];
  } else if (verification === 'SYNTHESIS_UNAVAILABLE' || verification === 'SERVICE_ERROR') {
    headline = verification === 'SERVICE_ERROR' ? 'The research service was unavailable.' : 'The verifier could not assess the retrieved text.';
    detail = plain(data.explanation) || plain(r.summary) || 'No verdict was reached. Try again later.';
  } else if (verification === 'SOURCE_ATTRIBUTION' && inspectable) {
    headline = 'The supplied page contains this statement.';
    detail = plain(data.explanation) || plain(r.summary);
  } else if (failed || verification === 'RETRIEVAL_FAILED') {
    headline = 'Aegis couldn’t retrieve evidence.';
    detail = plain(acquisition?.message) || plain(data.explanation) || plain(r.summary) || 'The search could not establish an answer.';
  } else if (discussion.length && !records.length && !passages.length && !lead) {
    headline = 'Social posts surfaced, but no supporting records were found.';
    detail = 'These leads can help you follow the discussion. They do not establish the claim or show how widely it spread.';
  } else if (topic && !reported.some(row => time(row.date) && linked(row))) {
    headline = 'No dated reporting established a trend.';
    detail = 'Undated sources can provide background. They do not show what is happening now.';
  } else if (mode === 'link') {
    headline = lead?.title || 'Source text unavailable.';
  } else if (!inspectable && label && !['UNVERIFIED', 'INSUFFICIENT_EVIDENCE'].includes(verdict)) {
    headline = 'No source-linked passage to check this assessment.';
    detail =
      'The service returned “' +
      verdict.replaceAll('_', ' ').toLowerCase() +
      '”. Review Method for the supplied reasoning.';
  } else if (!label) {
    if (answer.task_passages === 0) headline = 'No cited passage answers this question.';
    else if (topic && reported.includes(lead)) headline = lead.title;
    else if (linked(cited)) headline = cited.title;
    else if (!lead && all.length) headline = 'No eligible source answers this question.';
    else if (!records.length && !passages.length) headline = 'No retained evidence for this search.';
    else if (verdict) headline = 'Assessment · ' + verdict.replaceAll('_', ' ').toLowerCase();
    else if (!summary) headline = 'Review the returned records.';
  }
  if (
    !failed &&
    mode !== 'demo' &&
    label &&
    list(r.allegation_matrix).length === 1 &&
    ((['TRUE', 'SUPPORTED'].includes(verdict) && claim.verdict === 'REFUTED') ||
      (['FALSE', 'REFUTED'].includes(verdict) && claim.verdict === 'SUPPORTED'))
  ) {
    headline = 'The assessments disagree.';
    detail = 'Claim assessment: ' + verdict + '. Proposition assessment: ' + claim.verdict + '. ' + detail;
  }
  return {
    r,
    data,
    mode,
    agent,
    query,
    summary,
    headline,
    detail,
    gaps,
    lead,
    records,
    collections,
    all,
    byId,
    passages,
    challenge,
    reported,
    saved,
    failed,
    claim,
    groups: list(r.corroboration_summary?.groups),
  };
}

// A zero is meaningful only if all group members and every link resolve.
export function claimRoles(report){
  const roles=new Map();
  return linkedCounts(report,new Set(),roles)?roles:new Map();
}

export function experiment(report, group) {
  const ids = new Set(list(group?.all_source_ids));
  if (ids.size !== group?.all_source_ids?.length) return null;
  if (!ids.size || [...ids].some((id) => !eligible(report.byId.get(id))))
    return null;
  return linkedCounts(report,ids,new Map());
}
function linkedCounts(report,ids,roles) {
  const claim=report.claim;
  if(!claim?.claim?.claim_id)return null;
  if (!Array.isArray(claim.supporting_links) || !Array.isArray(claim.contradicting_links)) return null;
  const seen = new Map(),
    counts = [];
  for (const links of [claim.supporting_links, claim.contradicting_links]) {
    let total = 0,
      remaining = 0;
    for (const link of links) {
      if (
        !link?.link_id ||
        link.claim_id !== claim.claim.claim_id ||
        !eligible(report.byId.get(link.source_id))
      )
        return null;
      if (link.temporal_match === false || link.is_corporate_denial) continue;
      const matches = report.passages.filter(
        (p) =>
          p.id === link.source_id &&
          p.raw.text === link.passage_text &&
          p.raw.start === link.passage_offsets?.[0] &&
          p.raw.end === link.passage_offsets?.[1] &&
          Number.isInteger(p.raw.start) &&
          p.raw.start >= 0 &&
          Number.isInteger(p.raw.end) &&
          p.raw.end > p.raw.start &&
          (report.mode === 'demo' ||
            (p.raw.captured_text_sha256 && p.raw.captured_text_sha256 === link.captured_text_sha256)),
      );
      if (matches.length !== 1) return null;
      const identity = counts.length + '-' + matches[0].key;
      if (seen.has(link.link_id)) {
        if (seen.get(link.link_id) !== identity) return null;
        continue;
      }
      seen.set(link.link_id, identity);
      roles.set(matches[0],counts.length?'Contradicts':'Supports');
      total++;
      if (!ids.has(link.source_id)) remaining++;
    }
    counts.push({ total, remaining });
  }
  return seen.size ? counts : null;
}
