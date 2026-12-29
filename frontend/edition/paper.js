// Original broadsheet texture. The photograph and the text belong to the
// fictional case; neither is ever passed to a research request.
const W=1440,H=1760;
function printPage(canvas,photo,filing=false){
  canvas.width=W;canvas.height=H;
  const ctx=canvas.getContext('2d',{willReadFrequently:true});
  const ink='#1d2123',pencil='#b52235';
  ctx.fillStyle=filing?'#fcf0d1':'#f1e7d3';ctx.fillRect(0,0,W,H);
  const line=(x,y,w,h=2,c=ink)=>{ctx.fillStyle=c;ctx.fillRect(x,y,w,h)};
  function type(text,x,y,font,width=1310,color=ink){
    ctx.fillStyle=color;ctx.font=font;ctx.fillText(text,x,y,width)
  }
  function underline(x,y,w){
    ctx.strokeStyle=pencil;ctx.lineCap='round';
    for(let i=0;i<3;i++){
      ctx.beginPath();ctx.moveTo(x+9*i,y+3*i);
      ctx.quadraticCurveTo(x+w*.42,y-15+i*7,x+w-i*15,y-4*i);
      ctx.lineWidth=8-i;ctx.stroke();
    }
  }
  function paragraph(text,x,y,max,size=28){
    ctx.font=size+'px Georgia,serif';
    ctx.fillStyle=ink;
    let row='';
    for(const word of text.split(' ')){
      if(ctx.measureText(row+' '+word).width>max){
        ctx.fillText(row,x,y,max);row='';y+=size*1.15;
      }
      row+=(row?' ':'')+word;
    }
    ctx.fillText(row,x,y,max);
    return y+size*1.5;
  }
  if(filing){
    type('VEYRA ENERGY',105,165,'bold 60px Georgia');
    type('EXCHANGE FILING     /     14 MAY 2026',760,165,'26px monospace',580);
    line(100,202,1240,3);
    type('Notice of agreement',105,355,'bold 95px Georgia');
    type('To the Board and our shareholders,',105,470,'42px Georgia');
    paragraph('Veyra Energy has signed an agreement to acquire Kestrel Storage for up to ₹4,800 crore. The agreement is',105,605,1200,54);
    type('subject to approval.',102,891,'italic 112px Georgia');
    underline(100,923,875);
    line(100,1084,1220);
    type('ISSUER UPDATE     /     16:40 UTC',105,1204,'34px monospace');
    type('Approval remains pending.',105,1330,'bold 74px Georgia');
    type('Closing will be announced separately.',105,1411,'44px Georgia');
    type('AEGIS   /   FICTIONAL EXAMPLE',105,1636,'28px monospace');
  }else{
    type('BUSINESS',65,82,'bold 32px Arial');
    type('THURSDAY, 14 MAY 2026',543,82,'28px Georgia');
    type('FICTIONAL EDITION',1096,82,'bold 26px Arial',278);
    line(65,105,1310,4);
    ctx.textAlign='center';
    type('The Daily Ledger',720,292,'bold 189px Georgia',1320);
    ctx.textAlign='left';
    line(65,328,1310,9);line(65,346,1310,2);
    type('Veyra completes',65,502,'bold 166px Georgia',1280);
    type('Kestrel acquisition',65,657,'bold 161px Georgia',1300);
    const measure=ctx.measureText('Veyra ').width;
    underline(65+Math.min(475,measure),524,740);
    line(65,715,1310);
    type('ENERGY   /   MARKET REPORT',65,771,'bold 26px Arial');
    type('By the business desk',1115,771,'italic 28px Georgia',260);
    ctx.drawImage(photo,65,812,905,604);
    type('The proposed transaction would add battery storage capacity to the group.',65,1457,'italic 25px Georgia',905);
    line(998,811,2,858);
    let y=paragraph('Veyra Energy has completed the acquisition of Kestrel Storage, according to reports circulating on Thursday afternoon.',1027,840,348,32);
    y=paragraph('The proposed acquisition would add storage capacity to the group. Kestrel supplies battery storage to regional utilities.',1027,y+14,348,30);
    paragraph('The announcement specifies an upper limit of ₹4,800 crore. The final price is linked to conditions in the agreement.',1027,y+14,348,30);
    line(65,1485,905);
    paragraph('The companies announced the agreement on Thursday morning. An exchange filing set out the proposed terms. Existing supply contracts will stay in place during the review.',65,1532,427,27);
    paragraph('Further details of the regulatory timetable will be set out in a separate notice. The issuer expects to give a further update to shareholders after the next board meeting.',529,1532,440,27);
  }
  // A fine stock grain and the compressed central fold are part of the paper.
  const pixels=ctx.getImageData(0,0,W,H);
  let seed=145;
  for(let y=0;y<H;y++){
    const fold=filing?0:Math.exp(-Math.abs(y-H*.52)/14)*(y>H*.52?12:-28);
    for(let x=0;x<W;x++){
      seed=(Math.imul(seed,1664525)+1013904223)>>>0;
      const grain=fold+((seed>>>24)-128)*.135;
      const k=4*(y*W+x);
      for(let j=0;j<3;j++)pixels.data[k+j]+=grain;
    }
  }
  ctx.putImageData(pixels,0,0);
}

export async function installPaper(){
  const still=document.querySelector('#print'),canvas=document.querySelector('#curl');
  const cover=document.querySelector('#cover'),photo=document.querySelector('#plate'),handle=document.querySelector('.peel');
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  await photo.decode();
  printPage(still,photo);
  still.classList.add('printed');
  if(reduced.matches||navigator.connection?.saveData)return;
  const T=await import('./three.module.min.js');
  const gl=canvas.getContext('webgl2',{alpha:true,antialias:true});
  if(!gl)return;
  const renderer=new T.WebGLRenderer({canvas,context:gl,alpha:true,antialias:true});
  renderer.shadowMap.enabled=true;
  renderer.shadowMap.type=T.PCFSoftShadowMap;
  const scene=new T.Scene(),camera=new T.OrthographicCamera(-4,4,4,-4,.1,80);
  camera.position.set(0,0,16);
  const key=new T.DirectionalLight(0xfff2ce,2.19);
  key.position.set(-3,5,16);key.castShadow=true;
  Object.assign(key.shadow.camera,{left:-6,right:6,top:6,bottom:-6,near:.1,far:35});
  key.shadow.mapSize.set(1024,1024);key.shadow.bias=-.0005;key.shadow.normalBias=.009;key.shadow.radius=5;
  scene.add(key,new T.HemisphereLight(0xfff5eb,0xd8aca1,1.58));
  const group=new T.Group();scene.add(group);
  const desk=new T.Mesh(new T.PlaneGeometry(25,25),new T.ShadowMaterial({opacity:.086}));
  desk.position.z=-.43;desk.receiveShadow=true;scene.add(desk);
  const filing=document.createElement('canvas');printPage(filing,photo,true);
  function stock(source){
    const texture=new T.CanvasTexture(source);
    texture.colorSpace=T.SRGBColorSpace;texture.anisotropy=4;
    return new T.MeshStandardMaterial({map:texture,side:T.DoubleSide,roughness:.97});
  }
  const print=stock(still),notice=stock(filing);
  const paperWidth=5.1,paperHeight=paperWidth*H/W;
  const sheets=[];
  for(let i=0;i<8;i++){
    const edge=new T.Mesh(new T.PlaneGeometry(paperWidth,paperHeight,56,72),
      i===7?notice:new T.MeshStandardMaterial({color:i%2?0xc7c7bf:0xe8e7de,side:T.DoubleSide}));
    edge.receiveShadow=edge.castShadow=true;
    edge.position.set((i-7)*.011,(i-7)*.024,i*.012);
    edge.rotation.z=(i-7)*.014+.044;
    if(i===7){edge.rotation.z=.212;edge.position.set(-.17,.001,.084)}
    group.add(edge);
  }
  // A six-sided lacquer pencil. Its point sits off the type, along the
  // outer margin. It stays on the desk when the front page is lifted.
  const pencil=new T.Group();
  scene.add(pencil);
  pencil.rotation.z=-.34;
  pencil.position.set(2.78,-.90,.57);
  function part(top,bottom,length,y,color,facets=6,metal=0){
    const mesh=new T.Mesh(new T.CylinderGeometry(top,bottom,length,facets),
      new T.MeshStandardMaterial({color,roughness:metal?.32:.64,metalness:metal,flatShading:true}));
    mesh.position.y=y;
    mesh.receiveShadow=mesh.castShadow=true;pencil.add(mesh);
  }
  part(.074,.074,3.72,0,0xc01b30);
  part(.015,.074,.29,2.005,0xe7bb87);
  part(.002,.018,.083,2.191,0x921327);
  part(.074,.074,.018,-1.69,0xffce70,6,.45);
  part(.078,.078,.074,-1.86,0xfcc870,12,.38);
  part(.075,.075,.18,-1.98,0x38101a,12);
  part(.076,.067,.043,-2.09,0xb7152d,12);
  const geometry=new T.PlaneGeometry(paperWidth,paperHeight,84,114);
  const front=new T.Mesh(geometry,print);
  // Thin stock transmits a little of the ink through its reverse.
  const reverse=document.createElement('canvas');
  reverse.width=720;reverse.height=880;
  const ctx=reverse.getContext('2d');
  ctx.fillStyle='#e4e3dc';ctx.fillRect(0,0,720,880);
  ctx.globalAlpha=.085;ctx.drawImage(still,0,0,720,880);
  ctx.globalAlpha=1;
  for(let col=0;col<4;col++){
    for(let row=0;row<76;row++){
      ctx.fillStyle=row%17===0?'#8a8983':'#b8b7b0';
      ctx.fillRect(22+172*col,24+11*row,row%17===16?84:154-(row*11+col*7)%15,row%17===0?6:3);
    }
  }
  const back=new T.Mesh(geometry,stock(reverse));
  print.side=T.FrontSide;back.material.side=T.BackSide;
  front.castShadow=front.receiveShadow=back.castShadow=back.receiveShadow=true;group.add(front,back);
  const pos=geometry.attributes.position,vertices=pos.array.slice();
  const axisX=-.72,axisY=-Math.sqrt(1-axisX**2);
  const rest=.043;
  let lift=rest,targetLift=rest,angle=0,targetAngle=0,drag,frame,reveal=0,live=true;
  function bend(amount){
    const edge=3.13-amount*7.95,radius=.57+.15*amount;
    for(let i=0;i<pos.count;i++){
      const u=vertices[i*3],v=vertices[i*3+1],dist=Math.max(0,u*axisX+v*axisY-edge);
      const theta=Math.min(Math.PI*.96,dist/radius),tail=Math.max(0,dist-radius*Math.PI*.96);
      const shift=dist-radius*Math.sin(theta)-tail*Math.cos(theta);
      const crease=Math.exp(-Math.abs(v+.115)*8)*.058;
      const curve=.08*(u/2.55)**2+.02*Math.sin(v*2.6+u*.65);
      pos.setXYZ(i,u-shift*axisX,v-shift*axisY,.135+curve+crease+radius*(1-Math.cos(theta))+tail*Math.sin(theta));
    }
    pos.needsUpdate=true;geometry.computeVertexNormals();
  }
  function draw(){
    frame=0;if(!live||cover.hidden||reduced.matches)return;
    lift+=(targetLift-lift)*.18;angle+=(targetAngle-angle)*.14;
    const t=reveal?Math.min(1,(performance.now()-reveal)/680):0;
    const roll=t*t*(3-2*t);
    group.rotation.set(-.055+angle*.053,-.052+angle*.08,-.125+angle*.045);
    group.position.set(roll*.85,roll*.7,0);
    bend(lift+(1-lift)*roll);renderer.render(scene,camera);
    canvas.classList.add('ready');still.style.visibility='hidden';
    if(Math.abs(lift-targetLift)>.001||Math.abs(angle-targetAngle)>.001||(reveal&&t<1))request();
  }
  function request(){if(!frame)frame=requestAnimationFrame(draw)}
  function resize(){
    const w=canvas.clientWidth,h=canvas.clientHeight;if(!w||!h)return;
    const s=Math.min(w/7.1,h/8);
    camera.left=-w/2/s;camera.right=-camera.left;camera.top=h/2/s;camera.bottom=-camera.top;
    camera.updateProjectionMatrix();
    const ratio=Math.min(1.7,devicePixelRatio,1700/Math.max(w,h));
    renderer.setSize(w*ratio,h*ratio,false);request();
  }
  function move(e){
    if(cover.classList.contains('editing'))return;
    const rect=handle.getBoundingClientRect();
    targetAngle=(e.clientX-rect.left)/rect.width-.5;
    targetLift=drag?Math.max(rest,Math.min(.85,rest+(e.clientX-drag.x+drag.y-e.clientY)/rect.width*.85)):.078;
    request();
  }
  function release(){targetLift=rest;targetAngle=0;drag=null;request()}
  handle.addEventListener('pointerdown',e=>{
    if(e.button!==0)return;
    handle.setPointerCapture(e.pointerId);drag={x:e.clientX,y:e.clientY};move(e);
  });
  handle.addEventListener('pointermove',move);
  handle.addEventListener('pointerleave',()=>{if(!drag)release()});
  handle.addEventListener('pointercancel',release);
  handle.addEventListener('pointerup',e=>{
    if(drag&&Math.hypot(e.clientX-drag.x,e.clientY-drag.y)>10&&targetLift<.42){
      const suppress=e=>e.stopPropagation();
      handle.addEventListener('click',suppress,{once:true});
      setTimeout(()=>handle.removeEventListener('click',suppress),0);
    }
    if(targetLift>=.42)lift=targetLift;
    release();
  });
  cover.addEventListener('reveal',()=>{reveal=performance.now();request()});
  cover.addEventListener('reset',()=>{reveal=0;release()});
  canvas.addEventListener('webglcontextlost',()=>{live=false;still.style.visibility='';canvas.classList.remove('ready')});
  reduced.addEventListener('change',()=>{canvas.classList.remove('ready');still.style.visibility='';request()});
  new ResizeObserver(resize).observe(canvas);resize();
}
