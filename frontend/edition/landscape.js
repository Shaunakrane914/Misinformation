// Keep pointer work and text on the page, independent from mesh creation.
export async function landscape(canvas, setMarkers, compact, reduced, fallback, selectStop) {
  let course = [];
  let active = false,
    drag = null,
    slow = false,
    worker,
    send,
    failed = false;
  const visible = () => active && !document.hidden;
  const controls = new AbortController();
  function fail(error) {
    if (failed) return;
    failed = true;
    worker?.terminate();
    controls.abort();
    canvas.classList.remove('ready');
    fallback(error);
  }
  function receive(data) {
    if (data.failure) return fail(data.failure);
    if (data.lost) {
      canvas.classList.remove('ready');
      return;
    }
    if (!visible()) return;
    slow = data.slow;
    course = data.route;
    canvas.classList.add('ready');
    setMarkers(data.points);
  }
  const source = new URL('./watershed.js', import.meta.url);
  if (typeof Worker === 'function' && canvas.transferControlToOffscreen) {
    try {
      worker = new Worker(source, { type: 'module', name: 'Aegis landscape' });
      worker.onmessage = ({ data }) => receive(data);
      worker.onerror = (e) => fail(e.message || 'Scene worker unavailable');
      const surface = canvas.transferControlToOffscreen();
      worker.postMessage({ canvas: surface }, [surface]);
      send = (data) => worker.postMessage(data);
    } catch {
      worker?.terminate();
    }
  }
  if (!send) {
    const { watershed } = await import('./watershed.js');
    send = watershed(canvas, receive);
  }
  function sync() {
    if (!visible()) return send({ active: false });
    const w = canvas.clientWidth,
      h = canvas.clientHeight;
    if (!w || !h) return;
    const ratio = Math.min(devicePixelRatio, 2, Math.sqrt(3050000 / w / h));
    send({
      active: true,
      width: Math.floor(w * ratio),
      height: Math.floor(h * ratio),
      portrait: compact.matches,
      motion: !reduced.matches,
      tilt: [0, 0],
    });
  }
  function listen(el, name, fn) {
    el.addEventListener(name, fn, { signal: controls.signal });
  }
  function hit(e, bounds) {
    const x = e.clientX - bounds.left,
      y = e.clientY - bounds.top;
    let dist = compact.matches ? 17 : 22,
      selected = -1;
    for (const [u, v, index] of course) {
      const d = Math.hypot(u * bounds.width - x, v * bounds.height - y);
      if (d < dist) {
        dist = d;
        selected = index;
      }
    }
    return selected;
  }
  listen(canvas, 'pointerdown', (e) => {
    if (e.button !== 0 || reduced.matches || !visible()) return;
    drag = { x: e.clientX, y: e.clientY, id: e.pointerId };
    canvas.setPointerCapture(e.pointerId);
  });
  listen(canvas, 'pointermove', (e) => {
    if (reduced.matches || !visible()) return;
    const bounds = canvas.getBoundingClientRect();
    canvas.classList.toggle('on-stream', !drag && hit(e, bounds) >= 0);
    if (drag?.id === e.pointerId) {
      send({
        tilt: [
          0.31 * Math.tanh(((e.clientX - drag.x) * 5) / bounds.width),
          -0.14 * Math.tanh(((e.clientY - drag.y) * 5) / bounds.height),
        ],
      });
    } else if (!slow && e.pointerType !== 'touch') {
      send({
        tilt: [
          ((e.clientX - bounds.left) / bounds.width - 0.5) * 0.132,
          ((e.clientY - bounds.top) / bounds.height - 0.5) * 0.079,
        ],
      });
    }
  });
  listen(canvas, 'pointerup', (e) => {
    if (drag?.id !== e.pointerId || Math.hypot(e.clientX - drag.x, e.clientY - drag.y) > 6) return;
    const selected = hit(e, canvas.getBoundingClientRect());
    if (selected >= 0) selectStop(selected);
  });
  function reset() {
    drag = null;
    canvas.classList.remove('on-stream');
    send({ tilt: [0, 0] });
  }
  listen(canvas, 'lostpointercapture', reset);
  listen(canvas, 'pointerleave', reset);
  listen(reduced, 'change', sync);
  listen(document, 'visibilitychange', sync);
  return {
    resize: sync,
    setActive(value) {
      active = value;
      sync();
    },
    seek(f, highlight) {
      send({ seek: f, highlight });
    },
  };
}
