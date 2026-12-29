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
    cursor = [-9, -9, 0];
  const still = $('still'),
    inspect = $('observatory'),
    part = $('part'),
    orbit = $('orbit');
  const pointers = new Map(),
    marker = citation(canvas);
  let pick = null,
    selected = -1,
    gate = null;
  let pinch,
    heat = 0,
    zoom = 1,
    lens = 1,
    separation = 0,
    spread = 0;
  function init() {
    try {
      gpu = renderer(canvas);
    } catch (err) {
      console.warn('Signal drawing unavailable', err.message);
      gpu = null;
    }
    canvas.classList.toggle('unsupported', !gpu);
    still.hidden = orbit.hidden = !gpu;
  }
  init();
  const live = () => !!gpu && (active || inspect.open) && !document.hidden;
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
    lens += (zoom - lens) * ease;
    spread += (separation - spread) * ease;
    cursor[2] += (heat - cursor[2]) * ease;
    for (let i = 0; i < 4; i++) weights[i] += (Math.max(0, 1 - Math.abs(i - goal)) - weights[i]) * ease;
    const onStage = canvas.closest('#cover.in-story:not(.editing)');
    gpu.render({
      x,
      y,
      time: t,
      weights,
      cursor,
      zoom: lens,
      apart: spread,
      locator: onStage ? marker : null,
      gate,
      selected,
      pick,
    });
    pick = null;
    if (!paused) request();
  }
  function resize() {
    const w = canvas.clientWidth,
      h = canvas.clientHeight;
    if (!w || !h) return;
    // Fit the camera within the available space while letting enlarged
    // strands travel all the way to the edges of the full-screen canvas.
    if (inspect.open) {
      const r = $('orbitStage').getBoundingClientRect();
      gate = {
        x: (r.left + r.width / 2) / w,
        y: (r.top + r.height / 2) / h,
        w: r.width / w,
        h: r.height / h,
      };
    } else gate = null;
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
    still.setAttribute('aria-label', paused ? 'Play motion' : 'Pause motion');
    still.title = still.getAttribute('aria-label');
    still.classList.toggle('stopped', paused);
    request();
  }
  still.onclick = () => pause(!paused);
  pause(paused);
  motion.addEventListener('change', () => pause(motion.matches));
  function magnify(value) {
    zoom = clamp(value, 0.58, 2.65);
    $('magnification').value = Math.round(zoom * 100) + '%';
    request();
  }
  function selectStrand(index) {
    selected = index;
    const item = sources[index];
    const title = $('strandSource');
    title.hidden = !item;
    $('strandIndex').textContent = item ? '0' + (index + 1) + ' / 06' : '6 sources';
    if (item) {
      title.textContent = item.date.slice(11, 16) + ' UTC  /  ' + item.publisher + ' ↗';
      $('strandCopy').textContent = '“' + item.text.split('. ')[0].replace(/\.$/, '') + '.”';
      // Open enough space to follow this thread through the winding.
      if (separation < 0.6) {
        separation = 0.6;
        part.value = 60;
      }
    } else $('strandCopy').textContent = 'Pick a strand to read a source from this fictional case.';
    request();
  }
  $('strandSource').onclick = () => {
    const row = sources[selected];
    if (!row) return;
    inspect.close();
    readSource(row.id);
  };
  $('nextStrand').onclick = () => selectStrand((selected + 1) % sources.length);
  $('prevStrand').onclick = () =>
    selectStrand(((selected < 0 ? 0 : selected) + sources.length - 1) % sources.length);
  function reset() {
    pick = null;
    selectStrand(-1);
    pointers.clear();
    drag = null;
    pinch = null;
    tx = ty = heat = 0;
    separation = 0;
    part.value = 0;
    magnify(1);
  }
  function enter() {
    if (!gpu || inspect.open) return;
    reset();
    inspect.showModal();
    $('orbitStage').append(canvas);
    $('resetOrbit').before(still);
    goal = 0;
    resize();
    if (!paused) {
      for (const el of inspect.querySelectorAll('.orbitHead, .orbitControls, #strandNote')) {
        el.animate(
          [
            { opacity: 0, translate: '0 8px' },
            { opacity: 1, translate: 'none' },
          ],
          { duration: 410, easing: 'ease-out' },
        );
      }
    }
  }
  function leave() {
    $('instrument').prepend(canvas);
    orbit.after(still);
    goal = chapter;
    reset();
    x = y = spread = 0;
    lens = 1;
    resize();
  }
  orbit.onclick = enter;
  inspect.onclose = leave;
  $('exitOrbit').onclick = () => inspect.close();
  $('resetOrbit').onclick = reset;
  $('lessZoom').onclick = () => magnify(zoom / 1.23);
  $('moreZoom').onclick = () => magnify(zoom * 1.23);
  part.oninput = () => {
    separation = Number(part.value) * 0.01;
    request();
  };
  inspect.addEventListener('keydown', (e) => {
    if (e.target === part) return;
    switch (e.key) {
      case 'ArrowLeft':
        tx -= 0.18;
        break;
      case 'ArrowRight':
        tx += 0.18;
        break;
      case 'ArrowDown':
        ty += 0.18;
        break;
      case 'ArrowUp':
        ty -= 0.18;
        break;
      case '+':
      case '=':
        magnify(zoom * 1.12);
        break;
      case '-':
        magnify(zoom / 1.12);
        break;
      case '0':
        reset();
        break;
      default:
        return;
    }
    e.preventDefault();
    request();
  });
  canvas.addEventListener(
    'wheel',
    (e) => {
      if (!inspect.open) return;
      e.preventDefault();
      magnify(zoom * Math.exp(-clamp(e.deltaY * (e.deltaMode ? 16 : 1), -160, 160) * 0.0016));
    },
    { passive: false },
  );
  function distance() {
    const [a, b] = pointers.values();
    return Math.hypot(a.x - b.x, a.y - b.y);
  }
  function cursorAt(e) {
    const rect = canvas.getBoundingClientRect();
    cursor[0] = (e.clientX - rect.left) / rect.width;
    cursor[1] = (e.clientY - rect.top) / rect.height;
    heat = paused ? 0 : 1;
  }
  canvas.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || (!e.isPrimary && !inspect.open)) return;
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    canvas.setPointerCapture(e.pointerId);
    if (pointers.size === 2) {
      pinch = { size: Math.max(distance(), 1), lens: zoom };
      drag = null;
      return;
    }
    if (pointers.size > 1) return;
    cursorAt(e);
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
    if (pointers.has(e.pointerId)) pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pinch && pointers.size >= 2) {
      magnify((pinch.lens * distance()) / pinch.size);
      return;
    }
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
    } else if (!inspect.open && !drag && !paused && e.pointerType === 'mouse') {
      tx = 0.84 * (cursor[0] - 0.5);
      ty = 0.69 * (cursor[1] - 0.5);
    }
    request();
  });
  canvas.addEventListener('pointerup', (e) => {
    pointers.delete(e.pointerId);
    pinch = null;
    if (drag?.id !== e.pointerId) return;
    const { from, moved } = drag;
    drag = null;
    if (from === null) {
      if (inspect.open && !moved) {
        cursorAt(e);
        pick = { x: cursor[0], y: cursor[1], select: selectStrand };
        request();
      }
      return;
    }
    const next = Math.round(goal);
    if (!moved && gpu) enter();
    else if (next !== from) navigate(next);
    else {
      goal = from;
      tx = ty = 0;
      request();
    }
  });
  canvas.addEventListener('lostpointercapture', (e) => {
    pointers.delete(e.pointerId);
    pinch = null;
    if (drag?.id !== e.pointerId) return;
    if (drag.from !== null) {
      goal = drag.from;
      request();
    }
    drag = null;
  });
  canvas.addEventListener('pointerleave', () => {
    heat = 0;
    if (!drag && !inspect.open) tx = ty = 0;
    request();
  });
  canvas.addEventListener('webglcontextlost', (e) => {
    e.preventDefault();
    gpu = null;
    canvas.classList.add('unsupported');
    still.hidden = orbit.hidden = true;
    if (inspect.open) inspect.close();
    $('leader').classList.remove('drawn');
  });
  canvas.addEventListener('webglcontextrestored', () => {
    init();
    resize();
  });
  const observer = new ResizeObserver(resize);
  observer.observe(canvas);
  observer.observe($('orbitStage'));
  document.addEventListener('visibilitychange', request);
  return {
    change(page) {
      chapter = page;
      if (!inspect.open) {
        goal = page;
        tx = ty = 0;
      }
      canvas.dataset.page = page;
      request();
    },
    play(value) {
      active = value;
      request();
    },
  };
}
