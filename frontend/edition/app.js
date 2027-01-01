import { bindMarks, markControl } from './marks.js';
import { suggest, plan, routes, validate, missionPanel } from './missions.js';
import { project, dateLabel } from './report.js';
import { example } from './example.js';
import { theatre } from './theatre.js';
import { desk } from './desk.js';

const $ = (id) => document.getElementById(id);
const esc = window.escapeHtml;
const cover = $('cover'),
  field = $('query'),
  mode = $('mode'),
  content = $('content'),
  dialog = $('dialog');
let current = null,
  disposeDesk = null,
  chosen = false,
  transition = 0;
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
const stageView = theatre(cover, example(), demo);
const mission = $('missions');
let results = [],
  selectedRun = -1;
function clearMission() {
  mission.replaceChildren();
  mission.hidden = true;
  $('backStory').hidden = true;
  stageView.research(null);
  results = [];
  selectedRun = -1;
}
$('routeMenu').onclick = () => {
  field.focus();
  mode.focus();
};
$('backStory').onclick = () => back();

function popup(title, html) {
  $('dialogTitle').textContent = title;
  $('dialogBody').innerHTML = html;
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
  dialog.querySelector('[data-close]').focus();
}
dialog.onclick = (e) => {
  if (
    e.target === dialog &&
    (e.clientX < dialog.getBoundingClientRect().left ||
      e.clientX > dialog.getBoundingClientRect().right ||
      e.clientY < dialog.getBoundingClientRect().top ||
      e.clientY > dialog.getBoundingClientRect().bottom)
  )
    dialog.close();
};
function openDialog(name) {
  if (name === 'history') {
    const rows = window.AegisHistory.entries();
    const jobs = window.AegisResearch.pending?.() || [];
    popup(
      'History',
      `<label for="recentSearch">Recent investigations on this browser</label><input id="recentSearch" type="search" placeholder="Search saved links"><div class="tool-list">` +
        jobs.map(j => `<button data-resume="${esc(j.id)}"><strong>${esc(j.query)}</strong><small>Continue research</small></button>`).join('') +
        rows
          .map((r) => {
            const line = `<strong>${esc(r.query || 'Untitled report')}</strong><small>${esc(dateLabel(String(r.created_at || '')))}</small>`;
            return r.kind === 'claim'
              ? `<a href="status.html?id=${encodeURIComponent(r.id)}">${line}</a>`
              : `<button data-report="${esc(r.id)}">${line}</button>`;
          })
          .join('') +
        `</div>${!rows.length && !jobs.length ? '<p class="muted">No saved links yet. The example stays out of your history.</p>' : ''}
    <a href="dashboard.html">Open dashboard ↗</a> · <a href="status.html">Find by ID ↗</a>`,
    );
    $('recentSearch').oninput = () => {
      for (const node of $('dialogBody').querySelectorAll('.tool-list > *'))
        node.hidden = !node.textContent.toLowerCase().includes($('recentSearch').value.toLowerCase().trim());
    };
  } else if (name === 'about') {
    popup('How it works', $('about').innerHTML);
    const service = $('service');
    window
      .editionService()
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (Number.isFinite(d?.investigations_completed))
          service.textContent =
            d.investigations_completed.toLocaleString() + ' investigations stored by this service.';
      })
      .catch(() => {});
  } else {
    dialog.close();
    window.AegisNavigation.open();
  }
}

function options() {
  const input = field.value.trim(),
    suggested = suggest(input);
  const open =
    $('search').contains(document.activeElement) ||
    $('director').contains(document.activeElement) ||
    !!(input && cover.classList.contains('editing'));
  $('options').hidden = !open;
  const prompts = {
    cross: 'Claim to verify and trace',
    claim: 'Statement to check',
    topic: 'Company, person or topic',
    company: 'Ticker or company name',
    brand: 'Brand or product',
    person: 'Name of a public figure',
    link: 'Public source URL',
  };
  field.placeholder = open
    ? prompts[mode.value]
    : innerWidth <= 760
      ? 'Ask Aegis to investigate…'
      : 'Give Aegis a claim, a topic or a link…';
  $('routeMenu').textContent = open ? routes[mode.value][0] : 'Auto route';
  $('routeMenu').setAttribute('aria-expanded', String(open));
  const label = !chosen && input !== suggested.subject ? 'Task · ' + suggested.subject + ' — ' : '';
  $('director').hidden = !open;
  $('intent').textContent = label + routes[mode.value][1];
  $('selectionMode').textContent = chosen
    ? 'Your plan'
    : input
      ? 'Suggested agent'
      : 'Choose a research task';
  $('assignment').textContent = mode.value === 'cross' ? 'Two agents. One claim.' : routes[mode.value][0];
  $('secondAgent').textContent = mode.value === 'cross' ? 'Use verifier only' : 'Verify and trace coverage →';
  $('secondAgent').hidden = !['claim', 'cross', 'topic'].includes(mode.value);
  if (!cover.hidden) stageView.preview(open ? mode.value : null);
  field.setAttribute('aria-label', field.placeholder);
  if (!open) $('extra').hidden = true;
  cover.classList.toggle('editing', open);
  $('urlField').hidden = !['claim', 'cross'].includes(mode.value);
  $('depthField').hidden = ['link', 'claim'].includes(mode.value);
  $('url').disabled = $('urlField').hidden;
  $('statementField').hidden = mode.value !== 'person';
  $('statement').disabled = $('statementField').hidden;
  $('more').setAttribute('aria-expanded', String(!$('extra').hidden));
  $('more').textContent = $('extra').hidden ? 'Options' : 'Less';
}
function edit() {
  const q = field.value.trim();
  $('error').textContent = '';
  field.style.height = 'auto';
  field.style.height = field.scrollHeight + 'px';
  if (!q) chosen = false;
  if (!chosen) mode.value = suggest(q).kind;
  options();
}
function leavePlan() {
  document.activeElement.blur();
  cover.classList.remove('editing');
  $('extra').hidden = true;
  options();
}
$('leavePlan').onclick = leavePlan;
$('secondAgent').onclick = () => {
  if (!chosen) field.value = suggest(field.value.trim()).subject;
  mode.value = mode.value === 'cross' ? 'claim' : 'cross';
  chosen = true;
  field.focus();
  options();
};
field.oninput = edit;
field.onfocus = options;
mode.onchange = () => {
  chosen = true;
  options();
  $('error').textContent = '';
};
$('search').onfocusout = () => setTimeout(options);
$('more').onclick = () => {
  $('extra').hidden = !$('extra').hidden;
  options();
};
field.onkeydown = (e) => {
  if (e.key === 'Enter' && !e.isComposing && !e.shiftKey) {
    e.preventDefault();
    $('search').requestSubmit();
  }
};
document.addEventListener('keydown', (e) => {
  if (document.querySelector('#ed-map[open],#specimen[open]')) return;
  if (
    e.key === '/' &&
    !e.ctrlKey &&
    !e.metaKey &&
    !cover.hidden &&
    !dialog.open &&
    !e.target.closest('input, textarea, select, [contenteditable]')
  ) {
    e.preventDefault();
    field.focus();
  }
  if (e.key === 'Escape' && !dialog.open && !cover.hidden) {
    leavePlan();
  }
});
const trendingQuery = q => /\b(?:past|last)\s+\w+\s+(?:days?|hours?)\b/i.test(q) ? q : q + ' past 7 days';
const specialists = {
  topic: ['/api/trending/scan', (q) => ({ asset_name: q, query: trendingQuery(q), category: 'general', mode: 'auto' })],
  company: ['/api/scout/analyze', (q) => ({ ticker: q, query: q + ' latest earnings release, investor relations and regulatory filings' })],
  brand: ['/api/brandshield/scan', (q) => ({ brand_name: q })],
  person: ['/api/personal/scan', (q) => ({ name: q })],
};
function home() {
  transition++;
  clearMission();
  dialog.close();
  if (current) {
    current.controller.abort();
    clearInterval(current.timer);
    current = null;
  }
  disposeDesk?.();
  disposeDesk = null;
  content.replaceChildren();
  $('workspace').hidden = true;
  cover.hidden = false;
  cover.classList.remove('leaving');
  cover.inert = false;
  cover.dispatchEvent(new Event('reset'));
  window.scrollTo(0, 0);
  if (field.value) field.focus({ preventScroll: true });
  options();
}
function openWorkspace() {
  dialog.close();
  disposeDesk?.();
  disposeDesk = null;
  cover.hidden = true;
  $('workspace').hidden = false;
  window.scrollTo(0, 0);
  if (!history.state?.edition) history.pushState({ edition: true }, '', '#investigation');
}
function stopWaiting() {
  if (!results.length) return back();
  if (current && !confirm(stopWarning)) return;
  if (current) {
    current.controller.abort();
    clearInterval(current.timer);
    current = null;
  }
  review(results.length - 1);
}
function back() {
  if (current && !confirm(stopWarning)) return;
  if (current) current.confirmed = true;
  if (history.state?.edition) history.back();
  else home();
}
const stopWarning = 'Stop waiting? Server work may continue and this result could be lost.';
window.addEventListener('popstate', () => {
  if (current && !current.confirmed && !confirm(stopWarning)) {
    history.pushState({ edition: true }, '', '#investigation');
    return;
  }
  home();
  if (history.state?.edition) history.replaceState(null, '', location.pathname + location.search);
});
if (location.hash === '#investigation') history.replaceState(null, '', location.pathname + location.search);
function show(report, phrase = '', sourceId, tab, compareId) {
  stageView.research(null);
  let verify;
  if (report.mode !== 'demo' && results.length) {
    verify = missionPanel(mission, results, selectedRun, popup, review, (kind, q, url) =>
      investigate(kind, q, true, url),
    );
  }
  $('backStory').hidden = report.mode !== 'demo';
  disposeDesk?.();
  disposeDesk = desk(content, report, popup, phrase, sourceId, tab, compareId, verify);
  report.fetchedArticles?.attach(content);
}
function review(index, record) {
  if (current) return;
  selectedRun = index;
  const { report, phrase, focus } = results[index];
  if (record) {
    show(report, '', record);
    $('reader').scrollIntoView({ block: 'nearest' });
    $('reader').querySelector('h3')?.focus({ preventScroll: true });
    return;
  }
  const contrary = focus === 'challenge' ? report.challenge : null;
  show(
    report,
    phrase,
    contrary,
    focus === 'trace' && report.records.length > 1 ? 'Trace' : phrase ? 'Sources' : 'Brief',
  );
  if (focus === 'challenge' && !contrary) {
    const note = document.createElement('p');
    note.className = 'caution';
    note.textContent = 'No opposing passage was identified in this report. The original findings are shown.';
    $('pane').prepend(note);
  }
  window.scrollTo(0, 0);
}
async function demo(sourceId, phrase = '', tab = 'Brief', compareId) {
  if (current || cover.classList.contains('leaving')) return;
  clearMission();
  const serial = ++transition;
  dialog.close();
  if (!cover.hidden && !reduced.matches) {
    cover.classList.add('leaving');
    cover.inert = true;
    $('workspace').hidden = false;
    const data = example();
    show(project(data, 'demo', data._meta.query), phrase, sourceId, tab, compareId);
    cover.dispatchEvent(new Event('reveal'));
    await new Promise((resolve) => setTimeout(resolve, 460));
    if (serial !== transition) return;
    cover.classList.remove('leaving');
    cover.inert = false;
    cover.hidden = true;
    history.pushState({ edition: true }, '', '#investigation');
    content.querySelector('h1')?.focus({ preventScroll: true });
  } else {
    openWorkspace();
    const data = example();
    show(project(data, 'demo', data._meta.query), phrase, sourceId, tab, compareId);
  }
  window.scrollTo(0, 0);
}

document.addEventListener('click', (e) => {
  const target = e.target.closest('button');
  if (!target) return;
  const a = target.dataset;
  if (a.open) openDialog(a.open);
  if ('close' in a) dialog.close();
  if ('home' in a) back();
  if ('example' in a) demo();
  if (a.resume && !current) {
    const job = window.AegisResearch.pending().find(r => r.id === a.resume);
    if (job) investigate(({scout:'company',trending:'topic',personal:'person',brandshield:'brand'})[job.agent], job.query, false, '', job);
  }
  if (a.report && !current) investigate('saved', a.report);
});
$('search').onsubmit = (e) => {
  e.preventDefault();
  if (current || cover.hidden) return;
  const input = field.value.trim();
  const q = chosen ? input : suggest(input).subject,
    kind = mode.value;
  const warning = validate(kind, q, ['claim', 'cross'].includes(kind) ? $('url').value.trim() : '');
  if (warning) {
    field.focus();
    $('error').textContent = warning;
    return;
  }
  investigate(kind, q);
};

async function direct(kind, q, signal, sourceUrl) {
  const read = kind === 'link',
    saved = kind === 'saved';
  const path = saved
    ? '/api/investigations/' + encodeURIComponent(q)
    : read
      ? '/api/agent-reach/read'
      : '/api/claims/verify';
  const body = read ? { url: q, max_chars: 50000 } : { claim_text: q, source_url: sourceUrl || undefined };
  const response = await fetch(
    window.getAegisApiUrl(path),
    saved
      ? { signal }
      : {
          signal,
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        },
  );
  if (!response.ok)
    throw new Error(
      saved && response.status === 404
        ? 'This saved report is no longer available.'
        : response.status === 429
          ? 'The service is busy. Let the current investigation finish before retrying.'
          : 'Request failed (HTTP ' + response.status + '). No automatic retry was made.',
    );
  const data = await response.json();
  if (read) {
    const text = data.markdown || data.content;
    if (data.status !== 'success' || !text)
      throw new Error(({
        ACCESS_DENIED: 'The publisher denied access. Try a public version of the article.',
        AUTH_REQUIRED: 'The publisher requires a login. Try a public version.',
        EMPTY_EXTRACTION: 'The page returned no readable article text.',
        TIMEOUT: 'The publisher did not respond in time.',
      })[data.failure_kind] || 'The reader could not retrieve this page. No claim was assessed.');
    return {
      summary:
        'Text returned for this URL. Source inspection does not verify a claim. The capture may be incomplete.',
      evidence: [{ url: q, text, title: data.title || new URL(q).hostname, published_at: data.published }],
    };
  }
  return data;
}

function investigate(kind, q, follow = false, origin = '', resume = null) {
  if (current) return;
  if (!follow) clearMission();
  openWorkspace();
  mission.hidden = true;
  const run = {
    marks: [],
    start: Date.now(),
    controller: new AbortController(),
    steps: plan(kind), resume,
    q,
    step: 0,
    depth: follow ? undefined : $('depth').value || undefined,
    sourceUrl: follow ? origin : $('url').value.trim(),
    statement: !follow && kind === 'person' ? $('statement').value.trim() : '',
  };
  current = run;
  step(run);
}
async function step(run) {
  const { q } = run,
    kind = run.steps[run.step];
  const live = specialists[kind],
    saved = kind === 'saved',
    read = kind === 'link';
  const events = [],
    tracks = new Map();
  const specialist = routes[kind][0];
  let lastEvent = 0;
  function observe(key, label, value, t) {
    if (!Number.isInteger(value) || value < 0) return;
    if (!tracks.has(key)) tracks.set(key, { label, points: [] });
    const track = tracks.get(key);
    if (value !== track.points.at(-1)?.value) track.points.push({ t, value });
  }
  let paused = false,
    shape = 0;
  stageView.articles([]);
  stageView.research(shape);
  let stage = live
    ? 'Connecting to research'
    : saved
      ? 'Opening saved report'
      : read
        ? 'Reading the source'
        : 'Waiting for the assessment';
  let explanation = live
    ? 'The service may take a moment to wake up.'
    : saved
      ? 'Retrieving the stored snapshot.'
      : 'This request returns a single response. Keep this tab open.';
  content.innerHTML = `<section class="waiting"><div class="folio"><span>${esc(specialist)}${run.steps.length > 1 ? ' · ' + (run.step + 1) + ' / ' + run.steps.length : ''}</span><time id="elapsed">00:00</time></div>
    <h1 tabindex="-1" id="stage" role="status"></h1>
    <p id="waitingNote"></p><div class="meter"><div id="marks"></div><i aria-hidden="true"></i></div>
    <p class="question">${saved ? '' : esc(q)}</p>
    <div id="stats"></div><div id="liveArticles"></div>
    ${run.steps.length > 1 ? `<div class="itinerary"><span>${run.step ? '✓ ' : ''}Claim verifier</span> → <span>Topic coverage</span>${run.step ? '<button id="firstPass">Read first finding ↗</button>' : ''}</div>` : ''}
    <div class="aim"><label for="aim">Show first</label>
      <select id="aim"><option value="brief">Key finding</option><option value="challenge">Opposing evidence</option><option value="trace">Publication timeline</option></select>
    </div>
    ${markControl(saved)}
    <div class="actions"><button id="pause">Pause display</button><button id="stopRun">Stop waiting</button></div>
    </section>`;
  const articles = live || saved ? window.AegisResearch.createArticleList($('liveArticles')) : null;
  const pendingArticles = [];
  $('stopRun').onclick = stopWaiting;
  $('aim').value = run.focus || 'brief';
  const selectedTerms = bindMarks(content, run);
  function saveTerms() {
    run.draft = $('phrase').value;
    run.phrase = selectedTerms()[0] || '';
    run.focus = $('aim').value;
  }
  const first = $('firstPass');
  if (first)
    first.onclick = () => {
      const prior = results.at(-1).report;
      popup('Claim verifier', '<h3>' + esc(prior.headline) + '</h3><p>' + esc(prior.detail) + '</p>');
    };
  $('waitingNote').textContent = explanation;
  const update = () => {
    if (current !== run || paused) return;
    if (pendingArticles.length && articles) {
      for (const event of pendingArticles.splice(0)) articles.update(event);
      stageView.articles(articles.getSnapshot().items);
    }
    $('waitingNote').textContent = explanation;
    const elapsed = Math.floor((Date.now() - run.start) / 1000);
    $('elapsed').textContent = [Math.floor(elapsed / 60), elapsed % 60]
      .map((n) => String(n).padStart(2, '0'))
      .join(':');
    if ($('stage').textContent !== stage) $('stage').textContent = stage;
    const latest = events.at(-1);
    if (latest) {
      const since = Math.max(0, elapsed - Math.floor(lastEvent));
      $('stats').textContent =
        since > 12 ? 'Last update ' + since + 's ago' : tracks.size ? '' : latest.label;
    }
    if (!latest && elapsed >= 15)
      $('stats').textContent = 'Waiting for the next research update.';
    const ticks = (points) =>
      points
        .slice(-80)
        .map((p) => `<b aria-hidden="true" style="left:${(p.t * 100) / Math.max(12, elapsed + 1)}%"></b>`)
        .join('');
    $('marks').innerHTML = tracks.size
      ? [...tracks.values()]
          .map(
            ({ label, points }) =>
              `<div class="track"><span>${esc(label)}</span><div>${ticks(points)}</div><strong>${points.at(-1).value}</strong></div>`,
          )
          .join('')
      : `<div class="track"><span>${live ? 'Activity' : 'Request'}</span><div>${ticks(events)}</div><strong>…</strong></div>`;
  };
  update();
  $('stage').focus();
  const timer = (run.timer = setInterval(update, 1000));
  $('pause').onclick = () => {
    paused = !paused;
    stageView.research(shape, paused);
    $('pause').textContent = paused ? 'Resume display' : 'Pause display';
    $('waitingNote').textContent = paused ? 'Display paused. The request is still active.' : explanation;
    content.querySelector('.meter').classList.toggle('paused', paused);
    update();
  };
  const progress = {
    update(event) {
      if (current !== run) return;
      lastEvent = (Date.now() - run.start) / 1000;
      if (event.job && !$('cancelJob')) {
        $('stopRun').textContent = 'Leave running';
        const btn = document.createElement('button');
        btn.id = 'cancelJob';
        btn.textContent = 'Cancel research';
        btn.onclick = async () => {
          btn.disabled = true;
          const cancelled = await window.AegisResearch.cancel(event.job).catch(() => false);
          btn.textContent = cancelled ? 'Cancelled' : 'Retry cancellation';
          btn.disabled = cancelled;
        };
        $('stopRun').after(btn);
      }
      if (event.reconnecting) stage = 'Reconnecting to saved research';
      if (event.startup_attempt > 1) stage = 'Still connecting to research';
      const stages = {
        request: 'Sending your search',
        accepted: 'Request accepted',
        analysis: 'Research in progress',
        harvesting: 'Reading public sources',
        report: 'Preparing the report',
        legacy: 'Waiting for the report',
      };
      if (stages[event.phase]) {
        shape = { request: 0, accepted: 1, analysis: 1, harvesting: 2, report: 3, legacy: 0 }[event.phase];
        stageView.research(shape, paused);
      }
      let label = stages[event.phase];
      if (label) {
        stage = label;
        explanation =
          event.phase === 'legacy'
            ? 'This request will return a single report.'
            : event.phase === 'harvesting'
              ? 'Read as articles arrive. Citation checks continue in the background.'
              : 'The marks show activity reported by the research service.';
      }
      if (event.phase === 'harvesting') {
        if (Array.isArray(event.fetched_articles)) pendingArticles.push(event);
        observe('links', 'Links found', event.candidate_urls, lastEvent);
        observe('reads', 'Reads attempted', event.reads_attempted, lastEvent);
        observe('articles', 'Articles captured', event.article_bodies, lastEvent);
        label = ['candidate_urls', 'reads_attempted', 'article_bodies']
          .map((key, i) =>
            Number.isInteger(event[key])
              ? event[key] + ' ' + ['links found', 'reads attempted', 'article bodies'][i]
              : '',
          )
          .filter(Boolean)
          .join(' · ');
      }
      if (event.pipeline_step) {
        observe('steps', 'Steps in this pass', event.pipeline_completed, lastEvent);
        stage = event.pipeline_failed ? 'Research pass incomplete' : String(event.pipeline_step);
        label =
          Number.isInteger(event.pipeline_completed) && event.pipeline_total
            ? event.pipeline_completed + ' of ' + event.pipeline_total + ' steps completed in this pass'
            : stage;
      }
      if (label && label !== events.at(-1)?.label) events.push({ label, t: (Date.now() - run.start) / 1000 });
      update();
    },
    error() {}, // one terminal handler below for all transports
  };
  const deadline = saved ? setTimeout(() => run.controller.abort(), 20000) : null;
  try {
    const data = live
      ? await window.AegisResearch.run(
          live[0],
          {
            ...live[1](q),
            ...(run.statement ? { query: q + ' public statement "' + run.statement + '"' } : {}),
            research_profile: run.depth,
          },
          progress,
          { signal: run.controller.signal, resume: run.resume },
        )
      : await direct(kind, q, run.controller.signal, run.sourceUrl);
    if (current !== run) return;
    if (
      !data ||
      !(
        data.unified_report ||
        data.verdict ||
        data.claim?.verdict ||
        data.evidence ||
        (Array.isArray(data.social_signals) && data.social_signals.length) ||
        data.summary ||
        data.findings
      )
    ) {
      throw new Error('No readable report arrived. Your search has been preserved.');
    }
    const report = project(data, kind, saved ? data.unified_report?._meta?.query || 'Saved report' : q);
    report.events = events;
    for (const event of pendingArticles.splice(0)) articles?.update(event);
    articles?.setReport?.(data);
    report.fetchedArticles = articles;
    if (report.saved) window.AegisHistory.remember(report.r);
    else if (data.claim_id) window.AegisHistory.rememberClaim({ ...data, claim_text: q });
    saveTerms();
    report.marks = selectedTerms();
    results.push({ report, kind, phrase: run.phrase, focus: run.focus });
    const more = run.step + 1 < run.steps.length;
    const finish = () => {
      report.marks = selectedTerms();
      if (more) {
        run.step++;
        saveTerms();
        current = run;
        step(run);
      } else {
        const item = results.at(-1);
        saveTerms();
        item.phrase = run.phrase;
        item.focus = run.focus;
        review(results.length - 1);
      }
    };
    clearInterval(run.timer);
    current = null;
    if (
      paused || articles?.reading?.() ||
      dialog.open ||
      content.querySelector('.marking').contains(document.activeElement) ||
      $('aim') === document.activeElement
    ) {
      stageView.research(3, true);
      $('stage').textContent = 'Report ready';
      $('waitingNote').textContent = more
        ? 'The verifier has finished. Continue when ready.'
        : 'Open the report when you’re ready.';
      content.querySelector('.meter').remove();
      content.querySelector('.actions').innerHTML =
        '<button id="ready" class="primary">' + (more ? 'Start coverage' : 'Open report') + ' →</button>';
      $('ready').onclick = finish;
      if (more) {
        const view = document.createElement('button');
        view.textContent = 'Finish with this report';
        view.onclick = () => review(results.length - 1);
        $('ready').after(view);
      }
    } else finish();
  } catch (error) {
    if (current !== run) return;
    const message =
      error.name === 'AbortError'
        ? 'The wait ended. Server work may continue.'
        : error instanceof TypeError
          ? 'The research connection failed. Check that the API is running.'
          : error.message;
    stageView.research(null);
    content.innerHTML = `<section class="waiting"><div class="folio">Research interrupted</div>
      <h1 tabindex="-1">No completed report</h1><p>${esc(message)}</p>
      <div class="actions"><button class="primary" data-home>Return to search</button><button data-open="history">Open history</button></div></section>`;
    for (const event of pendingArticles.splice(0)) articles?.update(event);
    articles?.attach(content.querySelector('.waiting'), false);
    if (results.length) {
      const previous = document.createElement('button');
      previous.textContent = 'Open completed investigation →';
      previous.onclick = () => review(results.length - 1);
      content.querySelector('.actions').prepend(previous);
    }
    content.querySelector('h1').focus();
  } finally {
    clearTimeout(deadline);
    clearInterval(timer);
    if (current === run && run.steps[run.step] === kind) current = null;
  }
}
