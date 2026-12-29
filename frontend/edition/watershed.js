import * as T from './three.module.min.js';

// The valley is laid out in camera space. Intersect each framing ray with
// the ground to get the actual XZ coordinates, then build upward in metres.
const pitch = 0.495,
  lens = 35,
  tan = Math.tan((lens * Math.PI) / 360);
const sin = Math.sin(pitch),
  cos = Math.cos(pitch),
  tau = Math.PI * 2;
function ground(u, v, aspect, y = 0) {
  const q = (1 - 2 * v) * tan;
  const t = 1 / (sin - cos * q);
  return [(2 * u - 1) * aspect * tan * t, y, -(cos + sin * q) * t];
}
function randomizer(seed) {
  return () => (seed = (Math.imul(1664525, seed) + 1013904223) >>> 0) / 4294967296;
}
const rng = randomizer(10612);
const field = Float32Array.from({ length: 65536 }, () => rng() * 2 - 1);
const ease = (t) => t * t * (3 - 2 * t);
const sat = (x) => Math.min(1, Math.max(0, x));
const smooth = (a, b, x) => ease(sat((x - a) / (b - a)));
function noise(x, y) {
  const ix = Math.floor(x),
    iy = Math.floor(y);
  const u = ease(x - ix),
    v = ease(y - iy);
  const i = (ix + iy * 157) & 65535;
  return (
    (1 - v) * ((1 - u) * field[i] + u * field[(i + 1) & 65535]) +
    v * ((1 - u) * field[(i + 157) & 65535] + u * field[(i + 158) & 65535])
  );
}
function grain() {
  const buf = new Uint8Array(512 * 512);
  const random = randomizer(4883);
  for (let i = 0; i < buf.length; i++) buf[i] = random() * 256;
  const texture = new T.DataTexture(buf, 512, 512, T.RedFormat);
  texture.wrapS = texture.wrapT = T.RepeatWrapping;
  texture.magFilter = T.LinearFilter;
  texture.minFilter = T.LinearMipmapLinearFilter;
  texture.generateMipmaps = true;
  texture.needsUpdate = true;
  return texture;
}
// The three anchors on the spline refer to the filing, the conflicting
// headline and the later statement. Interpolate independently on each leg.
function channel(small, aspect) {
  const knots = small
    ? [
        [-0.24, 0.94],
        [-0.025, 0.819],
        [0.21, 0.716],
        [0.405, 0.693],
        [0.51, 0.637],
        [0.464, 0.59],
        [0.58, 0.508],
        [0.735, 0.463],
        [0.705, 0.397],
        [0.844, 0.322],
        [0.952, 0.257],
        [0.92, 0.196],
        [1.16, 0.127],
      ]
    : [
        [-0.19, 1.02],
        [-0.012, 0.886],
        [0.237, 0.745],
        [0.398, 0.723],
        [0.515, 0.647],
        [0.541, 0.591],
        [0.581, 0.536],
        [0.671, 0.466],
        [0.666, 0.4],
        [0.758, 0.332],
        [0.855, 0.263],
        [0.831, 0.21],
        [0.811, 0.17],
        [0.923, 0.117],
        [0.91, 0.081],
        [1.12, 0.021],
      ];
  const spline = new T.CatmullRomCurve3(knots.map(([x, y]) => new T.Vector3(aspect * x, y, 0)));
  const samples = 480;
  const path = [];
  for (let i = 0; i <= samples; i++) {
    const t = i / samples;
    const p = spline.getPoint(t),
      dir = spline
        .getPoint(Math.min(1, t + 0.035))
        .sub(spline.getPoint(Math.max(0, t - 0.035)))
        .normalize();
    const x = p.x / aspect,
      y = p.y;
    const w = (0.02 + 0.124 * y * y) * (small ? 0.89 : 1);
    path.push({ x, y, dx: -dir.y / aspect, dy: dir.x, width: w, t });
  }
  const indexes = [2, 6, small ? 9 : 10].map((index) => Math.round((index * samples) / (knots.length - 1)));
  const anchor = (idx) => path[indexes[idx]];
  const timing = (leg) =>
    leg < 1
      ? T.MathUtils.lerp(anchor(0).t, anchor(1).t, leg)
      : T.MathUtils.lerp(anchor(1).t, anchor(2).t, leg - 1);
  const segments = [];
  for (let i = 4; i <= samples; i += 4) {
    const a = path[i - 4],
      b = path[i];
    const x = (b.x - a.x) * aspect,
      y = b.y - a.y;
    segments.push({ a, x, y, inv: 1 / (x * x + y * y) });
  }
  const distance = (x, y) => {
    let best = 100;
    for (let n = 0; n < segments.length; n++) {
      const s = segments[n],
        px = (x - s.a.x) * aspect,
        py = y - s.a.y;
      const f = sat((px * s.x + py * s.y) * s.inv);
      const u = s.x * f - px,
        v = s.y * f - py,
        d2 = u * u + v * v;
      if (d2 < best) best = d2;
    }
    return Math.sqrt(best);
  };
  return { path, anchors: indexes.map((i) => path[i]), distance, timing };
}
function geometry(positions, indices, attr, itemSize) {
  const geo = new T.BufferGeometry();
  geo.setAttribute('position', new T.Float32BufferAttribute(positions, 3));
  geo.setAttribute('info', new T.Float32BufferAttribute(attr, itemSize));
  geo.setIndex(indices);
  return geo;
}
function peak(x, y, w, h) {
  return Math.exp(-((x * x) / (w * w) + (y * y) / (h * h)));
}
function hills(stream, aspect, small, un) {
  const nx = small ? 314 : 546,
    ny = small ? 310 : 388;
  const pos = [],
    props = [],
    idx = [],
    heights = [],
    rand = randomizer(64255);
  for (let j = 0; j <= ny; j++) {
    for (let i = 0; i <= nx; i++) {
      const u = ((i + rand() * 0.36) / nx) * 1.22 - 0.11,
        v = ((j + rand() * 0.36) / ny) * 1.36 - 0.047;
      const dist = stream.distance(u, v);
      const width = (0.018 + 0.114 * v * v) * (small ? 0.89 : 1);
      // Fold the strata in two directions, without disturbing the riverbed.
      const X = u * aspect,
        Y = v * 1.52;
      const p = X + 0.094 * noise(2.2 * X, 3.3 * Y) + 0.023 * noise(5 * X, 5 * Y);
      const q = Y + 0.068 * noise(3 * X + 5, 3 * Y) + 0.014 * noise(5.3 * X, 7 * Y + 3);
      const ridges =
        0.45 +
        0.22 * noise(2.2 * p, 3.9 * q) +
        0.22 * noise(4 * p + 24, 5.5 * q) +
        0.058 * noise(9 * p, 12 * q) +
        0.018 * noise(19 * p, 21 * q) +
        0.006 * noise(35 * p, 45 * q);
      const shelf = 1 - Math.sqrt(0.009 + noise(p * 3.46 + 1, q * 5.84) ** 2);
      const mass =
        0.126 * ridges +
        0.029 * shelf * shelf +
        0.135 * peak(u - 0.943, v - 0.788, 0.151, 0.166) +
        0.095 * peak(u - 0.676, v - 1.01, 0.165, 0.16) +
        0.112 * peak(u - 0.48, v - 0.55, 0.078, 0.084) +
        0.034 * peak(u - 0.134, v - 0.691, 0.13, 0.07);
      const bank = smooth(width * 0.61, width * 1.63 + 0.099, dist + 0.012 * noise(p * 8, q * 7));
      const h = Math.max(0.0003, mass * bank * (1.32 + 0.18 * v));
      const layer = h * 92;
      const wave = layer % 1;
      // Rolled edges on the embossed contour shelves.
      const height = (Math.floor(layer) + 0.52 * wave + 0.48 * smooth(0.14, 0.73, wave)) / 92;
      const [x, , z] = ground(u, v, aspect);
      pos.push(x, height, z);
      heights.push(height);
      props.push(dist / width, v, h, 1);
      if (i && j) {
        const m = j * (nx + 1) + i;
        idx.push(m - nx - 2, m - 1, m, m - nx - 2, m, m - nx - 1);
      }
    }
  }
  // Precompute short-range sky visibility. Deep folds stay shaded even
  // when the camera moves; this cost is paid only once per composition.
  for (let j = 0; j <= ny; j++) {
    for (let i = 0; i <= nx; i++) {
      const k = j * (nx + 1) + i,
        h = heights[k];
      let occlusion = 0;
      for (let d = 0; d < 8; d++) {
        let horizon = 0;
        const a = (d * Math.PI) / 4,
          dx = Math.round(Math.cos(a)),
          dy = Math.round(Math.sin(a));
        for (let r = 2; r <= 32; r *= 2) {
          const x = i + dx * r,
            y = j + dy * r;
          if (x < 0 || x > nx || y < 0 || y > ny) break;
          horizon = Math.max(horizon, (heights[y * (nx + 1) + x] - h) / ((r * 2.4) / ny));
        }
        occlusion += Math.atan(horizon);
      }
      props[k * 4 + 3] = Math.exp(-occlusion * 0.218);
    }
  }
  const g = geometry(pos, idx, props, 4);
  g.computeVertexNormals();
  const mat = new T.ShaderMaterial({
    side: T.DoubleSide,
    uniforms: un,
    vertexShader: `
      attribute vec4 info;
      varying vec4 data;varying vec3 n;varying vec3 P;
      void main(){
        data=info;n=normal;P=position;
        gl_Position=projectionMatrix*modelViewMatrix*vec4(P,1.);
      }`,
    fragmentShader: `
      uniform sampler2D tex;
      varying vec4 data;varying vec3 n;varying vec3 P;
      float grain(vec2 uv){return texture2D(tex,uv).r-.5;}
      void main(){
        vec2 uv=data.xy;
        vec2 st=P.xz;
        float a=grain(st*.32),b=grain(st*1.46),c=grain(gl_FragCoord.xy/512.);
        float detail=grain(st*.053)*.5+a*.54+b*.38+c*.38;
        vec3 N=normalize(n+vec3(detail*.067,0.,a*.051));
        vec3 V=normalize(cameraPosition-P);
        vec3 L=normalize(vec3(.65,.31,-.68));
        float k=max(dot(N,L),0.);
        
        float ao=data.w;
        float h=data.z;
        float spec=pow(max(0.,dot(N,normalize(V+L))),15.);
        float edge=pow(max(0.,1.-abs(dot(N,V))),3.);
        float layer=h*92.+.008*a;
        float fw=max(.009,fwidth(layer));
        float line=1.-smoothstep(.012,.038+fw*.56,abs(fract(layer-.28)-.5));
        float wall=1.-smoothstep(.12,.29,abs(fract(layer+.12)-.5));
        float cut=1.-smoothstep(.32,.96,fw);
        float rim=(line*.46-wall*.62)*cut;
        float relief=.3+.7*smoothstep(0.,.10,h);
        vec3 rock=vec3(.017,.066,.049)+vec3(.084,.192,.153)*k;
        rock+=vec3(.32,.43,.36)*(spec*.86+edge*.39);
        rock*=.57+relief*.71;
        rock*=1.+detail*.58;
        rock*=1.+rim;
        rock+=vec3(.22,.3,.235)*line*cut*(.16+k+.37*edge);
        rock*=mix(ao*ao,ao,.68);
        rock*=smoothstep(.0,.044,h)*.91+.09;
        float mist=smoothstep(.0,.47,uv.y);
        rock*=.28+.72*mist;
        rock+=vec3(.003,.032,.024)+vec3(.004,.045,.038)*(1.-mist);
        rock+=vec3(.28,.187,.065)*exp(-data.x*data.x*1.75)*smoothstep(.04,.46,uv.y);
        gl_FragColor=vec4(rock,1.);
      }`,
  });
  return new T.Mesh(g, mat);
}

function water(stream, aspect, un, small) {
  const pos = [],
    props = [],
    idx = [],
    random = randomizer(900);
  // Cross sections for glow, filaments and a few thicker specular fibres.
  // Offset the bundles as well as individual strands so the stream braids.
  const count = small ? 104 : 174;
  for (let i = 0; i < count; i++) {
    const seed = random();
    const branch = i % 7,
      phase = random() * tau;
    const side = random() * 2 - 1;
    const density = side * Math.abs(side);
    const size = random() * 0.013 + 0.004;
    const strength = (small ? 0.079 : 0.052) + 0.227 * Math.pow(random(), 3);
    const bundle = (branch - 3) / 3;
    for (let k = 0; k < stream.path.length; k++) {
      const { x, y, dx, dy, t, width } = stream.path[k];
      const turn = Math.sin(t * 26 + branch * 1.15);
      const fan = Math.sin(t * 39 + phase) * 0.073 + Math.cos(t * 79 + phase) * 0.021;
      const offset =
        bundle * (0.254 + 0.203 * Math.sin(t * 23)) +
        turn * 0.138 +
        density * (0.54 + 0.18 * Math.sin(t * 74 + branch)) +
        fan * Math.abs(side);
      const ribbon = width * offset * (0.69 + 0.34 * smooth(0.22, 0.74, y));
      const radius = Math.max(0.00098, size * width * 1.32);
      const lift = 0.008 + 0.004 * seed + 0.003 * Math.sin(phase + t * 27);
      const first = pos.length / 3;
      for (const sign of [-1, 1]) {
        const f = ribbon + sign * radius;
        pos.push(...ground(x + dx * f, y + dy * f, aspect, lift));
        props.push(sign, t, strength, seed + 0.001);
      }
      if (k) idx.push(first - 2, first, first + 1, first - 2, first + 1, first - 1);
    }
  }
  const material = new T.ShaderMaterial({
    uniforms: un,
    side: T.DoubleSide,
    transparent: true,
    depthTest: false,
    depthWrite: false,
    blending: T.AdditiveBlending,
    vertexShader: `
      attribute vec4 info;
      varying vec4 data;
      void main(){
        data=info;
        gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);
      }`,
    fragmentShader: `
      varying vec4 data;uniform float seconds,playhead,tracking;
      void main(){
        float across=abs(data.x),t=data.y,seed=abs(data.w);
        
        float falloff=pow(max(0.,1.-across),1.35);
        float pulse=sin(22.*t-1.74*seconds+seed*6.)*.5+.5;
        float lit=sin(384.*t-2.2*seconds+seed*126.)*.5+.5;
        float sparkle=pow(lit,14.)*pow(pulse,5.);
        float head=exp(-pow(abs(t-playhead)*31.,2.));
        float glow=1.+tracking*(head*2.3-.72*smoothstep(playhead,playhead+.04,t));
        float light=(.656+.51*pulse+sparkle*3.95)*data.z*falloff*glow;
        light*=1.-.76*smoothstep(.82,1.,t);
        light*=1.-.29*smoothstep(.15,.83,t);
        vec3 gold=mix(vec3(1.,.714,.372),vec3(1.,.94,.73),smoothstep(.23,.89,seed));
        vec3 color=mix(gold,vec3(.57,.88,.85),smoothstep(.81,.94,seed));
        gl_FragColor=vec4(color,light);
      }`,
  });
  material.forceSinglePass = true;
  const mesh = new T.Mesh(geometry(pos, idx, props, 4), material);
  mesh.renderOrder = 2;
  return mesh;
}
export function watershed(canvas, notify) {
  const gl = canvas.getContext('webgl2', { antialias: true, alpha: false, powerPreference: 'low-power' });
  if (!gl) throw new Error('WebGL 2 is unavailable');
  const renderer = new T.WebGLRenderer({ canvas, context: gl, antialias: true });
  renderer.setClearColor(0x010c09);
  const scene = new T.Scene();
  const smallAspect = 1.03,
    wideAspect = 1.76;
  const camera = new T.PerspectiveCamera(lens, wideAspect, 0.12, 14);
  const un = {
    tex: { value: grain() },
    seconds: { value: 0 },
    playhead: { value: 0.4 },
    tracking: { value: 0 },
  };
  let stream,
    anchors,
    course,
    small,
    frame = 0,
    active = false,
    dead = false;
  let movingAllowed = true,
    dx = 0,
    dy = 0,
    x = 0,
    y = 0,
    last = 0,
    seekTime = -9999,
    progress = 0.6,
    width = 0,
    height = 0;
  const slow = /swiftshader|llvmpipe/i.test(
    gl.getParameter(gl.getExtension('WEBGL_debug_renderer_info')?.UNMASKED_RENDERER_WEBGL || gl.RENDERER),
  );
  function build(portrait) {
    small = portrait;
    const aspect = small ? smallAspect : wideAspect;
    camera.aspect = aspect;
    camera.updateProjectionMatrix();
    for (const obj of [...scene.children]) {
      scene.remove(obj);
      obj.geometry.dispose();
      obj.material.dispose();
    }
    stream = channel(small, aspect);
    anchors = stream.anchors.map((p) => new T.Vector3(...ground(p.x, p.y, aspect, 0.004)));
    course = stream.path
      .filter((p, i) => i % 6 === 0)
      .map((p) => ({
        point: new T.Vector3(...ground(p.x, p.y, aspect, 0.008)),
        stop: stream.anchors.reduce(
          (closest, anchor, index) =>
            Math.abs(anchor.t - p.t) < Math.abs(stream.anchors[closest].t - p.t) ? index : closest,
          0,
        ),
      }));
    scene.add(hills(stream, aspect, small, un), water(stream, aspect, un, small));
    un.playhead.value = stream.timing(progress);
  }
  function draw(time) {
    frame = 0;
    if (!active || dead || !width) return;
    const moving = Math.abs(x - dx) + Math.abs(y - dy) > 0.00009;
    const animating = movingAllowed && !slow;
    if (animating && time - last < 31) {
      request();
      return;
    }
    x += (dx - x) * (slow ? 1 : 0.12);
    y += (dy - y) * (slow ? 1 : 0.12);
    camera.position.set(x, 1 + y, 0);
    camera.lookAt(0, 0, -cos / sin);
    camera.updateMatrixWorld();
    if (animating) un.seconds.value = time * 0.001;
    un.tracking.value = 1 - smooth(1200, 2050, time - seekTime);
    renderer.render(scene, camera);
    if (moving || !last) {
      const route = course.map(({ point, stop }) => {
        const p = point.clone().project(camera);
        return [p.x * 0.5 + 0.5, 0.5 - p.y * 0.5, stop];
      });
      notify({
        slow,
        route,
        points: anchors.map((anchor) => {
          const p = anchor.clone().project(camera);
          return [p.x * 0.5 + 0.5, 0.5 - p.y * 0.5];
        }),
      });
    }
    last = time;
    if (animating || moving) request();
  }
  function request() {
    if (active && !frame && !dead) frame = requestAnimationFrame(draw);
  }
  function resize(size) {
    if (!size.width || !size.height || dead) return;
    if (small !== size.portrait) build(size.portrait);
    if (width !== size.width || height !== size.height) {
      width = size.width;
      height = size.height;
      renderer.setSize(width, height, false);
    }
    last = 0;
    request();
  }
  canvas.addEventListener('webglcontextlost', (e) => {
    e.preventDefault();
    dead = true;
    notify({ lost: true });
  });
  canvas.addEventListener('webglcontextrestored', () => {
    dead = false;
    last = 0;
    request();
  });
  return function update(state) {
    if (state.active !== undefined) {
      active = state.active;
      if (!active) {
        cancelAnimationFrame(frame);
        frame = 0;
        return;
      }
      last = 0;
    }
    if (state.width) resize(state);
    if (state.motion !== undefined) movingAllowed = state.motion;
    if (state.tilt) [dx, dy] = state.tilt;
    if (state.seek !== undefined) {
      progress = state.seek;
      if (stream) un.playhead.value = stream.timing(progress);
      if (last && state.highlight) seekTime = performance.now();
    }
    request();
  };
}

// Identical renderer and geometry on both paths. The worker owns the GL
// context when supported, and projected label and hit-test coordinates travel back.
if (typeof document === 'undefined') {
  let update;
  self.onmessage = ({ data }) => {
    try {
      if (data.canvas) update = watershed(data.canvas, (payload) => self.postMessage(payload));
      update(data);
    } catch (error) {
      self.postMessage({ failure: String(error) });
      self.close();
    }
  };
}
