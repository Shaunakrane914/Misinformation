import { list, plain, dateLabel, experiment, claimRoles } from './report.js';
import { plot } from './trace.js';

const esc = window.escapeHtml;
const option = (key, label, current) =>
  `<option value="${esc(key)}" ${key === current ? 'selected' : ''}>${esc(label)}</option>`;
const labels = {
  claim_verifier: 'Claim review',
  claim: 'Claim review',
  topic: 'Topic coverage',
  trending: 'Topic coverage',
  scout: 'Scout',
  company: 'Scout',
  brandshield: 'BrandShield',
  brand: 'BrandShield',
  person: 'Personal Watch',
  personal_watch: 'Personal Watch',
  link: 'Source reader',
  saved: 'Saved report',
};
function highlight(text, phrase) {
  if (!phrase) return esc(text);
  const regex = new RegExp(phrase.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi');
  let html = '',
    cursor = 0;
  for (const match of text.matchAll(regex)) {
    html += esc(text.slice(cursor, match.index)) + '<mark>' + esc(match[0]) + '</mark>';
    cursor = match.index + match[0].length;
  }
  return html + esc(text.slice(cursor));
}
function lines(row) {
  if (!row) return [];
  const passages = row.passages.map((p) => p.text).filter(Boolean);
  if (row.text && !passages.includes(row.text)) passages.push(row.text);
  return passages;
}
function clip(text, max = 230) {
  return text.length > max ? text.slice(0, max).trimEnd() + '…' : text;
}
function download(report) {
  const blob = new Blob([JSON.stringify(report.data, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob),
    a = document.createElement('a');
  a.href = url;
  a.download = report.mode === 'demo' ? 'aegis-fictional-example.json' : 'aegis-report.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}
export function desk(
  root,
  report,
  popup,
  initialPhrase,
  initialSourceId,
  initialTab = 'Brief',
  compareId,
  verify,
) {
  const { r, records, passages, collections, lead, challenge, all, mode } = report;
  const discussion = collections.get('Discussion') || [];
  const publishers = new Map();
  for (const row of records) publishers.set(row.publisher, (publishers.get(row.publisher) || 0) + 1);
  const ranked = [...publishers].sort((a, b) => b[1] - a[1]);
  const demo = mode === 'demo';
  const $ = (sel) => root.querySelector(sel);
  const session = new AbortController();
  const camera = { yaw: -14, pitch: 32, zoom: 1 };
  const roles = claimRoles(report);
  let claimMode = false,
    groupMode = demo && initialTab === 'Trace';
  const rootNode = root.getRootNode();
  const focusPass = (row) =>
    row.passages.findIndex((p) =>
      claimMode ? roles.has(p) : phrase && p.text.toLowerCase().includes(phrase.toLowerCase()),
    );
  const traceMatch = (row) =>
    groupMode
      ? group.all_source_ids.includes(row.id)
      : claimMode
        ? row.passages.some((p) => roles.has(p))
        : !phrase ||
          lines(row).some((text) => text.toLowerCase().includes(phrase.toLowerCase())) ||
          row.title.toLowerCase().includes(phrase.toLowerCase());
  const groups = report.groups.filter((g) => list(g.all_source_ids).length > 1);
  const distinct = groups.filter(
    (g) =>
      new Set(g.all_source_ids).size === g.all_source_ids.length &&
      g.all_source_ids.every((id) => report.byId.get(id)),
  );
  let group = distinct[0];
  let tab = initialTab,
    active =
      (demo && report.byId.get(initialSourceId)) ||
      (initialSourceId && all.includes(initialSourceId) ? initialSourceId : null) ||
      lead,
    phrase = initialPhrase || '',
    collection = records.length
      ? 'Records'
      : [...collections.keys()].find((k) => collections.get(k).length) || 'Records';
  let pinned = null,
    offset = 0,
    pass = 0,
    excluded = false,
    spatial = initialTab === 'Trace',
    stopPlot;
  const count = 6,
    trail = [];
  const readings = report.reported.length ? report.reported : records;
  const unit = report.reported.length ? 'Reported items' : 'Records';
  let storyIndex = -1,
    platform = '',
    publisher = '',
    when = '',
    grouped = false,
    returnFocus;
  const tagged = report.marks || [];
  const dateKey = (row) =>
    Number.isFinite(Date.parse(row.date)) ? new Date(row.date).toISOString().slice(0, 10) : 'Undated';
  function reference(row) {
    if (row?.social) return null;
    return row && (records.includes(row) ? row : report.byId.get(row.id));
  }
  function focusTags() {
    return tagged.length
      ? '<div class="savedTerms" aria-label="Marked phrases">' +
          tagged
            .map(
              (word, i) =>
                '<button data-term="' +
                i +
                '" aria-pressed="' +
                (word === phrase) +
                '">' +
                esc(word) +
                '</button>',
            )
            .join('') +
          '</div>'
      : '';
  }
  function resetFilters() {
    platform = '';
    publisher = '';
    when = '';
    grouped = false;
    offset = 0;
  }
  const rows = () => collections.get(collection) || [];
  const matches = (row) =>
    !phrase ||
    [row.title, row.publisher, row.social?.platform, row.id, row.raw.passage_id, ...lines(row)].some(
      (x) => typeof x === 'string' && x.toLowerCase().includes(phrase.toLowerCase()),
    );
  const filtered = () =>
    rows().filter(
      (row) =>
        matches(row) &&
        (!platform || row.social?.platform === platform) &&
        (!publisher || row.publisher === publisher) &&
        (!when || dateKey(row) === when) &&
        (!grouped || group?.all_source_ids.includes(row.id)),
    );
  const position = (row) => row.social
    ? `<small><b>${esc(row.social.platform)}</b> · ${esc(row.social.status)}${row.social.status === 'Undated' ? '' : ' · ' + esc(dateLabel(row.date))}</small>`
    : `<small>${esc(row.publisher)} · ${esc(dateLabel(row.date))}</small>`;
  const sourceButton = (row, title) =>
    `<button class="entry ${active === row ? 'picked' : ''}" data-select="${row.key}" aria-pressed="${active === row}">${position(row)}<strong>${highlight(title || row.title, phrase)}</strong></button>`;
  const tabs = ['Brief', 'Sources', 'Trace', 'Method'];
  const id = report.saved ? r._meta.investigation_id : null;
  const savedLink = id
    ? 'status.html?report=' + encodeURIComponent(id)
    : /^[a-f\d-]{36}$|^[a-f\d]{64}$/i.test(report.data.claim_id || '')
      ? 'status.html?id=' + encodeURIComponent(report.data.claim_id)
      : '';
  const status = demo
    ? 'Fictional example'
    : id
      ? 'Saved report'
      : savedLink
        ? 'Claim status'
        : 'This session only';
  const meta = demo ? 'Claim review' : labels[report.agent] || 'Investigation';
  function shell() {
    root.innerHTML = `<div class="scope"><div class="folio"><span>${esc(meta)}  /  ${esc(status)}</span>
      ${savedLink ? `<a href="${savedLink}">Open stored record ↗</a>` : ''}</div>
      <div class="queryline"><h1 tabindex="-1">${demo ? esc(report.query).replace('completed', '<button class="keyword" data-word="completed" title="Trace this word across publications">completed</button>') : esc(report.query)}</h1>
      <button data-action="export">Export ↓</button></div></div>
      <nav class="sections" aria-label="Report sections">${tabs.map((t) => `<button data-tab="${t}" aria-current="${tab === t ? 'page' : 'false'}">${t}${t === 'Sources' && records.length ? ' <small>' + records.length + '</small>' : ''}</button>`).join('')}</nav>
      <div class="spread" data-viewing="${tab}"><div id="pane"></div><aside id="reader" aria-label="Source inspector"></aside></div>`;
  }
  function switcher() {
    if (readings.length < 2) return '';
    const latest = readings.findIndex((row) => Number.isFinite(Date.parse(row.date)));
    return `<div class="readStrip">
      <button data-action="overview" aria-pressed="${storyIndex < 0}">Lead</button>
      ${latest >= 0 ? '<button data-story="' + latest + '" aria-pressed="' + (storyIndex === latest) + '">Latest</button>' : ''}
      <button class="readIndex" data-collection="${unit}">${storyIndex >= 0 ? storyIndex + 1 + ' / ' : ''}${readings.length} ${unit.toLowerCase()} ↗</button>
      <button aria-label="Previous item" data-story="${storyIndex - 1}" ${storyIndex < 1 ? 'disabled' : ''}>←</button>
      <button aria-label="Next item" data-story="${storyIndex + 1}" ${storyIndex === readings.length - 1 ? 'disabled' : ''}>→</button>
    </div>`;
  }
  function overview() {
    const measures = [
      ['Records', records.length, 'data-collection="Records"'],
      ['Publishers', publishers.size, 'data-tab="Method"'],
      ['Passages', passages.length, 'data-collection="Passages"'],
      ['Social leads', discussion.length, 'data-collection="Discussion"'],
    ].filter(([, n]) => n);
    if (!measures.length) return '';
    return `<nav class="coverage" aria-label="Report coverage">${measures.map(([label, n, attr]) =>
      `<button ${attr}><strong>${n}</strong><span>${label}</span></button>`).join('')}</nav>`;
  }
  function socialFilters() {
    if (collection !== 'Discussion') return '';
    const platforms = new Map();
    for (const row of discussion) {
      const name = row.social.platform;
      platforms.set(name, (platforms.get(name) || 0) + 1);
    }
    return `<div class="social-filters"><p>Unverified leads · Check the original post before relying on it.</p>
      ${[['', discussion.length], ...platforms].map(([name, n]) =>
        `<button data-platform="${esc(name)}" aria-pressed="${platform === name}">${esc(name || 'All')} <b>${n}</b></button>`).join('')}</div>`;
  }
  function brief() {
    const item = readings[storyIndex];
    if (item) {
      return (
        switcher() +
        `<section class="briefStory" aria-live="polite">
        <div class="folio">${esc(item.publisher)} · ${esc(dateLabel(item.date))}</div>
        <h2 class="answer">${esc(item.title)}</h2>
        <p class="summary">${esc(clip(item.text || item.passages[0]?.text || 'No excerpt supplied.', 310))}</p>
        <div class="actions"><button class="primary" data-select="${item.key}">Read source ↗</button>
        ${lead && lead !== item ? '<button data-pair="' + item.key + '">Compare with lead</button>' : ''}
        <button data-collection="Records">All ${records.length} records</button></div></section>` +
        timeline()
      );
    }
    const opposite = demo ? report.byId.get('record-4') : challenge;
    const story = report.reported.find((x) => x !== lead && x.id !== lead?.id && x.title !== lead?.title);
    const reason = demo
      ? 'The filing describes signing and the later issuer statement says approval remains pending.'
      : report.failed
        ? 'Evidence acquisition failed.'
        : report.reported.includes(lead)
          ? 'Latest returned dated report with a matching retained record. Reported wording is attributed to the publisher.'
          : report.data.verdict
            ? 'Assessment returned for this claim. Check the evidence and limitations before sharing.'
            : lead?.kind === 'Published passage'
              ? 'A cited passage returned for the requested task.'
              : 'The service supplied this summary. Listed records are available for review.';
    const note = report.gaps.find((t) => t !== report.detail);
    const preview = report.detail.length > 420;
    const text = preview
      ? `<details><summary>${esc(clip(report.detail, 300))} Read in full</summary><p>${esc(report.detail)}</p></details>`
      : esc(report.detail);
    return (
      switcher() +
      `<div class="folio">${esc(lead?.kind || 'Research result')}${lead ? '<button data-action="why">Why this leads ↗</button>' : ''}</div>
      <h2 class="answer">${esc(report.headline)}</h2>
      ${lead ? '<button class="attribution" data-select="' + lead.key + '">' + esc(lead.publisher) + ' · ' + esc(dateLabel(lead.date)) + ' ↗</button>' : ''}
      <div class="summary">${text}</div>
      ${note ? `<p class="caution">${esc(note)}</p>` : ''}
      <p id="reason" hidden>${esc(reason)}</p>
      <div class="actions">
        ${lead ? `<button class="primary" data-action="lead">${active === lead ? 'Read source' : 'Return to lead'} ↗</button>` : ''}
        ${demo ? '<button data-select="' + report.byId.get('record-7').key + '">Read issuer update ↗</button>' : ''}

        ${phrase ? `<button data-tab="Sources">Find “${esc(clip(phrase, 36))}”</button>` : ''}
      </div>
      ${overview()}
      ${discussion.length && !lead ? `<section class="counter"><div class="folio">Unverified social leads</div>
        ${discussion.slice(0, 2).map(row => sourceButton(row)).join('')}</section>` : ''}
      ${
        lead && opposite && opposite !== lead && (!lead.id || lead.id !== opposite.id)
          ? `<section class="counter"><div class="folio">Conflicting report
      <button data-pair="${opposite.key}">Compare wording ↗</button></div>${sourceButton(opposite)}</section>`
          : ''
      }
      ${story ? `<button class="alsoStory" data-story="${readings.indexOf(story)}"><span>Also reported</span> ${esc(story.title)} ↗</button>` : ''}
      ${timeline()}`
    );
  }
  function timeline() {
    return records.length > 1
      ? `<div class="trace-head"><span>Publication time · UTC</span><button data-tab="Trace">Trace publications ↗</button></div><div id="plot" class="compact"></div>`
      : '';
  }
  function filterBar() {
    const publishers = [...new Set(rows().map((row) => row.publisher))].sort();
    const dates = [...new Set(rows().map(dateKey))].sort().reverse();
    return `<div class="refine">
    ${publishers.length > 1 ? '<select id="publisher" aria-label="Publisher">' + option('', 'All publishers', publisher) + publishers.map((p) => option(p, p, publisher)).join('') + '</select>' : ''}
    ${dates.length > 1 ? '<select id="when" aria-label="Publication date UTC">' + option('', 'All dates · UTC', when) + dates.map((d) => option(d, d, when)).join('') + '</select>' : ''}
    ${group && collection === 'Records' ? '<button data-action="related" aria-pressed="' + grouped + '">Related group · ' + group.all_source_ids.length + '</button>' : ''}
    </div>`;
  }
  function sources() {
    return `<div class="browse"><select aria-label="Collection" id="collection">${[...collections].map(([k, items]) => option(k, k + ' · ' + items.length, collection)).join('')}</select>
        <input type="search" id="find" aria-label="Search this collection" maxlength="150" placeholder="Search this collection" value="${esc(phrase)}"></div>
      ${socialFilters()}${filterBar()}${focusTags()}<div id="index"></div>`;
  }
  function index() {
    const found = filtered();
    const otherHits = phrase
      ? [...collections]
          .filter(([name]) => name !== collection)
          .map(([name, items]) => [name, items.filter(matches).length])
          .filter(([, n]) => n)
      : [];
    if (offset >= found.length) offset = Math.max(0, Math.floor((found.length - 1) / count) * count);
    $('#index').innerHTML =
      `<div class="folio" role="status">${found.length} of ${rows().length} · ${esc(collection)}
      ${phrase || platform || publisher || when || grouped ? '<button data-action="clear">Clear filters</button>' : ''}</div>
      ${
        found
          .slice(offset, offset + count)
          .map((row) =>
            sourceButton(
              row,
              collection === 'Passages' || collection === 'Source excerpts' ? clip(row.text, 130) : row.title,
            ),
          )
          .join('') ||
        '<p>No matching items in this collection. Try another collection or clear the search.</p>'
      }
      ${otherHits.length ? '<div class="alsoFound">Also in ' + otherHits.map(([name, n]) => '<button data-collection="' + esc(name) + '">' + esc(name) + ' · ' + n + '</button>').join('') + '</div>' : ''}
      ${
        found.length > count
          ? `<div class="paging"><button data-page="-1" ${offset ? '' : 'disabled'}>← Previous</button>
       <div class="jump"><input id="jump" aria-label="Go to position" type="number" min="1" max="${found.length}" value="${offset + 1}" required><button data-action="jump">Go</button></div>
       <button data-page="1" ${offset + count >= found.length ? 'disabled' : ''}>Next →</button></div>
       <input type="range" id="scrub" aria-label="Position in collection" min="1" max="${found.length}" value="${offset + 1}">`
          : ''
      }`;
  }
  function visibleRecords() {
    return records.filter((row) => !excluded || !group.all_source_ids.includes(row.id));
  }
  function traceMatches() {
    const visible = visibleRecords();
    const hits = visible.filter(traceMatch);
    if (hits.length && (!hits.includes(active) || (focusPass(active) >= 0 && pass !== focusPass(active)))) {
      active = hits.includes(active)
        ? active
        : hits.includes(reference(active))
          ? reference(active)
          : hits[0];
      pass = Math.max(0, focusPass(active));
      stopPlot?.select(active, pass);
    }
    const countByRole = (role) =>
      [...roles].filter(([p, value]) => role === value && visible.includes(report.byId.get(p.id))).length;
    $('#traceTotal').textContent = groupMode
      ? hits.length + ' of ' + visible.length + ' in this group'
      : claimMode
        ? countByRole('Supports') + ' supporting · ' + countByRole('Contradicts') + ' contrary'
        : phrase
          ? hits.length + ' of ' + visible.length + ' text matches'
          : visible.length +
            ' records · ' +
            visible.reduce((sum, row) => sum + row.passages.length, 0) +
            ' passages';
    $('.trace-list').innerHTML =
      hits
        .slice(0, 50)
        .map((row) => sourceButton(row))
        .join('') +
        (hits.length > 50 ? '<button class="entry" data-action="moreTrace">Show next 50</button>' : '') ||
      '<p>No matching records in view.</p>';
    stopPlot?.search(claimMode ? '' : phrase);
  }
  function trace() {
    const counts = experiment(report, group);
    const n = group?.all_source_ids.length || 0;
    return `<div class="trace-head"><h2>Publication trace</h2><div class="toggles">
      <button data-view="flat" aria-pressed="${!spatial}">Publishers</button><button data-view="depth" aria-pressed="${spatial}">Passages</button><button data-action="matches">Table ↓</button></div></div>
      <div class="trace-find"><div class="toggles"><button data-analysis="words" aria-pressed="${!claimMode && !groupMode}">Words</button>${group ? `<button data-analysis="group" aria-pressed="${groupMode}">Group</button>` : ''}<button data-analysis="links" aria-pressed="${claimMode}" ${roles.size ? '' : 'disabled title="No fully resolved claim links"'}>Claim links</button></div>
      ${claimMode || groupMode ? '' : '<input type="search" id="traceFind" aria-label="Find words across records" placeholder="Find words across records" maxlength="150" value="' + esc(phrase) + '">'}
      <span role="status" id="traceTotal"></span></div>
      ${claimMode ? '<p class="proposition">' + esc(report.claim.claim.normalized_proposition || 'First proposition') + '</p>' : ''}
      <div id="plot" class="${spatial ? 'model' : 'overhead'}"></div>
      <div class="legend"><span>Publication time · UTC</span><span>${records.filter((x) => !Number.isFinite(Date.parse(x.date))).length} undated</span></div>
      <p class="muted">${spatial ? 'Drag to rotate. Select a layer to read its passage. Up to 12 layers per record.' : 'Each row represents a publisher.'} ${claimMode ? 'Green supports · Coral contradicts.' : 'Search covers titles and supplied text.'}</p>
      ${spatial ? '<div class="actions model-controls"><button data-rotate="-1" aria-label="Rotate left">↶</button><button data-rotate="1" aria-label="Rotate right">↷</button><button data-elevation="-1">Lower</button><button data-elevation="1">Raise</button><button data-zoom="0.8" aria-label="Zoom out">−</button><button data-zoom="1.25" aria-label="Zoom in">+</button><button data-action="reset">Reset</button></div>' : ''}
      ${
        group
          ? `<div class="counter"><div class="folio">Related coverage</div>
        <select id="group" aria-label="Related coverage group">${distinct.map((g, i) => option(String(i), 'Group ' + (i + 1) + ' · ' + g.all_source_ids.length + ' records', String(distinct.indexOf(group)))).join('')}</select>
        <p class="muted">${demo ? '27 reports share the storage sentence. One more attributes the claim to the Daily Ledger.' : 'A group can reflect shared reporting or a common publisher. It does not prove independence.'}</p>
        <div class="actions"><button data-action="members">Group members</button>
        <button class="primary" data-action="exclude">${excluded ? 'Restore group' : counts ? 'Test without this group' : 'Hide group in plot'}</button></div>
        ${
          excluded
            ? `<div class="experiment"><strong>${records.length - n} of ${records.length} records in view</strong>
        ${
          counts
            ? `<p>${esc(report.claim.claim.normalized_proposition || 'First proposition')}</p>
        ${counts.map((c, i) => `<p>${i ? 'Contrary' : 'Supporting'} links · ${c.total} → ${c.remaining}</p>`).join('')}`
            : '<p>Passage links are insufficient for a comparison.</p>'
        }
        <p>Local view only. The assessment is unchanged.</p></div>`
            : ''
        }</div>`
          : ''
      }
      <div class="folio">Matching records · Table</div><div class="trace-list" tabindex="-1"></div>`;
  }
  function publisherFigure() {
    const top = ranked.slice(0, tab === 'Brief' ? 3 : 5);
    return `<section class="publishers"><h3>Records by publisher</h3>
      ${top.map(([name, count]) => `<button data-publisher="${esc(name)}"><span>${esc(name)}</span><meter min="0" max="${records.length}" value="${count}"></meter> ${count}</button>`).join('')}
      <small>Showing ${top.length} of ${publishers.size} publisher labels · ${records.length} records</small></section>`;
  }
  function method() {
    const notes = r.processing_notes,
      account = r.evidence_workbench?.accounting;
    const how = [...report.gaps, notes?.task_answer?.next_action, ...list(r.next_steps)].filter((x) =>
      plain(x),
    );
    const evText = plain(r.summary) || report.summary;
    return `<h2>What this report covers</h2>
      <p class="summary">${demo ? 'Fictional dates, sources and passages for exploring Aegis. No research request was made.' : esc(r.investigation_status || 'Research snapshot') + ' · ' + esc(dateLabel(r._meta?.generated_at))}</p>
      ${records.length ? publisherFigure() : ''}
      <div class="counts">${[...collections].map(([name, items]) => `<button data-collection="${esc(name)}">${esc(name)}<strong>${items.length} ↗</strong></button>`).join('')}</div>
      <p class="muted">Collections may overlap. Totals cover returned material only. Several publications can share one source.</p>
      ${account ? `<p>Omitted by passage budget · ${esc(account.omitted_by_workbench_budget ?? 'Unknown')}</p>` : ''}
      ${how.length ? '<ul>' + how.map((x) => '<li>' + esc(x) + '</li>').join('') + '</ul>' : ''}
      ${evText ? '<p class="note">' + esc(evText) + '</p>' : ''}
      ${report.events?.length ? `<details><summary>Research activity</summary>${report.events.map((e) => `<p>${e.t.toFixed(1)}s · ${esc(e.label)}</p>`).join('')}</details>` : ''}
      <button class="primary" data-action="details">Inspect report sections</button>`;
  }
  function reader() {
    const box = $('#reader');
    if (!active) {
      box.innerHTML = tab === 'Brief' && discussion.length
        ? '<div class="folio">Source inspector</div><p>Select a social lead to check its origin and what Aegis retrieved.</p>'
        : tab === 'Sources' && rows().length
        ? '<div class="folio">Source inspector</div><p>Select a matching source to read it here.</p>'
        : '<div class="folio">Source inspector</div><p>No readable sources arrived with this result. Review Method for details.</p>';
      return;
    }
    const row = active;
    const texts = lines(row);
    const record = reference(row);
    const order = records.indexOf(record);
    if (pass >= texts.length) pass = 0;
    const selected = texts[pass] || '';
    const more =
        tab === 'Trace' ? visibleRecords().filter(traceMatch) : tab === 'Sources' ? filtered() : readings,
      i = more.indexOf(row);
    const occurrence = pass < row.passages.length ? row.passages[pass] : row;
    const term =
      phrase ||
      (demo
        ? row.id === 'record-0'
          ? 'subject to approval'
          : row.id === 'record-7'
            ? 'Approval remains pending'
            : 'completed'
        : '');
    const outside = excluded && group?.all_source_ids.includes(row.id);
    const details = occurrence.raw;
    const label = occurrence === row ? row.kind : occurrence.kind;
    box.innerHTML = `<div class="folio"><span><button class="closeReader" data-action="closeReader">← Return</button> Source inspector</span>${trail.length ? '<button data-action="return">← Back</button>' : ''}</div>
      ${outside ? '<p class="caution">Set aside in Trace</p>' : phrase && !matches(row) ? '<p class="caution">This selection is outside the search results.</p>' : ''}
      <div class="role">${esc(label)}${roles.has(occurrence) ? ' · ' + roles.get(occurrence) : ''}</div>
      <h3 tabindex="-1">${highlight(row.title, phrase)}</h3>
      ${position(row)}
      ${record && record !== row ? `<button class="parentLink" data-select="${record.key}">Open parent record ${order + 1} ↗</button>` : ''}
      ${texts.length > 1 ? `<div class="controls"><button data-pass="-1" aria-label="Previous excerpt" ${pass ? '' : 'disabled'}>←</button>${pass + 1} of ${texts.length} excerpts<button data-pass="1" aria-label="Next excerpt" ${pass < texts.length - 1 ? '' : 'disabled'}>→</button></div>` : ''}
      <blockquote>${selected ? highlight(selected, term) : 'No excerpt supplied.'}</blockquote>
      ${row.kind === 'Previews' ? `<p class="caution">Acquisition preview · ${esc(row.raw.qualification_status || 'Unassessed')}</p>` : ''}
      ${row.social ? `<p class="caution">Unverified lead · ${esc(row.publisher)}<br>${esc(row.social.disclosure || 'This discussion is separate from the evidence for the claim.')}</p>` : ''}
      ${row.kind === 'Leads' ? '<p>Discovery lead only</p>' : ''}
      ${row.url ? `<a href="${esc(row.url)}" target="_blank" rel="noreferrer noopener">Open original ↗</a>` : ''}
      ${
        selected
          ? `<div class="actions">${verify ? '<button data-action="verify">Verify excerpt →</button>' : ''}<button data-action="copy">Copy citation</button>
        <button data-action="pin">${!pinned ? 'Compare' : pinned.row === row && pinned.pass === pass ? 'Unpin' : 'Read both ↗'}</button></div>`
          : ''
      }
      ${pinned ? `<p class="note">Pinned · ${esc(pinned.row.title)}<br> Choose a different excerpt to compare. <button data-action="unpin">Clear</button></p>` : ''}
      ${
        i >= 0 && more.length > 1
          ? `<div class="controls"><button data-select="${more[i - 1]?.key}" aria-label="Previous record" ${i ? '' : 'disabled'}>←</button>
        ${i + 1} / ${more.length} · ${tab === 'Trace' ? 'Records' : tab === 'Sources' ? esc(collection) : unit}<button data-select="${more[i + 1]?.key}" aria-label="Next record" ${i < more.length - 1 ? '' : 'disabled'}>→</button></div>`
          : ''
      }
      <details><summary>Source details</summary>
        ${
          [
            row.id,
            details.passage_id,
            details.content_role,
            details.attribution,
            details.start != null ? 'Characters ' + details.start + '–' + details.end : '',
            details.captured_text_sha256,
            details.observation_scope,
          ]
            .filter(Boolean)
            .map((t) => `<p>${esc(t)}</p>`)
            .join('') || 'No additional identifiers.'
        }
        ${['also_reported_by', 'contained_source_observations']
          .map((key, i) =>
            list(details[key])
              .map((ref) => {
                const related = report.byId.get(ref.evidence_id);
                return `<p>${i ? 'Shorter observation' : 'Also observed'} · ${related ? `<button data-select="${related.key}">${esc(related.title)} ↗</button>` : esc(ref.evidence_id)}</p>`;
              })
              .join(''),
          )
          .join('')}
      </details>${tab === 'Brief' && publishers.size > 1 ? publisherFigure() : ''}`;
  }
  function pair(a, b) {
    const candidates = records.filter((row) => row !== reference(a.row));
    const start = candidates.indexOf(reference(b.row));
    const words = ({ row, pass }) => lines(row)[pass] || row.title;
    const split = (text) => text.split(/([\p{L}\p{N}]+)/gu);
    function diff(first, second) {
      const common = new Set(split(second.toLowerCase()));
      return split(first)
        .map((part, i) =>
          i % 2 && !common.has(part.toLowerCase()) ? '<mark>' + esc(part) + '</mark>' : esc(part),
        )
        .join('');
    }
    popup(
      'Compare wording',
      `<div class="compareNav"><button data-diff aria-pressed="false">Highlight unique words</button>
        ${candidates.length > 1 ? '<button data-cycle="-1" aria-label="Previous comparison">←</button><span>' + (start < 0 ? 'Coverage' : start + 1 + ' / ' + candidates.length) + '</span><button data-cycle="1" aria-label="Next comparison">→</button>' : ''}</div><div class="pair">${[
          a,
          b,
        ]
          .map(({ row, pass }) => {
            const words = lines(row)[pass] || row.title;
            return `<article><div class="role">${esc(row.kind)}</div><h3>${esc(row.title)}</h3>${position(row)}
        <blockquote>${highlight(words, phrase || (demo ? (words.includes('subject to approval') ? 'subject to approval' : 'completed') : ''))}</blockquote></article>`;
          })
          .join(
            '',
          )}</div><p class="muted">Comparing supplied excerpts. Missing wording in one excerpt may appear elsewhere in the original.</p>`,
    );
    const dialogBody = rootNode.querySelector('#dialogBody');
    const toggle = dialogBody.querySelector('[data-diff]');
    const quotes = [...dialogBody.querySelectorAll('blockquote')];
    const original = quotes.map((q) => q.innerHTML);
    toggle.onclick = () => {
      const on = toggle.getAttribute('aria-pressed') !== 'true';
      toggle.setAttribute('aria-pressed', String(on));
      quotes.forEach((q, i) => (q.innerHTML = on ? diff(words(i ? b : a), words(i ? a : b)) : original[i]));
    };
    dialogBody.querySelectorAll('[data-cycle]').forEach(
      (btn) =>
        (btn.onclick = () => {
          const highlighted = toggle.getAttribute('aria-pressed') === 'true';
          const dir = Number(btn.dataset.cycle);
          const index = (start + (start < 0 && dir < 0 ? 0 : dir) + candidates.length) % candidates.length;
          pair(a, { row: candidates[index], pass: 0 });
          if (highlighted) dialogBody.querySelector('[data-diff]').click();
          dialogBody.querySelector('[data-cycle="' + dir + '"]').focus();
        }),
    );
  }
  function showSections() {
    const sections = Object.entries(r).filter(([k, v]) => v != null);
    if (r !== report.data) {
      for (const [key, value] of Object.entries(report.data)) {
        if (key !== 'unified_report' && value != null) sections.push(['Response · ' + key, value]);
      }
    }
    popup(
      'Report sections',
      `<p>Inspect the supplied report. Select a section to read its original fields.</p>
      <div class="tool-list">${sections.map(([k], i) => `<details><summary>${esc(k.replaceAll('_', ' '))}</summary><pre data-section="${i}"></pre></details>`).join('')}</div>`,
    );
    rootNode.querySelectorAll('#dialogBody details').forEach((node, i) => {
      node.ontoggle = () => {
        node.querySelector('pre').textContent = node.open ? JSON.stringify(sections[i][1], null, 2) : '';
      };
    });
  }
  function focusReader() {
    if (matchMedia('(max-width:840px)').matches) {
      if (!$('.spread').classList.contains('inspectOnly')) returnFocus = document.activeElement;
      $('.spread').classList.add('inspectOnly');
    }
    $('#reader h3')?.focus({ preventScroll: true });
    if (matchMedia('(max-width: 840px)').matches) $('#reader').scrollIntoView({ block: 'start' });
  }
  function remember() {
    trail.push({
      active,
      pass,
      tab,
      collection,
      platform,
      offset,
      phrase,
      publisher,
      when,
      grouped,
      storyIndex,
      excluded,
      spatial,
      claimMode,
      groupMode,
      group,
      y: window.scrollY,
    });
    if (trail.length > 60) trail.shift();
  }
  function select(row, focus = true, ordinal = -1) {
    if (!row) return;
    if (row !== active) remember();
    if (tab === 'Brief' && storyIndex >= 0 && readings.includes(row)) {
      storyIndex = readings.indexOf(row);
      active = row;
      pass = 0;
      paint();
      if (focus) focusReader();
      return;
    }
    active = row;
    if (tab === 'Sources') {
      const place = filtered().indexOf(row);
      if (place >= 0 && (place < offset || place >= offset + count)) {
        offset = Math.floor(place / count) * count;
        index();
      }
    }
    if (tab === 'Brief' && $('[data-action="lead"]'))
      $('[data-action="lead"]').textContent = active === lead ? 'Read source ↗' : 'Return to lead ↗';
    pass = Math.max(
      0,
      lines(row).findIndex((t) => phrase && t.toLowerCase().includes(phrase.toLowerCase())),
    );
    if (tab === 'Trace' && claimMode) pass = Math.max(0, focusPass(row));
    if (ordinal >= 0) pass = ordinal;
    root.querySelectorAll('.entry').forEach((el) => {
      const picked = Number(el.dataset.select) === row.key;
      el.classList.toggle('picked', picked);
      el.setAttribute('aria-pressed', String(picked));
    });
    stopPlot?.select(reference(row) || row, pass);
    window.AegisField?.setReaderState?.({ tab, activeUrl: row?.url || '' });
    reader();
    if (focus) focusReader();
  }
  function paint() {
    stopPlot?.dispose();
    stopPlot = null;
    shell();
    $('#pane').innerHTML = { Brief: brief, Sources: sources, Trace: trace, Method: method }[tab]();
    if (tab === 'Sources') index();
    if (tab === 'Trace') traceMatches();
    window.AegisField?.setReaderState?.({ tab, activeUrl: active?.url || '' });
    reader();
    if ($('#plot')) {
      stopPlot = plot($('#plot'), records, {
        selected: reference(active) || active,
        spatial: tab === 'Trace' && spatial,
        compact: tab === 'Brief',
        onSelect: select,
        camera,
        pass,
        groupMode: tab === 'Trace' && groupMode,
        roles: claimMode ? roles : null,
        claimMode,
        choose(choices) {
          popup(
            'Choose a passage',
            choices
              .map(
                ({ row, index, passage }, i) =>
                  `<button class="entry" data-choice="${i}">${position(row)}<strong>${index < 0 ? 'Record' : 'Passage ' + (index + 1)} · ${esc(clip(passage?.text || row.title, 88))}</strong></button>`,
              )
              .join(''),
          );
          rootNode.querySelectorAll('#dialogBody [data-choice]').forEach(
            (button) =>
              (button.onclick = () => {
                const obj = choices[button.dataset.choice];
                button.closest('dialog').close();
                select(obj.row, true, obj.index);
              }),
          );
        },
        group: new Set(tab === 'Trace' ? list(group?.all_source_ids) : []),
        excluded: tab === 'Trace' && excluded,
        query: claimMode ? '' : phrase,
        match: tab === 'Trace' ? traceMatch : matches,
      });
    }
  }
  function syncSelection() {
    const found = filtered();
    if (!found.includes(active)) {
      active = found[0];
      pass = 0;
    }
  }
  function go(t, c, clearSearch = false) {
    remember();
    tab = t;
    if (clearSearch) phrase = '';
    if (t === 'Brief' && (!active || active.social)) {
      active = readings[storyIndex] || lead;
      pass = 0;
    }
    if (t === 'Sources' && !c) syncSelection();
    if (c) {
      collection = c;
      resetFilters();
      syncSelection();
      const position = filtered().indexOf(active);
      if (position >= 0) offset = Math.floor(position / count) * count;
    }
    paint();
    root.querySelector('.sections').scrollIntoView({ block: 'nearest' });
    if (tab === 'Sources') $('#find').focus({ preventScroll: true });
    else $('[aria-current="page"]').focus({ preventScroll: true });
  }
  function jump(value) {
    const found = filtered(),
      indexValue = Number(value) - 1;
    if (!Number.isInteger(indexValue) || !found[indexValue]) return;
    const row = found[indexValue];
    select(row, false);
    $('.picked')?.focus();
  }
  function listen(name, handler) {
    root.addEventListener(name, handler, { signal: session.signal });
  }
  listen('input', (e) => {
    if (e.target.id === 'traceFind') {
      phrase = e.target.value.trim();
      offset = 0;
      traceMatches();
      reader();
    }
    if (e.target.id === 'find') {
      phrase = e.target.value.trim();
      offset = 0;
      syncSelection();
      index();
      window.AegisField?.setReaderState?.({ tab, activeUrl: active?.url || '' });
      reader();
    }
  });
  listen('keydown', (e) => {
    if (e.key === 'Escape' && $('.spread.inspectOnly')) $('.closeReader').click();
    if (e.target.id === 'jump' && e.key === 'Enter' && e.target.reportValidity()) jump(e.target.value);
  });
  listen('change', (e) => {
    const { id, value } = e.target;
    if (id === 'collection') {
      collection = value;
      resetFilters();
      active = filtered()[0];
      pass = 0;
      paint();
      $('#collection').focus({ preventScroll: true });
    }
    if (id === 'publisher' || id === 'when') {
      if (id === 'publisher') publisher = value;
      else when = value;
      offset = 0;
      syncSelection();
      index();
      window.AegisField?.setReaderState?.({ tab, activeUrl: active?.url || '' });
      reader();
    }
    if (id === 'scrub') jump(value);
    if (id === 'group') {
      group = distinct[value];
      excluded = false;
      paint();
    }
  });
  listen('click', async (e) => {
    const target = e.target.closest('button');
    if (!target) return;
    const d = target.dataset;
    if (d.platform != null) {
      platform = d.platform;
      offset = pass = 0;
      active = filtered()[0];
      paint();
      $('[data-platform][aria-pressed="true"]').focus({ preventScroll: true });
      return;
    }
    if (d.publisher) {
      remember();
      resetFilters();
      phrase = '';
      publisher = d.publisher;
      tab = 'Sources';
      collection = 'Records';
      active = filtered()[0];
      pass = 0;
      paint();
      $('#find').focus();
      return;
    }
    if (d.term != null) {
      phrase = tagged[Number(d.term)];
      offset = 0;
      const match = filtered()[0];
      if (match) {
        active = match;
        pass = Math.max(0, focusPass(active));
      }
      paint();
      $('[data-term="' + d.term + '"]')?.focus();
      return;
    }
    if (d.story != null || d.action === 'overview') {
      remember();
      storyIndex = d.story == null ? -1 : Number(d.story);
      active = readings[storyIndex] || lead;
      pass = 0;
      paint();
      $(
        '.readStrip ' +
          (d.action
            ? '[data-action="overview"]'
            : '[aria-label="' + (target.getAttribute('aria-label') || 'Next item') + '"]'),
      )?.focus({ preventScroll: true });
      return;
    }
    if (d.word) {
      groupMode = false;
      spatial = false;
      remember();
      tab = 'Trace';
      claimMode = false;
      phrase = d.word;
      offset = 0;
      paint();
      $('#traceFind').focus({ preventScroll: true });
      return;
    }
    if (d.tab === 'Sources' && tab === 'Brief' && storyIndex >= 0) return go('Sources', unit);
    if (d.tab) return go(d.tab);
    if (d.collection) return go('Sources', d.collection, !!target.closest('.coverage'));
    if (d.select != null) return select(all[Number(d.select)]);
    if (d.pair != null) return pair({ row: lead, pass: 0 }, { row: all[d.pair], pass: 0 });
    if (d.page) {
      offset += count * Number(d.page);
      index();
      $('.entry')?.focus({ preventScroll: true });
      return;
    }
    if (d.pass) {
      pass += Number(d.pass);
      stopPlot?.select(active, pass);
      reader();
      return;
    }
    if (d.view) {
      spatial = d.view === 'depth';
      paint();
      return;
    }
    if (d.analysis) {
      claimMode = d.analysis === 'links';
      groupMode = d.analysis === 'group';
      if (groupMode) {
        excluded = false;
        phrase = '';
      }
      paint();
      return;
    }
    if (d.elevation) return stopPlot?.raise?.(Number(d.elevation));
    if (d.zoom) return stopPlot?.zoom?.(Number(d.zoom));
    if (d.rotate) return stopPlot?.rotate(Number(d.rotate));
    switch (d.action) {
      case 'closeReader':
        $('.spread').classList.remove('inspectOnly');
        (returnFocus?.isConnected ? returnFocus : $('.sections [aria-current="page"]')).focus();
        break;
      case 'jump':
        if ($('#jump').reportValidity()) jump($('#jump').value);
        break;
      case 'moreTrace': {
        const visible = visibleRecords().filter(traceMatch);
        const n = $('.trace-list').querySelectorAll('[data-select]').length;
        target.insertAdjacentHTML(
          'beforebegin',
          visible
            .slice(n, n + 50)
            .map((row) => sourceButton(row))
            .join(''),
        );
        if (n + 50 >= visible.length) target.remove();
        $('.trace-list').children[n]?.focus();
        break;
      }
      case 'matches':
        $('.trace-list').scrollIntoView({ block: 'center' });
        ($('.trace-list .entry') || $('.trace-list')).focus({ preventScroll: true });
        break;
      case 'why':
        $('#reason').hidden = !$('#reason').hidden;
        break;
      case 'related':
        grouped = !grouped;
        offset = 0;
        target.setAttribute('aria-pressed', String(grouped));
        index();
        reader();
        break;
      case 'clear':
        phrase = '';
        resetFilters();
        syncSelection();
        paint();
        $('#find').focus();
        break;
      case 'lead':
        select(lead);
        break;
      case 'return': {
        const prev = trail.pop();
        if (!prev) break;
        ({
          active,
          pass,
          tab,
          collection,
          platform,
          offset,
          phrase,
          publisher,
          when,
          grouped,
          storyIndex,
          excluded,
          spatial,
          claimMode,
          groupMode,
          group,
        } = prev);
        paint();
        window.scrollTo(0, prev.y);
        $('.picked')?.focus({ preventScroll: true });
        break;
      }
      case 'export':
        download(report);
        break;
      case 'reset':
        stopPlot?.reset();
        break;
      case 'exclude':
        groupMode = false;
        excluded = !excluded;
        paint();
        $('[data-action="exclude"]').focus();
        break;
      case 'members':
        popup(
          'Related records',
          group.all_source_ids.map((id) => sourceButton(report.byId.get(id))).join(''),
        );
        rootNode.querySelectorAll('#dialogBody [data-select]').forEach(
          (btn) =>
            (btn.onclick = () => {
              btn.closest('dialog').close();
              select(all[btn.dataset.select]);
            }),
        );
        break;
      case 'details':
        showSections();
        break;
      case 'pin':
        if (!pinned) {
          pinned = { row: active, pass };
          reader();
        } else if (pinned.row === active && pinned.pass === pass) {
          pinned = null;
          reader();
        } else pair(pinned, { row: active, pass });
        break;
      case 'unpin':
        pinned = null;
        reader();
        break;
      case 'verify':
        verify?.(lines(active)[pass], active.url);
        break;
      case 'copy': {
        const text = [
          demo ? 'Fictional example' : '',
          active.title,
          active.publisher,
          dateLabel(active.date),
          lines(active)[pass],
          active.url,
        ]
          .filter(Boolean)
          .join('\n');
        try {
          await navigator.clipboard.writeText(text);
          target.textContent = 'Copied';
        } catch {
          popup('Copy citation', '<p class="note">' + esc(text) + '</p>');
        }
        break;
      }
    }
  });
  if (phrase && tab === 'Sources') {
    const hit = filtered()[0];
    if (hit) {
      active = hit;
      pass = Math.max(0, focusPass(hit));
    }
  }
  paint();
  $('h1')?.focus({ preventScroll: true });
  if (demo && active && report.byId.get(compareId))
    pair({ row: active, pass: 0 }, { row: report.byId.get(compareId), pass: 0 });
  return () => {
    session.abort();
    stopPlot?.dispose();
  };
}
