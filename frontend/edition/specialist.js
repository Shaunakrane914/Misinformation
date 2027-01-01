import { desk } from './desk.js';
import { project } from './report.js';

// Preserve the specialist's own tools and original response without a second
// request. DOM isolation stops legacy chart styles from overriding the reader.
let dispose,
  generation = 0;
export async function present(data, mode, query, marks = [], sourceSnapshot = null) {
  const hasDiscussion = Array.isArray(data?.social_signals) && data.social_signals.length;
  if (!data || (!data.unified_report && !data.verdict && !data.evidence && !hasDiscussion)) return;
  const version = ++generation;
  const report = project(data, mode, query || data.unified_report?._meta?.query || 'Investigation');
  report.marks = marks;
  const host = document.createElement('section');
  host.id = 'investigation-reader';
  host.setAttribute('aria-label', 'Investigation reader');
  host.hidden = true;
  const main = document.querySelector('main');
  const shadow = host.attachShadow({ mode: 'open' });
  const styles = ['front', 'desk', 'navigation', 'theatre', 'reading', 'evidence-field'].map(
    (file) =>
      new Promise((resolve, reject) => {
        const link = document.createElement('link');
        link.rel = 'stylesheet';
        link.href = new URL(file + '.css', import.meta.url).href;
        link.onload = resolve;
        link.onerror = reject;
        shadow.append(link);
      }),
  );
  const storedItems = data.unified_report?.article_library?.items;
  const snapshotItems = storedItems?.length ? storedItems : Array.isArray(sourceSnapshot?.items) && sourceSnapshot.items.length
    ? sourceSnapshot.items
    : (Array.isArray(report.records) ? report.records.map(r => ({ url: r.url, title: r.title, publisher: r.publisher })).filter(r => r.url) : []);
  const frame = document.createElement('div');
  frame.innerHTML = `<style>
    :host{display:block;font:16px/1.5 Edition,Arial,sans-serif;}
    :host([hidden]){display:none}
    #workspace{min-height:100svh;padding-top:68px;background:linear-gradient(90deg,rgba(9,12,18,0.82) 0%,rgba(9,12,18,0.58) 54%,rgba(9,12,18,0.28) 100%) !important}
    #workspace .sections{background:rgba(9,12,18,0.68) !important;backdrop-filter:blur(8px)}
    #workspace #pane{background:transparent !important}
    #workspace #reader{top:68px;max-height:calc(100svh - 68px);background:rgba(14,17,24,0.72) !important;backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px)}
    #workspace #plot{background:rgba(12,16,22,0.56) !important}
    .view-actions{padding:12px clamp(20px,4vw,84px);display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid var(--rule);gap:12px;flex-wrap:wrap;background:rgba(9,12,18,0.58);backdrop-filter:blur(6px)}
    .view-actions-right{display:flex;align-items:center;gap:16px;flex-wrap:wrap}
    .view-actions button{color:var(--accent);font-size:.98rem;min-height:38px}
    .view-actions button[aria-expanded='true']{color:var(--ink,#f7f5f2)}
    @media(max-width:840px){#reader{max-height:none}#workspace{background:rgba(9,12,18,0.84) !important}}
  </style>
  <section id="workspace">
    <div class="view-actions"><button id="edit">← Edit search</button><div class="view-actions-right">${snapshotItems.length ? `<button id="toggleSources" aria-expanded="false" aria-controls="readIndex">All read (${snapshotItems.length})</button>` : ''}<button id="detail">Specialist details ↗</button></div></div>
    <div id="readIndex" class="ed-read-index" hidden><details class="aegis-sources" open><summary>All read (${snapshotItems.length})</summary><p>Citations are listed in Brief and Sources.</p><ol id="readIndexList"></ol></details></div>
    <div id="content"></div>
  </section>
  <dialog id="dialog" aria-labelledby="dialogTitle"><header><h2 id="dialogTitle"></h2><button aria-label="Close">×</button></header><div id="dialogBody"></div></dialog>`;
  shadow.append(frame);
  const original = main.closest('.ae-page') || main;
  original.before(host);
  try {
    await Promise.all(styles);
  } catch (error) {
    host.remove();
    throw error;
  }
  if (version !== generation) {
    host.remove();
    return;
  }
  // Inject translucency overrides after desk.css/reading.css so the persistent
  // full-page 3D world breathes visibly behind Brief, Sources, Trace, and Method.
  const fieldOverride = document.createElement('style');
  fieldOverride.textContent = `
    :host{background:transparent !important;position:relative;z-index:1}
    #workspace{background:linear-gradient(90deg,rgba(8,11,16,0.68) 0%,rgba(8,11,16,0.38) 56%,rgba(8,11,16,0.18) 100%) !important}
    #workspace .scope,#workspace .spread,#workspace #content,#workspace #pane{background:transparent !important}
    #workspace .sections{background:rgba(8,11,16,0.58) !important;backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px)}
    #workspace #reader{background:rgba(12,16,23,0.62) !important;backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px)}
    #workspace #plot{background:rgba(10,14,20,0.48) !important}
    #workspace .view-actions{background:rgba(8,11,16,0.5) !important;backdrop-filter:blur(6px)}
    @media(max-width:840px){#workspace{background:rgba(8,11,16,0.8) !important}}
  `;
  shadow.append(fieldOverride);
  dispose?.();
  const dialog = shadow.querySelector('#dialog');
  dialog.querySelector('button').onclick = () => dialog.close();
  function popup(title, html) {
    shadow.querySelector('#dialogTitle').textContent = title;
    shadow.querySelector('#dialogBody').innerHTML = html;
    if (!dialog.open) dialog.showModal();
    dialog.scrollTop = 0;
  }
  const restore = document.createElement('button');
  restore.className = 'ed-restore';
  restore.textContent = 'Open investigation ↗';
  const footer = document.querySelector('footer');
  const input = main.querySelector(
    '#tickerInput,#personInput,#scanQueryInput,#brandInput,#claimText,#claimIdInput',
  );
  function switchView(reading) {
    host.hidden = !reading;
    original.hidden = reading;
    if (footer) footer.hidden = reading;
    restore.hidden = reading;
    if (!reading) window.AegisField?.setReaderState?.({ tab: '', activeUrl: '' });
    window.scrollTo({ top: 0, behavior: 'instant' });
  }
  restore.onclick = () => switchView(true);
  shadow.querySelector('#edit').onclick = () => {
    switchView(false);
    input?.focus({ preventScroll: true });
  };
  shadow.querySelector('#detail').onclick = () => {
    switchView(false);
    const result = main.querySelector(
      '#workspaceRoot,#resultsMount,#resultsContainer,#trendingUnifiedReportContainer,#savedReport,#resultsWorkspace,#trendsFeed',
    );
    result?.scrollIntoView({ block: 'start', behavior: 'instant' });
  };

  document.body.append(restore);
  let close;
  const toggleSources = shadow.querySelector('#toggleSources');
  const readIndex = shadow.querySelector('#readIndex');
  const readIndexList = shadow.querySelector('#readIndexList');
  if (toggleSources && readIndex && readIndexList) {
    if (storedItems?.length && window.AegisResearch?.createArticleList) {
      readIndex.replaceChildren();
      const library = window.AegisResearch.createArticleList(readIndex);
      library.setReport(data);
    } else import('./evidence-field.js').then((mod) => {
      const { rows } = mod.classifySources(snapshotItems, data);
      readIndexList.replaceChildren();
      for (const row of rows) {
        const li = document.createElement('li');
        li.setAttribute('data-status', row.status);
        const a = document.createElement('a');
        a.href = row.url;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        a.textContent = row.title;
        const small = document.createElement('small');
        const tag = row.status === 'qualified' ? ' · Qualified' : row.status === 'retained' ? ' · Retained' : row.status === 'filtered' ? ' · Filtered' : '';
        small.textContent = row.publisher + tag;
        li.addEventListener('pointerenter', () => window.AegisField?.focusSource?.(row.url));
        li.addEventListener('focusin', () => window.AegisField?.focusSource?.(row.url));
        li.addEventListener('pointerleave', () => window.AegisField?.focusSource?.(''));
        li.addEventListener('focusout', () => window.AegisField?.focusSource?.(''));
        li.append(a, small);
        readIndexList.appendChild(li);
      }
      window.AegisField?.setData?.(snapshotItems, sourceSnapshot?.harvest || undefined, data);
    }).catch(() => {});
    toggleSources.onclick = () => {
      const open = readIndex.hidden;
      readIndex.hidden = !open;
      toggleSources.setAttribute('aria-expanded', String(open));
    };
  }
  try {
    switchView(true);
    close = desk(
      shadow.querySelector('#content'),
      report,
      popup,
      marks[0] || '',
      null,
      marks.length ? 'Sources' : 'Brief',
    );
  } catch (error) {
    window.AegisField?.setReaderState?.({ tab: '', activeUrl: '' });
    switchView(false);
    host.remove();
    restore.remove();
    throw error;
  }
  dispose = () => {
    window.AegisField?.setReaderState?.({ tab: '', activeUrl: '' });
    switchView(false);
    close();
    host.remove();
    restore.remove();
  };
}
