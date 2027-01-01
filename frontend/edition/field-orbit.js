// Decorative ribbons share one draw call. Only the pillars represent sources.
export function ribbons(T, scene) {
  const geometry = new T.BufferGeometry();
  const seeds = [];
  const samples = innerWidth < 700 ? 320 : 640;
  for (let i = 0; i < samples; i++) {
    for (let j = 0; j < 42; j++) {
      seeds.push(i * Math.PI * 2 / samples, (j % 14) / 13, Math.floor(j / 14));
    }
  }
  geometry.setAttribute('position', new T.Float32BufferAttribute(seeds, 3));
  const uniforms = {
    clock: { value: 0 }, strength: { value: 1 }, density: { value: Math.min(devicePixelRatio, 2) },
    pointer: { value: new T.Vector2(4, 4) }, aspect: { value: 1 }, age: { value: 2 },
  };
  const material = new T.ShaderMaterial({
    uniforms, transparent: true, depthWrite: false, blending: T.AdditiveBlending,
    vertexShader: `
      uniform float clock, strength, density, age, aspect;
      uniform vec2 pointer;
      varying vec4 ink;
      void main() {
        float lane = position.z, t = position.x, s = position.y;
        float a = t + clock * .12 + s * .022;
        float phase = 3. * t + s * 1.4 + lane * 2. + clock * .18;
        float radius = 2.35 + lane * 2.82 + 1.1 * s + .62 * sin(phase);
        float h = 1.55 + .91 * cos(phase) + .48 * sin(t * 5. + s + lane);
        vec3 p = vec3(cos(a) * radius, h, sin(a) * radius);
        vec4 projected = projectionMatrix * modelViewMatrix * vec4(p, 1.);
        float d = length((projected.xy / projected.w - pointer) * vec2(aspect, 1.));
        float wave = (1. - smoothstep(.0,.18,abs(d - age * 1.55))) * max(0.,1.-age);
        p.y += .95 * wave + .45 * (1. - smoothstep(.0,.36,d));
        gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.);
        float light = .5 + .5 * cos(2. * t + lane + clock * .24);
        gl_PointSize = density * clamp(44. / gl_Position.w, 1.45, 3.) * (1. + wave + light * .35);
        vec3 tint = mix(vec3(1.,.21,.09),vec3(1.,.85,.76),step(.94,s));
        ink = vec4(tint, strength * (.12 + .53 * light + wave) * (.45 + .55 * s));
      }`,
    fragmentShader: `
      varying vec4 ink;
      void main() {
        float r = length(gl_PointCoord - .5);
        gl_FragColor = vec4(ink.rgb, ink.a * (1. - smoothstep(.19,.5,r)));
      }`,
  });
  const points = new T.Points(geometry, material);
  points.frustumCulled = false;
  scene.add(points);
  return uniforms;
}

// The page stays scrollable. Only presses in open space can steer the
// camera or choose a source. Links, text and form controls keep their events.
export function fieldInput(requestRender, pick, reduced) {
  const view = { x: 0, y: 0, pointerX: 4, pointerY: 4, press: -Infinity,
    paused: reduced.matches, selected: '' };
  const motion = document.createElement('button');
  motion.type = 'button';
  motion.className = 'field-motion';
  const summary = document.querySelector('.agent-hero');
  summary?.append(motion);
  const note = document.createElement('a');
  note.className = 'field-source';
  note.target = '_blank';
  note.rel = 'noopener noreferrer';
  note.hidden = true;
  document.body.append(note);
  let drag;
  function clear() {
    note.hidden = true;
    view.selected = '';
    requestRender();
  }
  view.clear = clear;
  function pause(value) {
    view.paused = value;
    motion.setAttribute('aria-label', value ? 'Play motion' : 'Pause motion');
    motion.title = motion.getAttribute('aria-label');
    motion.textContent = value ? '▷' : 'Ⅱ';
    view.x = view.y = 0;
    view.pointerX = view.pointerY = 4;
    view.press = -Infinity;
    requestRender();
  }
  reduced.addEventListener?.('change', () => pause(reduced.matches));
  pause(view.paused);
  motion.onclick = () => pause(!view.paused);
  const interactive = 'button,a,summary,input,textarea,select,form,details,dialog,nav,label,[contenteditable],[role=button],#investigation-reader';
  function point(e) {
    if (view.paused || !e.isPrimary || e.target.closest(interactive)) return;
    view.pointerX = 2 * e.clientX / innerWidth - 1;
    view.pointerY = 1 - 2 * e.clientY / innerHeight;
    if (drag) {
      view.x = drag.yaw + 4 * (e.clientX - drag.x) / innerWidth;
      view.y = Math.min(.34, Math.max(-.17, drag.pitch + (e.clientY - drag.y) / innerHeight));
    } else if (e.pointerType === 'mouse') {
      view.x = .24 * view.pointerX;
      view.y = .12 * view.pointerY;
    }
    requestRender();
  }
  window.addEventListener('pointerdown', e => {
    if (!e.isPrimary || e.button !== 0 || note.contains(e.target)) return;
    drag = null;
    if (view.selected) clear();
    if (e.target.closest(interactive + ',p,h1,h2,h3,li,span,small,strong')) return;
    drag = { id: e.pointerId, x: e.clientX, y: e.clientY, yaw: view.x, pitch: view.y };
    if (!view.paused) view.press = performance.now();
    point(e);
  }, { passive: true });
  window.addEventListener('pointermove', point, { passive: true });
  function release() {
    drag = null;
    view.pointerX = view.pointerY = 4;
    requestRender();
  }
  window.addEventListener('pointercancel', release);
  window.addEventListener('blur', release);
  window.addEventListener('pointerup', e => {
    if (drag?.id !== e.pointerId) return;
    const tap = Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 7;
    release();
    if (!tap || e.target.closest(interactive)) return;
    const row = pick(2 * e.clientX / innerWidth - 1, 1 - 2 * e.clientY / innerHeight);
    if (!row) return;
    view.selected = row.key;
    note.href = row.url;
    note.textContent = `${row.publisher} · ${row.status} / ${row.title} ↗`;
    note.hidden = false;
    requestRender();
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') clear(); });
  window.addEventListener('scroll', () => { if (view.selected) clear(); }, { passive: true });
  return view;
}
