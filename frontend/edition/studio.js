import { bindMarks, markControl } from './marks.js';
// Each specialist keeps its native form and guide. The sculpture is
// illustrative. No positions, pulses or particles represent live findings.
const profiles = {
  'trending-agent': [2, 1, 3],
  'scout-agent': [1, 3, 2],
  'brandshield-agent': [0, 2, 1],
  'personal-watch-agent': [3, 0, 2],
  'investigator-agent': [1],
  'research-agent': [2],
  submit: [3],
  agents: [0],
};

const liveFieldPages = new Set(['trending-agent', 'scout-agent', 'brandshield-agent', 'personal-watch-agent']);

export function mount(page, main) {
  if (!main) return;
  window.AegisMarkResearch = (mount) => {
    const actions = mount.querySelector('.research-progress-actions');
    if (!actions) return;
    actions.insertAdjacentHTML('beforebegin', markControl());
    const widget = mount.querySelector('.marking');
    widget.readTerms = bindMarks(widget);
  };
  if (liveFieldPages.has(page)) {
    if (!document.getElementById('aegis-evidence-field-css')) {
      const link = document.createElement('link');
      link.id = 'aegis-evidence-field-css';
      link.rel = 'stylesheet';
      link.href = new URL('evidence-field.css', import.meta.url).href;
      document.head.appendChild(link);
    }
    import('./evidence-field.js').then((m) => m.ensureEvidenceField?.()).catch(() => {});
    return;
  }
  const guide = main.querySelector('.agent-guide');
  const host = main.querySelector('.ed-start,.ed-intro') || main;
  const profile = profiles[page];
  if (profile) {
    const figure = document.createElement('div');
    figure.className = 'instrumentView';
    figure.innerHTML =
      '<canvas aria-hidden="true"></canvas><div class="instrumentBar"><span>Drag to rotate</span><button type="button" class="motionSwitch">Pause motion</button></div>';
    if (guide && host.classList.contains('ed-start')) {
      guide.replaceWith(figure);
      figure.append(guide);
    } else if (page === 'agents') host.append(figure);
    else {
      const wrap = document.createElement('div');
      wrap.className = 'editorIntro';
      const title = main.querySelector('h1');
      const subtitle = title.nextElementSibling;
      title.before(wrap);
      wrap.append(title);
      if (subtitle?.matches('p')) wrap.append(subtitle);
      wrap.append(figure);
    }
    const cards = [...figure.querySelectorAll('.agent-guide-card')];
    let change = () => {};
    if (cards.length) {
      const bar = figure.querySelector('.instrumentBar');
      bar.insertAdjacentHTML(
        'afterbegin',
        '<button aria-label="Previous tip">←</button><output></output><button aria-label="Next tip">→</button>',
      );
      const show = (n) => {
        const k = (n + cards.length) % cards.length;
        cards.forEach((card, i) => (card.hidden = k !== i));
        bar.querySelector('output').textContent = '0' + (k + 1) + ' / 0' + cards.length;
        bar.firstChild.onclick = () => show(k - 1);
        bar.querySelector('output').nextSibling.onclick = () => show(k + 1);
        change(profile[k % profile.length]);
      };
      guide.querySelector('.agent-guide-grid').setAttribute('aria-live', 'polite');
      show(0);
    }
    instrument(figure, profile[0]).then((fn) => {
      change = fn;
    });
    if (page === 'agents')
      main.querySelectorAll('.ed-catalog article').forEach((article, i) => {
        const preview = () => change([2, 1, 0, 3, 1, 2][i]);
        article.addEventListener('pointerenter', preview);
        article.addEventListener('focusin', preview);
      });
  }
  if (page === 'changelog') {
    const hero = main.querySelector('.cl-hero');
    const entries = [...main.querySelectorAll('.cl-version')];
    hero.insertAdjacentHTML(
      'beforeend',
      '<input type="search" aria-label="Search changes" placeholder="Search changes by feature or version"><output aria-live="polite"></output>',
    );
    const filter = hero.querySelector('input');
    filter.oninput = () => {
      const term = filter.value.trim().toLowerCase();
      for (const el of entries) el.hidden = !el.textContent.toLowerCase().includes(term);
      hero.querySelector('output').textContent = entries.filter((el) => !el.hidden).length + ' releases';
    };
  }
  if (page === 'about') {
    const el = main.querySelector('h1');
    el.insertAdjacentHTML(
      'afterend',
      '<a class="caseLink" href="index.html">Trace the fictional acquisition case ↗</a>',
    );
  }
}

async function instrument(figure, initial) {
  const canvas = figure.querySelector('canvas'),
    button = figure.querySelector('.motionSwitch');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  let paused = reduced.matches,
    visible = false,
    target = initial,
    frame = 0,
    last = 0,
    t = 1,
    x = 0,
    y = 0,
    drag;
  const weights = [0, 0, 0, 0];
  weights[initial] = 1;
  const cursor = [0, 0, 0];
  let gpu;
  function still() {
    gpu = null;
    button.hidden = true;
    button.previousElementSibling.hidden = true;
    canvas.style.background = 'url(edition/strands' + target + '.webp) center / contain no-repeat';
  }
  function draw(now) {
    frame = 0;
    if (!gpu || !visible || document.hidden) return;
    if (!paused && now - last < (gpu.software ? 92 : 24)) {
      request();
      return;
    }
    const dt = Math.min(0.12, (now - last) / 1000);
    if (!paused) t += dt;
    last = now;
    weights.forEach(
      (w, i) => (weights[i] += (Number(target === i) - w) * (paused ? 1 : 1 - Math.exp(-7 * dt))),
    );
    gpu.render({ x, y, time: t, weights, cursor, zoom: 0.93, apart: 0, selected: -1 });
    if (!paused) request();
  }
  function request() {
    if (!frame && visible && gpu) frame = requestAnimationFrame(draw);
  }
  function setMotion(value) {
    paused = value;
    button.textContent = paused ? 'Play motion' : 'Pause motion';
    request();
  }
  setMotion(paused);
  button.onclick = () => setMotion(!paused);
  reduced.addEventListener('change', () => setMotion(reduced.matches));
  canvas.addEventListener('pointerdown', (e) => {
    if (!e.isPrimary) return;
    canvas.setPointerCapture(e.pointerId);
    drag = [e.clientX, e.clientY, x, y];
  });
  canvas.addEventListener('lostpointercapture', () => (drag = null));
  canvas.addEventListener('pointermove', (e) => {
    cursor[0] = e.offsetX / canvas.clientWidth;
    cursor[1] = e.offsetY / canvas.clientHeight;
    cursor[2] = paused ? 0 : 1;
    if (drag) {
      x = drag[2] + ((e.clientX - drag[0]) * 5) / canvas.clientWidth;
      y = drag[3] + ((e.clientY - drag[1]) * 4) / canvas.clientHeight;
    }
    if (drag || !paused) request();
  });
  canvas.onpointerleave = () => {
    cursor[2] = 0;
  };
  const select = (n) => {
    target = n;
    if (!gpu) still();
    request();
  };
  try {
    const { renderer } = await import('./sculpture.js');
    gpu = renderer(canvas);
    if (!gpu) throw Error();
    canvas.addEventListener('webglcontextlost', still);
    new ResizeObserver(() => {
      const dpr = Math.min(2, Math.max(1.4, devicePixelRatio));
      canvas.width = Math.round(canvas.clientWidth * dpr);
      canvas.height = Math.round(canvas.clientHeight * dpr);
      request();
    }).observe(canvas);
    new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      request();
    }).observe(canvas);
    document.addEventListener('visibilitychange', request);
  } catch {
    still();
  }
  return select;
}
