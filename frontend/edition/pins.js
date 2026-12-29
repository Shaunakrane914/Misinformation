import * as T from './three.module.min.js';

const clamp = (n, low, high) => Math.min(high, Math.max(low, n));
const bell = (n) => Math.exp(-n * n);
const frac = (t) => t - Math.floor(t);
const hash = (x, z) => frac(Math.sin(x * 128.73 + z * 92.51) * 43758.963);
const noise = (x, z) => {
  const i = Math.floor(x),
    j = Math.floor(z);
  let a = frac(x),
    b = frac(z);
  a *= a * (3 - 2 * a);
  b *= b * (3 - 2 * b);
  return (
    (1 - b) * ((1 - a) * hash(i, j) + a * hash(i + 1, j)) +
    b * ((1 - a) * hash(i, j + 1) + a * hash(i + 1, j + 1))
  );
};

// One chamfered extrusion, shared by all the pins. Use a separate rim so
// even a narrow strip of polished metal catches the overhead softboxes.
function tool() {
  const geo = new T.InstancedBufferGeometry();
  const pos = [],
    normals = [],
    indices = [];
  const sides = 8;
  const ring = (radius, y) => {
    const e = radius - 0.043;
    return [
      [e, y, radius],
      [-e, y, radius],
      [-radius, y, e],
      [-radius, y, -e],
      [-e, y, -radius],
      [e, y, -radius],
      [radius, y, -e],
      [radius, y, e],
    ];
  };
  const rings = [ring(0.451, -26), ring(0.451, -0.066), ring(0.438, -0.025), ring(0.397, 0)];
  const add = (a, b, c, d) => {
    const start = pos.length / 3;
    pos.push(...a, ...b, ...c, ...d);
    const u = new T.Vector3(...b).sub(new T.Vector3(...a)),
      v = new T.Vector3(...d).sub(new T.Vector3(...a));
    const n = u.cross(v).normalize();
    for (let i = 0; i < 4; i++) normals.push(n.x, n.y, n.z);
    indices.push(start, start + 1, start + 2, start, start + 2, start + 3);
  };
  for (let i = 0; i < 3; i++)
    for (let j = 0; j < sides; j++) {
      const k = (j + 1) % sides;
      add(rings[i][j], rings[i + 1][j], rings[i + 1][k], rings[i][k]);
    }
  const start = pos.length / 3;
  for (const p of rings[3]) {
    pos.push(...p);
    normals.push(0, 1, 0);
  }
  for (let i = 1; i < sides - 1; i++) indices.push(start, start + i + 1, start + i);
  geo.setAttribute('position', new T.Float32BufferAttribute(pos, 3));
  geo.setAttribute('normal', new T.Float32BufferAttribute(normals, 3));
  geo.setIndex(indices);
  return geo;
}
function stock() {
  let seed = 59307;
  const texels = new Uint8Array(512 * 512);
  for (let i = 0; i < texels.length; i++)
    texels[i] = (seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) >>> 24;
  const t = new T.DataTexture(texels, 512, 512, T.RedFormat);
  t.magFilter = T.LinearFilter;
  t.minFilter = T.LinearMipmapLinearFilter;
  t.wrapS = t.wrapT = T.RepeatWrapping;
  t.generateMipmaps = true;
  t.needsUpdate = true;
  return t;
}

function relief(small, uniforms) {
  const half = small ? 14 : 35;
  const nx = small ? 27 : 53,
    nz = small ? 24 : 33;
  const step = small ? 0.818 : 1;
  const geometry = tool(),
    instances = [],
    extra = [],
    picks = [];
  const amplitude = small ? 0.89 : 1;
  // The red row is an index into the example, not an inferred trust score.
  const crest = (x) =>
    Math.round((small ? 3 : 5) + (small ? 1.6 : 3.4) * Math.sin(4 * x - 0.8) + 1.6 * Math.sin(8.2 * x));
  const top = (i, j) => {
    const x = ((i * step) / half + 1) * 0.5;
    const dist = j - crest(x);
    const s = i * (small ? 1.63 : 1),
      z = j;
    const roll =
      2.43 * Math.sin(0.29 * s + 0.093 * z) +
      1.94 * Math.cos(0.28 * z - 0.12 * s) +
      0.96 * Math.sin(0.123 * s + 0.27 * z + 1);
    const mass =
      3.3 * (noise(s * 0.086, z * 0.092) - 0.5) +
      2.12 * (noise(s * 0.24, z * 0.18) - 0.5) +
      1.03 * (hash(i, j) - 0.5);
    const a = bell((x - 0.696) / 0.136),
      b = bell((x - 0.344) / 0.119);
    const peak = bell((x - 0.696) / 0.026);
    const height =
      -4.9 +
      3.65 * Math.sin(x * 3.12 - 1.1) +
      8.32 * a +
      5.32 * peak +
      2.58 * b +
      0.82 * Math.sin(x * 28 - 1.4) +
      1.98 * hash(i, 8) +
      3.15 * bell((x - 0.438) / 0.079) +
      1.03 * bell((x - 0.889) / 0.087);
    if (dist === 0) return height * amplitude;
    const base = (roll + mass) * 0.89 + (0.94 + 1.32 * noise(1 + s * 0.22, z * 0.4)) * a;
    if (dist > 0) {
      const foot = 1.8 * bell((x - 0.36) / 0.14) + 0.74 * bell((x - 0.754) / 0.11);
      return (
        Math.min(
          height - 1.6 - 0.7 * hash(i, j) + 0.23 * dist,
          base - 4.47 - 0.066 * dist + 4.54 * a + 1.78 * b + foot,
        ) * amplitude
      );
    }
    return (
      (base +
        1.6 * a +
        2.9 * b -
        0.44 +
        2.28 * b * bell((dist + 6) / 3) +
        1.7 * bell((x - 0.057) / 0.105) -
        1.18 * bell((x - 0.12) / 0.17) +
        0.7 * Math.sin(x * 23) -
        0.125 * Math.max(0, -z - 19) +
        1.45 * bell((x - 0.297) / 0.111) * bell((z + 26) / 8) -
        0.88 * bell((x - 0.161) / 0.093) * bell((z + 25) / 7) +
        1.14 * bell((x - 0.56) / 0.174) * bell((z + 23) / 7)) *
      amplitude
    );
  };
  const pitches = [];
  // Draw the nearest rows first so hidden fragments fail the depth test before shading.
  for (let j = nz; j >= -nz; j--)
    for (let i = -nx; i <= nx; i++) {
      const x = ((i * step) / half + 1) * 0.5;
      const hit = j === crest(x),
        h = top(i, j);
      const faces = [top(i, j + 1), top(i + 1, j), top(i - 1, j), top(i, j - 1)];
      const shade = faces.reduce((sum, f) => sum + clamp(0.5 + (f - h) * 0.35, 0, 1), 0) / 4;
      const rowZ = j * step;
      const localX = i * step;
      instances.push(localX, h, rowZ, hit ? 1 : 0);
      extra.push(hash(i + 1, j + 52), shade, faces[0], faces[1]);
      if (hit) pitches.push(new T.Vector3(localX, h, rowZ));
    }
  pitches.sort((a, b) => a.x - b.x);
  for (const p of pitches) if (Math.abs(p.x) <= half + 2) picks.push(p);
  geometry.setAttribute('pin', new T.InstancedBufferAttribute(new Float32Array(instances), 4));
  geometry.setAttribute('details', new T.InstancedBufferAttribute(new Float32Array(extra), 4));
  geometry.instanceCount = instances.length / 4;
  const material = new T.ShaderMaterial({
    uniforms,
    vertexShader: `
   attribute vec4 pin;
   attribute vec4 details;
   uniform vec3 probe;
   uniform float scalePin;
   varying vec3 local,world,N;
   varying vec4 metal;
   varying vec3 aux;
   void main(){
     float angle=.228+.044*(details.x-.5);
     mat2 r=mat2(cos(angle),-sin(angle),sin(angle),cos(angle));
     local=position;
     vec3 offset=position;
     offset.xz=r*offset.xz*scalePin;
     N=normal;N.xz=r*N.xz;
     float delta=(pin.x-probe.x)/scalePin;
     float focus=exp(-delta*delta*.48)*probe.y;
     float bump=exp(-delta*delta*.075)*probe.y;
     float h=pin.y+(pin.w>.5?1.8*focus+.5*bump:.55*bump*cos(pin.z*.32));
     world=vec3(pin.x,h,pin.z)+offset;
     metal=vec4(pin.w,details.x,details.y,focus);
     aux=vec3(details.zw,h);
     gl_Position=projectionMatrix*viewMatrix*vec4(world,1.);
   }`,
    fragmentShader: `
   varying vec3 local,world,N;
   varying vec4 metal;
   varying vec3 aux;
   uniform sampler2D grain;
   uniform float scalePin;
   uniform float span;
   float brushed(vec2 p){return texture2D(grain,p).r-.5;}
   float soft(float x){return exp(-x*x);}
   void main(){
     vec3 V=normalize(cameraPosition-world);
     vec3 n=normalize(N);
     float seed=metal.y;
     float u=local.x+local.z*.78;
     float s=world.x/span;
     float dark=metal.z;
     float top=step(.99,n.y);
     float bevel=step(.15,n.y)-top;
     vec2 face=mix(vec2(u,world.y),local.xz,top);
     float scratch=brushed(face*vec2(.087,.003)+seed)+.46*brushed(face*vec2(.32,.021)+seed);
     float rough=brushed(gl_FragCoord.xy*.001953125)+.6*brushed(face*.054);
     float fine=brushed(vec2(u*.063+seed,world.y*.0017+seed));
     float brush=.47*scratch+.29*fine+.076*rough;
     float facing=step(.6,n.z);
     float highlight=soft((seed-.73)*6.);
     float keyband=soft((world.x*.039+world.z*.017-.65)*3.)+.57*soft((world.x*.066+world.z*.006+1.)*4.2);
     float variation=.5+.5*sin(world.z*.41+world.x*.34+.72*sin(world.x*.75));
     vec3 R=reflect(-V,n);
     float stripe=soft((R.x-.26+.035*seed)*8.5)+.36*soft((R.x+.52)*11.);
     float fill=.15+.35*max(0.,dot(n,normalize(vec3(.48,.55,.84))));
     float bounce=.47*soft((s-.37)*4.3)+.18*soft((s+.67)*5.5);
     float diffuse=.14+fill*.53+stripe*.23+.22*bounce;
     
     float seam=pow(clamp(abs(u)/.80,0.,1.),6.);
     float randomShine=mix(.49,1.18,seed);
     float surface=diffuse*randomShine*(.24+.74*facing);
     surface+=facing*(.055*sin(world.x*.16+seed*14.+local.x*1.25)+seam*.23+highlight*.17*keyband);
     surface*=.53+.65*keyband+.23*variation;
     surface+=facing*(.1*stripe+.33*highlight*soft((world.y-2.7)*.46)*variation);
     surface+=.14*pow(abs(local.x)/.451,8.)*facing;
     surface*=1.+brush;
     float key=.58+.21*sin(world.x*.16-world.z*.21)+.16*cos(world.x*.078+world.z*.317);
     float sky=(.34+.26*key+.22*seed+.43*keyband)*(.57+.59*variation)*(1.+brush*.54);
     float occ=1.-dark*.65;
     float sideAO=clamp(.6+(world.y-mix(aux.y,aux.x,abs(n.z)))*.22,.11,1.);
     float falloff=exp(.077*min(0.,local.y));
     float light=mix(surface*falloff*sideAO,sky,top);
     light+=bevel*(.4+.79*key+.59*seed+.5*keyband)*(.73+.27*facing);
     light*=occ;
     light+=.13*soft(local.y*2.1)*(1.-top)*facing;
     light+=.19*bevel*stripe+.15*bevel*sky;
     light+=top*soft((local.z-.28)*9.)*(.28+.21*keyband);
     vec3 steel=vec3(.047,.045,.053)+vec3(1.0,.941,.908)*light;
     steel+=vec3(.049,.022,.009)*bounce;
     float ridge=5.+3.4*sin(2.*(s+1.)-.8)+1.6*sin(4.1*(s+1.));
     float spill=soft((world.z/scalePin-ridge)*.5);
     steel+=vec3(.103,.014,.009)*spill*(1.-top*.54)*(.41+seed*.56);
     float gloss=top*(.64+.22*seed)+bevel*(.67+.67*key);
     float brightness=(.45+.37*seed+.14*stripe+.12*bounce)*(1.+brush)*exp(.151*min(0.,local.y))*(.76+.24*sideAO);
     vec3 red=vec3(1.08,.149,.103)*brightness+vec3(.17,.023,.013);
     red*=.28+.72*facing;
     red+=vec3(1.,.58,.51)*gloss;
     red+=facing*vec3(.34,.22,.18)*pow(abs(local.x)/.451,15.)*falloff;
     red+=vec3(.115,.065,.047)*(scratch+.77*fine)*facing;
     red+=vec3(.26,.17,.12)*soft(local.y*2.9)*(.52+seed*.6);
     red+=vec3(.26,.11,.05)*metal.w;
     vec3 color=mix(steel,red,metal.x);
     float haze=smoothstep(8.,30.,-world.z/scalePin);
     color=mix(color,vec3(.112,.106,.111),.48*haze);
     color+=rough*.012;
     gl_FragColor=vec4(color,1.);
   }`,
  });
  const mesh = new T.Mesh(geometry, material);
  mesh.frustumCulled = false;
  return { mesh, half, picks };
}

export function pinScene(canvas, notify) {
  const gl = canvas.getContext('webgl2', { alpha: true, antialias: false, powerPreference: 'low-power' });
  if (!gl) throw Error('WebGL2 unavailable');
  const renderer = new T.WebGLRenderer({ canvas, context: gl, alpha: true });
  renderer.setClearColor(0, 0);
  const target = new T.WebGLRenderTarget(1, 1, { samples: Math.min(gl.getParameter(gl.MAX_SAMPLES), 4) });
  const screen = new T.Scene(),
    ortho = new T.OrthographicCamera(-1, 1, 1, -1, 0, 2);
  ortho.position.z = 1;
  const blur = new T.ShaderMaterial({
    depthTest: false,
    depthWrite: false,
    uniforms: {
      field: { value: target.texture },
      px: { value: new T.Vector2(1, 1) },
      soften: { value: 1 },
    },
    vertexShader: `varying vec2 v;void main(){v=uv;gl_Position=vec4(position.xy,0.,1.);}`,
    fragmentShader: `
     uniform sampler2D field;
     uniform vec2 px;
     uniform float soften;
     varying vec2 v;
     void main(){
       vec4 sample0=texture2D(field,v);
       float behind=smoothstep(.52,.945,v.y);
       float inFocus=1.-smoothstep(.05,.30,sample0.r-sample0.g);
       float r=behind*(.08+.92*inFocus)*soften;
       vec4 a=sample0;
       if(r>.13){
         for(int i=0;i<12;i++){
           float phi=float(i)*2.39996;
           vec2 tap=vec2(cos(phi),sin(phi))*r*sqrt(float(i+1)/12.);
           a+=texture2D(field,v+px*tap);
         }
         a/=13.;
       }
       gl_FragColor=a;
     }`,
  });
  screen.add(new T.Mesh(new T.PlaneGeometry(2, 2), blur));
  const uniforms = {
    grain: { value: stock() },
    span: { value: 1 },
    scalePin: { value: 1 },
    probe: { value: new T.Vector3(0, 0, 0) },
  };
  const scene = new T.Scene(),
    camera = new T.PerspectiveCamera(18, 2.5, 1, 240);
  let model,
    small,
    active = false,
    motion = true,
    frame = 0,
    last = 0,
    lost = false;
  let x = 0,
    y = 0,
    dx = 0,
    dy = 0,
    hover = 0,
    focus = 0,
    resizePending = true;
  const slow = /swiftshader|llvmpipe/i.test(
    gl.getParameter(gl.getExtension('WEBGL_debug_renderer_info')?.UNMASKED_RENDERER_WEBGL || gl.RENDERER),
  );
  function draw(t) {
    frame = 0;
    if (!active || !model || lost) return;
    if (!slow && last && t - last < 14) {
      request();
      return;
    }
    const k = slow || !motion ? 1 : clamp(1 - Math.exp(-Math.max(10, t - last) / 84), 0.09, 0.49);
    x += (dx - x) * k;
    y += (dy - y) * k;
    focus += (hover - focus) * k;
    const shift = Math.abs(dx - x) + Math.abs(dy - y);
    const angle = (small ? 0.36 : 0.299) + y * 0.105;
    const radius = small ? 67 : 126;
    const a = x * 0.255;
    camera.position.set(
      Math.sin(a) * radius * Math.cos(angle),
      radius * Math.sin(angle),
      Math.cos(a) * radius * Math.cos(angle),
    );
    camera.lookAt(0, 0, 0);
    camera.updateMatrixWorld();
    uniforms.probe.value.y = focus;
    renderer.setRenderTarget(target);
    renderer.render(scene, camera);
    renderer.setRenderTarget(null);
    renderer.render(screen, ortho);
    if (shift > 0.0003 || resizePending || slow || !last) {
      // Keep each pin's publication fixed as the camera tilts. Use the
      // original projected x to align the picks with the timeline.
      const points = model.picks.map((p, i) => {
        const projected = p.clone().project(camera);
        return [0.5 + 0.5 * projected.x, 0.5 - 0.5 * projected.y, p.x, model.fractions[i]];
      });
      notify({ points, slow });
    }
    resizePending = false;
    last = t;
    if (shift + Math.abs(hover - focus) > 0.003) request();
  }
  function request() {
    if (!frame && active && !lost) frame = requestAnimationFrame(draw);
  }
  function size(state) {
    if (small !== state.small) {
      small = state.small;
      if (model) {
        scene.remove(model.mesh);
        model.mesh.geometry.dispose();
        model.mesh.material.dispose();
      }
      model = relief(small, uniforms);
      scene.add(model.mesh);
      uniforms.scalePin.value = small ? 0.818 : 1;
      uniforms.span.value = model.half;
      const h = small ? 13.25 : 14.95;
      camera.fov = (2 * Math.atan(h / (small ? 67 : 126)) * 180) / Math.PI;
      camera.aspect = model.half / h;
      camera.updateProjectionMatrix();
      const pitch = small ? 0.36 : 0.299,
        radius = small ? 67 : 126;
      camera.position.set(0, radius * Math.sin(pitch), radius * Math.cos(pitch));
      camera.lookAt(0, 0, 0);
      camera.updateMatrixWorld();
      model.fractions = model.picks.map((p) => clamp(0.5 + 0.5 * p.clone().project(camera).x, 0, 1));
    }
    if (target.width !== state.w || target.height !== state.h) {
      renderer.setSize(state.w, state.h, false);
      target.setSize(state.w, state.h);
    }
    blur.uniforms.px.value.set(1 / state.w, 1 / state.h);
    blur.uniforms.soften.value = clamp(state.h * 0.006, 1.1, 7);
    resizePending = true;
  }
  canvas.addEventListener('webglcontextlost', (e) => {
    e.preventDefault();
    lost = true;
    notify({ lost: true });
  });
  canvas.addEventListener('webglcontextrestored', () => {
    lost = false;
    resizePending = true;
    request();
  });
  return (state) => {
    if (state.active !== undefined) active = state.active;
    if (state.w) size(state);
    if (state.motion !== undefined) motion = state.motion;
    if (state.tilt) {
      [dx, dy] = state.tilt;
      resizePending = true;
    }
    if (state.hover !== undefined) {
      hover = state.hover === null ? 0 : 1;
      if (hover) uniforms.probe.value.x = state.hover;
    }
    request();
  };
}
if (typeof document === 'undefined') {
  let update;
  self.onmessage = ({ data }) => {
    try {
      if (data.canvas) update = pinScene(data.canvas, (payload) => self.postMessage(payload));
      update(data);
    } catch (error) {
      self.postMessage({ failure: String(error) });
      self.close();
    }
  };
}
