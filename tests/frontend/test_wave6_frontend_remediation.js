'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.resolve(__dirname, '../..');
const fe = name => fs.readFileSync(path.join(root, 'frontend', name), 'utf8');

function checkSecurityHeaders() {
  const headers = fe('_headers');
  assert(headers.includes('Content-Security-Policy:'), '_headers must set Content-Security-Policy');
  assert(headers.includes("object-src 'none'"), 'CSP must disallow object-src');
  assert(headers.includes("base-uri 'self'"), 'CSP must lock base-uri');
  assert(headers.includes("frame-ancestors 'self'"), 'CSP must lock frame-ancestors');
  assert(headers.includes('Strict-Transport-Security:'), '_headers must set HSTS');
}

function checkThemeCss() {
  const css = fe('aegis-theme.css');
  assert(!css.includes("@import url('https://fonts.googleapis.com"), 'aegis-theme.css must not use render-blocking Google Fonts @import');
  for (const token of ['--cyan:', '--accent-cyan:', '--font-display:', '--bg-card:', '--border-color:']) {
    assert(css.includes(token), `aegis-theme.css must define ${token}`);
  }
  for (const cls of ['.ae-badge-amber', '.ae-badge-cyan', '.ae-skip-link', '.hero-intent-btn']) {
    assert(css.includes(cls), `aegis-theme.css must define ${cls}`);
  }
  assert(css.includes('overflow-x: clip'), 'html/body must use overflow-x: clip instead of hidden');
  assert(/@media\s*\(max-width:\s*1080px\)/.test(css), 'Navbar must collapse cleanly at 1080px to prevent 1024px clipping');
}

function checkNavJs() {
  const nav = fe('aegis-nav.js');
  assert(nav.includes('ae-skip-link'), 'aegis-nav.js must inject a skip-to-main-content link');
  assert(nav.includes('#main-content'), 'Skip link must target #main-content');
  assert(nav.includes('window.safeEvidenceUrl'), 'aegis-nav.js must expose shared window.safeEvidenceUrl');
  assert(!nav.includes('window.createAgentProgressBar'), 'Dead unused window.createAgentProgressBar must be removed');
  assert(/window\.escapeHtml = function\(str\) \{[\s\S]*?\n  \};/.test(nav), 'Preserve window.escapeHtml extraction contract');
  // Avoid duplicating "Verify a Claim" in both nav pill list and right CTA
  const pagesBlock = nav.match(/const pages = \{[\s\S]*?\};/);
  assert(pagesBlock && !pagesBlock[0].includes("verify:"), 'Nav links list must not duplicate right-side Verify a Claim CTA');
}

function checkForensicExplorer() {
  const source = fe('forensic-explorer.js');
  const ctx = vm.createContext({ window: {}, URL });
  vm.runInContext(source, ctx);
  const explorer = new ctx.window.ForensicExplorer(null);

  // 1. Unsafe javascript: URLs must never appear in href attributes
  const sourcesHtml = explorer.renderSourcesTab([
    { title: 'Malicious', url: 'javascript:alert(1)', domain: 'evil.test', snippet: 'text' },
    { title: 'Safe', url: 'https://example.org/doc', domain: 'example.org', snippet: 'safe text' },
  ]);
  assert(!sourcesHtml.includes('href="javascript:'), 'renderSourcesTab must block javascript: URLs');
  assert(sourcesHtml.includes('href="https://example.org/doc"'), 'renderSourcesTab must keep safe https URLs');
  assert(sourcesHtml.includes('<button type="button" class="fe-s-header"'), 'Source drawer trigger must be a keyboard-accessible button');

  const primaryHtml = explorer.renderPrimariesTab([
    { title: 'Bad Primary', url: 'data:text/html,boom', domain: 'bad.test' },
  ]);
  assert(!primaryHtml.includes('href="data:'), 'renderPrimaryTab must block data: URLs');

  // 2. Graph tab must render dynamic nodes/edges (not hardcoded 5-node static SVG)
  const attack = '<img src=x onerror=alert(1)>';
  const graphHtml = explorer.renderGraphTab({
    nodes: [
      { id: 'n1', label: `Custom Claim ${attack}`, type: 'claim' },
      { id: 'n2', label: 'SEBI Circular 2026', type: 'primary' },
      { id: 'n3', label: 'Syndicated Wire', type: 'secondary' },
    ],
    edges: [
      { source: 'n2', target: 'n1', relation: 'REFUTES' },
      { source: 'n3', target: 'n1', relation: 'CITES' },
    ],
  });
  assert(graphHtml.includes('SEBI Circular 2026'), 'renderGraphTab must render real node labels');
  assert(graphHtml.includes('REFUTES'), 'renderGraphTab must render real edge relations');
  assert(!graphHtml.includes('Source Group A'), 'renderGraphTab must not hardcode fake "Source Group A" nodes');
  assert(!graphHtml.includes(attack), 'renderGraphTab must escape node labels');
}

function checkAegisGraphsAndTransformer() {
  const AegisGraphs = require(path.join(root, 'frontend/aegis-graphs.js'));
  const IntelligenceTransformer = require(path.join(root, 'frontend/intelligence-transformer.js'));

  const mount = () => ({ innerHTML: '', querySelectorAll: () => [] });
  const radar = mount();
  AegisGraphs.renderEpistemicRadar(radar, { relevance: 0.8, source_quality: 0.7 });
  assert(!radar.innerHTML.includes('Reported statements and quotations are subject to attribution review'),
    'Epistemic radar must not copy-paste Personal Watch quote disclaimer');

  const funnel = mount();
  AegisGraphs.renderEvidenceFunnel(funnel, { raw_candidates: 10, deep_read: 4 });
  assert(!funnel.innerHTML.includes('Reported statements and quotations are subject to attribution review'),
    'Evidence funnel must not copy-paste Personal Watch quote disclaimer');

  const disp = mount();
  AegisGraphs.renderChannelDispersion(disp, { regulatory_pct: 50, news_pct: 50, social_pct: 0, web_pct: 0, total_items: 2 });
  assert(!disp.innerHTML.includes('Reported statements and quotations are subject to attribution review'),
    'Channel dispersion must not copy-paste Personal Watch quote disclaimer');

  const inrVol = mount();
  AegisGraphs.renderVolatilityChart(inrVol, {
    currency: 'INR',
    history: [{ val: 950, time: 'T1' }, { val: 980, time: 'T2' }],
  });
  assert(inrVol.innerHTML.includes('₹950.00'), 'Volatility chart must format INR with ₹ when currency is INR');

  const deck = mount();
  AegisGraphs.renderSplitCommandDeck(deck, [
    { title: 'Item 1', text: 'Body', url: 'javascript:alert(1)' },
  ]);
  assert(!deck.innerHTML.includes('href="javascript:'), 'SplitCommandDeck must reject javascript: URLs');
  assert(deck.innerHTML.includes('<button type="button" class="ae-deck-item'), 'SplitCommandDeck items must be keyboard-accessible buttons');

  const indian = IntelligenceTransformer.enrich({
    evidence: [
      { url: 'https://www.sebi.gov.in/orders/order-123.html' },
      { url: 'https://www.bseindia.com/xml-data/corpfiling/1.pdf' },
      { url: 'https://www.livemint.com/markets/story.html' },
      { url: 'https://economictimes.indiatimes.com/markets/story.cms' },
    ],
  });
  assert.equal(indian.channel_dispersion.regulatory_pct, 50, 'SEBI/BSE must classify as regulatory');
  assert.equal(indian.channel_dispersion.news_pct, 50, 'Livemint/Economic Times must classify as news');
}

async function checkCancelableResearchClient() {
  const client = require(path.join(root, 'frontend/agent-research-client.js'));
  class El {
    constructor() { this.value = null; this.textContent = ''; this.hidden = false; this.disabled = false; this.listeners = {}; }
    removeAttribute(name) { if (name === 'value') this.value = null; }
    addEventListener(ev, fn) { this.listeners[ev] = fn; }
    click() { if (this.listeners.click) this.listeners.click(); }
  }
  const nodes = new Map();
  const mount = {
    innerHTML: '',
    querySelector(key) { if (!nodes.has(key)) nodes.set(key, new El()); return nodes.get(key); },
    appendChild() {},
  };
  global.document = { querySelector: () => mount };
  try {
    const progress = client.createProgress(mount, { title: 'Cancelable run' });
    assert(mount.innerHTML.includes('data-r-cancel'), 'Progress bar must render a Cancel button');
    assert.equal(typeof progress.cancel, 'function', 'Progress object must expose cancel()');

    let aborted = false;
    const runPromise = client.run('/api/scout/analyze', { ticker: 'INFY' }, progress, {
      fetch: async (url, opts) => {
        if (url.endsWith('healthz')) return Response.json({ status: 'ok' });
        return new Promise((_resolve, reject) => {
          opts.signal.addEventListener('abort', () => {
            aborted = true;
            reject(new DOMException('cancelled', 'AbortError'));
          });
          setTimeout(() => progress.cancel(), 10);
        });
      },
    });
    await assert.rejects(runPromise, /cancelled by user/i);
    assert(aborted, 'Cancel must abort the in-flight fetch signal');
  } finally {
    delete global.document;
  }
}

function checkUnifiedReportExports() {
  const mod = require(path.join(root, 'frontend/unified-report-renderer.js'));
  assert.equal(typeof mod.buildMarkdownReport, 'function', 'Must export buildMarkdownReport');
  assert.equal(typeof mod.buildPrintableHtmlReport, 'function', 'Must export buildPrintableHtmlReport');

  const sample = {
    _meta: { agent: 'claim_verifier', query: 'Test <script>bad</script> claim', generated_at: '2026-10-20T00:00:00Z' },
    verdict: { verdict: 'INSUFFICIENT_EVIDENCE', reasoning: 'No primary source found.' },
    summary: 'Insufficient evidence retrieved.',
    findings: ['Finding A'],
    evidence: {
      primary: [{ title: 'Official Filing', url: 'https://sec.gov/filing/1', snippet: 'Revenue was $10B.' }],
      independent: [{ title: 'Bad Link', url: 'javascript:alert(1)', snippet: 'Ignored URL' }],
    },
  };
  const mount = { innerHTML: '', querySelectorAll: () => [], querySelector: () => null };
  mod.renderUnifiedReport(mount, sample);
  assert(mount.innerHTML.includes('id="urBtnExportMd"'), 'Toolbar must include Markdown export button');
  assert(mount.innerHTML.includes('id="urBtnExportHtml"'), 'Toolbar must include Printable HTML briefing button');

  const md = mod.buildMarkdownReport(sample);
  assert(md.includes('https://sec.gov/filing/1'));
  assert(!md.includes('javascript:alert(1)'));

  const html = mod.buildPrintableHtmlReport(sample);
  assert(html.includes('<!doctype html>') || html.includes('<!DOCTYPE html>'));
  assert(!html.includes('<script>bad</script>'));
  assert(!html.includes('href="javascript:'));
}

function checkIndexAndSubmitHtml() {
  const index = fe('index.html');
  assert(!index.includes('three.min.js'), 'index.html must remove 600KB Three.js render-blocking CDN');
  assert(!index.includes('claim_text: text'), 'openHeroModal must not reference undefined variable `text`');
  assert(!index.includes('id="cmdPalette"'), 'index.html must not duplicate aegis-nav.js #cmdPalette');
  assert(!index.includes('function switchEquity('), 'index.html must remove dead switchEquity stub');
  assert(!index.includes('telCompletedCount'), 'index.html must remove dead deployment-status DOM fetch');
  assert(index.includes('<main id="main-content"'), 'index.html must include <main id="main-content">');
  assert(index.includes('role="dialog"') && index.includes('aria-modal="true"'), 'Hero modal must declare dialog semantics');
  // The shared reader now renders the report notes, including the home example.
  const reader = fe('edition/desk.js');
  assert(reader.includes('const esc = window.escapeHtml;'), 'Reader must use the shared HTML escape function');
  assert(/how\.map\(\s*\(?x\)?\s*=>\s*'<li>'\s*\+\s*esc\(x\)/.test(reader), 'Reader must escape each explanation');
  assert(/'<p class="note">'\s*\+\s*esc\(evText\)/.test(reader), 'Reader must escape the evidence summary');

  const submit = fe('submit.html');
  assert(!submit.includes('setSearchRecent'), 'submit.html must remove placebo #setSearchRecent checkbox');
  assert(!submit.includes('setCheckContradict'), 'submit.html must remove placebo #setCheckContradict checkbox');
  assert(!submit.includes('setPreferPrimary'), 'submit.html must remove placebo #setPreferPrimary checkbox');
  assert(submit.includes('id="researchProfile"'), 'submit.html must expose real #researchProfile selector');
  assert(submit.includes('id="cancelVerifyBtn"'), 'submit.html must expose #cancelVerifyBtn');
  assert(submit.includes('<main id="main-content"'), 'submit.html must include <main id="main-content">');
  assert(submit.includes('<footer'), 'submit.html must include a <footer>');
}

function checkSpecialistAndSecondaryPages() {
  const personal = fe('personal-watch-agent.html');
  assert(!personal.includes('openDossierModal('), 'personal-watch-agent.html must not call undefined openDossierModal');
  assert(personal.includes("window.AEGIS_ACTIVE='identity'") || personal.includes('window.AEGIS_ACTIVE = \'identity\''));

  const brand = fe('brandshield-agent.html');
  assert(brand.includes("window.AEGIS_ACTIVE='brand'"));
  assert(!brand.includes('openDossierModal(${lIdx})'), 'brandshield listings table must pass original threat index, not filtered lIdx');
  const brandHealthCalls = (brand.match(/loadBrandOperationHealth\(retrieval\.latency_ms\)/g) || []).length;
  assert(brandHealthCalls <= 2, `brandshield-agent.html must not duplicate loadBrandOperationHealth() (found ${brandHealthCalls})`);

  const trending = fe('trending-agent.html');
  assert(trending.includes("window.AEGIS_ACTIVE='trending'"));
  assert(!trending.includes('display:none;position:absolute;inset:0;display:flex'), 'Remove duplicate display property on #chartEmptyState');
  assert(!trending.includes('<div id="trendingLegacyMount"></div>'), 'Remove empty unpopulated #trendingLegacyMount trap');

  const scout = fe('scout-agent.html');
  assert(scout.includes("window.AEGIS_ACTIVE='company'"));
  assert(!scout.includes('chart.umd.min.js'), 'scout-agent.html must remove unused synchronous Chart.js CDN');
  assert(scout.includes('tensor.source_quality') && scout.includes('tensor.primary_weight'),
    'scout-agent.html openWhyDrawer must read canonical backend quality_tensor keys');

  const about = fe('about.html');
  assert(about.includes('<main id="main-content"'));
  assert(!about.includes('\\text{SHA256}') && !about.includes('$P(r)'), 'about.html must not render raw unparsed LaTeX');
  const preMatch = about.match(/<pre[^>]*id="stgInPayload"[^>]*>([\s\S]*?)<\/pre>/);
  assert(preMatch && !preMatch[1].includes('\\n'), 'about.html <pre> must not show literal \\n characters');
  assert(!about.includes('\\\\n'), 'about.html STAGE_DATA must not double-escape \\\\n');

  const lab = fe('lab.html');
  assert(lab.includes('<main id="main-content"'));
  assert(!lab.includes('\\lambda(t)'), 'lab.html must not render raw unparsed LaTeX');
  assert(!/\balert\(/.test(lab), 'lab.html must not use blocking window.alert() popups');
  assert(lab.includes('prefers-reduced-motion'), 'lab.html canvas animation must respect prefers-reduced-motion');
  assert(lab.includes('escapeHtml(agent.name') || lab.includes('esc(agent.name'), 'lab.html must escape consensus agent fields');

  const dashboard = fe('dashboard.html');
  const dashboardJs = fe('dashboard.js');
  assert(dashboard.includes('<main id="main-content"'));
  assert(dashboard.includes('<h1'), 'dashboard.html must have a semantic <h1>');
  assert(!dashboard.includes('chart.umd.min.js'), 'dashboard.html must remove unused Chart.js script');
  assert(!dashboard.includes('forensic-explorer.js'), 'dashboard.html must remove unused forensic-explorer.js script');
  assert(dashboard.includes('data-filter="claim_verifier"'), 'dashboard.html must provide Claims filter');
  assert(dashboardJs.includes("classList.remove('waking'") || dashboardJs.includes("statusBanner.className ="),
    'dashboard.js must transition #statusBanner out of waking state on live load');

  const status = fe('status.html');
  assert(status.includes('<main id="main-content"'));
  assert(!status.includes('window.aegisAudio'), 'status.html must remove dead window.aegisAudio reference');
  assert(status.includes('intelligence-transformer.js') && status.includes('aegis-graphs.js'),
    'status.html must load intelligence-transformer.js and aegis-graphs.js for unified reports');
  assert(status.includes('data.claim_id || data.id'), 'status.html must prefer data.claim_id over data.id');

  const agents = fe('agents.html');
  assert(agents.includes('<main id="main-content"'));
  assert(agents.includes('<h2 class="agent-name"'), 'agents.html must use <h2> for agent headings');

  const changelog = fe('changelog.html');
  assert(changelog.includes('<main id="main-content"'));

  for (const deadAsset of ['brandshield_logo.jpg', 'scout_logo.jpg', 'trending_logo.jpg', '12.png', '2.png', 'aegis-logo.svg']) {
    assert(!fs.existsSync(path.join(root, 'frontend', deadAsset)), `Unused asset frontend/${deadAsset} should be removed`);
  }
}

(async () => {
  checkSecurityHeaders();
  checkThemeCss();
  checkNavJs();
  checkForensicExplorer();
  checkAegisGraphsAndTransformer();
  await checkCancelableResearchClient();
  checkUnifiedReportExports();
  checkIndexAndSubmitHtml();
  checkSpecialistAndSecondaryPages();
  console.log('WAVE 6 FRONTEND REMEDIATION CONTRACTS PASSED');
})().catch(error => {
  console.error('WAVE 6 TEST FAILED:', error.message);
  process.exitCode = 1;
});
