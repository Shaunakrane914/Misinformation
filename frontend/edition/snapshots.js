import { project, dateLabel } from './report.js';
const esc = window.escapeHtml;
export function alignment(left, right) {
  const index = new Map();
  for (const [col, rows] of [left, right].entries()) {
    for (const row of rows) {
      // No fuzzy matching of headlines. A matching URL is only a candidate.
      const key = row.url || Symbol();
      if (!index.has(key)) index.set(key, [[], []]);
      index.get(key)[col].push(row);
    }
  }
  return [...index.values()].map(([a, b]) => {
    const url = (a[0] || b[0]).url;
    const ha = a[0]?.raw?.captured_text_sha256,
      hb = b[0]?.raw?.captured_text_sha256;
    const status =
      !url || a.length > 1 || b.length > 1
        ? 'Identity uncertain'
        : !a.length
          ? 'Only in second'
          : !b.length
            ? 'Only in first'
            : ha && hb
              ? ha === hb
                ? 'Same capture'
                : 'Different capture'
              : 'Shared URL';
    return { a, b, status };
  });
}

export async function compareSnapshots(ids, root) {
  const reports = await Promise.all(
    ids.map(async (id) => {
      const response = await fetch(window.getAegisApiUrl('/api/investigations/' + encodeURIComponent(id)), {
        signal: AbortSignal.timeout(20000),
      });
      if (!response.ok) throw Error('Unavailable');
      const data = await response.json();
      if (!data.unified_report) throw Error('No stored report');
      return project(data, 'saved', data.unified_report._meta?.query || 'Saved investigation');
    }),
  );
  const rows = alignment(...reports.map((r) => r.records));
  root.innerHTML = `<div class="comparison">${reports.map((r, i) => `<div><h3>${i ? 'Second' : 'First'} · ${esc(r.query)}</h3><p>${esc(r.agent)} · ${esc(dateLabel(r.r._meta?.generated_at))} · ${r.records.length} records</p><a href="status.html?report=${encodeURIComponent(ids[i])}">Open snapshot ↗</a></div>`).join('')}</div>
   <p>Coverage and search settings may differ. A shared URL can contain different text. An absent record only tells us what this sample contains.</p>
   <select aria-label="Source comparison"><option value="">All sources</option>${[...new Set(rows.map((item) => item.status))].map((status) => '<option>' + status + '</option>').join('')}</select>
   <div class="comparison" aria-live="polite"></div>
   <nav><button data-delta="-1">← Previous</button><output></output><button data-delta="1">Next →</button></nav>`;
  let index = 0;
  const filter = root.querySelector('select');
  function render() {
    const subset = rows.filter((row) => !filter.value || row.status === filter.value);
    const current = subset[index];
    root.querySelector('output').textContent = current
      ? index + 1 + ' / ' + subset.length + ' · ' + current.status
      : 'No retained records';
    root.querySelectorAll('[data-delta]').forEach((btn) => {
      const next = index + Number(btn.dataset.delta);
      btn.disabled = next < 0 || next >= subset.length;
      btn.onclick = () => {
        index = next;
        render();
      };
    });
    root.querySelector('select + div').innerHTML = current
      ? [current.a, current.b]
          .map(
            (records) =>
              '<div>' +
              (records
                .map(
                  (row) =>
                    `<article><small>${esc(row.publisher)} · ${esc(dateLabel(row.date))}</small><h3>${esc(row.title)}</h3><p>${esc(row.passages[0]?.text || row.text || 'No excerpt')}</p></article>`,
                )
                .join('') || 'No corresponding record') +
              '</div>',
          )
          .join('')
      : '';
  }
  filter.onchange = () => {
    index = 0;
    render();
  };
  render();
}
