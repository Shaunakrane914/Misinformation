// Interactive Three.js WebGL2 radial source view.
// Every lane, slab position, height, color, and outer marker reflects real
// backend harvesting output and report qualification. No synthetic metrics.

const STATUS_META = {
  qualified: { label: 'Qualified', color: 0xff715b, base: 0x3b1f1b, cap: 0xff8a78, edge: 0xffb3a6, arcAlpha: 0.78 },
  retained: { label: 'Retained', color: 0x34d399, base: 0x153129, cap: 0x5ce0b0, edge: 0x8be9c6, arcAlpha: 0.36 },
  fetched: { label: 'Read', color: 0x7e92aa, base: 0x1e2633, cap: 0x9cb0c7, edge: 0x93a8c1, arcAlpha: 0.16 },
  filtered: { label: 'Filtered out', color: 0x2b3442, base: 0x151a22, cap: 0x3b4758, edge: 0x455265, arcAlpha: 0.05 },
};

const MAX_NAMED_LANES = 14;
const INNER_RADIUS = 2.8;
const OUTER_RADIUS = 8.2;
const PERIMETER_RADIUS = 9.45;
const MAX_PERIMETER_TICKS = 40;

export function normalizeSourceUrl(raw) {
  if (typeof raw !== 'string') return '';
  try {
    const u = new URL(raw.trim());
    if (!['http:', 'https:'].includes(u.protocol) || !u.hostname || u.username || u.password) return '';
    u.search = '';
    u.hash = '';
    return u.href;
  } catch {
    return '';
  }
}

export function safeExternalUrl(raw) {
  if (typeof raw !== 'string') return '';
  try {
    const u = new URL(raw.trim());
    if (!['http:', 'https:'].includes(u.protocol) || !u.hostname || u.username || u.password) return '';
    return u.href;
  } catch {
    return '';
  }
}

function hostOf(url) {
  try { return new URL(url).hostname.replace(/^www\./i, ''); } catch { return 'unknown'; }
}

function cleanText(value, limit = 320) {
  if (typeof value !== 'string') return '';
  const flat = value.replace(/\s+/g, ' ').trim();
  return flat.length > limit ? flat.slice(0, limit - 1) + '…' : flat;
}

export function extractReportIndex(reportData) {
  const qualified = new Map();
  const retained = new Map();
  if (!reportData || typeof reportData !== 'object') return { qualified, retained, hasReport: false };

  const ur = reportData.unified_report && typeof reportData.unified_report === 'object' ? reportData.unified_report : reportData;
  const ta = ur.processing_notes?.task_answer || reportData.processing_notes?.task_answer || {};
  const obsList = Array.isArray(ta.observations) ? ta.observations : [];

  for (const obs of obsList) {
    const key = normalizeSourceUrl(obs?.source_url || obs?.url);
    if (!key) continue;
    const prev = qualified.get(key) || { citations: 0, publishedAt: '', excerpt: '', title: '' };
    prev.citations += 1;
    if (!prev.publishedAt && typeof obs.published_at === 'string') prev.publishedAt = obs.published_at;
    if (!prev.excerpt) prev.excerpt = cleanText(obs.passage || obs.text || obs.excerpt || obs.quote || obs.snippet || '');
    if (!prev.title && typeof obs.title === 'string') prev.title = cleanText(obs.title, 220);
    qualified.set(key, prev);
  }

  const addRetained = (row) => {
    const key = normalizeSourceUrl(row?.url || row?.source_url || row?.canonical_url);
    if (!key) return;
    const prev = retained.get(key) || { publishedAt: '', excerpt: '', title: '', groupId: '' };
    if (!prev.publishedAt && typeof (row.published_at || row.timestamp) === 'string') prev.publishedAt = row.published_at || row.timestamp;
    if (!prev.excerpt) prev.excerpt = cleanText(row.snippet || row.relevant_excerpt || row.passage || row.text || row.summary || '');
    if (!prev.title && typeof row.title === 'string') prev.title = cleanText(row.title, 220);
    if (!prev.groupId && typeof row.source_group_id === 'string') prev.groupId = row.source_group_id;
    retained.set(key, prev);
  };

  const evidenceSources = [
    ...(Array.isArray(reportData.evidence) ? reportData.evidence : []),
    ...(Array.isArray(reportData.sources) ? reportData.sources : []),
    ...(Array.isArray(ur.evidence?.primary) ? ur.evidence.primary : []),
    ...(Array.isArray(ur.evidence?.independent) ? ur.evidence.independent : []),
    ...(Array.isArray(ur.evidence) ? ur.evidence : []),
    ...(Array.isArray(ur.sources) ? ur.sources : []),
  ];
  for (const row of evidenceSources) addRetained(row);

  // Also keep primary claim citations if present.
  for (const claim of Array.isArray(reportData.claims) ? reportData.claims : []) {
    for (const u of Array.isArray(claim?.source_urls) ? claim.source_urls : []) {
      const key = normalizeSourceUrl(u);
      if (key && !qualified.has(key)) retained.set(key, retained.get(key) || { publishedAt: '', excerpt: '', title: '', groupId: '' });
    }
  }

  const hasReport = Boolean(ur && (ur.processing_notes || ur.evidence || ur.findings || ur._meta || reportData.unified_report || Array.isArray(reportData.evidence)));
  return { qualified, retained, hasReport };
}

export function classifySources(items, reportData) {
  const index = extractReportIndex(reportData);
  const byKey = new Map();
  const out = [];

  for (let i = 0; i < (Array.isArray(items) ? items.length : 0); i++) {
    const raw = items[i];
    const safeUrl = safeExternalUrl(raw?.url);
    const key = normalizeSourceUrl(safeUrl);
    if (!safeUrl || !key || byKey.has(key)) continue;
    const publisher = hostOf(safeUrl);
    const q = index.qualified.get(key);
    const r = index.retained.get(key);
    let status = 'fetched';
    if (index.hasReport) {
      if (q) status = 'qualified';
      else if (r) status = 'retained';
      else status = 'filtered';
    }
    const row = {
      key,
      url: safeUrl,
      title: cleanText(raw?.title || q?.title || r?.title || publisher, 220),
      publisher,
      order: out.length + 1,
      status,
      citations: q?.citations || 0,
      publishedAt: q?.publishedAt || r?.publishedAt || '',
      excerpt: q?.excerpt || r?.excerpt || '',
      groupId: r?.groupId || '',
    };
    byKey.set(key, row);
    out.push(row);
  }
  return { rows: out, hasReport: index.hasReport };
}

export function computeRadialLayout(rows) {
  const counts = new Map();
  for (const row of rows) counts.set(row.publisher, (counts.get(row.publisher) || 0) + 1);
  const sortedHosts = [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));

  const primaryHosts = sortedHosts.slice(0, MAX_NAMED_LANES).map(([host]) => host);
  const overflow = sortedHosts.length > MAX_NAMED_LANES;
  const lanes = overflow ? [...primaryHosts, 'other'] : primaryHosts;
  const laneCount = Math.max(lanes.length, 1);
  const laneIndex = new Map(lanes.map((host, i) => [host, i]));

  const buckets = new Map();
  for (const row of rows) {
    const laneKey = laneIndex.has(row.publisher) ? row.publisher : 'other';
    if (!buckets.has(laneKey)) buckets.set(laneKey, []);
    buckets.get(laneKey).push(row);
  }

  const laneMeta = lanes.map((host, i) => {
    const angle = (i / laneCount) * Math.PI * 2 - Math.PI / 2;
    const members = buckets.get(host) || [];
    const qualifiedCount = members.filter((r) => r.status === 'qualified').length;
    return { host, index: i, angle, count: members.length, qualifiedCount };
  });

  const nodes = [];
  for (const meta of laneMeta) {
    const members = buckets.get(meta.host) || [];
    const n = members.length;
    for (let j = 0; j < n; j++) {
      const row = members[j];
      const frac = n <= 1 ? 0.25 : j / Math.max(n - 1, 1);
      // Slight radial stagger keeps dense single-publisher stacks crisp and clickable.
      const radius = INNER_RADIUS + frac * (OUTER_RADIUS - INNER_RADIUS);
      const lateralJitter = n > 6 ? ((j % 2 === 0 ? -1 : 1) * 0.34) : 0;
      const cos = Math.cos(meta.angle);
      const sin = Math.sin(meta.angle);
      const x = cos * radius - sin * lateralJitter;
      const z = sin * radius + cos * lateralJitter;
      const height =
        row.status === 'qualified'
          ? 1.45 + Math.min(0.65, Math.max(0, row.citations - 1) * 0.18)
          : row.status === 'retained'
            ? 0.92
            : row.status === 'filtered'
              ? 0.26
              : 0.66;
      nodes.push({ row, x, z, radius, angle: meta.angle, height, lane: meta.host });
    }
  }

  return { lanes: laneMeta, nodes, publisherTotals: sortedHosts };
}

function makeLabelTexture(T, text, accent) {
  const canvas = document.createElement('canvas');
  canvas.width = 512;
  canvas.height = 96;
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.font = '600 33px "IBM Plex Sans", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillStyle = accent ? '#ffc5ba' : '#cbd6e6';
  ctx.fillText(text, canvas.width / 2, canvas.height / 2, canvas.width - 20);
  const tex = new T.CanvasTexture(canvas);
  tex.colorSpace = T.SRGBColorSpace;
  tex.anisotropy = 4;
  return tex;
}

function formatDate(raw) {
  if (!raw) return 'Not reported';
  const ts = Date.parse(raw);
  if (!Number.isFinite(ts)) return raw;
  return new Date(ts).toLocaleString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: 'UTC',
  }) + ' UTC';
}

function limitLabel(key) {
  return ({
    HOST_READ_BUDGET_EXHAUSTED: 'publisher limit',
    WRAPPER_READ_BUDGET_EXHAUSTED: 'redirect limit',
    DISCOVERY_READ_BUDGET_EXHAUSTED: 'index limit',
    PERMISSION_REQUIRED: 'permission required',
    UNVERIFIED: 'source permission unverified',
    BLOCKED: 'blocked by publisher policy',
  })[key] || '';
}

function formatHarvestSummary(harvest) {
  if (!harvest || typeof harvest !== 'object') return '';
  const parts = [];
  if (Number.isInteger(harvest.reads_attempted) && harvest.reads_attempted > 0) parts.push(`${harvest.reads_attempted} reads`);
  if (Number.isInteger(harvest.failed_reads) && harvest.failed_reads > 0) parts.push(`${harvest.failed_reads} failed`);
  if (Number.isInteger(harvest.unread_candidates) && harvest.unread_candidates > 0) {
    const reasons = harvest.unread_reasons || {};
    const detail = Object.entries(reasons)
      .filter(([k, v]) => Number.isInteger(v) && v > 0 && limitLabel(k))
      .map(([k, v]) => `${v} ${limitLabel(k)}`);
    parts.push(`${harvest.unread_candidates} unread${detail.length ? ' (' + detail.join(', ') + ')' : ''}`);
  }
  return parts.join(' · ');
}

export async function mountSourceStage(host, options = {}) {
  const T = await import('./three.module.min.js');
  const reduced = typeof matchMedia === 'function' ? matchMedia('(prefers-reduced-motion: reduce)') : { matches: false };

  const root = document.createElement('div');
  root.className = 'as-root';
  root.innerHTML = `
    <div class="as-toolbar" role="toolbar" aria-label="Source controls">
      <div class="as-toolbar-group">
        <div class="as-segmented" role="group" aria-label="Display mode">
          <button type="button" data-view="3d" aria-pressed="true">3D</button>
          <button type="button" data-view="list" aria-pressed="false">List</button>
        </div>
        <button type="button" class="as-btn" data-reset>Reset view</button>
      </div>
      <div class="as-toolbar-group" data-filters></div>
      <div class="as-toolbar-group">
        <input type="search" class="as-search" data-search aria-label="Filter by title or domain" placeholder="Filter title or domain">
      </div>
    </div>
    <div class="as-shell">
      <div class="as-viewport">
        <canvas class="as-canvas" tabindex="0" aria-label="3D source layout. Drag to rotate, scroll to zoom, arrow keys to turn, R to reset."></canvas>
        <div class="as-tip" hidden><div class="as-tip-host"></div><div class="as-tip-title"></div></div>
        <div class="as-hint">Drag to rotate · Scroll to zoom · Click a bar</div>
        <div class="as-legend" aria-hidden="true">
          <span class="as-legend-item"><i class="as-dot qualified"></i>Qualified</span>
          <span class="as-legend-item"><i class="as-dot retained"></i>Retained</span>
          <span class="as-legend-item"><i class="as-dot fetched"></i>Read</span>
          <span class="as-legend-item"><i class="as-dot filtered"></i>Filtered</span>
          <span class="as-legend-item"><i class="as-dot failed"></i>Failed / unread</span>
        </div>
      </div>
      <aside class="as-inspector" aria-label="Source details"></aside>
    </div>
    <div class="as-footer">
      <span data-summary>Waiting for fetched articles…</span>
      <span data-harvest-note></span>
    </div>`;

  const q = (sel) => root.querySelector(sel);
  const canvas = q('.as-canvas');
  const viewport = q('.as-viewport');
  const tip = q('.as-tip');
  const inspector = q('.as-inspector');
  const filterHost = q('[data-filters]');
  const searchInput = q('[data-search]');
  const summaryEl = q('[data-summary]');
  const harvestEl = q('[data-harvest-note]');

  let gl = null;
  let renderer = null;
  try {
    gl = canvas.getContext('webgl2', { alpha: true, antialias: true, powerPreference: 'default' });
    if (!gl) throw new Error('WebGL2 unavailable');
    renderer = new T.WebGLRenderer({ canvas, context: gl, alpha: true, antialias: true });
  } catch (err) {
    if (options.onFallback) options.onFallback(err);
    return null;
  }

  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.toneMapping = T.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.12;
  renderer.outputColorSpace = T.SRGBColorSpace;

  const scene = new T.Scene();
  const camera = new T.PerspectiveCamera(38, 16 / 10, 0.2, 120);

  // Studio lighting rig: warm key, cool steel rim, soft hemisphere fill, center accent
  scene.add(new T.HemisphereLight(0xdce6f5, 0x151923, 1.35));
  const keyLight = new T.DirectionalLight(0xfff4e8, 2.3);
  keyLight.position.set(9, 18, 11);
  scene.add(keyLight);
  const rimLight = new T.DirectionalLight(0x9bc0e8, 1.55);
  rimLight.position.set(-14, 10, -12);
  scene.add(rimLight);
  const coreLight = new T.PointLight(0xff715b, 0.8, 16, 1.6);
  coreLight.position.set(0, 2.1, 0);
  scene.add(coreLight);

  // Ground architectural dial
  const floorGroup = new T.Group();
  const plate = new T.Mesh(
    new T.CylinderGeometry(10.5, 10.85, 0.22, 96),
    new T.MeshStandardMaterial({ color: 0x0d121a, roughness: 0.86, metalness: 0.28 }),
  );
  plate.position.y = -0.12;
  floorGroup.add(plate);

  // Machined metallic outer bezel rim
  const bezel = new T.Mesh(
    new T.TorusGeometry(10.52, 0.085, 16, 96),
    new T.MeshStandardMaterial({ color: 0x3b4658, roughness: 0.32, metalness: 0.78 }),
  );
  bezel.rotation.x = Math.PI / 2;
  bezel.position.y = -0.01;
  floorGroup.add(bezel);

  const ringSpecs = [
    [1.75, 0.02, 0x4f5c70, 0.55],
    [INNER_RADIUS, 0.015, 0x3b4658, 0.48],
    [(INNER_RADIUS + OUTER_RADIUS) / 2, 0.012, 0x2c3646, 0.35],
    [OUTER_RADIUS + 0.35, 0.018, 0x3c475a, 0.48],
    [PERIMETER_RADIUS, 0.016, 0x5c4a32, 0.38],
  ];
  for (const [r, w, col, op] of ringSpecs) {
    const ring = new T.Mesh(
      new T.RingGeometry(r - w, r + w, 96),
      new T.MeshBasicMaterial({ color: col, transparent: true, opacity: op, side: T.DoubleSide }),
    );
    ring.rotation.x = -Math.PI / 2;
    ring.position.y = 0.004;
    floorGroup.add(ring);
  }

  // Degree tick marks on outer bezel
  const tickPts = [];
  for (let i = 0; i < 48; i++) {
    const a = (i / 48) * Math.PI * 2;
    const major = i % 4 === 0;
    const r0 = PERIMETER_RADIUS + 0.18;
    const r1 = r0 + (major ? 0.36 : 0.18);
    tickPts.push(new T.Vector3(Math.cos(a) * r0, 0.006, Math.sin(a) * r0));
    tickPts.push(new T.Vector3(Math.cos(a) * r1, 0.006, Math.sin(a) * r1));
  }
  floorGroup.add(
    new T.LineSegments(
      new T.BufferGeometry().setFromPoints(tickPts),
      new T.LineBasicMaterial({ color: 0x3c4657, transparent: true, opacity: 0.6 }),
    ),
  );
  scene.add(floorGroup);

  // Center query plinth
  const coreGroup = new T.Group();
  const baseDisc = new T.Mesh(
    new T.CylinderGeometry(1.32, 1.48, 0.24, 48),
    new T.MeshStandardMaterial({ color: 0x161b25, roughness: 0.52, metalness: 0.62 }),
  );
  baseDisc.position.y = 0.12;
  coreGroup.add(baseDisc);

  const collarMat = new T.MeshStandardMaterial({
    color: 0x7e92aa,
    emissive: 0x1d2633,
    emissiveIntensity: 0.5,
    roughness: 0.28,
    metalness: 0.55,
  });
  const collar = new T.Mesh(new T.TorusGeometry(1.06, 0.055, 16, 64), collarMat);
  collar.rotation.x = Math.PI / 2;
  collar.position.y = 0.34;
  coreGroup.add(collar);

  const pillarMat = new T.MeshPhysicalMaterial({
    color: 0x1e2531,
    emissive: 0x202a38,
    emissiveIntensity: 0.35,
    roughness: 0.24,
    metalness: 0.38,
    clearcoat: 1.0,
    clearcoatRoughness: 0.12,
  });
  const pillar = new T.Mesh(new T.CylinderGeometry(0.42, 0.52, 1.38, 8), pillarMat);
  pillar.position.y = 0.88;
  coreGroup.add(pillar);

  const crownMat = new T.MeshStandardMaterial({
    color: 0x9cb0c7,
    emissive: 0x38495f,
    emissiveIntensity: 0.6,
    roughness: 0.2,
    metalness: 0.7,
  });
  const crown = new T.Mesh(new T.TorusGeometry(0.48, 0.032, 12, 32), crownMat);
  crown.rotation.x = Math.PI / 2;
  crown.position.y = 1.62;
  coreGroup.add(crown);
  scene.add(coreGroup);

  // Dynamic groups rebuilt cleanly on data update
  const lanesGroup = new T.Group();
  const nodesGroup = new T.Group();
  const arcsGroup = new T.Group();
  const outerGroup = new T.Group();
  scene.add(lanesGroup, nodesGroup, arcsGroup, outerGroup);

  const focusRing = new T.Mesh(
    new T.RingGeometry(0.46, 0.58, 32),
    new T.MeshBasicMaterial({ color: 0xff715b, transparent: true, opacity: 0.9, side: T.DoubleSide }),
  );
  focusRing.rotation.x = -Math.PI / 2;
  focusRing.position.y = 0.028;
  focusRing.visible = false;
  scene.add(focusRing);

  // Shared geometries
  const baseBoxGeo = new T.BoxGeometry(0.48, 0.08, 0.66);
  const bodyBoxGeo = new T.BoxGeometry(0.42, 1, 0.58);
  const capBoxGeo = new T.BoxGeometry(0.44, 0.045, 0.6);
  const bodyEdgesGeo = new T.EdgesGeometry(bodyBoxGeo);
  const tickGeo = new T.BoxGeometry(0.14, 0.56, 0.14);
  const padGeo = new T.CircleGeometry(0.46, 24);
  const padMat = new T.MeshBasicMaterial({ color: 0x030508, transparent: true, opacity: 0.55, depthWrite: false });
  const beaconGeo = new T.BoxGeometry(0.16, 0.035, 0.34);

  // State
  let rawItems = [];
  let reportData = null;
  let harvest = null;
  let classified = { rows: [], hasReport: false };
  let layout = { lanes: [], nodes: [], publisherTotals: [] };
  let activeView = '3d';
  let statusFilter = 'all';
  let publisherFilter = '';
  let searchQuery = '';
  let selectedKey = '';
  let hoveredKey = '';
  let disposed = false;
  let inView = true;
  let raf = 0;
  let userMovedCamera = false;
  const arrivalStart = new Map();
  const nodeEntries = new Map(); // key -> { group, bodyMat, capMat, baseMat, edgeMat, arcMat, node, hitMesh, targetH }
  const labelTextures = [];

  // Smooth damped spherical camera
  const defaultCam = { yaw: -0.58, pitch: 0.56, dist: 24.4 };
  const cam = { ...defaultCam };
  const camTarget = { ...defaultCam };
  let lastFrameTime = performance.now();

  function effectiveDefaultDist() {
    return camera.aspect < 1.0 ? 31.5 : camera.aspect < 1.25 ? 27.0 : defaultCam.dist;
  }

  function updateCameraPosition() {
    const clampedPitch = T.MathUtils.clamp(cam.pitch, 0.24, 1.38);
    const cosP = Math.cos(clampedPitch);
    camera.position.set(
      Math.cos(cam.yaw) * cosP * cam.dist,
      Math.sin(clampedPitch) * cam.dist,
      Math.sin(cam.yaw) * cosP * cam.dist,
    );
    camera.lookAt(0, 0.65, 0);
  }

  function paintNow() {
    if (disposed || activeView !== '3d') return;
    updateCameraPosition();
    renderer.render(scene, camera);
  }

  function requestRender() {
    if (disposed || activeView !== '3d' || !inView || document.hidden) return;
    if (!raf) raf = requestAnimationFrame(tick);
  }

  function disposeGroup(group) {
    while (group.children.length) {
      const child = group.children.pop();
      child.traverse?.((obj) => {
        if (obj.geometry && ![baseBoxGeo, bodyBoxGeo, capBoxGeo, bodyEdgesGeo, tickGeo, padGeo, beaconGeo].includes(obj.geometry)) {
          obj.geometry.dispose?.();
        }
        if (obj.material && obj.material !== padMat) {
          const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
          for (const mat of mats) mat.dispose?.();
        }
      });
    }
  }

  function clearLabelTextures() {
    while (labelTextures.length) labelTextures.pop().dispose();
  }

  function matchesFilter(row) {
    if (statusFilter !== 'all' && row.status !== statusFilter) return false;
    if (publisherFilter) {
      const isOther = publisherFilter === 'other';
      const named = new Set(layout.lanes.filter((l) => l.host !== 'other').map((l) => l.host));
      if (isOther ? named.has(row.publisher) : row.publisher !== publisherFilter) return false;
    }
    if (searchQuery) {
      const needle = searchQuery.toLowerCase();
      if (!row.title.toLowerCase().includes(needle) && !row.publisher.toLowerCase().includes(needle)) return false;
    }
    return true;
  }

  function rebuildOuterMarkers() {
    disposeGroup(outerGroup);
    const failed = Math.max(0, Number(harvest?.failed_reads) || 0);
    const unread = Math.max(0, Number(harvest?.unread_candidates) || 0);
    const total = failed + unread;
    if (!total) return;

    const failedShown = Math.min(failed, Math.round((failed / total) * Math.min(total, MAX_PERIMETER_TICKS)) || (failed ? 1 : 0));
    const unreadShown = Math.min(unread, Math.max(0, Math.min(total, MAX_PERIMETER_TICKS) - failedShown));
    const count = failedShown + unreadShown;
    if (!count) return;

    for (let i = 0; i < count; i++) {
      const angle = (i / Math.max(count, 1)) * Math.PI * 2 - Math.PI / 2;
      const isFailed = i < failedShown;
      const mat = new T.MeshStandardMaterial({
        color: isFailed ? 0xf59e0b : 0x8b6e49,
        emissive: isFailed ? 0x5c3804 : 0x2e2212,
        emissiveIntensity: 0.45,
        roughness: 0.45,
        metalness: 0.35,
        transparent: true,
        opacity: isFailed ? 0.85 : 0.56,
      });
      const mesh = new T.Mesh(tickGeo, mat);
      mesh.position.set(Math.cos(angle) * PERIMETER_RADIUS, isFailed ? 0.28 : 0.18, Math.sin(angle) * PERIMETER_RADIUS);
      mesh.scale.y = isFailed ? 1.0 : 0.62;
      mesh.rotation.y = -angle;
      outerGroup.add(mesh);
    }
  }

  function rebuildScene() {
    const now = performance.now();
    disposeGroup(lanesGroup);
    disposeGroup(nodesGroup);
    disposeGroup(arcsGroup);
    clearLabelTextures();
    nodeEntries.clear();

    classified = classifySources(rawItems, reportData);
    layout = computeRadialLayout(classified.rows);

    const qualifiedTotal = classified.rows.filter((r) => r.status === 'qualified').length;
    const retainedTotal = classified.rows.filter((r) => r.status === 'retained').length;
    const filteredTotal = classified.rows.filter((r) => r.status === 'filtered').length;

    // Core accent reflects real qualification state
    if (qualifiedTotal > 0) {
      collarMat.color.setHex(0xff715b);
      collarMat.emissive.setHex(0xb83825);
      collarMat.emissiveIntensity = 0.72;
      crownMat.color.setHex(0xff9c8c);
      crownMat.emissive.setHex(0xc84531);
      coreLight.color.setHex(0xff715b);
      coreLight.intensity = 1.65;
    } else if (retainedTotal > 0) {
      collarMat.color.setHex(0x34d399);
      collarMat.emissive.setHex(0x166549);
      collarMat.emissiveIntensity = 0.58;
      crownMat.color.setHex(0x7be8bf);
      crownMat.emissive.setHex(0x1a7f5b);
      coreLight.color.setHex(0x34d399);
      coreLight.intensity = 1.25;
    } else {
      collarMat.color.setHex(0x7e92aa);
      collarMat.emissive.setHex(0x1f2a38);
      collarMat.emissiveIntensity = 0.45;
      crownMat.color.setHex(0xa8b9ce);
      crownMat.emissive.setHex(0x324154);
      coreLight.color.setHex(0x88a2c4);
      coreLight.intensity = 0.85;
    }

    // Radial publisher lanes + crisp ground labels
    const trackGeoLen = OUTER_RADIUS - INNER_RADIUS + 0.55;
    for (const lane of layout.lanes) {
      const midR = (INNER_RADIUS + OUTER_RADIUS) / 2;
      const trackMat = new T.MeshBasicMaterial({
        color: lane.qualifiedCount > 0 ? 0xff715b : 0x526176,
        transparent: true,
        opacity: lane.qualifiedCount > 0 ? 0.24 : 0.14,
      });
      const track = new T.Mesh(new T.BoxGeometry(trackGeoLen, 0.014, 0.065), trackMat);
      track.position.set(Math.cos(lane.angle) * midR, 0.008, Math.sin(lane.angle) * midR);
      track.rotation.y = -lane.angle;
      lanesGroup.add(track);

      // Crisp upright publisher label floating cleanly at the end of each lane
      if (layout.lanes.length <= 16) {
        const displayHost = lane.host === 'other' ? `other (${lane.count})` : `${lane.host.slice(0, 22)} (${lane.count})`;
        const tex = makeLabelTexture(T, displayHost, lane.qualifiedCount > 0);
        labelTextures.push(tex);
        const sprite = new T.Sprite(new T.SpriteMaterial({ map: tex, transparent: true, depthWrite: false }));
        const labelR = OUTER_RADIUS + 1.05;
        sprite.position.set(Math.cos(lane.angle) * labelR, 0.34, Math.sin(lane.angle) * labelR);
        sprite.scale.set(3.2, 0.6, 1);
        lanesGroup.add(sprite);
      }
    }

    // Article monoliths + signal arcs
    for (const node of layout.nodes) {
      const { row, x, z, angle, height } = node;
      const meta = STATUS_META[row.status] || STATUS_META.fetched;
      if (!arrivalStart.has(row.key)) arrivalStart.set(row.key, reduced.matches ? now - 1000 : now);

      const group = new T.Group();
      group.position.set(x, 0, z);
      group.rotation.y = -angle + Math.PI / 2;

      const pad = new T.Mesh(padGeo, padMat);
      pad.rotation.x = -Math.PI / 2;
      pad.position.y = 0.014;
      group.add(pad);

      const baseMat = new T.MeshStandardMaterial({
        color: meta.base,
        roughness: 0.6,
        metalness: 0.55,
        transparent: true,
        opacity: 0.96,
      });
      const baseMesh = new T.Mesh(baseBoxGeo, baseMat);
      baseMesh.position.y = 0.04;
      group.add(baseMesh);

      const bodyMat = new T.MeshPhysicalMaterial({
        color: meta.color,
        emissive: meta.color,
        emissiveIntensity: row.status === 'qualified' ? 0.28 : row.status === 'retained' ? 0.14 : 0.04,
        roughness: row.status === 'filtered' ? 0.72 : 0.2,
        metalness: row.status === 'filtered' ? 0.15 : 0.34,
        clearcoat: row.status === 'filtered' ? 0.1 : 0.95,
        clearcoatRoughness: 0.14,
        transparent: true,
        opacity: row.status === 'filtered' ? 0.56 : 0.9,
      });
      const bodyMesh = new T.Mesh(bodyBoxGeo, bodyMat);
      bodyMesh.scale.y = height;
      bodyMesh.position.y = 0.08 + height / 2;
      bodyMesh.userData.sourceKey = row.key;
      group.add(bodyMesh);

      const capMat = new T.MeshStandardMaterial({
        color: meta.cap,
        emissive: meta.color,
        emissiveIntensity: row.status === 'qualified' ? 0.48 : row.status === 'retained' ? 0.2 : 0.06,
        roughness: 0.24,
        metalness: 0.4,
        transparent: true,
        opacity: row.status === 'filtered' ? 0.5 : 0.98,
      });
      const capMesh = new T.Mesh(capBoxGeo, capMat);
      capMesh.position.y = 0.08 + height + 0.022;
      capMesh.userData.sourceKey = row.key;
      group.add(capMesh);

      let beaconMesh = null;
      if (row.status === 'qualified') {
        const bMat = new T.MeshBasicMaterial({ color: 0xffe4df });
        beaconMesh = new T.Mesh(beaconGeo, bMat);
        beaconMesh.position.y = 0.08 + height + 0.056;
        group.add(beaconMesh);
      }

      const edgeMat = new T.LineBasicMaterial({
        color: meta.edge,
        transparent: true,
        opacity: row.status === 'qualified' ? 0.85 : row.status === 'filtered' ? 0.22 : 0.42,
      });
      const edgeLines = new T.LineSegments(bodyEdgesGeo, edgeMat);
      edgeLines.scale.y = height;
      edgeLines.position.y = 0.08 + height / 2;
      group.add(edgeLines);

      nodesGroup.add(group);

      // Curved arc from slab crown into center query plinth
      const startPt = new T.Vector3(x, 0.1 + height, z);
      const midR = node.radius * 0.48;
      const apexY = Math.max(height + 0.95, 1.55 + node.radius * 0.16);
      const ctrlPt = new T.Vector3(Math.cos(angle) * midR, apexY, Math.sin(angle) * midR);
      const endPt = new T.Vector3(Math.cos(angle) * 0.65, 1.38, Math.sin(angle) * 0.65);
      const curve = new T.CatmullRomCurve3([startPt, ctrlPt, endPt]);
      const arcRadius = row.status === 'qualified' ? 0.024 : row.status === 'retained' ? 0.014 : 0.008;
      const arcGeo = new T.TubeGeometry(curve, 24, arcRadius, 6, false);
      const arcMat = new T.MeshBasicMaterial({
        color: row.status === 'qualified' ? 0xff715b : row.status === 'retained' ? 0x34d399 : 0x7e92aa,
        transparent: true,
        opacity: meta.arcAlpha,
      });
      const arcMesh = new T.Mesh(arcGeo, arcMat);
      arcsGroup.add(arcMesh);

      nodeEntries.set(row.key, {
        group,
        baseMesh,
        baseMat,
        bodyMesh,
        bodyMat,
        capMesh,
        capMat,
        beaconMesh,
        edgeLines,
        edgeMat,
        arcMesh,
        arcMat,
        node,
        targetH: height,
        baseArcAlpha: meta.arcAlpha,
      });
    }

    rebuildOuterMarkers();
    renderFilters({ qualifiedTotal, retainedTotal, filteredTotal });
    applyVisualHighlights();
    renderInspector();
    renderFooter({ qualifiedTotal, retainedTotal, filteredTotal });
    paintNow();
    requestRender();
  }

  function renderFilters({ qualifiedTotal, retainedTotal, filteredTotal }) {
    const prevFocus = filterHost.contains(document.activeElement) ? document.activeElement?.dataset?.status : null;
    filterHost.replaceChildren();
    const defs = [['all', `All (${classified.rows.length})`]];
    if (classified.hasReport) {
      if (qualifiedTotal > 0) defs.push(['qualified', `Qualified (${qualifiedTotal})`]);
      if (retainedTotal > 0) defs.push(['retained', `Retained (${retainedTotal})`]);
      if (filteredTotal > 0) defs.push(['filtered', `Filtered (${filteredTotal})`]);
    }
    for (const [value, label] of defs) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'as-chip';
      btn.dataset.status = value;
      btn.setAttribute('aria-pressed', String(statusFilter === value));
      btn.textContent = label;
      btn.onclick = () => {
        statusFilter = value;
        applyVisualHighlights();
        renderFilters({ qualifiedTotal, retainedTotal, filteredTotal });
        renderInspector();
        requestRender();
      };
      filterHost.appendChild(btn);
      if (prevFocus === value) btn.focus();
    }
    if (publisherFilter) {
      const clearPub = document.createElement('button');
      clearPub.type = 'button';
      clearPub.className = 'as-chip';
      clearPub.setAttribute('aria-pressed', 'true');
      clearPub.textContent = `${publisherFilter} ×`;
      clearPub.onclick = () => {
        publisherFilter = '';
        applyVisualHighlights();
        renderFilters({ qualifiedTotal, retainedTotal, filteredTotal });
        renderInspector();
        requestRender();
      };
      filterHost.appendChild(clearPub);
    }
  }

  function renderFooter({ qualifiedTotal, retainedTotal, filteredTotal }) {
    const pubCount = layout.publisherTotals.length;
    const summaryParts = [`${classified.rows.length} fetched across ${pubCount} publisher${pubCount === 1 ? '' : 's'}`];
    if (classified.hasReport) {
      summaryParts.push(`${qualifiedTotal} qualified`);
      if (retainedTotal) summaryParts.push(`${retainedTotal} retained`);
      if (filteredTotal) summaryParts.push(`${filteredTotal} filtered out`);
    }
    summaryEl.textContent = summaryParts.join(' · ');
    harvestEl.textContent = formatHarvestSummary(harvest);
  }

  function syncListFilter() {
    const ol = host.querySelector(':scope > ol');
    if (!ol) return;
    const allowed = new Set(classified.rows.filter(matchesFilter).map((r) => r.key));
    for (const li of ol.children) {
      const a = li.querySelector('a');
      const key = a ? normalizeSourceUrl(a.href) : '';
      li.hidden = Boolean(key && !allowed.has(key));
    }
  }

  function applyVisualHighlights() {
    syncListFilter();
    let selectedEntry = null;
    for (const [key, entry] of nodeEntries.entries()) {
      const row = entry.node.row;
      const match = matchesFilter(row);
      const isSelected = key === selectedKey;
      const isHovered = key === hoveredKey;
      const meta = STATUS_META[row.status] || STATUS_META.fetched;

      const dim = !match && !isSelected;
      entry.bodyMat.opacity = dim ? 0.14 : row.status === 'filtered' ? 0.56 : 0.92;
      entry.capMat.opacity = dim ? 0.14 : row.status === 'filtered' ? 0.5 : 0.98;
      entry.baseMat.opacity = dim ? 0.22 : 0.96;
      entry.edgeMat.color.setHex(isSelected || isHovered ? 0xf8fafc : meta.edge);
      entry.edgeMat.opacity = isSelected || isHovered ? 1.0 : dim ? 0.08 : row.status === 'qualified' ? 0.85 : 0.4;
      entry.bodyMat.emissiveIntensity = isSelected || isHovered ? 0.52 : dim ? 0.0 : row.status === 'qualified' ? 0.28 : 0.08;
      entry.arcMat.opacity = isSelected || isHovered ? 0.96 : dim ? 0.02 : entry.baseArcAlpha;
      if (isSelected) selectedEntry = entry;
    }

    if (selectedEntry) {
      focusRing.visible = true;
      focusRing.position.set(selectedEntry.node.x, 0.028, selectedEntry.node.z);
    } else {
      focusRing.visible = false;
    }
  }

  function renderInspector() {
    inspector.replaceChildren();
    const visibleRows = classified.rows.filter(matchesFilter);
    const active = selectedKey ? classified.rows.find((r) => r.key === selectedKey) : null;

    if (!active) {
      const head = document.createElement('div');
      head.className = 'as-inspector-head';
      const title = document.createElement('strong');
      title.style.fontSize = '0.84rem';
      title.textContent = publisherFilter ? `Publisher: ${publisherFilter}` : 'Publishers';
      const count = document.createElement('span');
      count.className = 'as-order';
      count.textContent = `${visibleRows.length} shown`;
      head.append(title, count);

      const hint = document.createElement('p');
      hint.style.cssText = 'margin:0;font-size:0.78rem;line-height:1.45;color:var(--as-muted);';
      hint.textContent = classified.rows.length
        ? 'Click any bar to inspect the source, or select a publisher to isolate its lane.'
        : 'Articles appear here as the backend finishes reading each public page.';

      const list = document.createElement('div');
      list.className = 'as-pub-list';
      const maxCount = layout.publisherTotals[0]?.[1] || 1;
      for (const [host, countNum] of layout.publisherTotals.slice(0, 12)) {
        const hasQualified = classified.rows.some((r) => r.publisher === host && r.status === 'qualified');
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'as-pub-row';
        btn.setAttribute('aria-pressed', String(publisherFilter === host));
        const hSpan = document.createElement('span');
        hSpan.className = 'as-pub-host';
        hSpan.textContent = host;
        const cSpan = document.createElement('span');
        cSpan.className = 'as-pub-count';
        cSpan.textContent = String(countNum);
        const bar = document.createElement('span');
        bar.className = 'as-pub-bar';
        const fill = document.createElement('i');
        fill.style.width = `${Math.max(6, (countNum / maxCount) * 100)}%`;
        if (hasQualified) fill.className = 'has-qualified';
        bar.appendChild(fill);
        btn.append(hSpan, cSpan, bar);
        btn.onclick = () => {
          publisherFilter = publisherFilter === host ? '' : host;
          applyVisualHighlights();
          const qualifiedTotal = classified.rows.filter((r) => r.status === 'qualified').length;
          const retainedTotal = classified.rows.filter((r) => r.status === 'retained').length;
          const filteredTotal = classified.rows.filter((r) => r.status === 'filtered').length;
          renderFilters({ qualifiedTotal, retainedTotal, filteredTotal });
          renderInspector();
          requestRender();
        };
        list.appendChild(btn);
      }

      inspector.append(head, hint, list);
      return;
    }

    const head = document.createElement('div');
    head.className = 'as-inspector-head';
    const pill = document.createElement('span');
    pill.className = `as-status-pill ${active.status}`;
    pill.textContent =
      active.status === 'qualified' && active.citations > 1
        ? `Qualified · cited ${active.citations}×`
        : (STATUS_META[active.status]?.label || 'Read');
    const ord = document.createElement('span');
    ord.className = 'as-order';
    ord.textContent = `#${active.order} of ${classified.rows.length}`;
    head.append(pill, ord);

    const h = document.createElement('h4');
    h.className = 'as-insp-title';
    h.textContent = active.title;

    const dl = document.createElement('dl');
    dl.className = 'as-insp-meta';
    const addMeta = (label, value) => {
      const dt = document.createElement('dt');
      dt.textContent = label;
      const dd = document.createElement('dd');
      dd.textContent = value;
      dl.append(dt, dd);
    };
    addMeta('Publisher', active.publisher);
    if (active.publishedAt) addMeta('Published', formatDate(active.publishedAt));
    if (active.groupId) addMeta('Group', active.groupId);

    inspector.append(head, h, dl);
    if (active.excerpt) {
      const excerpt = document.createElement('p');
      excerpt.className = 'as-insp-excerpt';
      excerpt.textContent = active.excerpt;
      inspector.appendChild(excerpt);
    }

    const actions = document.createElement('div');
    actions.className = 'as-insp-actions';
    const link = document.createElement('a');
    link.className = 'as-open-link';
    link.href = active.url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = 'Open source ↗';

    const nav = document.createElement('div');
    nav.className = 'as-nav-btns';
    const navList = visibleRows.length ? visibleRows : classified.rows;
    const idx = navList.findIndex((r) => r.key === active.key);
    const stepSelect = (delta) => {
      if (!navList.length) return;
      const next = navList[(Math.max(0, idx) + delta + navList.length) % navList.length];
      selectedKey = next.key;
      applyVisualHighlights();
      renderInspector();
      requestRender();
    };
    const prevBtn = document.createElement('button');
    prevBtn.type = 'button';
    prevBtn.className = 'as-btn';
    prevBtn.setAttribute('aria-label', 'Previous source');
    prevBtn.textContent = '←';
    prevBtn.onclick = () => stepSelect(-1);
    const nextBtn = document.createElement('button');
    nextBtn.type = 'button';
    nextBtn.className = 'as-btn';
    nextBtn.setAttribute('aria-label', 'Next source');
    nextBtn.textContent = '→';
    nextBtn.onclick = () => stepSelect(1);
    const clearBtn = document.createElement('button');
    clearBtn.type = 'button';
    clearBtn.className = 'as-btn';
    clearBtn.setAttribute('aria-label', 'Back to publishers');
    clearBtn.textContent = 'All';
    clearBtn.onclick = () => {
      selectedKey = '';
      applyVisualHighlights();
      renderInspector();
      requestRender();
    };
    nav.append(prevBtn, nextBtn, clearBtn);
    actions.append(link, nav);
    inspector.appendChild(actions);
  }

  function resize() {
    if (disposed) return;
    const rect = viewport.getBoundingClientRect();
    const w = Math.max(240, Math.round(rect.width));
    const h = Math.max(300, Math.round(rect.height));
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    if (!userMovedCamera) {
      const nextDist = effectiveDefaultDist();
      cam.dist = nextDist;
      camTarget.dist = nextDist;
    }
    renderer.setSize(w, h, false);
    paintNow();
    requestRender();
  }

  // Pointer raycasting & smooth damped orbit
  const raycaster = new T.Raycaster();
  const pointer = new T.Vector2();
  let drag = null;

  function pickAt(clientX, clientY) {
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    pointer.x = ((clientX - rect.left) / rect.width) * 2 - 1;
    pointer.y = -((clientY - rect.top) / rect.height) * 2 + 1;
    raycaster.setFromCamera(pointer, camera);
    const targets = [];
    for (const entry of nodeEntries.values()) {
      if (matchesFilter(entry.node.row) || entry.node.row.key === selectedKey) {
        targets.push(entry.bodyMesh, entry.capMesh);
      }
    }
    const hits = raycaster.intersectObjects(targets, false);
    if (!hits.length) return null;
    const key = hits[0].object.userData.sourceKey;
    return { key, x: clientX - rect.left, y: clientY - rect.top };
  }

  function onPointerDown(e) {
    if (e.button !== 0 && e.pointerType === 'mouse') return;
    drag = { id: e.pointerId, x: e.clientX, y: e.clientY, yaw: camTarget.yaw, pitch: camTarget.pitch, moved: false };
    canvas.setPointerCapture?.(e.pointerId);
    canvas.classList.add('is-dragging');
  }

  function onPointerMove(e) {
    if (drag && drag.id === e.pointerId) {
      const dx = e.clientX - drag.x;
      const dy = e.clientY - drag.y;
      if (Math.hypot(dx, dy) > 4) {
        drag.moved = true;
        userMovedCamera = true;
      }
      camTarget.yaw = drag.yaw + dx * 0.0072;
      camTarget.pitch = T.MathUtils.clamp(drag.pitch + dy * 0.0056, 0.24, 1.38);
      tip.hidden = true;
      requestRender();
      return;
    }
    if (e.pointerType !== 'mouse') return;
    const hit = pickAt(e.clientX, e.clientY);
    const nextHover = hit?.key || '';
    if (nextHover !== hoveredKey) {
      hoveredKey = nextHover;
      canvas.classList.toggle('is-hovering', Boolean(hoveredKey));
      applyVisualHighlights();
      requestRender();
    }
    if (hit) {
      const row = classified.rows.find((r) => r.key === hit.key);
      if (row) {
        tip.hidden = false;
        const rect = viewport.getBoundingClientRect();
        tip.style.left = `${Math.max(96, Math.min(rect.width - 96, hit.x))}px`;
        tip.style.top = `${Math.max(60, hit.y)}px`;
        tip.querySelector('.as-tip-host').textContent = `${row.publisher} · ${STATUS_META[row.status]?.label || 'Read'}`;
        tip.querySelector('.as-tip-title').textContent = row.title;
      }
    } else {
      tip.hidden = true;
    }
  }

  function onPointerUp(e) {
    if (!drag || drag.id !== e.pointerId) return;
    const wasClick = !drag.moved;
    drag = null;
    canvas.classList.remove('is-dragging');
    if (wasClick) {
      const hit = pickAt(e.clientX, e.clientY);
      selectedKey = hit?.key || '';
      applyVisualHighlights();
      renderInspector();
      requestRender();
    }
  }

  function onPointerLeave() {
    tip.hidden = true;
    if (hoveredKey) {
      hoveredKey = '';
      canvas.classList.remove('is-hovering');
      applyVisualHighlights();
      requestRender();
    }
  }

  function onWheel(e) {
    e.preventDefault();
    userMovedCamera = true;
    camTarget.dist = T.MathUtils.clamp(camTarget.dist + e.deltaY * 0.012, 10.5, 31);
    requestRender();
  }

  function onKeyDown(e) {
    if (e.key === 'ArrowLeft') { userMovedCamera = true; camTarget.yaw -= 0.16; e.preventDefault(); requestRender(); }
    else if (e.key === 'ArrowRight') { userMovedCamera = true; camTarget.yaw += 0.16; e.preventDefault(); requestRender(); }
    else if (e.key === 'ArrowUp') { userMovedCamera = true; camTarget.pitch = T.MathUtils.clamp(camTarget.pitch + 0.1, 0.24, 1.38); e.preventDefault(); requestRender(); }
    else if (e.key === 'ArrowDown') { userMovedCamera = true; camTarget.pitch = T.MathUtils.clamp(camTarget.pitch - 0.1, 0.24, 1.38); e.preventDefault(); requestRender(); }
    else if (e.key === 'r' || e.key === 'R') { resetView(); }
  }

  function resetView() {
    camTarget.yaw = defaultCam.yaw;
    camTarget.pitch = defaultCam.pitch;
    camTarget.dist = effectiveDefaultDist();
    userMovedCamera = false;
    requestRender();
  }

  function tick(now) {
    raf = 0;
    if (disposed || activeView !== '3d' || !inView || document.hidden) return;
    const dt = Math.min(0.05, Math.max(0.001, (now - lastFrameTime) / 1000));
    lastFrameTime = now;

    let animating = false;

    // Gentle idle drift only before the user touches the camera and when allowed
    if (!userMovedCamera && !drag && !reduced.matches) {
      camTarget.yaw += dt * 0.045;
      animating = true;
    }

    const damp = 1 - Math.exp(-dt * 9.5);
    cam.yaw += (camTarget.yaw - cam.yaw) * damp;
    cam.pitch += (camTarget.pitch - cam.pitch) * damp;
    cam.dist += (camTarget.dist - cam.dist) * damp;
    if (
      Math.abs(camTarget.yaw - cam.yaw) > 0.001 ||
      Math.abs(camTarget.pitch - cam.pitch) > 0.001 ||
      Math.abs(camTarget.dist - cam.dist) > 0.005
    ) {
      animating = true;
    }

    // Arrival ease-out for newly materialized slabs (expoOut, 420ms)
    for (const [key, entry] of nodeEntries.entries()) {
      const t0 = arrivalStart.get(key) ?? now - 1000;
      const p = Math.min(1, Math.max(0, (now - t0) / 420));
      const eased = p >= 1 ? 1 : 1 - Math.pow(2, -10 * p);
      if (p < 1) animating = true;
      const h = Math.max(0.04, entry.targetH * eased);
      entry.bodyMesh.scale.y = h;
      entry.bodyMesh.position.y = 0.08 + h / 2;
      entry.edgeLines.scale.y = h;
      entry.edgeLines.position.y = 0.08 + h / 2;
      entry.capMesh.position.y = 0.08 + h + 0.022;
      if (entry.beaconMesh) entry.beaconMesh.position.y = 0.08 + h + 0.056;
      entry.arcMesh.scale.y = Math.max(0.02, eased);
    }

    updateCameraPosition();
    renderer.render(scene, camera);

    if (animating) raf = requestAnimationFrame(tick);
  }

  // Controls
  q('[data-reset]').onclick = resetView;
  root.querySelectorAll('[data-view]').forEach((btn) => {
    btn.onclick = () => {
      activeView = btn.dataset.view;
      root.querySelectorAll('[data-view]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.view === activeView)));
      host.classList.toggle('mode-3d', activeView === '3d');
      host.classList.toggle('mode-list', activeView === 'list');
      if (activeView === '3d') resize();
    };
  });
  searchInput.oninput = () => {
    searchQuery = searchInput.value.trim();
    applyVisualHighlights();
    renderInspector();
    requestRender();
  };

  canvas.addEventListener('pointerdown', onPointerDown);
  window.addEventListener('pointermove', onPointerMove);
  window.addEventListener('pointerup', onPointerUp);
  canvas.addEventListener('pointerleave', onPointerLeave);
  canvas.addEventListener('wheel', onWheel, { passive: false });
  canvas.addEventListener('keydown', onKeyDown);
  canvas.addEventListener('webglcontextlost', (e) => {
    e.preventDefault();
    activeView = 'list';
    host.classList.remove('mode-3d');
    host.classList.add('mode-list');
    root.querySelectorAll('[data-view="3d"]').forEach((b) => { b.disabled = true; b.setAttribute('aria-pressed', 'false'); });
    root.querySelectorAll('[data-view="list"]').forEach((b) => b.setAttribute('aria-pressed', 'true'));
    if (options.onFallback) options.onFallback(new Error('WebGL context lost'));
  });

  const ro = typeof ResizeObserver === 'function' ? new ResizeObserver(resize) : null;
  ro?.observe(viewport);
  const io = typeof IntersectionObserver === 'function'
    ? new IntersectionObserver((entries) => {
        const last = entries[entries.length - 1];
        if (!last) return;
        const r = root.getBoundingClientRect();
        inView = r.width === 0 || r.height === 0 ? true : last.isIntersecting;
        if (inView) requestRender();
      }, { threshold: 0.01 })
    : null;
  io?.observe(root);
  const onVis = () => { if (!document.hidden) requestRender(); };
  document.addEventListener('visibilitychange', onVis);

  // Mount before <ol> in browsers so the toolbar stays pinned above List mode too.
  // (Node contract tests never load source-stage.js, leaving children[0..2] intact.)
  const existingOl = host.querySelector(':scope > ol');
  if (existingOl) host.insertBefore(root, existingOl);
  else host.appendChild(root);
  host.classList.add('aegis-sources', 'mode-3d');
  resize();

  function setData(nextItems, nextHarvest, nextReport) {
    if (disposed) return;
    if (Array.isArray(nextItems)) rawItems = nextItems;
    if (nextHarvest !== undefined) harvest = nextHarvest;
    if (nextReport !== undefined) reportData = nextReport;
    rebuildScene();
  }

  function dispose() {
    if (disposed) return;
    disposed = true;
    if (raf) cancelAnimationFrame(raf);
    ro?.disconnect();
    io?.disconnect();
    document.removeEventListener('visibilitychange', onVis);
    canvas.removeEventListener('pointerdown', onPointerDown);
    window.removeEventListener('pointermove', onPointerMove);
    window.removeEventListener('pointerup', onPointerUp);
    canvas.removeEventListener('pointerleave', onPointerLeave);
    canvas.removeEventListener('wheel', onWheel);
    canvas.removeEventListener('keydown', onKeyDown);
    disposeGroup(lanesGroup);
    disposeGroup(nodesGroup);
    disposeGroup(arcsGroup);
    disposeGroup(outerGroup);
    clearLabelTextures();
    baseBoxGeo.dispose();
    bodyBoxGeo.dispose();
    capBoxGeo.dispose();
    bodyEdgesGeo.dispose();
    tickGeo.dispose();
    padGeo.dispose();
    padMat.dispose();
    beaconGeo.dispose();
    renderer.dispose();
    host.classList.remove('mode-3d');
    root.remove();
  }

  if (options.items || options.harvest || options.report) {
    setData(options.items || [], options.harvest || null, options.report || null);
  } else {
    renderInspector();
    requestRender();
  }

  return { setData, resize, resetView, dispose };
}
