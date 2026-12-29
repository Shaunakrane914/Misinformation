import * as T from './three.module.min.js';

// Orthographic publication model. Axes are publication time, retained
// passage ordinal, and publisher lane. All dimensions use report data.
export function relief(box, rows, options) {
  const canvas=document.createElement('canvas');
  const gl=canvas.getContext('webgl2',{alpha:true,antialias:true});
  if(!gl)throw new Error('WebGL unavailable');
  const renderer=new T.WebGLRenderer({canvas,context:gl,alpha:true,antialias:true});
  const scene=new T.Scene(), camera=new T.OrthographicCamera(-1,1,1,-1,1,5000);
  const labels=document.createElement('canvas');
  labels.style.pointerEvents='none';
  const ctx=labels.getContext('2d');
  const tip=document.createElement('div');
  tip.hidden=true;tip.className='plot-tip';
  canvas.setAttribute('aria-label','Publication model. Drag to turn. Select a passage, or use Table to read the records.');
  box.replaceChildren(canvas,labels,tip);
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  const {group,excluded}=options;
  const lanes=[...new Set(rows.map(r=>r.publisher))].sort((a,b)=>a.localeCompare(b));
  const times=rows.map(r=>Date.parse(r.date));
  const first=Math.min(...times),last=Math.max(...times),span=last-first;
  const format=new Intl.DateTimeFormat('en-GB',span>=86400000?
    {day:'numeric',month:'short',timeZone:'UTC'}:{hour:'2-digit',minute:'2-digit',timeZone:'UTC'});
  const lane=(i)=>lanes.length<2?0:390*(i/(lanes.length-1)-.5);
  const points=rows.map((row,i)=>{
    const x=span?820*((times[i]-first)/span-.5):0;
    const z=lane(lanes.indexOf(row.publisher));
    const levels=row.passages.slice(0,12);
    return {x,z,row,levels,off:excluded&&group.has(row.id)};
  });
  const high=Math.max(...points.map(p=>p.levels.length),1);
  const step=Math.min(25,185/high);
  const width=Math.min(35,Math.max(9,1300/rows.length));
  const depth=Math.min(23,240/lanes.length);
  const floor=new T.GridHelper(1,16,0x77777d,0x515158);
  floor.scale.set(820,1,390);
  floor.material.transparent=true;floor.material.opacity=.34;
  scene.add(floor);
  const laneLines=[];
  for(let i=0;i<lanes.length;i+=Math.max(1,Math.ceil(lanes.length/16))){
    laneLines.push(new T.Vector3(-410,0,lane(i)),new T.Vector3(410,0,lane(i)));
  }
  const paths=new T.LineSegments(new T.BufferGeometry().setFromPoints(laneLines),new T.LineBasicMaterial({color:0x77777e}));
  scene.add(paths);
  const plates=[], anchors=[];
  for(const point of points){
    const {x,z,row,levels}=point;
    anchors.push({point,row,index:-1,pos:new T.Vector3(x,1,z)});
    levels.forEach((p,i)=>plates.push({point,row,index:i,passage:p,pos:new T.Vector3(x,(i+1)*step,z)}));
  }
  const objects=[...anchors,...plates];
  const plane=new T.BoxGeometry(1,1,1);
  const mesh=new T.InstancedMesh(plane,new T.MeshStandardMaterial({roughness:.36,metalness:.24}),objects.length*2);
  mesh.frustumCulled=false;scene.add(mesh);
  const key=new T.DirectionalLight(0xfffdf8,2.55);
  key.position.set(50,300,130);scene.add(key);
  const rim=new T.DirectionalLight(0xffad9e,2.5);
  rim.position.set(-100,50,-260);scene.add(rim);
  scene.add(new T.HemisphereLight(0xeef1ff,0x787a86,1.46));
  const m=new T.Object3D(),color=new T.Color();
  let selected=options.selected, selectedPass=options.pass||0;
  let w,h,ratio,drag,hovered,frame,dead=false;
  const state=options.camera;
  const clamp=T.MathUtils.clamp;
  const rad=T.MathUtils.degToRad;
  let start=state.opened||reduced.matches?0:performance.now();
  state.opened=true;
  const V=new T.Vector3();
  function screen(v){
    V.copy(v).project(camera);
    return [(1+V.x)*w/2,(1-V.y)*h/2];
  }
  function block(i,x,y,z,a,b,c,tone){
    m.position.set(x,y,z);m.scale.set(a,b,c);m.updateMatrix();
    mesh.setMatrixAt(i,m.matrix);mesh.setColorAt(i,color.set(tone));
  }
  function update(){
    const q=options.query?.toLowerCase();
    let n=0;
    for(const obj of objects){
      const {point,row,index,pos,passage}=obj;
      const active=selected===row||(selected?.id&&selected.id===row.id);
      const hit=passage&&q?passage.text.toLowerCase().indexOf(q):-1;
      const stance=passage&&options.roles?.get(passage);
      const match=options.groupMode?group.has(row.id):options.claimMode?Boolean(stance):q?hit>=0||index<0&&options.match(row):true;
      obj.bright=match;
      const focus=active&&index===selectedPass||obj===hovered;
      const tone=point.off?0x26262b:focus?0xfffdec:!match?0x393a40:stance==='Contradicts'?0xf34755:
        stance?0x60d5b1:q?0xff6648:active?0xed485a:group.has(row.id)?0xff6951:0xc3c4ca;
      const {x,y,z}=pos;
      if(index<0){
        block(n++,x,y,z,width*.75,2,5,tone);
        if(point.levels.length)block(n++,x,step*point.levels.length/2,z,1.1,step*point.levels.length,1.1,point.off?0x28282d:0x8b8c91);
      }else{
        block(n++,x,y,z,width,point.off?1.1:3.3,point.off?2:depth,tone);
        if(!point.off&&hit>=0&&!options.claimMode)
          block(n++,x+width*(hit/passage.text.length-.5),y+3,z,2.7,6,depth+3,0xffffff);
      }
    }
    mesh.count=n;mesh.instanceMatrix.needsUpdate=true;mesh.instanceColor.needsUpdate=true;
  }
  function label(text,x,y,tone,align='center'){
    ctx.font='11px ui-monospace,monospace';ctx.textAlign=align;
    ctx.lineWidth=4;ctx.strokeStyle='#141416';ctx.strokeText(text,x,y);ctx.fillStyle=tone;ctx.fillText(text,x,y);
  }
  function render(){
    frame=0;
    if(dead||!w||!h)return;
    const fraction=start?Math.min(1,(performance.now()-start)/440):1;
    const ease=1-(1-fraction)**3;
    const yaw=rad(state.yaw)*ease, pitch=rad(90+(state.pitch-90)*ease);
    const cx=state.center||0,cy=high*step*.29;
    camera.position.set(cx+1700*Math.sin(yaw)*Math.cos(pitch),cy+1700*Math.sin(pitch),1700*Math.cos(yaw)*Math.cos(pitch));
    camera.lookAt(cx,cy,0);
    const scale=Math.min((w-42)/990,(h-75)/(Math.sin(pitch)*(390+820*Math.abs(Math.sin(yaw)))+high*step*Math.cos(pitch)+32))*state.zoom;
    camera.left=-w/(2*scale);camera.right=-camera.left;camera.top=h/(2*scale);camera.bottom=-camera.top;
    camera.updateProjectionMatrix();camera.updateMatrixWorld();
    renderer.render(scene,camera);
    ctx.setTransform(ratio,0,0,ratio,0,0);ctx.clearRect(0,0,w,h);
    for(const obj of objects)obj.xy=screen(obj.pos);
    const tickCount=w<460?3:5;
    for(let i=0;i<=tickCount;i++){
      if(!span&&i)break;
      const [x,y]=screen(new T.Vector3(span?820*(i/tickCount-.5):0,0,210));
      if(x>=21&&x<=w-21)label(format.format(first+span*i/tickCount),x,Math.min(h-10,y+14),'#dadbde');
    }
    for(const p of anchors){
      if(!p.point.off)continue;
      const [x,y]=p.xy;
      ctx.strokeStyle='#bbbcc4';ctx.strokeRect(x-4,y-2,8,4);
      ctx.beginPath();ctx.moveTo(x-5,y+4);ctx.lineTo(x+5,y-4);ctx.stroke();
    }
    const focus=hovered||objects.find(o=>o.index===selectedPass&&(o.row===selected||o.row.id&&o.row.id===selected?.id))||
      anchors.find(o=>o.row===selected||o.row.id&&o.row.id===selected?.id);
    if(focus){
      const [x,y]=focus.xy;
      const shift=x>w*.55?-1:1;
      const dx=clamp(x+shift*32,20,w-20),dy=clamp(y-45,36,h-65);
      ctx.lineWidth=1.5;ctx.strokeStyle='#ff8872';ctx.beginPath();ctx.arc(x,y,6,0,Math.PI*2);ctx.stroke();
      ctx.beginPath();ctx.moveTo(x,y-7);ctx.lineTo(dx,dy);ctx.stroke();
      label(focus.row.publisher.slice(0,20),dx,dy-5,'#fbfbff',shift<0?'right':'left');
    }
    label(lanes.length+' publisher lanes',16,21,'#c6c7c9','left');
    label(Math.round(T.MathUtils.radToDeg(pitch))+'°',w-14,21,'#c6c7c9','right');
    if(fraction<1)request();
  }
  function request(){if(!frame&&!dead)frame=requestAnimationFrame(render)}
  function resize(){
    w=box.clientWidth;h=box.clientHeight;
    if(!w||!h)return;
    ratio=Math.min(2,devicePixelRatio);renderer.setPixelRatio(ratio);renderer.setSize(w,h,false);
    labels.width=w*ratio;labels.height=h*ratio;request();
  }
  function hit(e){
    const r=canvas.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top;
    const radius=e.pointerType==='touch'?18:9;
    return objects.filter(o=>o.xy&&!o.point.off).map(o=>({o,d:Math.hypot(x-o.xy[0],y-o.xy[1])}))
      .filter(a=>a.d<radius).sort((a,b)=>a.d-b.d).map(a=>a.o);
  }
  function adjust(yaw,pitch){
    start=0;state.yaw=clamp(yaw,-28,28);state.pitch=clamp(pitch,22,65);request();
  }
  canvas.style.touchAction='none';
  canvas.onpointerdown=e=>{
    canvas.setPointerCapture(e.pointerId);
    drag={x:e.clientX,y:e.clientY,...state};
  };
  canvas.onpointermove=e=>{
    if(drag){
      tip.hidden=true;
      if(Math.hypot(e.clientX-drag.x,e.clientY-drag.y)>5)
        adjust(drag.yaw+(e.clientX-drag.x)/5,drag.pitch+(e.clientY-drag.y)/4);
      return;
    }
    const item=hit(e)[0];
    if(item!==hovered){hovered=item;update();request()}
    tip.hidden=!item;
    if(item){
      tip.textContent=format.format(Date.parse(item.row.date))+' · '+(item.passage?'Passage '+(item.index+1):'Record')+' · '+(item.passage?.text||item.row.title).slice(0,84);
      tip.style.left=clamp(e.offsetX+12,0,Math.max(0,w-tip.offsetWidth))+'px';
      tip.style.top=Math.max(0,e.offsetY-tip.offsetHeight-12)+'px';
    }
  };
  canvas.onpointerup=e=>{
    const pressed=drag&&Math.hypot(e.clientX-drag.x,e.clientY-drag.y)<6;drag=null;
    if(!pressed)return;
    const choices=hit(e);
    if(choices.length>1)options.choose(choices);
    else if(choices.length)options.onSelect(choices[0].row,true,choices[0].index);
  };
  canvas.onpointercancel=()=>{drag=null};
  canvas.onpointerleave=()=>{hovered=null;tip.hidden=true;update();request()};
  function zoom(d){
    state.zoom=clamp(state.zoom*d,.8,3.5);
    const focus=points.find(p=>p.row===selected||p.row.id&&p.row.id===selected?.id);
    state.center=(focus?.x||0)*Math.max(0,1-1/state.zoom);
    request();
  }
  function reset(){state.zoom=1;state.center=0;adjust(-14,32)}
  canvas.ondblclick=reset;
  const observer=new ResizeObserver(resize);
  observer.observe(box);update();resize();
  return {
    select(row,pass=0){selected=row;selectedPass=pass;update();request()},
    search(q){options.query=q;update();request()},
    rotate(dir){adjust(state.yaw+dir*7,state.pitch)},
    raise(dir){adjust(state.yaw,state.pitch+dir*8)},
    zoom,reset,
    dispose(){
      dead=true;observer.disconnect();cancelAnimationFrame(frame);
      for(const obj of [mesh,floor,paths]){obj.geometry.dispose();obj.material.dispose()}
      mesh.dispose();renderer.dispose();renderer.forceContextLoss();
    }
  };
}
