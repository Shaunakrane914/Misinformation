import { segments, sides } from './signal-form.js';

export const vertex = `#version 300 es
precision highp float;
precision highp int;
uniform highp sampler2D surface;
uniform highp sampler2DShadow shadowMap;
uniform mat3 basis;
uniform int pass;
uniform vec2 viewport, mouse, shift;
uniform float time, span, split, apart, activity, focus;
uniform int density;
uniform vec3 press;
out vec3 norm, point, coat;
out vec2 uv;
out vec4 speck;
out float band, blocked;
flat out int strand;
const int N=${segments}, M=${sides};
const vec3 key=vec3(-.48,.8,.36);
const vec3 right=vec3(.6,0.,.8);
const vec3 up=vec3(.64,.6,-.48);
vec3 lightSpace(vec3 p){return vec3(dot(p,right),dot(p,up),-dot(p,key))*.326+.5;}
float hash(uint x){
 x ^= x >> 16; x *= 0x7feb352du;
 x ^= x >> 15; x *= 0x846ca68bu;
 x ^= x >> 16;
 return float(x)/4294967296.;
}
vec4 cell(ivec2 st){return texelFetch(surface,st,0);}
float soft(float x){return exp(-x*x);}
void main(){
 int id=gl_VertexID;
 uint seed=uint(id)*11u;
 bool mote=pass==2;
 int lane=mote?id/density:0;
 bool dust=lane>=M*2;
 float g=hash(seed+4u);
 float h=hash(seed+2u);
 float rnd=hash(seed+7u);
 float charge=hash(seed+5u);
 vec2 st;
 if(mote){
   float s=(float(id%density)+g)/float(density);
   float v=fract((float(lane)+.47+(.31+charge*.5)*(h-.5))/float(2*M));
   // Adjacent layers slide at slightly different rates on the closed orbit.
   s=fract(s+time*(.007+.003*sin(6.283*v)));
   if(dust)v=h;
   st=vec2(v*float(M),s*float(N));
 }else st=vec2(float(id%(M+1)),float(id/(M+1)));
 ivec2 grid=ivec2(st);
 strand=(grid.x/16)%6;
 vec3 p;
 if(!mote){
   vec4 q=cell(grid);
   p=q.xyz;
   band=q.w;
   ivec2 l=ivec2(grid.x==0?M-1:grid.x-1,grid.y);
   ivec2 r=ivec2(grid.x==M?1:grid.x+1,grid.y);
   ivec2 back=ivec2(grid.x,max(0,grid.y-1));
   ivec2 next=ivec2(grid.x,min(N,grid.y+1));
   if(apart>.01){
      int start=(grid.x/16)*16;
      l.x=start+((grid.x+15)%16);
      r.x=start+((grid.x+1)%16);
   }
   vec3 du=cell(next).xyz-cell(back).xyz;
   vec3 dv=cell(r).xyz-cell(l).xyz;
   norm=normalize(basis*cross(du,dv));
 }else{
   grid=clamp(grid,ivec2(0),ivec2(M-1,N-1));
   vec2 k=st-vec2(grid);
   int rightEdge=apart>.01&&grid.x%16==15 ? grid.x-15 : grid.x+1;
   vec4 a=cell(grid),b=cell(ivec2(rightEdge,grid.y)),c=cell(grid+ivec2(0,1)),d=cell(ivec2(rightEdge,grid.y+1));
   vec4 samplePoint=mix(mix(a,b,k.x),mix(c,d,k.x),k.y);
   p=samplePoint.xyz;
   band=samplePoint.w;
   norm=normalize(basis*cross(mix(c.xyz-a.xyz,d.xyz-b.xyz,k.x),mix(b.xyz-a.xyz,d.xyz-c.xyz,k.y)));
 }
 uv=st/vec2(float(M),float(N));
 vec3 w=basis*p;
 if(pass==0){
   gl_Position=vec4(lightSpace(w)*2.-1.,1.);
   return;
 }
 float wave=0.,sweep=0.;
 if(mote){
   // A travelling pressure front in projected space. The solid surface
   // stays in place so strand picking and citation anchors remain exact.
   vec2 screen=w.xy/(1.-w.z*.23);
   vec2 delta=screen-mouse;
   float radius=length(delta);
   float age=clamp(time-press.z,0.,1.25);
   wave=soft((length(screen-press.xy)-age*1.65)*10.)*(1.-age*.8);
   sweep=soft((radius-.15)*9.)*activity;
   w.xy+=delta*(sweep*.48)+wave*(screen-press.xy)*.12;
   w.z+=wave*.165;
   vec3 poles=vec3(hash(seed+1u),hash(seed+8u),hash(seed+6u))-.5;
   float drift=.008+.018*rnd*rnd;
   if(dust){
     drift=.075+.52*charge*charge;
     poles+=.16*vec3(sin(time*.7+h*75.),sin(time+g*29.),cos(time*.8+17.*h));
   }
   w+=poles*drift+norm*(.004+.012*g*g*g);
   w+=sweep*(.054+.076*rnd)*normalize(poles+.62*norm);
   w.z+=.0025;
 }
 vec3 sc=lightSpace(w+norm*.005);
 blocked=texture(shadowMap,vec3(sc.xy,sc.z-.0024));
 point=w;
 float lens=1.-w.z*.23;
 gl_Position=vec4(w.xy*span/viewport+shift*lens,-.48*w.z,lens);
 if(mote){
   float strength=dot(norm,key)*.5+.5;
   float edge=pow(1.-abs(norm.z),2.);
   float beam=pow(max(0.,cos(uv.y*6.283-time*.62)),16.);
   float glow=.52+.6*strength+.26*edge;
   float dotSize=.92+2.18*rnd*rnd+.64*charge+.81*sweep;
   if(dust)dotSize=.48+3.15*rnd*rnd*rnd;
   float blur=smoothstep(.24,1.4,abs(w.z-focus))*(dust?2.9:1.43);
   gl_PointSize=max(1.12,(dotSize+blur)*clamp(span/730.,.74,2.45)/lens);
   float brightness=(.36+.93*h)*glow*(.68+.46*beam+.54*sweep);
   brightness*=(.47+.53*blocked)*(.86+.24*w.z);
   float warm=step(.52,band);
   coat=mix(vec3(1.,.967,.921),vec3(1.24,.081,.023),warm)*brightness;
   coat+=vec3(1.,.39,.17)*(wave*1.55+sweep*.48);
   gl_PointSize+=1.8*wave;
   speck=vec4(rnd,blur,dust?.45:.96,beam);
   if(split>.33&&band>.08&&band<.92)gl_PointSize=0.;
 }
}`;

export const fragment = `#version 300 es
precision highp float;
precision highp int;
uniform int pass;
uniform float time, split, apart;
in vec3 norm, point, coat;
in vec2 uv;
in vec4 speck;
in float band,blocked;
flat in int strand;
uniform int selected, sourceCount;
out vec4 result;
float strip(float x,float width){float a=x/width;return exp(-a*a);}
float hash(vec2 p){
 vec3 p3=fract(vec3(p.xyx)*.1031);p3+=dot(p3,p3.yzx+33.33);
 return fract((p3.x+p3.y)*p3.z);
}
void main(){
 // Map all faces of the same source together, even while the first
 // batch has fewer than six pages. Picking uses the same grouping.
 int source=strand%sourceCount;
 if(pass==3){
   result=vec4(float(source+1)*32./255.,0.,0.,1.);
   return;
 }
 bool highlight=selected==source;
 bool mute=selected>=0&&!highlight;
 if(split>.21&&band>.08&&band<.92)discard;
 if(pass==0){result=vec4(0.);return;}
 if(pass==2){
   vec2 sphere=(gl_PointCoord-.5)*2.;
   float d=dot(sphere,sphere);
   if(d>=1.)discard;
   float z=sqrt(1.-d);
   vec3 n=vec3(sphere.x,-sphere.y,z);
   float spec=pow(max(0.,dot(n,vec3(-.34,.49,.802))),14.);
   float rim=pow(1.-z,2.);
   float key=.34+.55*z+.26*dot(n,vec3(-.36,.67,.64));
   vec3 c=coat*(key+.74*rim+spec)+vec3(1.,.84,.71)*spec*.62;
   c+=coat*speck.w*.23;
   float alpha=speck.z*(1.-smoothstep(.55-.27*speck.y,1.,d))/(1.+.56*speck.y);
   result=vec4(c*(highlight?1.4:1.),mute?alpha*.18:alpha);
   return;
 }
 vec3 N=normalize(norm);
 vec3 eye=normalize(vec3(0.,0.,4.348)-point);
 N=faceforward(N,-eye,N);
 float facing=dot(eye,N);
 float edge=pow(1.-clamp(facing,0.,1.),2.6);
 vec3 R=reflect(-eye,N);
 float sky=strip(R.y-.61+.15*R.x,.21);
 float panel=strip(R.x+.68+.32*R.z,.135);
 float knife=strip(R.y-.76*R.x+.28,.052);
 float fill=max(0.,dot(N,vec3(-.48,.8,.36)));
 float reflection=(.62*sky+.43*panel+.25*knife+.32*edge);
 float occlusion=.31+.69*blocked;
 float striae=uv.x*192.+.21*sin(uv.y*31.4159+.2*time);
 float hair=cos(striae*6.283)*exp(-min(8.,fwidth(striae)*2.));
 float grain=hash(floor(uv*vec2(986.,2016.)));
 float light=(.063+.135*fill+reflection)*occlusion;
 vec3 silver=vec3(.78,.776,.77)*light+vec3(.011,.013,.017);
 silver+=vec3(.15,.12,.10)*reflection*panel;
 float pulse=pow(max(0.,cos(uv.y*6.283-time*.62)),13.);
 vec3 red=vec3(.29,.019,.011)*(.36+occlusion)+vec3(.91,.042,.008)*(light+edge*.25+.36*pulse);
 red+=vec3(.41,.25,.18)*pow(reflection,2.)*occlusion;
 float accent=strip(abs(uv.x-.745)-.091,.009)*(1.-apart);
 vec3 color=mix(silver,red,smoothstep(.28,.65,band));
 float strut=fract(uv.y*80.);
 float groove=1.-smoothstep(.023,.075,min(strut,1.-strut));
 color*=1.-.31*groove*apart;
 color+=vec3(.28,.25,.23)*strip(strut-.074,.026)*apart*reflection;
 color+=vec3(.28,.017,.004)*accent*occlusion;
 color*=.88+.18*hair+.24*grain;
 color*=.79+.23*point.z;
 if(mute)color*=.26;
 if(highlight){
   float trace=pow(max(0.,cos(uv.y*6.283-time*1.42)),20.);
   color+=mix(vec3(.23,.224,.211),vec3(.21,.05,.016),band)*(.65+edge+.9*trace);
 }
 result=vec4(color,1.);
}`;
