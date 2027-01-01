// Run with node tests/frontend/test_edition.js. The browser entry points are ES modules.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

function loadModule(name) {
  const contents = fs.readFileSync(path.join(__dirname, '../../frontend/edition', name));
  return import('data:text/javascript;base64,' + contents.toString('base64'));
}

async function run() {
  const { project, safeUrl, experiment } = await loadModule('report.js');
  const { example } = await loadModule('example.js');
  const { firstStatement } = await loadModule('missions.js');
  const sentence = 'An example company published its latest annual report.';
  assert.equal(firstStatement('# About us\n' + sentence + ' Extra text. '.repeat(400)), sentence);
  assert.ok(firstStatement('x'.repeat(5000)).length <= 420);
  const matched = project({ verification_status:'SOURCE_ATTRIBUTION', verdict:'TRUE',
    supporting_evidence:[{url:'https://example.org/about', text:sentence}] },'claim',sentence);
  assert.match(matched.headline, /supplied page/);
  assert.match(project({verification_status:'RETRIEVAL_FAILED'},'claim','x').headline, /retrieve/);
  assert.match(project({verification_status:'SERVICE_ERROR'},'claim','x').headline, /unavailable/);
  assert.match(project({evidence:[{url:'https://example.org',text:'About'}]},'topic','x').headline,/No dated/);
  const social = project({ unified_report: { social_signals: [
    { platform: 'reddit', title: 'Undated post', metadata: {alert_status:'RECENT_LEAD', alert_eligible:true} },
    { platform: 'twitter', title: 'Post', published_at: '2026-12-29T14:12:00Z',
      metadata: { alert_status:'RECENT_LEAD', alert_eligible:true, honest_disclosure:'Preview only' } },
    { platform: 'youtube', title: 'Clip', published_at: '2026-12-27T14:12:00Z',
      metadata: { alert_status:'HISTORICAL_DISCUSSION', alert_eligible:false } },
    { platform: 'instagram', title: 'Photo', published_at: '2026-12-28T14:12:00Z',
      metadata: { alert_status:'RECENT_LEAD', alert_eligible:false } },
  ] } }, 'topic', 'news');
  const leads = social.collections.get('Discussion');
  assert.deepEqual(leads.map(r => r.social.platform), ['X', 'Instagram', 'YouTube', 'Reddit']);
  assert.deepEqual(leads.map(r => r.social.status), ['Recent lead', 'Discussion', 'Earlier discussion', 'Undated']);
  assert.equal(leads[0].social.disclosure, 'Preview only');
  assert.equal(social.records.length, 0);
  assert.equal(social.lead, undefined);
  assert.match(social.headline, /no supporting records/);
  assert.equal(project({ social_signals: [ { platform: 'reddit', title: 'Discussion only' } ] },
    'topic', 'news').collections.get('Discussion').length, 1);
  const sample = example();
  const demo = project(sample, 'demo', sample._meta.query);
  const group = demo.groups[0];
  assert.equal(demo.records.length, 86);
  assert.equal(demo.passages.length, 412);
  assert.equal(group.all_source_ids.length, 28);
  assert.equal(demo.records.filter(r=>r.passages.some(p=>p.text.includes('completed'))).length,19);
  assert.equal(demo.records.filter(r=>!group.all_source_ids.includes(r.id)).length,58);
  assert.equal(demo.lead.id, 'record-0');
  assert.equal(demo.records[0].id, 'record-7');
  assert.equal(demo.saved, false);
  assert.deepEqual(experiment(demo, group), [
    { total: 3, remaining: 0 },
    { total: 1, remaining: 1 },
  ]);
  assert.equal(experiment(demo, { all_source_ids: ['record-1', null] }), null);
  assert.equal(experiment(demo, { all_source_ids: ['record-1', 'record-1'] }), null);
  assert.equal(experiment(project(sample, 'claim', ''), group), null, 'live links require capture identity');
  demo.claim.supporting_links[0].passage_offsets[1] += 1;
  assert.equal(experiment(demo, group), null, 'broken linkage must never display as zero');
  const duplicate = example();
  duplicate.evidence.primary.push({ evidence_id: 'record-0', url: 'https://unrelated.test/' });
  const ambiguous = project(duplicate, 'demo', '');
  assert.equal(ambiguous.byId.get('record-0'), null);
  assert.equal(ambiguous.passages[0].url, '');
  assert.equal(
    ambiguous.records.filter((row) => row.id === 'record-0').some((row) => row.passages.length),
    false,
  );

  const records = Array.from({ length: 86 }, (_, i) => ({
    evidence_id: 'r' + i,
    title: 'Shared headline',
    url: 'https://example.org/' + i,
  }));
  const passages = Array.from({ length: 412 }, (_, i) => ({
    passage_id: 'p' + i,
    evidence_id: 'r' + (i % records.length),
    text: 'Quoted passage ' + i,
  }));
  const data = {
    evidence: { primary: records },
    evidence_workbench: { passages },
    agent_intelligence: {
      recent_developments: [
        { evidence_id: 'missing', title: 'Unmatched', published_at: '2026-06-30' },
        { evidence_id: 'r0', title: 'Earlier', published_at: '2026-03-01' },
        { evidence_id: 'r1', title: 'Correction', published_at: '2026-03-02' },
      ],
    },
  };
  const large = project({ unified_report: data }, 'topic', 'Example');
  assert.equal(large.lead.title, 'Correction');
  assert.equal(large.collections.get('Reported items').length, 3);
  assert.equal(large.records.length, 86);
  assert.equal(large.passages.length, 412);
  assert.equal(large.passages[411].url, 'https://example.org/67');
  assert.equal(
    large.all.every((row, i) => row.key === i),
    true,
  );
  const weak = project(
    {
      verdict: 'TRUE',
      evidence: [
        {
          title: 'Lead only',
          text: 'Preview',
          url: 'https://example.org',
          extraction: { evidentiary_use: 'DISCOVERY_ONLY' },
        },
      ],
    },
    'claim',
    '',
  );
  assert.match(weak.headline, /No source-linked passage/);
  assert.equal(weak.lead, undefined);
  assert.equal(weak.records.length, 1);
  const failed = project({ verdict: 'TRUE', investigation_status: 'ACQUISITION_FAILED' }, 'claim', '');
  assert.match(failed.headline, /retrieve evidence/);
  assert.equal(safeUrl('javascript:alert(1)'), '');
  assert.equal(safeUrl('https://example:secret@example.org/'), '');
  assert.equal(safeUrl('https://example.org'), 'https://example.org/');

  const fe = (name) => fs.readFileSync(path.join(__dirname, '../../frontend', name), 'utf8');
  const indexHtml = fe('index.html');
  assert(!indexHtml.includes('Signal or noise?'), 'index.html should use clear onboarding copy');
  const researchHtml = fe('research-agent.html');
  assert(researchHtml.includes('/api/agent-reach/read'), 'research-agent.html must expose live Source Reader');
  assert(researchHtml.includes('aegis_pending_source_url'), 'research-agent.html must pass source URL handoff');
  const submitHtml = fe('submit.html');
  assert(submitHtml.includes('aegis_pending_source_url'), 'submit.html must consume source URL handoff');
  assert(!submitHtml.includes('stable microscopic wormholes'), 'submit.html presets must be real verifiable claims');
  const appJs = fe('edition/app.js');
  assert(!appJs.includes('consumer complaints and product safety notices'), 'BrandShield entity scans must not over-constrain explicit tasks');
  console.log('Edition projection, attribution and related coverage checks passed.');
}
run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
