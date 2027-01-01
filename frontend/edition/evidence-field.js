// Full-page persistent Three.js r180 WebGL2 architectural backdrop.
// One living 3D world per specialist page: scroll position, live SSE events,
// hovered/focused articles, publisher filters, and Investigation reader tabs
// all pilot the exact same camera and source geometry. No demo box or chrome.

const STATUS_META = {
  qualified: { label: 'Qualified', color: 0xff715b, base: 0x3b1f1b, cap: 0xff9280, edge: 0xffb9ad, arcAlpha: 0.84 },
  retained: { label: 'Retained', color: 0x34d399, base: 0x153129, cap: 0x5de0b1, edge: 0x8be9c6, arcAlpha: 0.42 },
  fetched: { label: 'Read', color: 0x889cb4, base: 0x1d2532, cap: 0xaec2d8, edge: 0xa1b4ca, arcAlpha: 0.22 },
  filtered: { label: 'Filtered out', color: 0x2c3544, base: 0x151a22, cap: 0x3c485b, edge: 0x475468, arcAlpha: 0.06 },
};

const MAX_NAMED_LANES = 14;
const INNER_RADIUS = 2.7;
const OUTER_RADIUS = 8.1;
const PERIMETER_RADIUS = 9.4;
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
      const frac = n <= 1 ? 0.28 : j / Math.max(n - 1, 1);
      const radius = INNER_RADIUS + frac * (OUTER_RADIUS - INNER_RADIUS);
      const lateralJitter = n > 6 ? ((j % 2 === 0 ? -1 : 1) * 0.34) : 0;
      const cos = Math.cos(meta.angle);
      const sin = Math.sin(meta.angle);
      const x = cos * radius - sin * lateralJitter;
      const z = sin * radius + cos * lateralJitter;
      const height =
        row.status === 'qualified'
          ? 1.55 + Math.min(0.7, Math.max(0, row.citations - 1) * 0.2)
          : row.status === 'retained'
            ? 0.98
            : row.status === 'filtered'
              ? 0.26
              : 0.72;
      nodes.push({ row, x, z, radius, angle: meta.angle, height, lane: meta.host });
    }
  }

  return { lanes: laneMeta, nodes, publisherTotals: sortedHosts };
}

// Pure camera choreography driven strictly by real page state:
// idle hero -> live harvest tracking -> scroll waypoints -> hovered/selected node -> reader tabs.
export function computeCameraPose({
  phase = 'idle',
  scrollFrac = 0,
  readerTab = '',
  focusedNode = null,
  laneAngle = null,
  wide = true,
  drift = 0,
} = {}) {
  const s = Math.max(0, Math.min(1, Number.isFinite(scrollFrac) ? scrollFrac : 0));
  const offsetLeft = wide ? -4.2 : 0; // keep full architecture framed on the open right half on desktop

  if (focusedNode) {
    return {
      yaw: focusedNode.angle + 0.52,
      pitch: 0.44,
      dist: wide ? 19.2 : 23.0,
      targetX: focusedNode.x * 0.42 + (wide ? -2.8 : 0),
      targetY: Math.max(0.5, focusedNode.height * 0.42),
      targetZ: focusedNode.z * 0.42,
    };
  }

  if (readerTab === 'Trace') {
    return { yaw: -Math.PI / 2 + drift * 0.2, pitch: 1.24, dist: wide ? 24.5 : 29.0, targetX: wide ? -1.4 : 0, targetY: 0, targetZ: 0 };
  }
  if (readerTab === 'Method') {
    return { yaw: 0.85 + drift * 0.25, pitch: 0.58, dist: wide ? 29.0 : 34.0, targetX: wide ? -1.8 : 0, targetY: 0.2, targetZ: 0 };
  }
  if (readerTab === 'Sources') {
    return { yaw: 0.22 + drift * 0.2, pitch: 0.38, dist: wide ? 21.5 : 26.5, targetX: wide ? -2.4 : 0, targetY: 0.72, targetZ: 0 };
  }
  if (readerTab === 'Brief') {
    return { yaw: -0.52 + drift * 0.2, pitch: 0.46, dist: wide ? 23.0 : 28.0, targetX: wide ? -2.8 : 0, targetY: 0.65, targetZ: 0 };
  }

  if (laneAngle !== null && Number.isFinite(laneAngle)) {
    return {
      yaw: laneAngle + 0.5,
      pitch: 0.48,
      dist: wide ? 22.0 : 26.5,
      targetX: offsetLeft * 0.78 + Math.cos(laneAngle) * 1.6,
      targetY: 0.55,
      targetZ: Math.sin(laneAngle) * 1.6,
    };
  }

  if (phase === 'idle') {
    return {
      yaw: -0.62 + drift + s * 0.7,
      pitch: 0.5 + s * 0.22,
      dist: (wide ? 23.2 : 28.0) + s * 4.5,
      targetX: offsetLeft * (0.85 - s * 0.35),
      targetY: 0.5,
      targetZ: 0,
    };
  }

  if (phase === 'accepted' || phase === 'analysis' || phase === 'request') {
    return {
      yaw: -0.54 + drift * 0.6 + s * 0.5,
      pitch: 0.44 + s * 0.2,
      dist: wide ? 21.0 : 26.0,
      targetX: offsetLeft * 0.9,
      targetY: 0.65,
      targetZ: 0,
    };
  }

  if (phase === 'harvesting') {
    return {
      yaw: -0.6 + drift * 0.5 + s * 1.15,
      pitch: 0.52 - Math.sin(s * Math.PI) * 0.14 + s * 0.18,
      dist: (wide ? 23.5 : 28.5) + s * 4.2,
      targetX: offsetLeft * (0.95 - s * 0.35),
      targetY: 0.65,
      targetZ: 0,
    };
  }

  // Completed report: scroll glides through 4 viewpoints:
  // top hero -> active harvest -> low qualified coral skyline -> outer failed/unread ring
  if (s < 0.33) {
    const t = s / 0.33;
    return {
      yaw: -0.58 + t * 0.45 + drift * 0.25,
      pitch: 0.5 - t * 0.12,
      dist: (wide ? 24.5 : 29.0) - t * 2.5,
      targetX: offsetLeft * (0.95 - t * 0.15),
      targetY: 0.65 + t * 0.15,
      targetZ: 0,
    };
  }
  if (s < 0.68) {
    const t = (s - 0.33) / 0.35;
    return {
      yaw: -0.13 + t * 0.85,
      pitch: 0.38 + t * 0.12,
      dist: (wide ? 22.0 : 26.5) + t * 2.5,
      targetX: offsetLeft * (0.8 - t * 0.3),
      targetY: 0.8 - t * 0.22,
      targetZ: 0,
    };
  }
  const t = (s - 0.68) / 0.32;
  return {
    yaw: 0.72 + t * 0.62,
    pitch: 0.5 + t * 0.26,
    dist: (wide ? 24.5 : 29.0) + t * 5.0,
    targetX: offsetLeft * 0.5 * (1 - t),
    targetY: 0.58 - t * 0.36,
    targetZ: 0,
  };
}

function makeLabelTexture(T, text, accent) {
  const canvas = document.createElement('canvas');
  canvas.width = 512;
  canvas.height = 96;
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.font = '600 32px "IBM Plex Sans", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillStyle = accent ? '#ffc5ba' : '#c6d2e2';
  ctx.fillText(text, canvas.width / 2, canvas.height / 2, canvas.width - 20);
  const tex = new T.CanvasTexture(canvas);
  tex.colorSpace = T.SRGBColorSpace;
  tex.anisotropy = 4;
  return tex;
}

let singleton = null;

export async function ensureEvidenceField() {
  if (singleton) return singleton;
  if (typeof window === 'undefined' || typeof document === 'undefined' || !document.body) return null;

  const [T, { ribbons, fieldInput }] = await Promise.all([
    import('./three.module.min.js'), import('./field-orbit.js'),
  ]);
  if (singleton) return singleton;
  const reduced = typeof matchMedia === 'function' ? matchMedia('(prefers-reduced-motion: reduce)') : { matches: false };

  const layer = document.createElement('div');
  layer.className = 'aegis-field-layer';
  layer.setAttribute('aria-hidden', 'true');
  const canvas = document.createElement('canvas');
  canvas.className = 'aegis-field-canvas';
  layer.appendChild(canvas);

  let gl = null;
  let renderer = null;
  try {
    gl = canvas.getContext('webgl2', { alpha: true, antialias: true, powerPreference: 'default' });
    if (!gl) return null;
    renderer = new T.WebGLRenderer({ canvas, context: gl, alpha: true, antialias: true });
  } catch {
    return null;
  }

  document.body.prepend(layer);
  document.documentElement.classList.add('has-aegis-field');

  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.toneMapping = T.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.15;
  renderer.outputColorSpace = T.SRGBColorSpace;

  const scene = new T.Scene();
  const camera = new T.PerspectiveCamera(39, window.innerWidth / Math.max(window.innerHeight, 1), 0.2, 140);

  // Studio lighting matching obsidian + warm coral editorial system
  scene.add(new T.HemisphereLight(0xdce6f5, 0x11151d, 1.3));
  const keyLight = new T.DirectionalLight(0xfff4e8, 2.35);
  keyLight.position.set(10, 20, 12);
  scene.add(keyLight);
  const rimLight = new T.DirectionalLight(0x8cb6e8, 1.65);
  rimLight.position.set(-15, 11, -13);
  scene.add(rimLight);
  const coreLight = new T.PointLight(0xff715b, 0.75, 18, 1.5);
  coreLight.position.set(0, 2.2, 0);
  scene.add(coreLight);

  // Ground architectural dial
  const floorGroup = new T.Group();
  const plate = new T.Mesh(
    new T.CylinderGeometry(10.5, 10.9, 0.24, 96),
    new T.MeshStandardMaterial({ color: 0x0c1017, roughness: 0.88, metalness: 0.26 }),
  );
  plate.position.y = -0.13;
  floorGroup.add(plate);

  const bezel = new T.Mesh(
    new T.TorusGeometry(10.52, 0.08, 16, 96),
    new T.MeshStandardMaterial({ color: 0x3a4557, roughness: 0.3, metalness: 0.8 }),
  );
  bezel.rotation.x = Math.PI / 2;
  bezel.position.y = -0.01;
  floorGroup.add(bezel);

  for (const [r, w, col, op] of [
    [1.75, 0.02, 0x526176, 0.52],
    [INNER_RADIUS, 0.015, 0x3b475a, 0.46],
    [(INNER_RADIUS + OUTER_RADIUS) / 2, 0.012, 0x2c3646, 0.34],
    [OUTER_RADIUS + 0.35, 0.018, 0x3c475a, 0.48],
    [PERIMETER_RADIUS, 0.016, 0x624e33, 0.36],
  ]) {
    const ring = new T.Mesh(
      new T.RingGeometry(r - w, r + w, 96),
      new T.MeshBasicMaterial({ color: col, transparent: true, opacity: op, side: T.DoubleSide }),
    );
    ring.rotation.x = -Math.PI / 2;
    ring.position.y = 0.005;
    floorGroup.add(ring);
  }

  // Outer drafting degree ticks
  const tickPts = [];
  for (let i = 0; i < 72; i++) {
    const a = (i / 72) * Math.PI * 2;
    const major = i % 6 === 0;
    const r0 = PERIMETER_RADIUS + 0.16;
    const r1 = r0 + (major ? 0.38 : 0.16);
    tickPts.push(new T.Vector3(Math.cos(a) * r0, 0.006, Math.sin(a) * r0));
    tickPts.push(new T.Vector3(Math.cos(a) * r1, 0.006, Math.sin(a) * r1));
  }
  floorGroup.add(
    new T.LineSegments(
      new T.BufferGeometry().setFromPoints(tickPts),
      new T.LineBasicMaterial({ color: 0x3c4657, transparent: true, opacity: 0.55 }),
    ),
  );
  scene.add(floorGroup);

  // Center query plinth with 4 pipeline arc segments
  const coreGroup = new T.Group();
  const baseDisc = new T.Mesh(
    new T.CylinderGeometry(1.34, 1.5, 0.24, 48),
    new T.MeshStandardMaterial({ color: 0x151a24, roughness: 0.5, metalness: 0.65 }),
  );
  baseDisc.position.y = 0.12;
  coreGroup.add(baseDisc);

  const stageMats = [];
  for (let i = 0; i < 4; i++) {
    const mat = new T.MeshStandardMaterial({
      color: 0x526176,
      emissive: 0x151c27,
      emissiveIntensity: 0.35,
      roughness: 0.26,
      metalness: 0.62,
    });
    const seg = new T.Mesh(new T.TorusGeometry(1.08, 0.052, 12, 24, Math.PI * 0.42), mat);
    seg.rotation.x = Math.PI / 2;
    seg.rotation.z = i * (Math.PI / 2) + 0.12;
    seg.position.y = 0.35;
    stageMats.push(mat);
    coreGroup.add(seg);
  }

  const pillarMat = new T.MeshPhysicalMaterial({
    color: 0x1d2430,
    emissive: 0x1c2633,
    emissiveIntensity: 0.34,
    roughness: 0.22,
    metalness: 0.4,
    clearcoat: 1.0,
    clearcoatRoughness: 0.12,
  });
  const pillar = new T.Mesh(new T.CylinderGeometry(0.42, 0.52, 1.42, 8), pillarMat);
  pillar.position.y = 0.9;
  coreGroup.add(pillar);

  const crownMat = new T.MeshStandardMaterial({
    color: 0x9cb0c7,
    emissive: 0x38495f,
    emissiveIntensity: 0.55,
    roughness: 0.2,
    metalness: 0.72,
  });
  const crown = new T.Mesh(new T.TorusGeometry(0.49, 0.032, 12, 32), crownMat);
  crown.rotation.x = Math.PI / 2;
  crown.position.y = 1.66;
  coreGroup.add(crown);
  scene.add(coreGroup);
  const ribbon = ribbons(T, scene);

  const raysGroup = new T.Group();
  const lanesGroup = new T.Group();
  const nodesGroup = new T.Group();
  const arcsGroup = new T.Group();
  const outerGroup = new T.Group();
  scene.add(raysGroup, lanesGroup, nodesGroup, arcsGroup, outerGroup);

  const focusRing = new T.Mesh(
    new T.RingGeometry(0.48, 0.6, 32),
    new T.MeshBasicMaterial({ color: 0xff715b, transparent: true, opacity: 0.92, side: T.DoubleSide }),
  );
  focusRing.rotation.x = -Math.PI / 2;
  focusRing.position.y = 0.03;
  focusRing.visible = false;
  scene.add(focusRing);

  const baseBoxGeo = new T.BoxGeometry(0.48, 0.08, 0.66);
  const bodyBoxGeo = new T.BoxGeometry(0.42, 1, 0.58);
  const capBoxGeo = new T.BoxGeometry(0.44, 0.045, 0.6);
  const bodyEdgesGeo = new T.EdgesGeometry(bodyBoxGeo);
  const tickGeo = new T.BoxGeometry(0.14, 0.56, 0.14);
  const padGeo = new T.CircleGeometry(0.46, 24);
  const padMat = new T.MeshBasicMaterial({ color: 0x030508, transparent: true, opacity: 0.58, depthWrite: false });
  const beaconGeo = new T.BoxGeometry(0.16, 0.035, 0.34);

  // Live state
  let phase = 'idle';
  let rawItems = [];
  let harvest = null;
  let reportData = null;
  let classified = { rows: [], hasReport: false };
  let layout = { lanes: [], nodes: [], publisherTotals: [] };
  let publisherFilter = '';
  let focusedKey = '';
  let arrivalFocusKey = '';
  let arrivalFocusUntil = 0;
  let readerTab = '';
  let readerActiveUrl = '';
  let raf = 0;
  let drift = 0;
  let lastFrame = performance.now();
  const arrivalStart = new Map();
  const nodeEntries = new Map();
  const labelTextures = [];

  const cam = { yaw: -0.62, pitch: 0.48, dist: 21.0, targetX: -3.2, targetY: 0.5, targetZ: 0 };
  const lookAtVec = new T.Vector3();
  const ray = new T.Raycaster();
  function pickSource(x, y) {
    ray.setFromCamera({ x, y }, camera);
    let nearest = Infinity, result, nearby;
    let gap = 18;
    const point = new T.Vector3();
    for (const entry of nodeEntries.values()) {
      // Give small caps a finger-sized target. Direct intersections win.
      point.set(entry.node.x, entry.capMesh.position.y, entry.node.z).project(camera);
      const distance = Math.hypot((point.x - x) * innerWidth, (point.y - y) * innerHeight) / 2;
      if (point.z > -1 && point.z < 1 && distance < gap) {
        gap = distance;
        nearby = entry.node.row;
      }
      const hit = ray.intersectObjects([entry.bodyMesh, entry.capMesh, entry.baseMesh])[0];
      if (hit && hit.distance < nearest) {
        nearest = hit.distance;
        result = entry.node.row;
      }
    }
    return result || nearby;
  }
  const view = fieldInput(requestRender, pickSource, reduced);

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

  function syncCoreStages() {
    const activeCount =
      phase === 'complete' ? 4 :
      phase === 'report' ? 3 :
      phase === 'harvesting' ? 2 :
      phase === 'accepted' || phase === 'analysis' || phase === 'request' ? 1 : 0;
    const qualifiedTotal = classified.rows.filter((r) => r.status === 'qualified').length;
    const retainedTotal = classified.rows.filter((r) => r.status === 'retained').length;
    const accentHex = qualifiedTotal > 0 ? 0xff715b : retainedTotal > 0 ? 0x34d399 : 0x9ab0c9;

    stageMats.forEach((mat, i) => {
      if (i < activeCount) {
        mat.color.setHex(accentHex);
        mat.emissive.setHex(qualifiedTotal > 0 ? 0xb83825 : retainedTotal > 0 ? 0x166549 : 0x2c3c52);
        mat.emissiveIntensity = 0.72;
      } else {
        mat.color.setHex(0x3a4658);
        mat.emissive.setHex(0x10151e);
        mat.emissiveIntensity = 0.25;
      }
    });
    crownMat.color.setHex(activeCount > 0 ? accentHex : 0x9ab0c9);
    crownMat.emissive.setHex(qualifiedTotal > 0 ? 0xc84531 : retainedTotal > 0 ? 0x1a7f5b : 0x2c3a4c);
    coreLight.color.setHex(accentHex);
    coreLight.intensity = qualifiedTotal > 0 ? 1.75 : activeCount > 0 ? 1.2 : 0.75;
  }

  function rebuildDiscoveryRays() {
    disposeGroup(raysGroup);
    const n = Math.min(24, Math.max(0, Number(harvest?.queries_generated) || (phase === 'analysis' || phase === 'accepted' ? 8 : 0)));
    if (!n || classified.rows.length > 0) return;
    const pts = [];
    for (let i = 0; i < n; i++) {
      const a = (i / n) * Math.PI * 2;
      pts.push(new T.Vector3(Math.cos(a) * 1.4, 0.25, Math.sin(a) * 1.4));
      pts.push(new T.Vector3(Math.cos(a) * 8.9, 0.04, Math.sin(a) * 8.9));
    }
    raysGroup.add(
      new T.LineSegments(
        new T.BufferGeometry().setFromPoints(pts),
        new T.LineBasicMaterial({ color: 0x7087a6, transparent: true, opacity: 0.32 }),
      ),
    );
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
        color: isFailed ? 0xf59e0b : 0x90704a,
        emissive: isFailed ? 0x5c3804 : 0x2e2212,
        emissiveIntensity: 0.45,
        roughness: 0.45,
        metalness: 0.36,
        transparent: true,
        opacity: isFailed ? 0.88 : 0.56,
      });
      const mesh = new T.Mesh(tickGeo, mat);
      mesh.position.set(Math.cos(angle) * PERIMETER_RADIUS, isFailed ? 0.28 : 0.18, Math.sin(angle) * PERIMETER_RADIUS);
      mesh.scale.y = isFailed ? 1.0 : 0.62;
      mesh.rotation.y = -angle;
      outerGroup.add(mesh);
    }
  }

  function applyHighlights() {
    const activeFocus = view.selected || focusedKey || normalizeSourceUrl(readerActiveUrl) || (performance.now() < arrivalFocusUntil ? arrivalFocusKey : '');
    let ringNode = null;

    for (const [key, entry] of nodeEntries.entries()) {
      const row = entry.node.row;
      const laneMatch = !publisherFilter || row.publisher === publisherFilter ||
        (publisherFilter === 'other' && !layout.lanes.some((l) => l.host !== 'other' && l.host === row.publisher));
      const isFocused = activeFocus && key === activeFocus;
      const dim = !laneMatch || (Boolean(focusedKey || readerActiveUrl) && !isFocused);
      const meta = STATUS_META[row.status] || STATUS_META.fetched;

      entry.bodyMat.opacity = dim ? 0.18 : row.status === 'filtered' ? 0.58 : 0.92;
      entry.capMat.opacity = dim ? 0.18 : row.status === 'filtered' ? 0.8 : 0.98;
      entry.baseMat.opacity = dim ? 0.26 : 0.96;
      entry.edgeMat.color.setHex(isFocused ? 0xf8fafc : meta.edge);
      entry.edgeMat.opacity = isFocused ? 1.0 : dim ? 0.1 : row.status === 'qualified' ? 0.85 : 0.4;
      entry.bodyMat.emissiveIntensity = isFocused ? 0.56 : dim ? 0.0 : row.status === 'qualified' ? 0.3 : 0.08;
      entry.arcMat.opacity = isFocused ? 0.98 : dim ? 0.025 : entry.baseArcAlpha;
      if (isFocused) ringNode = entry.node;
    }

    if (ringNode) {
      focusRing.visible = true;
      focusRing.position.set(ringNode.x, 0.03, ringNode.z);
    } else {
      focusRing.visible = false;
    }
  }

  function rebuildScene() {
    const now = performance.now();
    const prevCount = classified.rows.length;
    disposeGroup(lanesGroup);
    disposeGroup(nodesGroup);
    disposeGroup(arcsGroup);
    clearLabelTextures();
    nodeEntries.clear();

    classified = classifySources(rawItems, reportData);
    layout = computeRadialLayout(classified.rows);

    // Track newest arriving article briefly so the camera glides with live evidence
    if (!view.paused && classified.rows.length > prevCount && phase === 'harvesting') {
      arrivalFocusKey = classified.rows[classified.rows.length - 1].key;
      arrivalFocusUntil = now + 2600;
    }

    syncCoreStages();
    rebuildDiscoveryRays();

    const trackLen = OUTER_RADIUS - INNER_RADIUS + 0.55;
    for (const lane of layout.lanes) {
      const midR = (INNER_RADIUS + OUTER_RADIUS) / 2;
      const trackMat = new T.MeshBasicMaterial({
        color: lane.qualifiedCount > 0 ? 0xff715b : 0x526176,
        transparent: true,
        opacity: lane.qualifiedCount > 0 ? 0.28 : 0.14,
      });
      const track = new T.Mesh(new T.BoxGeometry(trackLen, 0.014, 0.065), trackMat);
      track.position.set(Math.cos(lane.angle) * midR, 0.008, Math.sin(lane.angle) * midR);
      track.rotation.y = -lane.angle;
      lanesGroup.add(track);

      if (layout.lanes.length <= 16 && window.innerWidth >= 860) {
        const displayHost = lane.host === 'other' ? `other (${lane.count})` : `${lane.host.slice(0, 22)} (${lane.count})`;
        const tex = makeLabelTexture(T, displayHost, lane.qualifiedCount > 0);
        labelTextures.push(tex);
        const sprite = new T.Sprite(new T.SpriteMaterial({ map: tex, transparent: true, depthWrite: false }));
        const labelR = OUTER_RADIUS + 1.05;
        sprite.position.set(Math.cos(lane.angle) * labelR, 0.36, Math.sin(lane.angle) * labelR);
        sprite.scale.set(3.2, 0.6, 1);
        lanesGroup.add(sprite);
      }
    }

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

      const baseMat = new T.MeshStandardMaterial({ color: meta.base, roughness: 0.6, metalness: 0.56, transparent: true, opacity: 0.96 });
      const baseMesh = new T.Mesh(baseBoxGeo, baseMat);
      baseMesh.position.y = 0.04;
      group.add(baseMesh);

      const bodyMat = new T.MeshPhysicalMaterial({
        color: meta.color,
        emissive: meta.color,
        emissiveIntensity: row.status === 'qualified' ? 0.3 : row.status === 'retained' ? 0.14 : 0.05,
        roughness: row.status === 'filtered' ? 0.72 : 0.2,
        metalness: row.status === 'filtered' ? 0.15 : 0.34,
        clearcoat: row.status === 'filtered' ? 0.1 : 0.95,
        clearcoatRoughness: 0.14,
        transparent: true,
        opacity: row.status === 'filtered' ? 0.58 : 0.92,
      });
      const bodyMesh = new T.Mesh(bodyBoxGeo, bodyMat);
      bodyMesh.scale.y = height;
      bodyMesh.position.y = 0.08 + height / 2;
      group.add(bodyMesh);

      const capMat = new T.MeshStandardMaterial({
        color: meta.cap,
        emissive: meta.color,
        emissiveIntensity: row.status === 'qualified' ? 0.48 : row.status === 'retained' ? 0.22 : 0.06,
        roughness: 0.22,
        metalness: 0.42,
        transparent: true,
        opacity: row.status === 'filtered' ? 0.52 : 0.98,
      });
      const capMesh = new T.Mesh(capBoxGeo, capMat);
      capMesh.position.y = 0.08 + height + 0.022;
      group.add(capMesh);

      let beaconMesh = null;
      if (row.status === 'qualified') {
        beaconMesh = new T.Mesh(beaconGeo, new T.MeshBasicMaterial({ color: 0xffe6e1 }));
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

      const startPt = new T.Vector3(x, 0.1 + height, z);
      const midR = node.radius * 0.48;
      const apexY = Math.max(height + 1.0, 1.55 + node.radius * 0.16);
      const ctrlPt = new T.Vector3(Math.cos(angle) * midR, apexY, Math.sin(angle) * midR);
      const endPt = new T.Vector3(Math.cos(angle) * 0.65, 1.4, Math.sin(angle) * 0.65);
      const curve = new T.CatmullRomCurve3([startPt, ctrlPt, endPt]);
      const arcRadius = row.status === 'qualified' ? 0.026 : row.status === 'retained' ? 0.015 : 0.008;
      const arcMat = new T.MeshBasicMaterial({
        color: row.status === 'qualified' ? 0xff715b : row.status === 'retained' ? 0x34d399 : 0x8096b0,
        transparent: true,
        opacity: meta.arcAlpha,
      });
      const arcMesh = new T.Mesh(new T.TubeGeometry(curve, 24, arcRadius, 6, false), arcMat);
      arcsGroup.add(arcMesh);

      nodeEntries.set(row.key, {
        group, baseMesh, baseMat, bodyMesh, bodyMat, capMesh, capMat,
        beaconMesh, edgeLines, edgeMat, arcMesh, arcMat, node, targetH: height, baseArcAlpha: meta.arcAlpha,
      });
    }

    rebuildOuterMarkers();
    if (view.selected && !nodeEntries.has(view.selected)) view.clear();
    applyHighlights();
    paintNow();
    requestRender();
  }

  function currentTargetPose(now) {
    const doc = document.documentElement;
    const maxScroll = Math.max(1, doc.scrollHeight - window.innerHeight);
    const scrollFrac = Math.min(1, Math.max(0, window.scrollY / maxScroll));
    const wide = window.innerWidth >= 1024;
    const focusKey = focusedKey || normalizeSourceUrl(readerActiveUrl) || (now < arrivalFocusUntil ? arrivalFocusKey : '');
    const focusedNode = focusKey ? (nodeEntries.get(focusKey)?.node || null) : null;
    const laneMeta = publisherFilter ? layout.lanes.find((l) => l.host === publisherFilter) : null;
    return computeCameraPose({
      phase,
      scrollFrac,
      readerTab,
      focusedNode,
      laneAngle: laneMeta ? laneMeta.angle : null,
      wide,
      drift,
    });
  }

  function paintNow() {
    const cosP = Math.cos(T.MathUtils.clamp(cam.pitch, 0.2, 1.38));
    camera.position.set(
      cam.targetX + Math.cos(cam.yaw) * cosP * cam.dist,
      cam.targetY + Math.sin(T.MathUtils.clamp(cam.pitch, 0.2, 1.38)) * cam.dist,
      cam.targetZ + Math.sin(cam.yaw) * cosP * cam.dist,
    );
    lookAtVec.set(cam.targetX, cam.targetY, cam.targetZ);
    camera.lookAt(lookAtVec);
    renderer.render(scene, camera);
  }

  function requestRender() {
    if (document.hidden || gl.isContextLost()) return;
    if (!raf) raf = requestAnimationFrame(tick);
  }

  function tick(now) {
    raf = 0;
    if (document.hidden) return;
    const dt = Math.min(0.05, Math.max(0.001, (now - lastFrame) / 1000));
    lastFrame = now;

    let animating = false;
    if (!view.paused && !view.selected && !focusedKey && !readerActiveUrl && (phase === 'idle' || phase === 'harvesting' || phase === 'accepted' || phase === 'analysis')) {
      drift += dt * 0.032;
      animating = true;
    }
    if (!view.paused && now < arrivalFocusUntil) animating = true;

    const target = currentTargetPose(now);
    if (!focusedKey && !readerActiveUrl) {
      target.yaw += view.x;
      target.pitch += view.y;
    }
    ribbon.aspect.value = camera.aspect;
    ribbon.strength.value = nodeEntries.size ? .18 : camera.aspect < 1 ? 1.12 : .7;
    ribbon.pointer.value.set(view.pointerX, view.pointerY);
    ribbon.age.value = Math.max(0, Math.min(2, (now - view.press) / 1000));
    if (!view.paused && ribbon.age.value < 1) animating = true;
    if (!view.paused && !nodeEntries.size) ribbon.clock.value += dt;
    const k = view.paused ? 1 : (1 - Math.exp(-dt * 6));
    for (const prop of ['yaw', 'pitch', 'dist', 'targetX', 'targetY', 'targetZ']) {
      cam[prop] += (target[prop] - cam[prop]) * k;
      if (Math.abs(target[prop] - cam[prop]) > 0.003) animating = true;
    }

    for (const [key, entry] of nodeEntries.entries()) {
      const t0 = arrivalStart.get(key) ?? now - 1000;
      const p = view.paused ? 1 : Math.min(1, Math.max(0, (now - t0) / 480));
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

    applyHighlights();
    paintNow();
    if (animating) raf = requestAnimationFrame(tick);
  }

  function syncSpriteVisibility() {
    const show = window.innerWidth >= 860;
    lanesGroup.traverse((obj) => { if (obj.isSprite) obj.visible = show; });
  }

  function resize() {
    const w = Math.max(1, window.innerWidth);
    const h = Math.max(1, window.innerHeight);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    renderer.setSize(w, h, false);
    syncSpriteVisibility();
    const target = currentTargetPose(performance.now());
    Object.assign(cam, target);
    paintNow();
    requestRender();
  }

  window.addEventListener('resize', resize, { passive: true });
  window.addEventListener('scroll', requestRender, { passive: true });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) requestRender(); });
  canvas.addEventListener('webglcontextlost', (e) => {
    e.preventDefault();
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    view.clear();
  });
  canvas.addEventListener('webglcontextrestored', requestRender);

  singleton = {
    setPhase(nextPhase) {
      if (typeof nextPhase === 'string' && nextPhase !== phase) {
        phase = nextPhase;
        syncCoreStages();
        rebuildDiscoveryRays();
        requestRender();
      }
    },
    setData(nextItems, nextHarvest, nextReport) {
      if (Array.isArray(nextItems)) rawItems = nextItems;
      if (nextHarvest !== undefined) harvest = nextHarvest;
      if (nextReport !== undefined) {
        reportData = nextReport;
        if (nextReport) phase = 'complete';
      }
      rebuildScene();
    },
    setPublisherFilter(host) {
      publisherFilter = typeof host === 'string' ? host : '';
      applyHighlights();
      requestRender();
    },
    focusSource(url) {
      focusedKey = normalizeSourceUrl(url);
      applyHighlights();
      requestRender();
    },
    setReaderState({ tab = '', activeUrl = '' } = {}) {
      readerTab = tab;
      readerActiveUrl = activeUrl;
      applyHighlights();
      requestRender();
    },
    getState() {
      return { phase, count: classified.rows.length, rows: classified.rows, lanes: layout.lanes, publisherTotals: layout.publisherTotals };
    },
    reset() {
      view.clear();
      phase = 'idle';
      rawItems = [];
      harvest = null;
      reportData = null;
      publisherFilter = '';
      focusedKey = '';
      arrivalFocusKey = '';
      readerTab = '';
      readerActiveUrl = '';
      rebuildScene();
    },
  };

  window.AegisField = singleton;
  resize();
  return singleton;
}
