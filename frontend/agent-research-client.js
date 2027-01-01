/* Shared cold-start handling and server-observed research progress. No simulated ETA. */
(function (root) {
  'use strict';
  const STARTUP_MS = 90000;
  const ANALYSIS_MS = null; // No elapsed-time cutoff for live research.
  const PHASES = { accepted: 0, analysis: 1, report: 2 };
  const LABELS = { accepted: 'Request accepted', analysis: 'Running agent research', report: 'Assembling the report' };
  const api = path => typeof root.getAegisApiUrl === 'function' ? root.getAegisApiUrl(path) : path;
  const scriptBase = (typeof document !== 'undefined' && document.currentScript?.src)
    ? document.currentScript.src
    : (typeof location !== 'undefined' && location.href ? location.href : '');
  let fieldModulePromise = null;

  function ensureFieldCss() {
    if (typeof document === 'undefined' || !document.head?.appendChild || !scriptBase) return;
    if (document.getElementById('aegis-evidence-field-css')) return;
    const link = document.createElement('link');
    link.id = 'aegis-evidence-field-css';
    link.rel = 'stylesheet';
    link.href = new URL('edition/evidence-field.css', scriptBase).href;
    document.head.appendChild(link);
  }

  function loadFieldModule() {
    if (typeof window === 'undefined' || typeof document === 'undefined' || !document.head?.appendChild || !scriptBase) {
      return Promise.resolve(null);
    }
    if (document.documentElement?.hasAttribute?.('data-edition')) return Promise.resolve(null);
    ensureFieldCss();
    if (!fieldModulePromise) {
      fieldModulePromise = import(new URL('edition/evidence-field.js', scriptBase).href).catch(() => null);
    }
    return fieldModulePromise;
  }

  // A separate list for each run. Search hits and feed summaries never enter it.
  // In browsers, rows stream openly over the full-page AegisField 3D world and
  // steer the camera on arrival, hover, focus, and publisher selection.
  function createArticleList(host) {
    const seen = new Set();
    const collected = [];
    let latestHarvest = null;
    let latestReport = null;
    let field = null;
    let fieldMod = null;
    let fieldRequested = false;
    let activePublisher = '';
    let filterStrip = null;
    let section, heading, list, note, tools, search, mode, topic, counts, unavailable;
    let interacted = false;
    const cards = new Map();
    const saved = new Set();
    let highlights = new Set();
    try { for (const id of JSON.parse(root.localStorage.getItem('aegis.bookmarks') || '[]')) saved.add(id); } catch {}

    function element(tag, label) {
      const node = document.createElement(tag);
      node.textContent = label;
      return node;
    }
    function filter() {
      if (!tools) return;
      const text = search.value.toLowerCase().trim();
      let visible = 0;
      const pubs = new Set();
      for (const [id, {row, item}] of cards) {
        const matches = (!activePublisher || activePublisher === row.publisher.replace(/^www\./i, '') || activePublisher === row.publisher)
          && (!topic.value || topic.value === row.category)
          && (mode.value !== 'saved' || saved.has(id))
          && (mode.value !== 'highlights' || highlights.has(id))
          && (mode.value !== 'unique' || !row.duplicate_of)
          && (!text || [row.title, row.publisher, row.author, ...row.passages].join(' ').toLowerCase().includes(text));
        item.hidden = !matches;
        if (matches) { visible++; pubs.add(row.publisher); }
      }
      counts.textContent = visible + ' of ' + cards.size + ' articles · ' + pubs.size + ' publishers';
    }
    function toolbar() {
      tools = element('div','');
      tools.className = 'collection-tools';
      search = element('input','');
      search.type = 'search';
      search.placeholder = 'Search articles and publishers';
      search.setAttribute('aria-label', search.placeholder);
      mode = element('select','');
      mode.setAttribute('aria-label', 'Article selection');
      for (const [value, label] of [['all','All articles'],['unique','Hide copies'],['saved','Saved']]) mode.add(new Option(label,value));
      topic = element('select','');
      topic.setAttribute('aria-label', 'Topic');
      topic.add(new Option('All topics',''));
      counts = element('small','');
      const order = element('select','');
      order.setAttribute('aria-label','Sort articles');
      for (const [key,label] of [['collected_at','Arrival'],['published_at','Latest'],['relevance','Relevance']]) order.add(new Option(label,key));
      order.onchange = () => {
        const key = order.value;
        const ordered = [...cards.values()].sort(({row:a},{row:b}) => key === 'relevance' ? b[key]-a[key] :
          key === 'published_at' ? b[key].localeCompare(a[key]) : a[key].localeCompare(b[key]));
        for (const entry of ordered) list.appendChild(entry.item);
      };
      const download = element('button','Export articles');
      download.type = 'button';
      download.onclick = () => {
        const data = [...cards.values()].filter(c => !c.item.hidden).map(c => c.row);
        const link = element('a','');
        link.href = URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
        link.download = 'aegis-articles.json';
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 2000);
      };
      tools.append(search, mode, topic, order, download, counts);
      tools.addEventListener('input',filter);
      section.insertBefore(tools,list);
      for (const name of ['focusin','pointerdown','wheel','touchstart']) section.addEventListener(name, () => { interacted = true; }, {passive:true});
    }
    function card(row, item) {
      if (!tools) toolbar();
      cards.set(row.id,{row,item});
      if (![...topic.options].some(o => o.value === row.category)) topic.add(new Option(row.category,row.category));
      const meta = element('span',[row.published_at || 'Undated',row.category,row.author,
        row.duplicate_of ? 'Repeated text' : ''].filter(Boolean).join(' · '));
      const body = element('div','');
      body.className = 'article-copy';
      body.append(element('p', row.passages.slice(0,2).join(' ') || 'No complete excerpt available. The headline opens the original.'));
      if (row.passages.length > 2) {
        const more = element('details','');
        more.append(element('summary','More from this article'),element('p',row.passages.slice(2).join(' ')));
        body.append(more);
      }
      const save = element('button','');
      save.type = 'button';
      function paint() {
        save.textContent = saved.has(row.id) ? 'Saved' : 'Save';
        save.setAttribute('aria-pressed', String(saved.has(row.id)));
      }
      paint();
      save.onclick = () => {
        saved.has(row.id) ? saved.delete(row.id) : saved.add(row.id);
        try { root.localStorage.setItem('aegis.bookmarks', JSON.stringify([...saved])); } catch {}
        paint(); filter();
      };
      body.append(save);
      item.append(meta,body);
    }

    function updateRowsFromField() {
      if (!list || !fieldMod?.classifySources) return;
      const { rows } = fieldMod.classifySources(collected, latestReport);
      const byUrl = new Map(rows.map(r => [r.url, r]));
      const counts = new Map();
      for (const r of rows) counts.set(r.publisher, (counts.get(r.publisher) || 0) + 1);
      const sortedHosts = [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));

      for (const li of list.children) {
        const a = li.querySelector?.('a');
        const info = a ? byUrl.get(a.href) : null;
        if (!info) continue;
        li.setAttribute('data-status', info.status);
        li.hidden = Boolean(activePublisher && info.publisher !== activePublisher);
        const meta = li.querySelector?.('small');
        if (meta) {
          const tag = info.status === 'qualified'
            ? (info.citations > 1 ? ` · Qualified (${info.citations}×)` : ' · Qualified')
            : info.status === 'retained' ? ' · Retained'
              : info.status === 'filtered' ? ' · Filtered' : '';
          meta.textContent = info.publisher + tag;
        }
      }

      filter();
      if (section && sortedHosts.length >= 2 && typeof document.createElement === 'function' && section.insertBefore) {
        if (!filterStrip) {
          filterStrip = document.createElement('div');
          filterStrip.className = 'as-inline-filters';
          filterStrip.setAttribute('role', 'group');
          filterStrip.setAttribute('aria-label', 'Filter by publisher');
          section.insertBefore(filterStrip, list);
        }
        filterStrip.replaceChildren();
        const addBtn = (label, hostKey) => {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'as-lane-btn';
          btn.setAttribute('aria-pressed', String(activePublisher === hostKey));
          btn.textContent = label;
          btn.onclick = () => {
            activePublisher = activePublisher === hostKey ? '' : hostKey;
            field?.setPublisherFilter?.(activePublisher);
            updateRowsFromField();
          };
          filterStrip.appendChild(btn);
        };
        addBtn(`All ${rows.length}`, '');
        for (const [hostName, count] of sortedHosts.slice(0, 8)) {
          addBtn(`${hostName} ${count}`, hostName);
        }
      }
    }

    function syncField() {
      if (!section) return;
      if (field) {
        field.setData(collected, latestHarvest, latestReport);
        updateRowsFromField();
        return;
      }
      if (fieldRequested || typeof window === 'undefined' || typeof document === 'undefined' || !document.head?.appendChild) return;
      fieldRequested = true;
      loadFieldModule().then(async mod => {
        if (!mod?.ensureEvidenceField) return;
        fieldMod = mod;
        const inst = await mod.ensureEvidenceField();
        if (!inst) return;
        field = inst;
        field.setData(collected, latestHarvest, latestReport);
        updateRowsFromField();
      }).catch(() => {});
    }

    function update(event) {
      if (!host) return;
      if (event && event.phase === 'harvesting') {
        latestHarvest = {
          stage: event.stage,
          queries_generated: event.queries_generated,
          candidate_urls: event.candidate_urls,
          reads_attempted: event.reads_attempted,
          failed_reads: event.failed_reads,
          unread_candidates: event.unread_candidates,
          unread_reasons: event.unread_reasons,
        };
      }
      if (Array.isArray(event?.fetched_articles)) {
        for (const row of event.fetched_articles) {
          let url;
          try { url = new URL(row?.url); } catch { continue; }
          if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password || seen.has(url.href)) continue;
          if (!section) {
            section = document.createElement('details');
            section.className = 'fetched-articles aegis-sources';
            section.open = true;
            heading = document.createElement('summary');
            heading.setAttribute('aria-live', 'polite');
            note = document.createElement('p');
            note.textContent = 'Pages appear as they finish loading. Aegis is still checking which ones answer your question.';
            list = document.createElement('ol');
            section.append(heading, note, list);
            host.appendChild(section);
          }
          const hostName = url.hostname.replace(/^www\./i, '');
          const cleanRow = { url: url.href, title: String(row.title || url.hostname), publisher: row.publisher || url.hostname };
          const rich = Boolean(row.id && Array.isArray(row.passages));
          collected.push(rich ? {...row,...cleanRow} : cleanRow);
          const item = document.createElement('li');
          item.className = 'is-new';
          item.setAttribute('data-status', 'fetched');
          const link = document.createElement('a');
          link.href = url.href;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          link.textContent = cleanRow.title;
          const publisher = document.createElement('small');
          publisher.textContent = hostName;
          if (item.addEventListener) {
            const focus = () => field?.focusSource?.(url.href);
            const blur = () => field?.focusSource?.('');
            item.addEventListener('pointerenter', focus);
            item.addEventListener('focusin', focus);
            item.addEventListener('pointerleave', blur);
            item.addEventListener('focusout', blur);
          }
          item.append(link, publisher);
          if (rich) card(collected.at(-1), item);
          list.appendChild(item);
          seen.add(url.href);
          heading.textContent = 'Sources (' + seen.size + ')';
        }
      }
      if (section && event?.stage === 'HARVEST_COMPLETE') {
        const reasons = event.unread_reasons || {};
        const limits = [
          ['HOST_READ_BUDGET_EXHAUSTED', 'publisher limit'],
          ['WRAPPER_READ_BUDGET_EXHAUSTED', 'redirect limit'],
          ['DISCOVERY_READ_BUDGET_EXHAUSTED', 'index limit'],
          ['PERMISSION_REQUIRED', 'permission required'],
          ['UNVERIFIED', 'source permission unverified'],
          ['BLOCKED', 'blocked by publisher policy'],
        ].filter(([key]) => Number.isInteger(reasons[key]) && reasons[key] > 0)
          .map(([key, label]) => reasons[key] + ' ' + label);
        note.textContent = 'Fetched pages may include unrelated or older material. Check the final citations for evidence.' +
          (event.failed_reads ? ' Failed reads in this pass — ' + event.failed_reads + '.' : '') +
          (event.unread_candidates ? ' Links left unread in this pass — ' + event.unread_candidates +
            (limits.length ? ' (' + limits.join(', ') + ')' : '') + '.' : '');
      }
      if (section) { filter(); syncField(); }
    }
    return {
      reading() { return interacted; },
      update,
      setReport(reportData) {
        latestReport = reportData || null;
        const library = reportData?.unified_report?.article_library;
        if (library?.items) {
          update({fetched_articles:library.items});
          highlights = new Set(library.highlights || []);
          if (tools && highlights.size && !mode.querySelector('[value="highlights"]')) mode.add(new Option('Highlights','highlights'));
          if (tools) {
            heading.textContent = 'All articles (' + cards.size + ')';
            note.textContent = 'Reading collection · Citations are listed separately in Sources.';
            for (const {row,item} of cards.values()) {
              item.classList.toggle('article-lead', highlights.has(row.id));
              const related = collected.filter(r => r.event_id && r.event_id === row.event_id && r.id !== row.id);
              if (related.length && !item.querySelector('.related-articles')) {
                const details = element('details','');
                details.className = 'related-articles';
                details.append(element('summary',related.length + ' related'));
                for (const other of related) {
                  const link = element('a',other.title);
                  link.href = other.url;
                  link.target = '_blank';
                  link.rel = 'noopener noreferrer';
                  details.append(link);
                }
                item.append(details);
              }
            }
          }
          if (library.unavailable?.length && host && !unavailable) {
            unavailable = element('details','');
            unavailable.className = 'read-failures';
            unavailable.append(element('summary','Unavailable (' + library.unavailable.length + ')'));
            for (const r of library.unavailable) unavailable.append(element('p',r.publisher + ' · ' + r.reason.replaceAll('_',' ').toLowerCase()));
            (section || host).appendChild(unavailable);
          }
          filter();
        }
        if (section) syncField();
      },
      getSnapshot() {
        return { items: collected.slice(), harvest: latestHarvest ? { ...latestHarvest } : null };
      },
      attach(destination, complete = true) {
        if (!section && unavailable && destination) destination.appendChild(unavailable);
        if (!section || !destination) return;
        if (!complete) note.textContent = 'Research stopped before the report was ready. These pages have not been verified.';
        destination.appendChild(section);
      },
      dispose() {
        field?.setPublisherFilter?.('');
        field?.focusSource?.('');
      },
    };
  }

  function createProgress(target, options = {}) {
    const mount = typeof target === 'string' ? document.querySelector(target) : target;
    if (!mount) return null;
    mount.innerHTML = `<section class="research-progress agent-progress-box">
      <h3 data-r-title></h3><p data-r-status role="status" aria-live="polite">Connecting to the backend; a free server may need to wake.</p>
      <label>Overall confirmed stages <span data-r-count>0 / 3</span>
        <progress data-r-overall max="3" aria-label="Confirmed overall stages"></progress></label>
      <p>Stages have different durations. This bar is not a time-remaining estimate.</p>
      <div data-r-pass hidden><label data-r-step></label>
        <progress data-r-work max="13" value="0" aria-label="Confirmed steps in this research pass"></progress>
        <p>Each pass is counted separately; completing a pass does not mean the whole analysis is complete.</p></div>
      <p><span data-r-elapsed>0s elapsed</span> · Articles appear as they load. You can stop waiting at any time.</p>
      <div class="research-progress-actions">
        <button type="button" class="research-cancel-btn" data-r-cancel>Cancel Investigation</button>
      </div>
      <div data-r-articles></div>
      <details data-r-debug><summary>Connection diagnostics</summary><pre data-r-diagnostics></pre></details>
    </section>`;
    root.AegisMarkResearch?.(mount);
    const find = name => mount.querySelector(`[data-r-${name}]`);
    find('title').textContent = options.title || 'Research progress';
    const started = Date.now();
    const diagnostic = { phase: 'startup', analysis_id: 'Not assigned', last_backend_event: 'None', http_status: null };
    const articles = createArticleList(find('articles'));
    root.__aegisLastRunArticles = () => articles.getSnapshot();
    const passes = new Map();
    const cancelListeners = [];
    let cancelled = false;
    let stopped = false;
    const cancelBtn = find('cancel');
    const triggerCancel = () => {
      if (stopped || cancelled) return;
      cancelled = true;
      if (cancelBtn) { cancelBtn.disabled = true; cancelBtn.textContent = 'Cancelling…'; }
      diagnostic.phase = 'cancelled';
      find('status').textContent = 'Investigation cancelled by user. Server work may still finish.';
      cancelListeners.splice(0).forEach(fn => { try { fn(); } catch (_) {} });
      stop();
    };
    if (cancelBtn && typeof cancelBtn.addEventListener === 'function') {
      cancelBtn.addEventListener('click', triggerCancel);
    }
    const refresh = () => {
      find('elapsed').textContent = `${Math.floor((Date.now() - started) / 1000)}s elapsed`;
      find('diagnostics').textContent = JSON.stringify(diagnostic, null, 2);
    };
    const timer = setInterval(refresh, 1000);
    function update(event = {}) {
      if (stopped) return;
      if (event.phase) diagnostic.phase = event.phase;
      if (event.http_status) diagnostic.http_status = event.http_status;
      for (const key of ['startup_attempt', 'startup_http_status', 'startup_error', 'backend_status']) {
        if (event[key] != null) diagnostic[key] = event[key];
      }
      if (event.analysis_id) diagnostic.analysis_id = event.analysis_id;
      if (event.elapsed_seconds != null) diagnostic.backend_elapsed_seconds = event.elapsed_seconds;
      if (event.analysis_id) diagnostic.last_backend_event = new Date().toISOString();
      if (Object.hasOwn(PHASES, event.phase)) {
        find('overall').value = PHASES[event.phase];
        find('count').textContent = `${PHASES[event.phase]} / 3`;
        find('status').textContent = LABELS[event.phase];
      }
      if (event.phase === 'legacy') {
        find('overall').removeAttribute('value');
        find('status').textContent = 'This backend has no live-progress support. Waiting for its report; progress is unknown.';
      }
      if (typeof event.pipeline_pass === 'string' && Number.isInteger(event.pipeline_completed) && Number.isInteger(event.pipeline_total) && event.pipeline_total > 0 && event.pipeline_total <= 30 && event.pipeline_completed >= 0 && event.pipeline_completed <= event.pipeline_total) {
        if (!passes.has(event.pipeline_pass)) passes.set(event.pipeline_pass, passes.size + 1);
        find('pass').hidden = false;
        find('work').value = event.pipeline_completed;
        find('work').max = event.pipeline_total;
        find('step').textContent = `Research pass ${passes.get(event.pipeline_pass)}: ${event.pipeline_completed} / ${event.pipeline_total} steps finished — ${event.pipeline_step}`;
        diagnostic.research_step = event.pipeline_step;
        find('status').textContent = event.pipeline_completed === event.pipeline_total ? 'Research pass finished; agent analysis may still be running.' : `Research: ${event.pipeline_step}`;
        if (event.pipeline_failed) {
          diagnostic.research_pass_incomplete = true;
          find('status').textContent = 'Research pass could not finish. A report, if returned, may have evidence limitations.';
        }
      }
      if (event.phase === 'harvesting') {
        articles.update(event);
        diagnostic.harvesting = { ...event, fetched_articles: undefined };
        find('status').textContent = `Acquiring public sources: ${Number(event.candidate_urls) || 0} URLs, ${Number(event.reads_attempted) || 0} reads, ${Number(event.article_bodies) || 0} article bodies. Not yet qualified evidence.`;
      }
      if (event.phase) root.AegisField?.setPhase?.(event.phase);
      if (event.acquisition_metrics) diagnostic.acquisition_metrics = event.acquisition_metrics;
      refresh();
    }
    function stop() {
      clearInterval(timer);
      stopped = true;
      if (cancelBtn) cancelBtn.disabled = true;
      refresh();
    }
    return {
      update,
      cancel: triggerCancel,
      isCancelled: () => cancelled,
      onCancel(fn) {
        if (typeof fn !== 'function') return;
        if (cancelled) fn();
        else cancelListeners.push(fn);
      },
      setReport(reportData) {
        articles.setReport(reportData);
      },
      finish(callback) {
        find('overall').value = 3;
        find('count').textContent = '3 / 3';
        find('status').textContent = 'Report received. Research may be incomplete; inspect the evidence and uncertainty. Completion is not verification.';
        diagnostic.phase = 'complete'; stop();
        const debug = find('debug');
        if (callback) { callback(); articles.attach(mount); mount.appendChild(debug); }
      },
      error(message) {
        diagnostic.phase = 'failed';
        find('status').textContent = message; stop();
      }
    };
  }

  async function consumeStream(response, onEvent) {
    if (!response.body || !response.headers.get('content-type')?.includes('text/event-stream')) throw new Error('Backend did not return a live-progress stream.');
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let pending = '', bytes = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        bytes += value.byteLength;
        if (bytes > 32 * 1024 * 1024) throw new Error('Research response exceeded the safe display limit.');
        pending += decoder.decode(value, { stream: true });
        if (pending.indexOf('\r') !== -1) pending = pending.replace(/\r\n/g, '\n');
        let boundary;
        while ((boundary = pending.indexOf('\n\n')) !== -1) {
          const block = pending.slice(0, boundary); pending = pending.slice(boundary + 2);
          const lines = block.split('\n');
          const type = lines.find(line => line.startsWith('event:'))?.slice(6).trim();
          const text = lines.filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n');
          if (!text) continue;
          const data = JSON.parse(text);
          onEvent(type, data);
          if (type === 'error') throw new Error(data.status === 429 ? 'Another scan is still running. Wait before retrying.' : data.status === 504 ? 'Backend observation wait expired. Server work may still continue.' : 'The backend could not finish the report. Server work may still continue.');
          if (type === 'result') {
            if (!data.result || typeof data.result !== 'object' || Array.isArray(data.result)) throw new Error('Backend returned an invalid report.');
            return data.result;
          }
        }
        if (pending.length > 16 * 1024 * 1024) throw new Error('Research event exceeded the safe display limit.');
      }
      throw new Error('Connection ended before a completed report. Server work may still continue.');
    } finally {
      await reader.cancel().catch(() => {});
      reader.releaseLock();
    }
  }

  const jobsPath = '/api/research/jobs';
  const pendingKey = 'aegis.research.active.v1';
  function pending() {
    try {
      const rows = JSON.parse(root.localStorage.getItem(pendingKey) || '[]');
      return rows.filter(r => /^[a-f0-9-]{36}$/.test(r.id));
    } catch { return []; }
  }
  function track(job, done = false) {
    const rows = pending().filter(r => r.id !== job.id);
    if (!done) rows.unshift(job);
    try { root.localStorage.setItem(pendingKey, JSON.stringify(rows.slice(0, 40))); } catch {}
  }
  async function cancel(job) {
    const response = await root.fetch(api(jobsPath + '/' + job.id + '/cancel'), {
      method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({key: job.key})
    });
    if (response.ok) track(job, true);
    return response.ok;
  }
  async function follow(job, update, signal, fetcher) {
    let cursor = 0, retries = 0, previous = '';
    update({phase:'accepted', job, analysis_id: job.id});
    while (!signal.aborted) {
      let data;
      try {
        const res = await fetcher(api(jobsPath + '/' + job.id + '?after=' + cursor),
          {cache:'no-store', signal: AbortSignal.any([signal, AbortSignal.timeout(25000)])});
        if (res.status === 404) throw new Error('This investigation is unavailable.');
        if (!res.ok) throw new TypeError('Waiting for connection');
        data = await res.json();
        retries = 0;
      } catch (error) {
        if (signal.aborted || error.name === 'Error') throw error;
        update({reconnecting:true});
        await new Promise(resolve => setTimeout(resolve, Math.min(15000, 1000 * 2 ** ++retries)));
        continue;
      }
      const progress = {...data.progress, elapsed_seconds:data.elapsed_seconds, analysis_id:job.id};
      if (data.articles?.length) {
        update({...progress, phase:'harvesting', fetched_articles:data.articles});
        cursor = data.cursor;
      }
      const stamp = JSON.stringify(data.progress);
      if (previous !== stamp) { update(progress); previous = stamp; }
      if (data.state === 'complete' && data.result) {
        root.AegisHistory?.remember?.(data.result.unified_report);
        track(job, true);
        return data.result;
      }
      if (['failed','cancelled'].includes(data.state)) {
        track(job, true);
        throw new Error(data.reason || 'Research cancelled.');
      }
      await new Promise(resolve => setTimeout(resolve, root.document?.hidden ? 6000 : 1500));
    }
    throw new DOMException('Detached', 'AbortError');
  }

  async function run(path, payload, progress, options = {}) {
    const fetcher = options.fetch || root.fetch.bind(root);
    const started = Date.now();
    let analysisId = 'Not assigned', phase = 'startup', httpStatus = null;
    const update = event => { if (progress) progress.update(event); };
    const startupMs = options.startupMs ?? STARTUP_MS;
    const analysisMs = options.analysisMs ?? ANALYSIS_MS;
    let ready = false, attempts = 0;
    let userCancelled = false;
    const controller = new AbortController();
    const markCancelled = () => {
      userCancelled = true;
      controller.abort();
    };
    if (progress && typeof progress.onCancel === 'function') progress.onCancel(markCancelled);
    if (options.signal) {
      if (options.signal.aborted) markCancelled();
      else options.signal.addEventListener('abort', markCancelled, { once: true });
    }
    const startupDeadline = Date.now() + startupMs;
    try {
      while (Date.now() < startupDeadline) {
        if (userCancelled) throw new DOMException('cancelled', 'AbortError');
        update({ startup_attempt: ++attempts });
        try {
          const response = await fetcher(api('/api/healthz'), { signal: AbortSignal.timeout(Math.max(1, Math.min(15000, startupDeadline - Date.now()))), cache: 'no-store' });
          update({ startup_http_status: response.status });
          if (response.ok && (await response.json()).status === 'ok') { ready = true; break; }
        } catch (error) {
          update({ startup_error: ['AbortError', 'TimeoutError'].includes(error.name) ? 'Health check timed out' : 'Health request failed' });
        }
        if (userCancelled) throw new DOMException('cancelled', 'AbortError');
        await new Promise(resolve => setTimeout(resolve, Math.min(1000, Math.max(0, startupDeadline - Date.now()))));
      }
      if (!ready) throw new Error('Backend startup wait expired. Check connectivity or Render service status.');
      phase = 'request'; update({ phase });
      const timeout = analysisMs == null ? null : setTimeout(() => controller.abort(), analysisMs);
      const request = { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload), signal: controller.signal };
      try {
        const agent = path.split('/')[2];
        if (options.resume || ((options.jobs ?? !options.fetch) && root.crypto?.randomUUID && !payload.phone_number &&
            ['trending','personal','brandshield','scout'].includes(agent))) {
          let job = options.resume;
          if (!job) {
            const key = root.crypto.randomUUID();
            const response = await fetcher(api(jobsPath), {...request,body:JSON.stringify({agent,payload,key})});
            if (response.ok) {
              const {id} = await response.json();
              job = {id,key,agent,query: payload.asset_name || payload.name || payload.brand_name || payload.ticker || payload.query};
              track(job);
            } else if (![404,405].includes(response.status)) {
              throw new Error('Research queue unavailable (HTTP ' + response.status + ').');
            }
          }
          if (job) {
            analysisId = job.id;
            return await follow(job, update, controller.signal, fetcher);
          }
        }
        let response = await fetcher(api(`${path}/stream`), request);
        httpStatus = response.status; update({ http_status: httpStatus });
        // Safe rollback compatibility: a missing route did not start research.
        // Never resubmit after timeouts, 429, 5xx, or a partially received stream.
        if ([404, 405].includes(response.status)) {
          phase = 'legacy'; update({ phase });
          response = await fetcher(api(path), request);
          httpStatus = response.status; update({ http_status: httpStatus });
          if (!response.ok) throw new Error(`Research request failed (HTTP ${response.status}). No automatic retry was made.`);
          const legacyResult = await response.json();
          if (!legacyResult || typeof legacyResult !== 'object' || Array.isArray(legacyResult)) throw new Error('Backend returned an invalid report.');
          return legacyResult;
        }
        if (!response.ok) throw new Error(response.status === 429 ? 'Another scan is still running. Wait before retrying.' : `Research request failed (HTTP ${response.status}). No automatic retry was made.`);
        return await consumeStream(response, (type, data) => {
          if (typeof data.analysis_id === 'string' && /^[a-f0-9-]{36}$/i.test(data.analysis_id)) analysisId = data.analysis_id;
          if (data.phase) phase = data.phase;
          if (type === 'error') data.backend_status = data.status;
          update(data);
          if (type === 'progress' && data.phase) console.info('[Aegis research]', { analysis_id: analysisId, phase, elapsed_seconds: data.elapsed_seconds });
        });
      } finally { clearTimeout(timeout); }
    } catch (cause) {
      const reason = userCancelled
        ? 'Investigation cancelled by user. Server work may still finish.'
        : ['AbortError', 'TimeoutError'].includes(cause.name)
        ? 'Analysis wait expired. This does not prove the backend is down; server work may still continue. Do not repeatedly retry.'
        : cause.name === 'TypeError' ? 'Research connection interrupted. Check network, CORS or proxy availability; server work may still continue.'
        : cause.name === 'SyntaxError' ? 'Backend returned an unreadable research response; no completed report is claimed.' : cause.message;
      const error = new Error(`${reason} Analysis ID: ${analysisId}. Last phase: ${phase}. Elapsed: ${Math.floor((Date.now() - started) / 1000)}s. HTTP: ${httpStatus ?? 'unavailable'}.`);
      if (progress) progress.error(error.message);
      throw error;
    }
  }

  const exported = { pending, cancel, createArticleList, createProgress, run, consumeStream, STARTUP_MS, ANALYSIS_MS };
  root.AegisResearch = exported;
  if (typeof module !== 'undefined' && module.exports) module.exports = exported;
})(typeof window !== 'undefined' ? window : globalThis);
