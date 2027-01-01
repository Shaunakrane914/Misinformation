import { threads } from './threads.js';
import { project, experiment } from './report.js';
import { signal } from './signal.js';
const $ = (id) => document.getElementById(id);

export function theatre(cover, data, read) {
  const sources = signal(cover, data, read);
  const report = project(data, 'demo', data._meta.query);
  const group = report.groups[0];
  const [support] = experiment(report, group);
  const repeated = report.records.filter((row) => row.passages.some((p) => /\bcompleted\b/i.test(p.text)));
  const red = $('advance'),
    other = $('branch'),
    witness = $('witness'),
    chapters = $('chapters');
  // The red strand carries the disputed wording. The other five preserve
  // the filing, conditions, price, attribution and follow-up respectively.
  const strands = [0, 2, 3, 5, 4, 7].map((id) => report.byId.get('record-' + id));
  const sculpture = threads($('threads'), move, strands, sources.inspect);
  const scenes = [
    {
      label: 'The claim',
      title: ['Check claims.', 'See sources.'],
      source: 4,
      text: 'A ₹4,800 crore deal went from “signed” to “completed” in four and a half hours. Who changed the story?',
      action: 'Trace the claim',
      alt: 'Read the filing',
      compare: 0,
    },
    {
      label: 'The source',
      title: ['One word', 'changed.'],
      source: 0,
      text: 'The filing said “signed.” At 13:42, the Daily Ledger reported the deal was complete. What did the other outlets say?',
      action: 'Find the repeats',
      alt: 'Compare wording',
      compare: 4,
    },
    {
      label: 'The echo',
      title: [repeated.length + ' reports.', 'One phrase.'],
      source: 5,
      text:
        repeated.length +
        ' publications say “completed.” ' +
        group.all_source_ids.length +
        ' are linked by wording or attribution. What if we set that group aside?',
      action: 'Set aside ' + group.all_source_ids.length + ' reports',
      alt: 'Inspect the group',
    },
    {
      label: 'The finding',
      title: ['Approval', 'still pending.'],
      source: 7,
      text:
        'Set those reports aside and ' +
        support.remaining +
        ' of ' +
        support.total +
        ' supporting citations remain. The issuer confirms a signed agreement. Closing is still unconfirmed.',
      action: 'Open the findings',
      alt: 'Restore the group',
    },
  ];
  let page = 0,
    index = false;
  let researching = false,
    paused = false,
    planning = null;
  const visible = () =>
    !document.querySelector('dialog[open]') &&
    (researching ? !paused : !cover.hidden && !index && !cover.inert);
  function sync() {
    sculpture.play(visible());
  }
  const buttons = scenes.map((scene, i) => {
    const btn = document.createElement('button');
    btn.textContent = scene.label;
    btn.setAttribute('aria-label', 'Chapter ' + (i + 1) + ', ' + scene.label);
    btn.onclick = () => move(i);
    chapters.append(btn);
    return btn;
  });
  function changeView(next) {
    index = next;
    sources.index(next);
    sync();
    if (next) $('returnStory').focus({ preventScroll: true });
    else $('advance').focus({ preventScroll: true });
  }
  function move(i) {
    page = i;
    const scene = scenes[page];
    const row = report.byId.get('record-' + scene.source);
    const title = $('sceneTitle');
    title.setAttribute('aria-label', scene.title.join(' '));
    title.replaceChildren(
      ...scene.title.map((line) => {
        const part = document.createElement('span');
        part.textContent = line;
        return part;
      }),
    );
    $('sceneLabel').textContent = 'Fictional case   /   0' + (page + 1) + ' of 04';
    $('voice').textContent = scene.text;
    $('stamp').textContent = row.date.slice(11, 16) + ' UTC   /   ' + row.publisher;
    $('quote').textContent = '“' + row.text.split('. ')[0].replace(/\.$/, '') + '.”';
    witness.onclick = () => sources.inspect(row.id);
    red.textContent = scene.action;
    other.textContent = scene.alt;
    red.onclick = () => (page === 3 ? read(row.id) : move(page + 1));
    other.onclick = () => {
      if (page === 3) return move(2);
      if (page === 2) return read('record-4', '', 'Trace');
      if (page === 1) return read('record-0', '', 'Brief', 'record-4');
      sources.inspect('record-' + scene.compare);
    };
    buttons.forEach((btn, j) => btn.setAttribute('aria-current', i === j ? 'step' : 'false'));
    cover.dataset.scene = page;
    sculpture.change(page);
    if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
      for (const el of [$('narration'), witness]) {
        el.animate(
          [
            { opacity: 0, transform: 'translateY(12px)' },
            { opacity: 1, transform: 'translateY(0)' },
          ],
          { duration: 460, easing: 'cubic-bezier(.17,.74,.26,1)' },
        );
      }
    }
  }
  $('indexView').textContent = report.records.length + ' sources ↗';
  $('indexView').onclick = () => changeView(true);
  $('returnStory').onclick = () => changeView(false);
  document.addEventListener('keydown', (e) => {
    if (
      cover.hidden ||
      !visible() ||
      cover.classList.contains('editing') ||
      e.target.closest('input,textarea,select,[contenteditable]') ||
      e.metaKey ||
      e.ctrlKey ||
      e.altKey
    )
      return;
    const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!d || !scenes[page + d]) return;
    e.preventDefault();
    move(page + d);
  });
  const watch = new MutationObserver(sync);
  watch.observe(cover, { attributes: true, attributeFilter: ['hidden', 'inert'] });
  for (const dialog of document.querySelectorAll('dialog'))
    watch.observe(dialog, { attributes: true, attributeFilter: ['open'] });
  move(0);
  sync();
  return {
    preview(kind) {
      if (planning === kind || researching || index) return;
      planning = kind;
      sculpture.change(
        kind === null
          ? page
          : { claim: 3, topic: 2, company: 2, link: 1, brand: 0, person: 0, cross: 1 }[kind],
      );
    },
    articles: sculpture.articles,
    research(stage, freeze = false) {
      const enabled = stage !== null;
      const canvas = $('threads');
      if (enabled !== researching) {
        researching = enabled;
        if (!enabled) sculpture.articles([]);
        $('stageArt').hidden = !enabled;
        $(enabled ? 'stageArt' : 'instrument').prepend(canvas);
      }
      paused = freeze;
      if (!freeze) sculpture.change(enabled ? stage : page);
      if (!enabled) planning = null;
      sync();
    },
  };
}
