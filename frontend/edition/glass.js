import * as T from './three.module.min.js';

// A polished lip, a thick internal edge and two parallel faces. The side
// facets reflect the same studio lights as the faces, at different angles.
function plateGeometry() {
  const a = 2,
    b = 1.23,
    r = 0.26;
  const shape = new T.Shape();
  shape.moveTo(-a + r, -b);
  shape.lineTo(a - r, -b);
  shape.quadraticCurveTo(a, -b, a, -b + r);
  shape.lineTo(a, b - r);
  shape.quadraticCurveTo(a, b, a - r, b);
  shape.lineTo(-a + r, b);
  shape.quadraticCurveTo(-a, b, -a, b - r);
  shape.lineTo(-a, -b + r);
  shape.quadraticCurveTo(-a, -b, -a + r, -b);
  const geometry = new T.ExtrudeGeometry(shape, {
    depth: 0.148,
    bevelSize: 0.018,
    bevelThickness: 0.021,
    bevelSegments: 4,
    curveSegments: 16,
  });
  geometry.center();
  geometry.rotateX(-Math.PI / 2);
  return geometry;
}

function smokedGlass(i) {
  return new T.ShaderMaterial({
    uniforms: { hot: { value: 0 }, light: { value: 0 }, layer: { value: i } },
    transparent: true,
    side: T.DoubleSide,
    depthWrite: false,
    vertexShader: `
     varying vec3 local,N,world;
     void main(){
       local=position;
       world=(modelMatrix*vec4(position,1.)).xyz;
       N=mat3(modelMatrix)*normal;
       gl_Position=projectionMatrix*viewMatrix*vec4(world,1.);
     }`,
    fragmentShader: `
     uniform float hot,light,layer;
     varying vec3 local,N,world;
     float stripe(float x,float w){return exp(-x*x/(w*w));}
     void main(){
       float s=world.x+.25*world.z-.12*world.y;
       vec3 n=normalize(N);
       float face=step(.999,abs(n.y));
       float sparkle=stripe(s-.91,.024)+stripe(s-1.36,.21)+.86*stripe(s+.91,.021);
       float window=.47*stripe(s+.93,.52)+.81*stripe(s-1.1,.43);
       float block=smoothstep(-.8,-.77,s)*(1.-smoothstep(.98,1.,s));
       float edge=1.-smoothstep(0.,.06,min(2.-abs(local.x),1.23-abs(local.z)));
       float coat=.16+window*.55+.12*block+.08*light+.09*sin(world.z*3.3+layer*.9);
       float gleam=dot(n,normalize(vec3(.63,.42,.36)));
       float bevel=step(.02,abs(n.y))*(1.-face);
       float band=.18+.12*cos(45.*s)+.10*cos(19.*s+layer)+.1*sin(s*4.67);
       float glint=stripe(gleam-.67,.047)+.36*stripe(gleam-.49,.038);
       float wall=.05+band*.49+.33*window+.19*sparkle+glint*.25;
       float shade=mix(wall,coat,face);
       vec3 neutral=vec3(.037,.04,.055)+vec3(.91,.93,.98)*shade;
       vec3 ruby=vec3(.61,.046,.02)+vec3(.72,.14,.082)*shade;
       vec3 color=mix(neutral,ruby,hot);
       color*=mix(.68,1.,smoothstep(-.1,.07,local.y));
       color+=vec3(1.,.98,.93)*(.035*face*sparkle+.16*face*edge*window);
       color+=vec3(1.,.93,.82)*bevel*(.08+.42*window+.61*sparkle+.64*glint+.11*light);
       color+=vec3(1.,.97,.91)*stripe(local.y-.073,.005)*(.25+.53*window);
       float alpha=mix(.92,.42+.09*hot+.12*window+.18*edge,face);
       if(face>.5&&n.y>.9){
         vec2 grid=local.xz*8.;
         float d=length(fract(grid+.5)-.5);
         float dots=(1.-smoothstep(.043,.14,d))*step(abs(local.x),1.15)*step(abs(local.z),.71);
         color=mix(color,mix(vec3(1.,.98,.85),vec3(1.,.58,.43),hot),dots);
         alpha+=dots*.54;
       }
       if(!gl_FrontFacing)alpha*=.53;
       gl_FragColor=vec4(color,alpha);
     }`,
  });
}

export function glassStack(container, reduced, onSelect) {
  const canvas = container.querySelector('canvas');
  const gl = canvas.getContext('webgl2', { alpha: true, antialias: true });
  if (!gl) throw Error('WebGL2 unavailable');
  const renderer = new T.WebGLRenderer({ canvas, context: gl, alpha: true, antialias: true });
  renderer.setClearColor(0, 0);
  const scene = new T.Scene(),
    camera = new T.OrthographicCamera(-3, 3, 3, -3, 0.1, 40);
  camera.position.set(0, 6.15, 20);
  camera.lookAt(0, 0, 0);
  const geometry = plateGeometry();
  const meshes = Array.from({ length: 5 }, (_, i) => {
    const mesh = new T.Mesh(geometry, smokedGlass(i));
    mesh.renderOrder = 5 - i;
    mesh.userData.index = i;
    scene.add(mesh);
    return mesh;
  });
  let frame,
    previous = 0,
    selected = 2,
    over = -1,
    drag;
  let spread = 0.85,
    goal = 0.85,
    angle = 0.58,
    turn = 0.58;
  function schedule() {
    if (!frame) frame = requestAnimationFrame(paint);
  }
  function paint(now) {
    frame = null;
    if (!container.clientWidth) return;
    const k = reduced.matches || !previous ? 1 : Math.min(1, 1 - Math.exp(-(now - previous) / 95));
    previous = now;
    spread += k * (goal - spread);
    angle += k * (turn - angle);
    let change = Math.abs(spread - goal) + Math.abs(turn - angle);
    meshes.forEach((mesh, i) => {
      const { hot, light } = mesh.material.uniforms;
      const delta = Number(i === selected) - hot.value;
      hot.value += delta * k;
      light.value = Number(i === over);
      change += Math.abs(delta);
      mesh.position.set(-0.28 + hot.value * 0.64, (2 - i) * spread + 0.18, 0);
      mesh.rotation.y = angle - 0.11 * hot.value;
    });
    renderer.render(scene, camera);
    if (change > 0.002) schedule();
  }
  function resize() {
    const w = container.clientWidth,
      h = container.clientHeight;
    if (!w || !h) return;
    const ratio = Math.min(devicePixelRatio, 2);
    renderer.setSize(Math.round(w * ratio), Math.round(h * ratio), false);
    const frame = Math.max(6.18, (5.92 * h) / w);
    camera.top = frame / 2;
    camera.bottom = -frame / 2;
    camera.right = ((frame / 2) * w) / h;
    camera.left = -camera.right;
    camera.updateProjectionMatrix();
    schedule();
  }
  const ray = new T.Raycaster();
  function hit(e) {
    const rect = canvas.getBoundingClientRect();
    ray.setFromCamera(
      {
        x: (2 * (e.clientX - rect.left)) / rect.width - 1,
        y: 1 - (2 * (e.clientY - rect.top)) / rect.height,
      },
      camera,
    );
    return ray.intersectObjects(meshes, false)[0]?.object.userData.index ?? -1;
  }
  canvas.onpointerdown = (e) => {
    if (!e.isPrimary || e.button !== 0) return;
    drag = { x: e.clientX, y: e.clientY, id: e.pointerId, gap: goal, moved: false };
    canvas.setPointerCapture(e.pointerId);
  };
  canvas.onpointermove = (e) => {
    if (drag?.id === e.pointerId) {
      const dx = e.clientX - drag.x,
        dy = e.clientY - drag.y;
      drag.moved ||= Math.hypot(dx, dy) > 5;
      goal = T.MathUtils.clamp(drag.gap - (dy * 1.85) / container.clientHeight, 0.28, 1.04);
      turn = 0.58 + Math.tanh((dx * 3) / container.clientWidth) * 0.74;
    } else over = hit(e);
    canvas.style.cursor = drag ? 'grabbing' : over >= 0 ? 'pointer' : 'ns-resize';
    schedule();
  };
  canvas.onpointerup = (e) => {
    if (drag?.id !== e.pointerId || drag.moved) return;
    const index = hit(e);
    if (index >= 0) onSelect(index);
  };
  canvas.onlostpointercapture = () => {
    drag = null;
    canvas.style.cursor = '';
    schedule();
  };
  canvas.onpointerleave = () => {
    over = -1;
    schedule();
  };
  canvas.onwebglcontextrestored = resize;
  new ResizeObserver(resize).observe(container);
  return {
    select(index) {
      selected = index;
      resize();
    },
  };
}
