import { renderer } from './sculpture.js';

const $ = (id) => document.getElementById(id);
const clamp = (v, min, max) => Math.max(min, Math.min(max, v));

function citation(canvas) {
  const witness = $('witness'),
    line = $('leader');
  const path = line.querySelector('path'),
    pin = line.querySelector('circle');
  pin.addEventListener('click', () => witness.click());
  function place([x, y]) {
    const a = x * canvas.clientWidth,
      b = y * canvas.clientHeight;
    const dx = witness.offsetLeft + 5,
      dy = witness.offsetTop + 19;
    pin.setAttribute('cx', a);
    pin.setAttribute('cy', b);
    path.setAttribute('d', 'M' + a + ' ' + b + ' L' + (dx - 21) + ' ' + dy + ' H' + dx);
    line.classList.add('drawn');
  }
  return place;
}

export function threads(canvas, navigate, sources, readSource) {
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  let gpu,
    active = false,
    paused = motion.matches,
    frame = 0,
    stamp = 0,
    t = 1,
    drag;
  let tx = 0,
    ty = 0,
    x = 0,
    y = 0,
    goal = 0,
    chapter = 0;
  const weights = [1, 0, 0, 0],
    cursor = [-9, -9, 0],
    pulse = [0, 0, -10];
  const still = $('still'), marker = citation(canvas);
  let pick = null, heat = 0, selected = -1;
  let liveRows = [];
  const caption = $('liveSource');
  let linkedItem;
  function showArticle(index) {
    linkedItem?.classList.remove('current-source');
    linkedItem = null;
    const row = liveRows[index];
    selected = row ? index : -1;
    caption.hidden = !row;
    if (row) {
      linkedItem = [...document.querySelectorAll('#liveArticles li a')].find(a => a.href === row.url)?.closest('li');
      linkedItem?.classList.add('current-source');
      const label = document.createElement('small');
      label.textContent = 'Fetched · ' + new URL(row.url).hostname;
      caption.replaceChildren(label, document.createTextNode(row.title.slice(0, 120) + ' ↗'));
    }
    request();
  }
  caption.onclick = () => {
    if (!liveRows[selected]) return;
    const link = linkedItem?.querySelector('a');
    if (link) {
      link.closest('details').open = true;
      link.focus();
      link.scrollIntoView({ block: 'center' });
    }
  };
  function followArticle(e) {
    const link = e.target.closest('#liveArticles li a');
    if (link) showArticle(liveRows.findIndex(row => row.url === link.href));
  }
  document.addEventListener('focusin', followArticle);
  document.addEventListener('pointerover', followArticle);
  function inspectSource(index) {
    if (canvas.closest('#stageArt')) {
      showArticle(index);
    } else if (sources[index]) readSource(sources[index].id);
  }
  function init() {
    try {
      gpu = renderer(canvas);
    } catch (err) {
      console.warn('Signal drawing unavailable', err.message);
      gpu = null;
    }
    canvas.classList.toggle('unsupported', !gpu);
    still.hidden = !gpu;
  }
  init();
  const live = () => !!gpu && active && !document.hidden;
  function request() {
    if (live() && !frame) frame = requestAnimationFrame(draw);
  }
  function draw(now) {
    frame = 0;
    if (!live()) return;
    if (!pick && !paused && now - stamp < (gpu.software ? 86 : 16)) {
      request();
      return;
    }
    const delta = Math.min(135, now - stamp) / 1000;
    stamp = now;
    if (!paused) t += delta;
    const ease = paused ? 1 : 1 - Math.exp(-delta * (drag ? 19 : 7.4));
    x += (tx - x) * ease;
    y += (ty - y) * ease;
    cursor[2] += (heat - cursor[2]) * ease;
    for (let i = 0; i < 4; i++) weights[i] += (Math.max(0, 1 - Math.abs(i - goal)) - weights[i]) * ease;
    const onStage = canvas.closest('#cover.in-story:not(.editing)');
    gpu.render({
      x,
      y,
      time: t,
      weights,
      cursor,
      pulse: paused ? null : pulse,
      zoom: 1,
      apart: liveRows.length > 1 ? .42 : 0,
      locator: onStage ? marker : null,
      selected,
      sourceCount: liveRows.length || sources.length,
      pick,
    });
    pick = null;
    if (!paused) request();
  }
  function resize() {
    const w = canvas.clientWidth,
      h = canvas.clientHeight;
    if (!w || !h) return;
    const pixels = gpu?.software ? 1840000 : 3200000;
    const dpr = Math.min(2, Math.max(1.48, devicePixelRatio), Math.sqrt(pixels / (w * h)));
    const width = Math.round(w * dpr),
      height = Math.round(h * dpr);
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    request();
  }
  function pause(value) {
    paused = value;
    if (paused) {
      heat = cursor[2] = 0;
      pulse[2] = -10;
    }
    still.setAttribute('aria-label', paused ? 'Play motion' : 'Pause motion');
    still.title = still.getAttribute('aria-label');
    still.classList.toggle('stopped', paused);
    request();
  }
  still.onclick = () => pause(!paused);
  pause(paused);
  motion.addEventListener('change', () => pause(motion.matches));
  function cursorAt(e) {
    const rect = canvas.getBoundingClientRect();
    cursor[0] = (e.clientX - rect.left) / rect.width;
    cursor[1] = (e.clientY - rect.top) / rect.height;
    heat = paused ? 0 : 1;
  }
  canvas.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || !e.isPrimary) return;
    canvas.setPointerCapture(e.pointerId);
    cursorAt(e);
    if (!paused) {
      pulse[0] = cursor[0];
      pulse[1] = cursor[1];
      pulse[2] = t;
    }
    const story = canvas.closest('#cover.in-story:not(.editing)');
    drag = {
      id: e.pointerId,
      x: e.clientX,
      y: e.clientY,
      tx,
      ty,
      moved: false,
      from: story ? chapter : null,
    };
  });
  canvas.addEventListener('pointermove', (e) => {
    cursorAt(e);
    if (drag?.id === e.pointerId) {
      const dx = (drag.x - e.clientX) / canvas.clientWidth;
      const dy = (e.clientY - drag.y) / canvas.clientHeight;
      drag.moved ||= Math.hypot(e.clientX - drag.x, e.clientY - drag.y) > 5;
      if (drag.from !== null) {
        const travel = drag.from === 0 ? Math.abs(dx) : drag.from === 3 ? -Math.abs(dx) : dx;
        goal = clamp(drag.from + travel * 3.65, 0, 3);
        tx = drag.tx - dx * 0.91;
      } else tx = drag.tx - 5.1 * dx;
      ty = drag.ty + 3.5 * dy;
    } else if (!drag && !paused && e.pointerType === 'mouse') {
      tx = 0.84 * (cursor[0] - 0.5);
      ty = 0.69 * (cursor[1] - 0.5);
    }
    request();
  });
  canvas.addEventListener('pointerup', (e) => {
    if (drag?.id !== e.pointerId) return;
    const { from, moved } = drag;
    drag = null;
    if (!moved && gpu && (from !== null || liveRows.length)) {
      pick = { x: cursor[0], y: cursor[1], select: inspectSource };
      request();
      return;
    }
    if (from === null) return;
    const next = Math.round(goal);
    if (next === from) {
      goal = from;
      tx = ty = 0;
      request();
    } else navigate(next);
  });
  canvas.addEventListener('lostpointercapture', (e) => {
    if (drag?.id !== e.pointerId) return;
    if (drag.from !== null) {
      goal = drag.from;
      request();
    }
    drag = null;
  });
  canvas.addEventListener('pointerleave', () => {
    heat = 0;
    if (!drag) tx = ty = 0;
    request();
  });
  canvas.addEventListener('webglcontextlost', (e) => {
    e.preventDefault();
    gpu = null;
    canvas.classList.add('unsupported');
    still.hidden = true;
    $('leader').classList.remove('drawn');
  });
  canvas.addEventListener('webglcontextrestored', () => {
    init();
    resize();
  });
  const observer = new ResizeObserver(resize);
  observer.observe(canvas);
  document.addEventListener('visibilitychange', request);
  return {
    change(page) {
      chapter = page;
      goal = page;
      tx = ty = 0;
      canvas.dataset.page = page;
      request();
    },
    articles(items) {
      // The six most recently fetched pages stay linked to the source list.
      const previous = liveRows[selected];
      const followLatest = selected === liveRows.length - 1;
      liveRows = items.slice(-6);
      pick = null;
      const retained = liveRows.findIndex(row => row.url === previous?.url);
      showArticle(followLatest || (previous && retained < 0) ? liveRows.length - 1 : retained);
    },
    play(value) {
      active = value;
      request();
    },
  };
}
