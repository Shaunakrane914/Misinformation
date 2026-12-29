// Recent completed investigations: no fixtures, model calls or automatic reruns.
(() => {
  const escape = (value) =>
    String(value ?? '').replace(
      /[&<>"']/g,
      (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch],
    );
  let reports = [];
  let activeController = null;

  function setBannerState(banner, state, text) {
    if (!banner) return;
    banner.classList.remove('waking', 'live', 'err');
    if (state) banner.classList.add(state);
    banner.textContent = text;
  }

  const byId = (id) => document.getElementById(id);
  const chosen = new Set();
  let page = 0;
  const pageSize = 6;
  function updatePair() {
    const button = byId('compareHistory');
    button.textContent = 'Compare selected (' + chosen.size + '/2)';
    button.disabled = chosen.size !== 2;
    for (const box of document.querySelectorAll('[data-choose]'))
      box.disabled = chosen.size === 2 && !box.checked;
  }
  function remove(id) {
    const entries = window.AegisHistory.entries(),
      index = entries.findIndex((row) => row.id === id);
    if (index < 0 || !window.AegisHistory.save(entries.filter((row) => row.id !== id))) return;
    chosen.delete(id);
    byId('undoRemoval').innerHTML = 'Link removed on this browser. <button>Undo</button>';
    byId('undoRemoval').querySelector('button').onclick = () => {
      const recent = window.AegisHistory.entries().filter((row) => row.id !== id);
      if (recent.length >= 50) {
        byId('undoRemoval').textContent = 'History is full.';
        return;
      }
      recent.splice(index, 0, entries[index]);
      if (window.AegisHistory.save(recent)) {
        byId('undoRemoval').textContent = 'Link restored.';
        load();
      }
    };
    load();
  }
  function render() {
    const query = document.getElementById('searchInput').value.toLowerCase();
    const filter = document.querySelector('.db-filter-btn.active')?.dataset.filter || 'all';
    const rows = reports.filter(
      (row) =>
        (filter === 'all' || row.agent === filter) &&
        String(row.query || '')
          .toLowerCase()
          .includes(query),
    );
    page = Math.max(0, Math.min(page, Math.ceil(rows.length / pageSize) - 1));
    const start = page * pageSize;
    byId('claimsContainer').innerHTML = rows.length
      ? rows
          .slice(start, start + pageSize)
          .map((row) => {
            const claim = row.kind === 'claim';
            const date = Date.parse(row.created_at);
            const label = Number.isFinite(date) ? new Date(date).toLocaleString() : 'Date unavailable';
            return `<article class="claim-card">
        <small>${escape(String(row.agent || 'Research').replaceAll('_', ' '))} · ${escape(label)} · ${claim ? 'Claim status' : row.localOnly ? 'Local link' : 'Saved report'}</small>
        <h2><a href="status.html?${claim ? 'id' : 'report'}=${encodeURIComponent(row.id)}">${escape(row.query || 'Saved investigation')}</a></h2>
        <p>${escape(row.summary || (row.localOnly ? 'Open to check availability.' : 'Open to review the evidence.'))}</p>
        <div class="historyActions">
          ${claim ? '' : '<label><input type="checkbox" data-choose="' + escape(row.id) + '" ' + (chosen.has(row.id) ? 'checked' : '') + '> Compare</label>'}
          <details><summary>Full ID</summary><code>${escape(row.id)}</code></details>
          <button data-remove="${escape(row.id)}">Remove link</button>
        </div></article>`;
          })
          .join('')
      : reports.length
        ? '<p>No links match these filters.</p>'
        : '<p class="emptyHistory">Your next saved investigation will appear here.<br><a href="index.html">Start a search ↗</a></p>';
    byId('historyPager').innerHTML =
      rows.length > pageSize
        ? `<button data-page="-1" ${page ? '' : 'disabled'}>← Previous</button><span>${start + 1}–${Math.min(rows.length, start + pageSize)} of ${rows.length}</span><button data-page="1" ${start + pageSize < rows.length ? '' : 'disabled'}>Next →</button>`
        : '';
    updatePair();
  }

  async function load() {
    const banner = document.getElementById('statusBanner');
    if (activeController) {
      try {
        activeController.abort();
      } catch (_) {}
    }
    activeController = new AbortController();
    const signal = activeController.signal;

    const entries = window.AegisHistory?.entries() || [];
    const claims = entries
      .filter((row) => row.kind === 'claim')
      .map((row) => ({
        ...row,
        summary: 'Open for the latest claim status.',
        passage_words: 'Not measured',
      }));
    const ids = entries.filter((row) => row.kind !== 'claim').map((row) => row.id);
    reports = entries.map((row) => ({ ...row, localOnly: true }));
    if (!ids.length) {
      setBannerState(
        banner,
        'live',
        claims.length
          ? 'Saved claim status links; open a link for its current result.'
          : 'No report links saved in this browser yet.',
      );
      render();
      return;
    }
    setBannerState(banner, 'waking', 'Loading saved reports…');
    try {
      const combined =
        typeof AbortSignal !== 'undefined' && AbortSignal.any
          ? AbortSignal.any([signal, AbortSignal.timeout(10000)])
          : signal;
      const response = await fetch(
        window.getAegisApiUrl('/api/investigations?ids=' + encodeURIComponent(ids.join(','))),
        { signal: combined },
      );
      if (signal.aborted) return;
      if (!response.ok) throw new Error('History unavailable');
      const details = new Map(((await response.json()).investigations || []).map((row) => [row.id, row]));
      reports = entries.map((row) =>
        row.kind === 'claim' ? row : { ...row, ...details.get(row.id), localOnly: !details.has(row.id) },
      );
      setBannerState(
        banner,
        'live',
        `${details.size} reports · ${claims.length} claim links · ${ids.filter((id) => !details.has(id)).length} unavailable reports`,
      );
    } catch (_) {
      if (signal.aborted) return;
      setBannerState(
        banner,
        'err',
        'History could not be loaded. Your saved links are retained; refresh to try again.',
      );
    }
    render();
  }

  document.addEventListener('DOMContentLoaded', () => {
    const pref = byId('rememberSearch');
    pref.checked = window.AegisHistory.enabled();
    pref.onchange = () => {
      if (!window.AegisHistory.enable(pref.checked)) pref.checked = !pref.checked;
    };
    byId('claimsContainer').onclick = (e) => {
      const d = e.target.dataset;
      if (d.remove) remove(d.remove);
      if (d.choose) {
        if (e.target.checked) chosen.add(d.choose);
        else chosen.delete(d.choose);
        updatePair();
      }
    };
    byId('historyPager').onclick = (e) => {
      if (e.target.dataset.page) {
        page += Number(e.target.dataset.page);
        render();
        byId('searchInput').focus();
      }
    };
    byId('compareHistory').onclick = async () => {
      const target = byId('compareBody');
      byId('historyCompare').showModal();
      target.textContent = 'Opening both stored reports…';
      try {
        const { compareSnapshots } = await import('./edition/snapshots.js');
        await compareSnapshots([...chosen], target);
      } catch {
        target.textContent = 'One or both saved reports could not be opened. Close to retry.';
      }
    };
    document.getElementById('searchInput').addEventListener('input', () => {
      page = 0;
      render();
    });
    document.getElementById('refreshBtn').addEventListener('click', load);
    document.querySelectorAll('.db-filter-btn').forEach((button) =>
      button.addEventListener('click', () => {
        document.querySelectorAll('.db-filter-btn').forEach((item) => {
          item.classList.remove('active');
          item.setAttribute('aria-pressed', 'false');
        });
        button.classList.add('active');
        button.setAttribute('aria-pressed', 'true');
        page = 0;
        render();
      }),
    );
    load();
  });
})();
