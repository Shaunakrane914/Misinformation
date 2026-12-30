import { desk } from './desk.js';
import { project } from './report.js';

// Preserve the specialist's own tools and original response without a second
// request. DOM isolation stops legacy chart styles from overriding the reader.
let dispose,
  generation = 0;
export async function present(data, mode, query, marks = [], sourceSnapshot = null) {
  if (!data || (!data.unified_report && !data.verdict && !data.evidence)) return;
  const version = ++generation;
  const report = project(data, mode, query || data.unified_report?._meta?.query || 'Investigation');
  report.marks = marks;
  const host = document.createElement('section');
  host.id = 'investigation-reader';
  host.setAttribute('aria-label', 'Investigation reader');
  host.hidden = true;
  const main = document.querySelector('main');
  const shadow = host.attachShadow({ mode: 'open' });
  const styles = ['front', 'desk', 'navigation', 'theatre', 'reading', 'source-stage'].map(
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
  const snapshotItems = Array.isArray(sourceSnapshot?.items) && sourceSnapshot.items.length
    ? sourceSnapshot.items
    : (Array.isArray(report.records) ? report.records.map(r => ({ url: r.url, title: r.title, publisher: r.publisher })).filter(r => r.url) : []);
  const frame = document.createElement('div');
  frame.innerHTML = `<style>
    :host{display:block;font:16px/1.5 Edition,Arial,sans-serif;}
    :host([hidden]){display:none}
    #workspace{min-height:100svh;padding-top:68px}
    .view-actions{padding:12px clamp(20px,4vw,84px);display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid var(--rule);gap:12px;flex-wrap:wrap}
    .view-actions-right{display:flex;align-items:center;gap:16px;flex-wrap:wrap}
    .view-actions button{color:var(--accent);font-size:.98rem;min-height:38px}
    .view-actions button[aria-expanded='true']{color:var(--ink,#f7f5f2)}
    #workspace #reader{top:68px;max-height:calc(100svh - 68px)}
    @media(max-width:840px){#reader{max-height:none}}
  </style>
  <section id="workspace">
    <div class="view-actions"><button id="edit">← Edit search</button><div class="view-actions-right">${snapshotItems.length ? `<button id="toggleSources" aria-expanded="false" aria-controls="sourcesDrawer">3D Sources (${snapshotItems.length})</button>` : ''}<button id="detail">Specialist details ↗</button></div></div>
    <div id="sourcesDrawer" class="ed-sources-drawer" hidden><div id="sourcesStageMount" class="aegis-sources"></div></div>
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
  let stageCtrl = null;
  let stageLoading = false;
  const toggleSources = shadow.querySelector('#toggleSources');
  const sourcesDrawer = shadow.querySelector('#sourcesDrawer');
  const sourcesMount = shadow.querySelector('#sourcesStageMount');
  if (toggleSources && sourcesDrawer && sourcesMount) {
    // Keep a fallback accessible list inside the drawer if WebGL2 fails.
    const fallbackList = document.createElement('ol');
    for (const item of snapshotItems) {
      let parsed;
      try { parsed = new URL(item.url); } catch { continue; }
      if (!['http:', 'https:'].includes(parsed.protocol) || parsed.username || parsed.password) continue;
      const li = document.createElement('li');
      const a = document.createElement('a');
      a.href = parsed.href;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.textContent = item.title || parsed.hostname;
      const hostLabel = document.createElement('small');
      hostLabel.textContent = ' · ' + parsed.hostname;
      li.append(a, hostLabel);
      fallbackList.appendChild(li);
    }
    sourcesMount.appendChild(fallbackList);
    toggleSources.onclick = async () => {
      const open = sourcesDrawer.hidden;
      sourcesDrawer.hidden = !open;
      toggleSources.setAttribute('aria-expanded', String(open));
      if (open && !stageCtrl && !stageLoading) {
        stageLoading = true;
        try {
          const mod = await import('./source-stage.js');
          if (version !== generation) return;
          stageCtrl = await mod.mountSourceStage(sourcesMount, {
            items: snapshotItems,
            harvest: sourceSnapshot?.harvest || null,
            report: data,
          });
        } catch {
          sourcesMount.classList.add('mode-list');
        } finally {
          stageLoading = false;
        }
      } else if (open && stageCtrl) {
        stageCtrl.resize?.();
      }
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
    stageCtrl?.dispose?.();
    switchView(false);
    host.remove();
    restore.remove();
    throw error;
  }
  dispose = () => {
    stageCtrl?.dispose?.();
    switchView(false);
    close();
    host.remove();
    restore.remove();
  };
}
