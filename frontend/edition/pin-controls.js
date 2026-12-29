// Keep control handling available on the static preview, including when
// WebGL is disabled. Only rendering is delegated to the worker.
export async function landscape(canvas, compact, reduced, pick, hover) {
  let slow = false,
    active = false,
    worker,
    drag,
    points = [],
    timer,
    draw = () => {},
    highlighted = null;
  const visible = () => active && !document.hidden;
  function fallback() {
    worker?.terminate();
    draw = () => {};
    points = [];
    canvas.classList.remove('ready');
  }
  function receive(data) {
    if (data.failure) return fallback();
    if (data.lost) {
      canvas.classList.remove('ready');
      return;
    }
    if (!data.points) return;
    slow = data.slow;
    points = data.points;
    canvas.classList.add('ready');
  }
  if (!navigator.connection?.saveData) {
    if (typeof Worker === 'function' && canvas.transferControlToOffscreen) {
      try {
        worker = new Worker(new URL('./pins.js', import.meta.url), { type: 'module', name: 'Aegis relief' });
        worker.onmessage = ({ data }) => receive(data);
        worker.onerror = fallback;
        const surface = canvas.transferControlToOffscreen();
        worker.postMessage({ canvas: surface }, [surface]);
        draw = (data) => worker.postMessage(data);
      } catch {
        worker?.terminate();
        worker = null;
      }
    }
    if (!worker) {
      try {
        const { pinScene } = await import('./pins.js');
        draw = pinScene(canvas, receive);
      } catch {
        fallback();
      }
    }
  }
  function sync() {
    if (!visible()) {
      draw({ active: false });
      return;
    }
    // The projection is normalized. Avoid clearing the drawing buffer
    // when the form expands or collapses and changes only the CSS height.
    const w = canvas.clientWidth,
      h = Math.ceil(canvas.closest('#cover').clientHeight * (compact.matches ? 0.565 : 0.676));
    if (!w || !h) return;
    const ratio = Math.min(devicePixelRatio, 2, Math.sqrt(2350000 / w / h));
    draw({
      active: true,
      w: Math.round(w * ratio),
      h: Math.round(h * ratio),
      tilt: [0, 0],
      small: compact.matches,
      motion: !reduced.matches,
    });
  }
  function highlight(fraction) {
    let value = null,
      best = Infinity;
    if (fraction !== null) {
      for (const [, , x, f] of points) {
        const d = Math.abs(f - fraction);
        if (d < best) {
          best = d;
          value = x;
        }
      }
    }
    if (value !== highlighted) {
      highlighted = value;
      draw({ hover: value });
    }
  }
  function nearest(e) {
    const bounds = canvas.getBoundingClientRect();
    const x = Math.min(1, Math.max(0, (e.clientX - bounds.left) / bounds.width));
    const y = (e.clientY - bounds.top) / bounds.height;
    if (!points.length) return [x, x, y];
    let winner = 0,
      dist = Infinity;
    for (const [i, [u]] of points.entries()) {
      if (Math.abs(x - u) < dist) {
        dist = Math.abs(x - u);
        winner = i;
      }
    }
    const [u, v] = points[winner];
    return [points[winner][3], u, v];
  }
  function leave() {
    clearTimeout(timer);
    hover(null);
  }
  canvas.addEventListener('pointerdown', (e) => {
    if (!visible() || e.button !== 0 || !e.isPrimary) return;
    leave();
    drag = { x: e.clientX, y: e.clientY, id: e.pointerId, moved: false };
    canvas.setPointerCapture(e.pointerId);
  });
  canvas.addEventListener('pointermove', (e) => {
    if (!visible() || !e.isPrimary) return;
    if (drag?.id === e.pointerId) {
      const dx = e.clientX - drag.x,
        dy = e.clientY - drag.y;
      drag.moved ||= Math.hypot(dx, dy) > 5;
      if (drag.moved)
        draw({
          tilt: [-Math.tanh((dx * 4) / canvas.clientWidth), Math.tanh((dy * 4) / canvas.clientHeight)],
        });
    } else if (e.pointerType !== 'touch') {
      if (!slow && !reduced.matches) {
        draw({
          tilt: [
            0.21 * (0.5 - e.offsetX / canvas.clientWidth),
            0.17 * (e.offsetY / canvas.clientHeight - 0.5),
          ],
        });
      }
      const [f, x, y] = nearest(e);
      clearTimeout(timer);
      if (Math.abs(e.offsetY - y * canvas.clientHeight) > canvas.clientHeight * 0.2 + 10) {
        leave();
        return;
      }
      if (!slow) highlight(f);
      timer = setTimeout(() => {
        highlight(f);
        hover(f, x, y);
      }, 155);
    }
  });
  canvas.addEventListener('pointerleave', () => {
    leave();
    if (!slow && !drag && !reduced.matches) draw({ tilt: [0, 0] });
  });
  canvas.addEventListener('pointerup', (e) => {
    if (drag?.id !== e.pointerId) return;
    if (!drag.moved) pick(nearest(e)[0]);
  });
  canvas.addEventListener('lostpointercapture', () => {
    if (drag?.moved) draw({ tilt: [0, 0] });
    drag = null;
  });
  reduced.addEventListener('change', sync);
  document.addEventListener('visibilitychange', sync);
  return {
    resize: sync,
    highlight,
    setActive(value) {
      if (value === active) return;
      active = value;
      if (!active) {
        clearTimeout(timer);
        drag = null;
      }
      sync();
    },
  };
}
