import { landscape } from './pin-controls.js';

const $ = (id) => document.getElementById(id);
const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
const time = (row) => row.timestamp.slice(11, 16);

// These example publications are local. The position along the ridge is
// chronological. The topography never assigns a score to a source.
export function signal(cover, example, inspect) {
  const canvas = $('pinfield'),
    map = $('gridMap'),
    art = $('art'),
    hint = $('pinHint');
  const reliefButton = $('reliefView'),
    mapButton = $('mapView'),
    slider = $('pinIndex');
  const modal = $('specimen'),
    line = $('traceLine'),
    cursor = line.querySelector('circle');
  const compact = matchMedia('(max-width:760px),(max-aspect-ratio:1/1)');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const records = [...example.evidence.primary, ...example.evidence.independent].sort((a, b) =>
    a.timestamp.localeCompare(b.timestamp),
  );
  const last = records.length - 1;

  // Count publications in (t - 30 minutes, t]. Reports with the same
  // timestamp share a value. The profile above the line is illustrative.
  const times = records.map((row) => Date.parse(row.timestamp));
  const counts = times.map((t) => times.filter((dt) => dt <= t && t - dt < 30 * 60000).length);
  const peak = Math.max(...counts);
  const heights = counts.map((n) => 76 - (53 * n) / peak);
  line
    .querySelector('path')
    .setAttribute('d', 'M' + heights.map((h, i) => [(1000 * i) / last, h].join(',')).join('L'));
  let selected = records.findIndex((row) => row.evidence_id === 'record-4'),
    flat = false,
    model,
    unloading = false;
  let timer,
    dragSlider = false,
    glass,
    start = 0;
  const places = [];
  slider.max = last;
  function updateSlider() {
    const row = records[selected];
    slider.value = selected;
    map.style.setProperty('--selected', (100 * (selected + 0.5)) / records.length + '%');
    slider.setAttribute(
      'aria-valuetext',
      selected +
        1 +
        ' of ' +
        records.length +
        ', ' +
        time(row) +
        ' UTC, ' +
        row.source.publisher +
        ', ' +
        counts[selected] +
        ' in the past 30 minutes',
    );
    cursor.setAttribute('cx', (1000 * selected) / last);
    cursor.setAttribute('cy', heights[selected]);
  }
  function marker(index, x, y, showCount = false) {
    if (index < 0 || index > last || modal.open) return;
    clearTimeout(timer);
    selected = index;
    updateSlider();
    const row = records[index];
    const small = document.createElement('small');
    small.textContent = 'Example · ' + time(row) + ' UTC · ' + row.source.publisher;
    hint.replaceChildren(small, document.createTextNode(row.title.split(' · ')[0]));
    if (showCount) {
      const count = document.createElement('small');
      count.textContent =
        counts[index] + (counts[index] === 1 ? ' publication' : ' publications') + ' in the last 30 min';
      hint.append(count);
    } else if (!flat && canvas.classList.contains('ready')) {
      const action = document.createElement('small');
      action.textContent = 'Drag to tilt · Click to inspect';
      hint.append(action);
    }
    hint.hidden = false;
    cursor.removeAttribute('hidden');
    const half = hint.offsetWidth / 2 + 8;
    const spaceAbove = art.clientHeight * (y - 0.16) - 64;
    const beside = !flat && spaceAbove < hint.offsetHeight && !compact.matches;
    const move = beside ? (x > 0.5 ? -1 : 1) * (half + 30) : 0;
    hint.style.left = clamp(x * art.clientWidth + move, half, art.clientWidth - half) + 'px';
    const py = art.clientHeight * y;
    const low = hint.offsetHeight + (flat ? 4 : art.clientHeight * 0.16);
    const target = flat && py < low + 12 ? py + hint.offsetHeight + 48 : py - (flat ? 12 : 64);
    hint.style.top = clamp(target, low, art.clientHeight * 0.94) + 'px';
    if (flat) {
      map.querySelector('.picked')?.classList.remove('picked');
      places[index]?.classList.add('picked');
    }
  }
  function clear() {
    hint.hidden = true;
    cursor.setAttribute('hidden', '');
    model?.highlight(null);
  }
  function setActive() {
    model?.setActive(!cover.classList.contains("in-story") && !flat && !cover.hidden && !modal.open && !unloading);
  }
  function setView(next) {
    clear();
    flat = next;
    reliefButton.setAttribute('aria-pressed', String(!flat));
    mapButton.setAttribute('aria-pressed', String(flat));
    map.hidden = !flat;
    cover.classList.toggle('flat', flat);
    setActive();
    if (next) {
      map.querySelector('.picked')?.classList.remove('picked');
      places[selected]?.classList.add('picked');
    }
  }
  function open(index) {
    selected = index;
    clear();
    updateSlider();
    const row = records[selected];
    $('recordTitle').textContent = row.title.split(' · ')[0];
    $('sampleQuestion').textContent = example._meta.query;
    $('byline').textContent = row.source.publisher + ' · ' + time(row) + ' UTC';
    $('snippet').textContent = row.snippet;
    $('counter').textContent = selected + 1 + ' / ' + records.length;
    $('older').disabled = selected === 0;
    $('newer').disabled = selected === last;
    if (!modal.open || index < start || index >= start + 5) start = clamp(index - 2, 0, records.length - 5);
    if (!modal.open) {
      modal.showModal();
      setActive();
    }
    const stack = $('plates').querySelector('.layer-list');
    if (!glass && !navigator.connection?.saveData) {
      glass = import('./glass.js')
        .then(({ glassStack }) =>
          glassStack($('plates'), reduced, (offset) => {
            open(start + offset);
          }),
        )
        .catch(() => null);
    }
    Promise.resolve(glass).then((api) => {
      if (!modal.open || index !== selected) return;
      if (!api) {
        stack.replaceChildren(
          ...records.slice(start, start + 5).map((item, i) => {
            const btn = document.createElement('button');
            btn.textContent = time(item) + ' · ' + item.source.publisher;
            btn.setAttribute('aria-pressed', String(start + i === index));
            btn.onclick = () => open(start + i);
            return btn;
          }),
        );
        $('plates').classList.add('without-gl');
      } else api.select(index - start);
    });
  }
  $('older').onclick = () => open(Math.max(0, selected - 1));
  $('newer').onclick = () => open(Math.min(last, selected + 1));
  $('readPin').onclick = () => {
    modal.close();
    inspect(records[selected].evidence_id);
  };
  $('dismiss').onclick = () => modal.close();
  modal.onclose = () => {
    setActive();
    if (flat) setView(true);
  };
  modal.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault();
      open(clamp(selected + (e.key === 'ArrowLeft' ? -1 : 1), 0, last));
    }
  });
  modal.onclick = (e) => {
    if (e.target !== modal) return;
    const b = modal.getBoundingClientRect();
    if (e.clientX < b.left || e.clientX > b.right || e.clientY < b.top || e.clientY > b.bottom) modal.close();
  };
  function showSlider() {
    selected = +slider.value;
    marker(selected, selected / last, 0.9, true);
    if (!flat) model?.highlight(selected / last);
  }
  slider.oninput = showSlider;
  slider.onfocus = showSlider;
  slider.onblur = clear;
  slider.onkeydown = (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      open(selected);
    }
    if (e.key === 'Escape') clear();
  };
  slider.onpointerdown = (e) => {
    dragSlider = { x: e.clientX, moved: false };
    slider.setPointerCapture(e.pointerId);
  };
  slider.onpointerup = () => {
    const tap = dragSlider && !dragSlider.moved;
    dragSlider = false;
    if (tap) open(+slider.value);
    else timer = setTimeout(clear, 1800);
  };
  slider.onpointermove = (e) => {
    if (dragSlider) {
      dragSlider.moved ||= Math.abs(e.clientX - dragSlider.x) > 5;
      return;
    }
    if (e.pointerType !== 'mouse') return;
    const f = clamp(e.offsetX / slider.clientWidth, 0, 1);
    slider.value = Math.round(f * last);
    showSlider();
  };
  slider.onpointerleave = () => {
    if (!dragSlider) clear();
  };
  slider.onpointercancel = () => {
    dragSlider = false;
    clear();
  };
  function drawMap() {
    map.replaceChildren();
    const publishers = [...new Set(records.map((row) => row.source.publisher))];
    const axis = document.createElement('div');
    axis.className = 'axis';
    const ticks = compact.matches ? 3 : 6;

    for (let i = 0; i <= ticks; i++) {
      const span = document.createElement('span');
      span.textContent = time(records[Math.round((last * i) / ticks)]);
      axis.append(span);
    }
    map.append(axis);
    map.style.setProperty('--columns', records.length);
    map.style.gridTemplateRows = 'repeat(' + (publishers.length + 1) + ',1fr)';
    const lanes = publishers.map((publisher) => {
      const label = document.createElement('span');
      label.textContent = publisher;
      const lane = document.createElement('div');
      lane.className = 'map-row';
      lane.style.gridTemplateColumns = 'repeat(' + records.length + ',1fr)';
      // A tap just beside a narrow cell still reaches its publication.
      lane.onclick = (e) => {
        if (e.target !== lane) return;
        let next = null,
          distance = 24;
        for (const btn of lane.children) {
          const box = btn.getBoundingClientRect();
          const delta = Math.abs(e.clientX - box.left - box.width / 2);
          if (delta < distance) {
            distance = delta;
            next = btn;
          }
        }
        next?.click();
      };
      map.append(label, lane);
      return lane;
    });
    records.forEach((row, i) => {
      const btn = document.createElement('button');
      const lane = lanes[publishers.indexOf(row.source.publisher)];
      btn.style.gridColumn = i + 1;
      btn.setAttribute('aria-label', row.source.publisher + ' · ' + time(row) + ' · ' + row.title);
      btn.tabIndex = -1;
      btn.onclick = () => open(i);
      btn.onpointerenter = () => {
        const box = btn.getBoundingClientRect(),
          area = art.getBoundingClientRect();
        marker(i, (box.left - area.left + box.width / 2) / area.width, (box.top - area.top) / area.height);
      };
      btn.onpointerleave = clear;
      lane.append(btn);
      places[i] = btn;
      if (i === selected) btn.classList.add('picked');
    });
  }
  mapButton.onclick = () => setView(true);
  reliefButton.onclick = () => setView(false);
  compact.addEventListener('change', drawMap);
  updateSlider();
  drawMap();
  cover.addEventListener('reveal', () => {
    unloading = true;
    setActive();
  });
  cover.addEventListener('reset', () => {
    unloading = false;
    clear();
    setActive();
  });
  new MutationObserver(setActive).observe(cover, { attributes: true, attributeFilter: ['hidden'] });
  new ResizeObserver(() => {
    if (!flat && !cover.hidden) model?.resize();
  }).observe(art);
  function pick(fraction) {
    open(Math.round(fraction * last));
  }
  function hover(fraction, x, y) {
    if (fraction == null) {
      clear();
      return;
    }
    marker(Math.round(fraction * last), x, y);
  }
  let loaded = false;
  function load() {
    if (loaded) return;
    loaded = true;
    landscape(canvas, compact, reduced, pick, hover)
      .then((view) => {
        model = view;
        setActive();
      })
      .catch(() => {
        canvas.classList.remove('ready');
      });
  }
  return {
    inspect(id){const index=records.findIndex(row=>row.evidence_id===id);if(index>=0)open(index)},
    index(enabled){
      cover.classList.toggle('in-story',!enabled);
      if(enabled)load();
      clear();
      setActive();
    }
  };
}
