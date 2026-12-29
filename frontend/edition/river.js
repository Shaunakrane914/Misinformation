// All clocks on the cover refer to the example. No input or live data enters this scene.
const ns = 'http://www.w3.org/2000/svg';
const limit = (n, min, max) => Math.max(min, Math.min(n, max));
const clock = (ms) => new Date(ms).toISOString().slice(11, 16);
export function river(cover, example, inspect) {
  const $ = (id) => document.getElementById(id);
  const art = $('art'),
    canvas = $('landscape'),
    svg = $('profile'),
    markers = $('milestones'),
    slider = $('storyTime'),
    play = $('playStory'),
    spatial = $('terrainView'),
    flat = $('chartView');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const compact = matchMedia('(max-aspect-ratio:6/5),(max-width:820px)');
  const records = [...example.evidence.primary, ...example.evidence.independent].sort((a, b) =>
    a.timestamp.localeCompare(b.timestamp),
  );
  const time = (row) => Date.parse(row.timestamp);
  const start = time(records[0]),
    duration = (time(records.at(-1)) - start) / 60000;
  const minutes = (row) => (time(row) - start) / 60000;
  const fraction = (row) => minutes(row) / duration;
  slider.max = duration;
  const story = $('story'),
    hero = cover.querySelector('.hero');
  const stops = ['record-0', 'record-4', 'record-7'].map((id, i) => {
    const row = records.find((r) => r.evidence_id === id);
    const node = document.createElement('div');
    node.className = 'stop';
    node.innerHTML = '<button aria-expanded="false" aria-controls="story"><span></span></button>';
    const button = node.firstElementChild;
    const label = clock(time(row));
    button.firstElementChild.textContent = label;
    button.setAttribute('aria-label', label + ' UTC · ' + row.source.publisher + ' · Fictional example');
    button.onclick = () => {
      pause();
      if (open === i) {
        close();
        return;
      }
      focusPoint.hidden = true;
      started = true;
      seek(minutes(row));
      display(i);
    };
    markers.append(node);
    return { node, button, row };
  });
  // Time is proportional within each leg. The middle stop is the report
  // that changed “signed” into “completed”, wherever it falls in the day.
  const pivot = minutes(stops[1].row);
  const leg = (value) => (value <= pivot ? value / pivot : 1 + (value - pivot) / (duration - pivot));
  slider.value = pivot;
  const readout = document.createElement('span');
  readout.className = 'readout';
  readout.hidden = true;
  slider.parentNode.append(readout);
  let model,
    chart = false,
    open = -1,
    frame = 0,
    previous = 0,
    current = +slider.value;
  let hideTimer,
    refresh = 0,
    started = false;
  function close() {
    if (open < 0) return;
    stops[open].button.setAttribute('aria-expanded', 'false');
    open = -1;
    story.hidden = true;
    hero.hidden = false;
    focusPoint.hidden = !chart;
  }
  function display(i) {
    if (open === i) return;
    close();
    open = i;
    const { row, button } = stops[i];
    button.setAttribute('aria-expanded', 'true');
    story.querySelector('h2').textContent = row.title;
    story.querySelector('strong').textContent = clock(time(row)) + ' UTC · ' + row.source.publisher;
    story.querySelector('p').textContent = row.snippet;
    hero.hidden = true;
    focusPoint.hidden = true;
    story.hidden = false;
  }
  $('readStop').onclick = () => {
    pause();
    inspect(stops[open].row.evidence_id);
  };
  $('storyBack').onclick = () => {
    pause();
    close();
    $('query').focus({ preventScroll: true });
  };
  function setMarkers(points) {
    if (chart) return;
    points.forEach(([x, y], i) => {
      const st = stops[i].node.style;
      st.setProperty('--x', 100 * x + '%');
      st.setProperty('--y', 100 * y + '%');
    });
  }
  let chartPosition;
  // An accessible, chronological selection across every dot, including
  // records that share a timestamp. The time slider works in both views.
  const focusPoint = document.createElement('button');
  focusPoint.id = 'point';
  focusPoint.hidden = true;
  art.append(focusPoint);
  function position2d() {
    const w = art.clientWidth,
      h = art.clientHeight,
      m = compact.matches;
    const pos = (row) => {
      const progress = fraction(row);
      return [
        (m ? 0.12 : 0.09) + progress * (m ? 0.73 : 0.76),
        (m ? 0.775 : 0.82) - ((records.indexOf(row) + 1) / records.length) * (m ? 0.485 : 0.58),
      ];
    };
    svg.replaceChildren();
    svg.setAttribute('viewBox', '0 0 ' + w + ' ' + h);
    function draw(tag, attributes, label) {
      const el = document.createElementNS(ns, tag);
      for (const [key, value] of Object.entries(attributes)) el.setAttribute(key, String(value));
      if (label) el.textContent = label;
      svg.append(el);
      return el;
    }
    const coords = records.map((r) => pos(r).map((n, i) => n * (i ? h : w)));
    const [x0, y0] = coords[0],
      [xe, ye] = coords.at(-1);
    for (let i = 0; i <= 8; i++) {
      const x = x0 + ((xe - x0) * i) / 8;
      draw('path', {
        d: 'M' + x + ' ' + (y0 + ((ye - y0) * i) / 8) + 'V' + (y0 + 8),
        stroke: '#7db799',
        'stroke-opacity': 0.18,
        'stroke-dasharray': '3 6',
      });
    }
    draw('path', {
      d: 'M' + coords.map((c) => c.join(' ')).join('L') + 'V' + (y0 + 8) + 'H' + x0 + 'Z',
      fill: '#103427',
      'fill-opacity': '.57',
    });
    draw('path', {
      d: 'M' + coords.map((c) => c.join(' ')).join('L'),
      stroke: '#e8cf94',
      fill: 'none',
      'stroke-width': 1.3,
    });
    for (const [cx, cy] of coords) draw('circle', { cx, cy, r: m ? 1.7 : 2.7, fill: '#ffecb6' });
    // Short vertical strokes show publication density along the time axis.
    for (const [cx] of coords) {
      draw('path', { d: 'M' + cx + ' ' + (y0 + 2) + 'v7', stroke: '#f6dd9f', 'stroke-opacity': 0.62 });
    }
    draw(
      'text',
      { x: x0, y: y0 + 30, fill: '#d1ddc8', 'font-size': m ? 12 : 16 },
      records.length + ' publications · fictional example · UTC',
    );
    stops.forEach(({ row, node }) => {
      const [x, y] = pos(row);
      node.style.setProperty('--x', 100 * x + '%');
      node.style.setProperty('--y', 100 * y + '%');
    });
    draw('path', { id: 'chartNeedle', stroke: '#ffecb6', 'stroke-width': 1.5 });
    draw('circle', { id: 'chartDot', r: 4.5, fill: '#fff3c7' });
    let selected;
    chartPosition = (currentMinute, exact) => {
      const index =
        exact ??
        Math.max(
          0,
          records.findLastIndex((r) => minutes(r) <= currentMinute),
        );
      selected = index;
      const x = x0 + ((xe - x0) * currentMinute) / duration;
      const y = coords[index][1];
      $('chartNeedle').setAttribute('d', 'M' + x + ' ' + y + 'V' + (y0 + 8));
      $('chartDot').setAttribute('cx', x);
      $('chartDot').setAttribute('cy', y);
      const row = records[index];
      focusPoint.textContent = index + 1 + ' / ' + records.length + ' · ' + row.source.publisher + ' ↗';
      focusPoint.setAttribute(
        'aria-label',
        'Open ' + row.title + ' · ' + clock(time(row)) + ' UTC. Use arrow keys to change publication.',
      );
      focusPoint.style.left = m ? '39%' : '73%';
      focusPoint.style.top = m ? '25%' : '70%';
    };
    chartPosition(current);
    function setPoint(index) {
      pause();
      close();
      started = true;
      seek(minutes(records[index]));
      chartPosition(current, index);
      focusPoint.hidden = false;
    }
    svg.onpointermove = (e) => {
      if (frame || e.pointerType === 'touch' || open !== -1) return;
      const x = e.offsetX,
        y = e.offsetY;
      if (x < x0 - 20 || x > xe + 20 || y < ye - 12 || y > y0 + 8) return;
      const i = coords.reduce(
        (best, p, j) => (Math.abs(p[0] - x) < Math.abs(coords[best][0] - x) ? j : best),
        0,
      );
      if (Math.abs(coords[i][1] - y) < 32 && (i !== selected || focusPoint.hidden)) setPoint(i);
    };
    svg.onclick = (e) => {
      const x = e.offsetX,
        y = e.offsetY;
      const nearest = coords.reduce(
        (best, p, j) => {
          const d = Math.hypot(p[0] - x, p[1] - y);
          return d < best.d ? { i: j, d } : best;
        },
        { i: 0, d: Infinity },
      );
      if (nearest.d < 30) setPoint(nearest.i);
    };
    focusPoint.onclick = () => inspect(records[selected].evidence_id);
    focusPoint.onkeydown = (e) => {
      if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
      e.preventDefault();
      setPoint(limit(selected + (e.key === 'ArrowRight' ? 1 : -1), 0, records.length - 1));
    };
  }
  function redraw() {
    if (cover.hidden) return;
    if (chart) position2d();
    else if (model) model.resize();
    else
      setMarkers(
        compact.matches
          ? [
              [0.21, 0.715],
              [0.58, 0.507],
              [0.844, 0.321],
            ]
          : [
              [0.237, 0.744],
              [0.581, 0.535],
              [0.855, 0.262],
            ],
      );
  }
  function changeView(next) {
    pause();
    focusPoint.hidden = !next || open >= 0;
    chart = next;
    cover.classList.toggle('flat', chart);
    flat.setAttribute('aria-pressed', String(chart));
    spatial.setAttribute('aria-pressed', String(!chart));
    svg.toggleAttribute('hidden', !chart);
    model?.setActive(!chart);
    if (chart || !model) redraw();
    else model.seek(leg(current), started);
  }
  flat.onclick = () => changeView(true);
  spatial.onclick = () => changeView(false);
  function seek(value, showTime = false) {
    current = limit(value, 0, duration);
    slider.value = Math.round(current);
    const f = current / duration;
    const label = clock(start + Math.round(current) * 60000) + ' UTC';
    slider.setAttribute('aria-valuetext', label);
    if (chart) {
      chartPosition?.(current);
    } else model?.seek(leg(current), started);
    if (showTime) {
      const index = records.filter((r) => minutes(r) <= current).length;
      readout.hidden = false;
      readout.style.left = limit(f * 100, 12, 88) + '%';
      readout.textContent = label + ' · ' + index + ' / ' + records.length;
      clearTimeout(hideTimer);
      if (!frame) hideTimer = setTimeout(() => (readout.hidden = true), 2400);
    }
  }
  function pause() {
    cancelAnimationFrame(frame);
    frame = 0;
    previous = 0;
    play.classList.remove('playing');
    play.title = 'Play the example timeline';
    play.setAttribute('aria-label', play.title);
    clearTimeout(hideTimer);
    readout.hidden = true;
  }
  function tick(now) {
    if (cover.hidden || document.hidden) {
      pause();
      return;
    }
    const old = current;
    if (previous) seek(current + (Math.min(600, now - previous) * duration) / 15500, true);
    previous = now;
    if (old < minutes(stops[1].row) && current >= minutes(stops[1].row)) display(1);
    if (current >= duration) {
      pause();
      display(2);
      return;
    }
    frame = requestAnimationFrame(tick);
  }
  play.onclick = () => {
    if (frame) {
      pause();
      return;
    }
    if (current >= duration || !started) seek(0);
    if (compact.matches && window.scrollY > 0) window.scrollTo(0, 0);
    started = true;
    focusPoint.hidden = true;
    display(current < minutes(stops[1].row) ? 0 : 1);
    play.title = 'Pause the example timeline';
    play.setAttribute('aria-label', play.title);
    play.classList.add('playing');
    frame = requestAnimationFrame(tick);
  };
  slider.oninput = () => {
    const follow = open >= 0;
    focusPoint.hidden = !chart || follow;
    pause();
    started = true;
    seek(+slider.value, true);
    if (follow) display(current >= duration ? 2 : current >= minutes(stops[1].row) ? 1 : 0);
  };
  cover.addEventListener('pointerdown', (e) => {
    if (!e.target.closest('.stop,.transport,#story,#landscape')) {
      pause();
      close();
    }
  });
  cover.addEventListener('focusin', (e) => {
    if (e.target.closest('.hero,.mast')) {
      pause();
      close();
    }
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === '/' && open !== -1 && !e.metaKey && !e.ctrlKey && !document.querySelector('dialog[open]')) {
      pause();
      close();
    }
    if (e.key === 'Escape' && open !== -1) {
      const item = stops[open];
      pause();
      close();
      item.button.focus();
    }
  });
  cover.addEventListener('reset', () => {
    pause();
    close();
    focusPoint.hidden = !chart;
    model?.setActive(!chart);
    if (chart || !model) redraw();
  });
  cover.addEventListener('reveal', () => {
    pause();
    model?.setActive(false);
  });
  new ResizeObserver(() => {
    clearTimeout(refresh);
    refresh = setTimeout(redraw, 80);
  }).observe(art);
  new MutationObserver(() => {
    if (cover.hidden) {
      pause();
      close();
      model?.setActive(false);
    }
  }).observe(cover, { attributes: true, attributeFilter: ['hidden'] });
  seek(current);
  redraw();
  // Defer the mesh until the native form and still image can be painted.
  let loading = false;
  function loadScene() {
    if (navigator.connection?.saveData || reduced.matches || model || loading) return;
    loading = true;
    function fallback(err) {
      model = null;
      redraw();
      console.warn('Using the still landscape.', err);
    }
    import('./landscape.js')
      .then(({ landscape }) =>
        landscape(canvas, setMarkers, compact, reduced, fallback, (i) => {
          if (!chart && !cover.hidden && !cover.classList.contains('editing')) stops[i].button.click();
        }),
      )
      .then((view) => {
        model = view;
        model.setActive(!chart && !cover.hidden);
        model.seek(leg(current), false);
      })
      .catch(fallback);
  }
  reduced.addEventListener('change', loadScene);
  if (window.requestIdleCallback) window.requestIdleCallback(loadScene, { timeout: 750 });
  else setTimeout(loadScene, 30);
}
