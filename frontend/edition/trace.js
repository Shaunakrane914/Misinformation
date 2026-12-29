// A perspective projection of the very same publication lanes used by the
// flat view. Keep this usable on devices that can't create a WebGL context.
export function plot(box, records, options) {
  const timed=records.filter(row=>Number.isFinite(Date.parse(row.date)));
  if (!options.spatial || !timed.length) return projection(box,records,options);
  let view,disposed=false;
  box.textContent='Preparing passage layers…';
  function fallback(){
    if(disposed)return;
    view=projection(box,records,options);
  }
  import('./relief.js').then(({relief})=>{
    if(!disposed)view=relief(box,timed,options);
  }).catch(fallback);
  return {
    select(row,pass){options.selected=row;options.pass=pass;view?.select(row,pass)},
    search(value){options.query=value;view?.search(value)},
    rotate(dir){view?.rotate(dir)},
    raise(dir){view?.raise?.(dir)},
    zoom(factor){view?.zoom?.(factor)},
    reset(){view?.reset()},
    dispose(){disposed=true;view?.dispose()}
  };
}
function projection(box, records, options) {
  const canvas = document.createElement('canvas');
  canvas.setAttribute(
    'aria-label',
    'Publication times. Select a mark, or use Sources for the equivalent list.',
  );
  const tip = document.createElement('div');
  tip.className = 'plot-tip';
  box.replaceChildren(canvas, tip);
  const ctx = canvas.getContext('2d');
  const { compact, spatial, group, excluded } = options;
  const dark=spatial||!!box.closest('#workspace');
  const rows = records.filter((r) => Number.isFinite(Date.parse(r.date)));
  if (!rows.length) {
    box.textContent = 'No dated records to plot. Use Sources to read available text.';
    return;
  }
  const lanes = [...new Set(rows.map((r) => r.publisher))].sort((a, b) => a.localeCompare(b));
  const laneIndex = new Map(lanes.map((lane, i) => [lane, i]));
  const times = rows.map((r) => Date.parse(r.date));
  const first = Math.min(...times),
    last = Math.max(...times);
  const span = last - first;
  let selected = options.selected,
    hovered,
    drag,
    yaw,
    pitch,
    zoom,
    targets = [];
  function reset() {
    yaw = spatial ? -0.23 : 0;
    pitch = spatial ? 0.62 : Math.PI / 2;
    zoom = 1;
  }
  reset();
  const fmt = new Intl.DateTimeFormat(
    'en-GB',
    span >= 86400000
      ? { month: 'short', day: 'numeric', timeZone: 'UTC' }
      : { hour: '2-digit', minute: '2-digit', timeZone: 'UTC' },
  );
  function draw() {
    const w = canvas.clientWidth,
      h = canvas.clientHeight;
    if (!w || !h) return;
    const scale = Math.min(devicePixelRatio, 2);
    canvas.width = w * scale;
    canvas.height = h * scale;
    ctx.scale(scale, scale);
    const gridWidth = w * (spatial ? 0.7 : 0.86);
    const depth = spatial ? Math.min(h * 0.8, w * 0.44) : h * 0.6;
    function point(x, y, z) {
      const a = x * Math.cos(yaw) + z * Math.sin(yaw),
        b = z * Math.cos(yaw) - x * Math.sin(yaw);
      const distance = b * Math.cos(pitch) + y * Math.sin(pitch);
      const k = zoom * (spatial ? 1 / (1 - distance / (w * 1.38)) : 1);
      return {
        x: w / 2 + a * k,
        y: h * (spatial ? 0.54 : 0.46) + (b * Math.sin(pitch) - y * Math.cos(pitch)) * k,
        k,
      };
    }
    function line(a, b, color, width = 1) {
      ctx.strokeStyle = color;
      ctx.lineWidth = width;
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
      ctx.stroke();
    }
    function text(str, x, y, color, align = 'center') {
      ctx.fillStyle = color;
      ctx.font = '11px monospace';
      ctx.textAlign = align;
      ctx.fillText(str, x, y);
    }
    const half = gridWidth / 2,
      d = depth / 2;
    const step = lanes.length > 1 ? depth / (lanes.length - 1) : 0;
    for (let i = 0; i < lanes.length; i += Math.max(1, Math.ceil(lanes.length / 15))) {
      const z = step ? step * i - d : 0;
      line(point(-half, 0, z), point(half, 0, z), (dark?'#ffffff32':'#60382b2e'));
    }
    const ticks = w < 460 ? 3 : 6;
    let lastTick = -Infinity;
    for (let i = 0; i <= ticks; i++) {
      const x = (i * gridWidth) / ticks - half;
      line(point(x, 0, -d), point(x, 0, d), (dark?'#ffffff1e':'#60382b19'));
      const labelX = span ? point(x, 0, d).x : w / 2;
      if (
        (span || i === Math.floor(ticks / 2)) &&
        labelX >= 20 &&
        labelX <= w - 20 &&
        labelX - lastTick > 48
      ) {
        text(fmt.format(first + (span * i) / ticks), labelX, h - 11, (dark?'#bfbfc5':'#4c3931'));
        lastTick = labelX;
      }
    }
    targets = rows
      .map((row, i) => {
        const x = span ? ((times[i] - first) * gridWidth) / span - half : 0;
        const z = step ? laneIndex.get(row.publisher) * step - d : 0;
        const levels = Math.min(12, row.passages.length);
        const height = spatial
          ? (levels ? Math.min(h * 0.34, h * (0.115 + Math.log2(levels) * 0.065)) : 0) + 4
          : 0;
        return { row, x, z, height, levels, base: point(x, 0, z), top: point(x, height, z) };
      })
      .sort((a, b) => a.base.k - b.base.k);
    // A shared bracket indicates membership without asserting who cited whom.
    const members = targets.filter((t) => group.has(t.row.id));
    if (members.length > 1 && !excluded) {
      const center = members.reduce((s, t) => s + t.x, 0) / members.length;
      const hub = point(center, spatial ? h * 0.43 : 0, spatial ? 0 : -d - 16);
      ctx.save();
      ctx.setLineDash([3, 4]);
      for (const t of members) {
        const control = point(t.x, spatial ? h * 0.5 : 0, spatial ? t.z : -d - 16);
        ctx.beginPath();
        ctx.moveTo(t.top.x, t.top.y);
        ctx.quadraticCurveTo(control.x, control.y, hub.x, hub.y);
        ctx.strokeStyle = (dark?'#ff705a9a':'#8d19397d');
        ctx.stroke();
      }
      ctx.restore();
      text(members.length + ' related', hub.x, hub.y - 7, (dark?'#ff9587':'#921636'));
    }
    for (const t of targets) {
      const { row, base, top, levels } = t;
      const member = group.has(row.id),
        hidden = member && excluded;
      const focus = row === hovered || row === selected || (row.id && row.id === selected?.id);
      const isMatch = (options.claimMode || options.groupMode || options.query) && options.match(row);
      const role=options.claimMode&&row.passages.find(p=>options.roles?.has(p));
      const color = hidden
        ? '#75859c'
        : role ? (options.roles.get(role)==='Supports'?'#93d7c4':'#ff674f') : isMatch
          ? (dark?'#ff674f':'#921636')
          : focus
            ? (dark?'#ff8a70':'#921636')
            : member
              ? (dark?'#93d7c4':'#2b7566')
              : (dark?'#dbdcdf':'#675950');
      ctx.globalAlpha = hidden ? 0.14 : (options.claimMode || options.groupMode || options.query) && !isMatch ? 0.17 : 1;
      if (spatial) {
        line(base, top, color, 1.4);
        for (let j = 1; j <= levels; j++) {
          const level = (t.height * j) / levels;
          const v = Math.min((gridWidth / rows.length) * 0.26, 21);
          const corners = [
            [-v, -v * 0.55],
            [v, -v * 0.55],
            [v, v * 0.55],
            [-v, v * 0.55],
          ];
          ctx.beginPath();
          for (const [dx, dz] of corners) {
            const pt = point(t.x + dx, level, t.z + dz);
            ctx.lineTo(pt.x, pt.y);
          }
          ctx.closePath();
          ctx.fillStyle = color + '42';
          ctx.fill();
          ctx.strokeStyle = color;
          ctx.lineWidth = 1;
          ctx.stroke();
        }
      } else line({ x: base.x, y: base.y - 8 }, { x: base.x, y: base.y + 8 }, color, 2);
      ctx.beginPath();
      ctx.arc(top.x, top.y, (compact ? 3.5 : 5) * top.k, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
      if (focus || (isMatch && !compact && w>540)) {
        ctx.beginPath();
        ctx.arc(top.x, top.y, 10, 0, Math.PI * 2);
        ctx.strokeStyle = color;
        ctx.lineWidth = 1;
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
    }
    if (compact && !hovered && w > 500 && targets.length < 15) {
      for (const t of targets) {
        if (t.row !== selected && (!t.row.id || t.row.id !== selected?.id)) continue;
        text(
          t.row.publisher.slice(0, 21),
          Math.max(79, Math.min(w - 79, t.top.x)),
          Math.max(14, t.top.y - 18),
          (dark?'#ff674f':'#921636'),
        );
      }
    }
    if (!compact) {
      const current = hovered || selected;
      text(current?.publisher?.slice(0, 30) || 'Select a record', 16, 22, (dark?'#efeff3':'#352320'), 'left');
      text(spatial ? '3D' : '2D', w - 18, 22, (dark?'#bfbfc5':'#4c3931'), 'right');
    }
  }
  function hit(e) {
    const rect = canvas.getBoundingClientRect(),
      x = e.clientX - rect.left,
      y = e.clientY - rect.top;
    return targets
      .map((t) => ({
        row: t.row,
        dist: Math.min(Math.hypot(t.top.x - x, t.top.y - y), Math.hypot(t.base.x - x, t.base.y - y)),
      }))
      .filter((hit) => hit.dist < 20 && !(excluded && group.has(hit.row.id)))
      .sort((a, b) => a.dist - b.dist)[0]?.row;
  }
  canvas.onpointerdown = (e) => {
    canvas.setPointerCapture(e.pointerId);
    drag = { x: e.clientX, y: e.clientY, yaw, pitch };
  };
  canvas.onpointermove = (e) => {
    if (drag) {
      if (!spatial) return;
      yaw = Math.max(-1.1, Math.min(1.1, drag.yaw + (e.clientX - drag.x) / 220));
      pitch = Math.max(0.2, Math.min(1.38, drag.pitch + (e.clientY - drag.y) / 185));
      tip.hidden = true;
      draw();
      return;
    }
    const row = hit(e);
    if (row !== hovered) {
      hovered = row;
      draw();
    }
    tip.hidden = !row;
    if (row) {
      tip.textContent =
        row.publisher + ' · ' + fmt.format(Date.parse(row.date)) + ' · ' + row.passages.length + ' passages';
      tip.style.left = Math.max(0, Math.min(box.clientWidth - tip.offsetWidth, e.offsetX + 10)) + 'px';
      tip.style.top = Math.max(0, e.offsetY - 41) + 'px';
    }
  };
  canvas.onpointerup = (e) => {
    const row = hit(e);
    if (drag && Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 8 && row) options.onSelect(row);
    drag = null;
  };
  canvas.onpointercancel = () => {
    drag = null;
  };
  canvas.onpointerleave = () => {
    hovered = null;
    tip.hidden = true;
    draw();
  };
  if (spatial) {
    canvas.style.touchAction = 'none';
    canvas.onwheel = (e) => {
      if (e.ctrlKey) return;
      const next = Math.max(0.55, Math.min(2, zoom * Math.exp(-e.deltaY * 0.001)));
      if (next !== zoom) {
        zoom = next;
        e.preventDefault();
        draw();
      }
    };
  }
  const observer = new ResizeObserver(draw);
  observer.observe(box);
  draw();
  return {
    select(row) {
      selected = row;
      draw();
    },
    search(value) {
      options.query = value;
      draw();
    },
    reset() {
      reset();
      draw();
    },
    rotate(direction) {
      yaw = Math.max(-1.1, Math.min(1.1, yaw + direction * 0.15));
      draw();
    },
    dispose() {
      observer.disconnect();
    },
  };
}
