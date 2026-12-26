// Where the pictures in this folder come from. Not part of the site: a drawing of the genie as distances, rendered once at 960 by 1200.
// part 0 is the genie, 1 the lamp; eyes 0 open, 1 shut, 2 on the message box; pal 0 is the jade one we use.
precision highp float;
uniform vec2 res; uniform vec2 off; uniform float part, eyes, pal; // part 0 genie, 1 lamp; eyes 0 open, 1 shut, 2 looking down left
#define PI 3.14159265
float smin(float a,float b,float k){float h=max(k-abs(a-b),0.)/k;return min(a,b)-h*h*k*.25;}
float ell(vec3 p,vec3 r){float k0=length(p/r),k1=length(p/(r*r));return k0*(k0-1.)/k1;}
float cap(vec3 p,vec3 a,vec3 b,float r1,float r2){vec3 pa=p-a,ba=b-a;float h=clamp(dot(pa,ba)/dot(ba,ba),0.,1.);return length(pa-ba*h)-mix(r1,r2,h);}
float tor(vec3 p,float R,float r){return length(vec2(length(p.xz)-R,p.y))-r;}
mat2 rot(float a){float c=cos(a),s=sin(a);return mat2(c,-s,s,c);}
vec2 U(vec2 a,vec2 b){return a.x<b.x?a:b;}
const vec3 H=vec3(.10,1.10,.03); const float Z=1.24;
// 1 skin 2 cloth cream 3 gold 4 white of eye 5 dark 6 gem 7 silver 8 vest 9 mouth 10 teeth
vec3 bez(float t){ // the smoke, from the waist down to the spout
  vec3 p0=vec3(.02,-.30,0),p1=vec3(.42,-.62,.05),p2=vec3(.38,-1.02,.12),p3=vec3(-.22,-.98,.1),p4=vec3(-.62,-1.05,.05),p5=vec3(-.77,-1.42,.02);
  float s=t*3.; if(s<1.)return mix(mix(p0,p1,s),mix(p1,(p1+p2)*.5,s),s); s-=1.;
  if(s<1.){vec3 a=(p1+p2)*.5,b=(p2+p3)*.5;return mix(mix(a,p2,s),mix(p2,b,s),s);} s-=1.;
  vec3 a=(p2+p3)*.5; return mix(mix(a,mix(p3,p4,.5),s),mix(mix(p3,p4,.8),p5,s),s);}
vec2 genie(vec3 p){
  // body
  float chest=ell(p-vec3(.04,.36,0),vec3(.50,.36,.31)), belly=ell(p-vec3(.02,-.06,.03),vec3(.36,.36,.29));
  float body=smin(chest,belly,.22);
  body=smin(body,length(p-vec3(-.46,.50,0))-.17,.16); body=smin(body,length(p-vec3(.56,.50,0))-.17,.16);
  float d=1e3; if(p.y<-.02){ float bt=0.,bd=1e3; for(int i=0;i<=26;i++){float t=float(i)/26.;float q=length(p-bez(t))-mix(.30,.028,pow(t,.62));if(q<bd){bd=q;bt=t;}}
    float st=.019; for(int i=0;i<6;i++){for(int j=0;j<2;j++){float t=clamp(bt+(j==0?st:-st),0.,1.);float q=length(p-bez(t))-mix(.30,.028,pow(t,.62));if(q<bd){bd=q;bt=t;}}st*=.5;}
    vec3 c=bez(bt),tg=normalize(bez(min(bt+.01,1.))-bez(max(bt-.01,0.))+1e-5),o=p-c,sx=normalize(cross(tg,vec3(0,0,1))); float an=atan(o.z,dot(o,sx)); d=(bd+.020*sin(an*2.+bt*15.)*smoothstep(.02,.2,bt)*smoothstep(1.,.55,bt))*.85; }
  body=smin(body,d,.12);
  // arms: one on the hip, one raised with the dish
  float a1=cap(p,vec3(-.50,.50,0),vec3(-.88,.10,.02),.145,.115); a1=smin(a1,cap(p,vec3(-.88,.10,.02),vec3(-.47,-.13,.24),.115,.075),.05);
  a1=smin(a1,ell(p-vec3(-.40,-.14,.27),vec3(.11,.075,.07)),.05);
  float a2=cap(p,vec3(.60,.50,0),vec3(.98,.12,.12),.145,.115); a2=smin(a2,cap(p,vec3(.98,.12,.12),vec3(1.08,.62,.24),.115,.072),.05);
  a2=smin(a2,ell(p-vec3(1.08,.71,.26),vec3(.13,.05,.11)),.06);
  for(int i=0;i<4;i++){float k=float(i);a2=smin(a2,cap(p,vec3(1.02+.045*k,.71,.32),vec3(.98+.075*k,.765,.40),.030,.022),.025);}
  float skin=smin(body,min(a1,a2),.07);
  // head
  vec3 h=(p-H)/Z; float s=abs(h.x); vec3 m=vec3(s,h.yz);
  float hd=ell(h,vec3(.285,.33,.29)); hd=smin(hd,ell(h-vec3(0,-.17,.05),vec3(.215,.19,.21)),.12);
  hd=smin(hd,ell(m-vec3(.15,-.075,.20),vec3(.095,.08,.075)),.07);          // cheeks
  hd=smin(hd,ell(h-vec3(0,-.045,.315),vec3(.062,.058,.07)),.045); hd=smin(hd,cap(h,vec3(0,.07,.27),vec3(0,-.03,.32),.024,.036),.04); // nose
  hd=smin(hd,ell(m-vec3(.295,-.02,.0),vec3(.045,.085,.055)),.03);         // ears
  hd=smin(hd,cap(h,vec3(0,-.25,-.03),vec3(-.03,-.44,-.04),.12,.15),.07);
  hd=max(hd,-(ell(m-vec3(.108,.055,.285),vec3(.078,.074,.09))));           // sockets
  vec2 r=vec2(1e3,1.); vec2 keep=vec2(smin(skin,hd*Z,.06),1.);
  // smile under the moustache
  vec3 q=h-vec3(0,-.190,.248); q.y-=q.x*q.x*3.2; r=U(r,vec2(ell(q,vec3(.120,.050,.045)),9.)); r=U(r,vec2(ell(q-vec3(0,.016,.014),vec3(.104,.026,.036)),10.));
  // eyes
  if(eyes==1.){float lid=ell(m-vec3(.108,.052,.222),vec3(.080,.074,.076)); r=U(r,vec2(lid,1.)); vec3 e=m-vec3(.108,.030,.290); e.y+=.020-e.x*e.x*4.; r=U(r,vec2(ell(e,vec3(.066,.0085,.018)),5.));}
  else{ float w=length(m-vec3(.108,.052,.212))-.078; r=U(r,vec2(w,4.));
    vec3 lid=m-vec3(.108,.052,.212); float l=max(length(lid)-.088,-(lid.y*.92+lid.z*.10-(eyes==2.?.012:.034))); r=U(r,vec2(l,1.));}
  vec3 b=m-vec3(.120,.150,.285); b.y+=b.x*b.x*5.+b.x*.10-.010; r=U(r,vec2(ell(b,vec3(.088,.021,.028)),5.));
  // moustache with a curl, small beard
  float mo=cap(m,vec3(.012,-.115,.318),vec3(.10,-.135,.285),.024,.026); mo=smin(mo,cap(m,vec3(.10,-.135,.285),vec3(.195,-.105,.225),.026,.018),.02); mo=smin(mo,cap(m,vec3(.185,-.105,.240),vec3(.215,-.050,.262),.018,.010),.02);
  mo=max(mo,s-.188);
  mo=min(mo,cap(h,vec3(0,-.300,.215),vec3(.012,-.43,.215),.046,.012)); r=U(r,vec2(mo,5.));
  // turban: wound cloth
  vec3 t=h-vec3(0,.300,-.03); t.yz*=rot(-.16); float an=atan(t.x,t.z);
  float tb=ell(t,vec3(.375,.200,.355)); float side=smoothstep(-.10,.10,t.x+t.y*.35); float w1=t.y*46.-t.x*17.*(1.-abs(t.x)),w2=t.y*46.+t.x*17.*(1.-abs(t.x));
  tb-=.017*mix(abs(sin(w2*.5)),abs(sin(w1*.5)),side)-.010; float tp=ell(t-vec3(0,.140,-.03),vec3(.255,.165,.245)); tp-=.014*abs(sin((t.y*40.+t.x*9.)*.5))-.008;
  tb=smin(tb,tp,.03); r=U(r,vec2(tb*.62,2.));
  vec3 g=h-vec3(0,.315,.340); r=U(r,vec2(ell(g,vec3(.066,.082,.035)),3.)); r=U(r,vec2(ell(g-vec3(0,0,.022),vec3(.043,.057,.034)),6.));
  vec3 f=g-vec3(.015,.19,-.03); f.x-=f.y*f.y*.9; r=U(r,vec2(ell(f,vec3(.044,.155,.018))*.8,2.));
  r.x*=Z; r=U(keep,r); m=vec3(abs(p.x-H.x),p.yz-H.yz);
  // waistcoat, open in front
  float ve=smin(ell(p-vec3(.04,.36,0),vec3(.525,.375,.332)),ell(p-vec3(.02,-.02,.03),vec3(.385,.34,.315)),.2);
  float open=.10+.30*max(.62-p.y,0.)*.55; float cut=max(max(ve,open-abs(p.x-.04)-step(p.z,0.)*9.),max(p.y-.60,-.16-p.y));
  r=U(r,vec2(cut*.8,8.)); float hem=max(max(abs(ve)-.013,abs(abs(p.x-.04)-open-.012)-.016),max(p.y-.60,max(-.16-p.y,-p.z))); r=U(r,vec2(hem*.8,3.));
  // sash, bracelets, earrings
  vec3 w=p-vec3(.03,-.255,.02); w.xy*=rot(.06); w.z*=1.13; float sa=length(vec2(length(w.xz)-.325,w.y*.62))-.052; sa+=.008*sin(w.y*70.+atan(w.x,w.z)*3.); r=U(r,vec2(sa*.7,2.)); r=U(r,vec2(ell(p-vec3(.03,-.26,.375),vec3(.072,.066,.03)),3.));
  vec3 u1=normalize(vec3(.41,-.23,.22)),c1=p-vec3(-.60,-.058,.170); float h1=dot(c1,u1); r=U(r,vec2(max(length(c1-u1*h1)-.112,abs(h1)-.042)-.008,3.));
  vec3 u2=normalize(vec3(.10,.50,.12)),c2=p-vec3(1.058,.515,.215); float h2=dot(c2,u2); r=U(r,vec2(max(length(c2-u2*h2)-.104,abs(h2)-.042)-.008,3.));
  vec3 e=m-vec3(.385,-.185,.02); r=U(r,vec2(length(vec2(length(e.xy)-.050,e.z))-.0125,3.));
  // the covered dish
  vec3 c=p-vec3(1.07,.80,.27); r=U(r,vec2(max(length(c.xz)-.40+c.y*-.6,abs(c.y)-.012)-.010,7.)); vec3 k=c-vec3(0,.03,0); float dm=max(length(k*vec3(1.,1.04,1.))-.315,-k.y); r=U(r,vec2(dm,7.));
  r=U(r,vec2(tor(k-vec3(0,.012,0),.318,.014),3.)); r=U(r,vec2(min(length(k-vec3(0,.352,0))-.038,cap(k,vec3(0,.28,0),vec3(0,.34,0),.02,.014)),3.));
  return r;}
vec2 lamp(vec3 p){
  vec3 l=p-vec3(.26,-1.665,0); float an=atan(l.x/1.45,l.z); float b=ell(l,vec3(.60,.225,.40)); b-=.010*(.5+.5*cos(an*16.))*smoothstep(.02,-.14,l.y);
  b=smin(b,cap(p,vec3(-.12,-1.66,0),vec3(-.50,-1.615,0),.15,.088),.14); b=smin(b,cap(p,vec3(-.50,-1.615,0),vec3(-.765,-1.40,.01),.088,.052),.06);
  vec3 tp=p-vec3(-.778,-1.388,.01); tp.xy*=rot(-.88); b=min(b,tor(tp,.056,.017)); b=max(b,-(cap(p,vec3(-.72,-1.44,.01),vec3(-.80,-1.36,.01),.030,.050)));
  float o=smin(b,ell(l-vec3(0,-.215,0),vec3(.17,.10,.14)),.06); o=smin(o,ell(l-vec3(0,-.290,0),vec3(.33,.036,.24)),.03);
  o=min(o,ell(l-vec3(0,.215,0),vec3(.27,.105,.215))); vec3 rm=l-vec3(0,.190,0); rm.z*=1.24; o=min(o,tor(rm,.285,.021)); o=min(o,length(l-vec3(0,.355,0))-.048); o=smin(o,cap(l,vec3(0,.29,0),vec3(0,.40,0),.030,.012),.03);
  vec3 h=p-vec3(.955,-1.555,0); h.xy*=rot(.25); o=smin(o,length(vec2(length(h.xy*vec2(1.,.84))-.175,h.z))-.036,.05); o=smin(o,ell(p-vec3(1.07,-1.36,0),vec3(.075,.040,.05)),.05);
  vec2 r=vec2(o*.85,3.); r=U(r,vec2(ell(l-vec3(0,-.02,.385),vec3(.062,.062,.04)),6.)); vec3 g=l-vec3(0,-.02,.378); r=U(r,vec2(length(vec2(length(g.xy)-.074,g.z))-.013,3.)); return r;}
vec2 map(vec3 p){return part<.5?genie(p):lamp(p);}
vec3 nor(vec3 p){vec2 e=vec2(.0012,-.0012);return normalize(e.xyy*map(p+e.xyy).x+e.yyx*map(p+e.yyx).x+e.yxy*map(p+e.yxy).x+e.xxx*map(p+e.xxx).x);}
float sh(vec3 p,vec3 l){float t=.03,r=1.;for(int i=0;i<36;i++){float d=map(p+l*t).x;r=min(r,9.*d/t);t+=clamp(d,.02,.12);if(r<.01||t>2.2)break;}return clamp(r,0.,1.);}
float ao(vec3 p,vec3 n){float o=0.,s=1.;for(int i=0;i<5;i++){float h=.015+.075*float(i);o+=(h-map(p+n*h).x)*s;s*=.82;}return clamp(1.-1.35*o,0.,1.);}
vec3 env(vec3 d){float y=d.y; vec3 c=mix(vec3(.05,.035,.025),vec3(.34,.25,.16),smoothstep(-.5,.6,y)); c+=vec3(2.6,2.2,1.7)*smoothstep(.80,.96,dot(d,normalize(vec3(-.55,.62,.55)))); c+=vec3(1.5,.95,.42)*smoothstep(.80,.97,dot(d,normalize(vec3(.92,.18,.12)))); c+=vec3(.75,.62,.48)*smoothstep(.05,.0,abs(y-.18))*smoothstep(-.4,.7,-d.x); return c;}
float hash(vec3 p){return fract(sin(dot(p,vec3(12.99,78.23,37.72)))*43758.5);}
float noi(vec3 p){vec3 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);float n=0.;for(int k=0;k<8;k++){vec3 o=vec3(mod(float(k),2.),mod(floor(float(k)/2.),2.),floor(float(k)/4.));vec3 w=mix(1.-f,f,o);n+=hash(i+o)*w.x*w.y*w.z;}return n;}
void main(){
  vec2 uv=(gl_FragCoord.xy+off)/res; vec3 col=vec3(0); vec2 s=vec2(mix(-1.52,1.68,uv.x),mix(-2.04,1.96,uv.y));
  vec3 ro=vec3(s*.86+vec2(.02,-.006),6.),rd=normalize(vec3(s*.0235,-1.)); float t=4.6; vec2 r; bool hit=false;
  for(int i=0;i<190;i++){r=map(ro+rd*t);if(r.x<.0009){hit=true;break;}t+=r.x*.8;if(t>8.)break;}
  if(!hit){gl_FragColor=vec4(0);return;}
  vec3 p=ro+rd*t,n=nor(p),v=-rd; float m=r.y; vec3 L=normalize(vec3(-.55,.70,.62)),B=normalize(vec3(.90,.25,-.35));
  float a=ao(p,n),sd=sh(p+n*.006,L),df=max(dot(n,L),0.),wr=max((dot(n,L)+.45)/1.45,0.),fr=pow(1.-max(dot(n,v),0.),3.),rim=pow(max(dot(n,B),0.),1.5); vec3 R=reflect(rd,n);
  vec3 K=vec3(1.0,.90,.76)*1.42,F=vec3(.13,.13,.15); vec3 A; float gl=0.,sp=30.;
  vec3 S1=pal<.5?vec3(.018,.215,.200):pal<1.5?vec3(.64,.27,.07):vec3(.13,.20,.42), S2=pal<.5?vec3(.07,.46,.37):pal<1.5?vec3(.95,.52,.14):vec3(.30,.42,.75);
  if(m<1.5){A=mix(S2,S1,smoothstep(-1.3,.5,p.y)); gl=.22;sp=24.;}
  else if(m<2.5){A=vec3(.74,.64,.49);gl=.05;} else if(m<3.5)A=vec3(1.,.66,.26); else if(m<4.5){A=vec3(.93,.92,.88);gl=.8;sp=120.;
    vec3 h=(p-H)/Z; float sx=sign(h.x); vec2 lk=eyes==2.?vec2(-.030,-.034):vec2(-.004,-.006); vec2 e=vec2(h.x-sx*.108,h.y-.052)-lk; float d=length(e); A=mix(vec3(.35,.17,.05),A,smoothstep(.044,.048,d)); A=mix(vec3(.02),A,smoothstep(.025,.029,d)); A=mix(vec3(1.4),A,smoothstep(.010,.014,length(e-vec2(-.015,.017))));}
  else if(m<5.5){A=vec3(.030,.022,.020);gl=.25;sp=18.;} else if(m<6.5)A=vec3(.62,.05,.05); else if(m<7.5)A=vec3(.86,.86,.84); else if(m<8.5){A=vec3(.36,.030,.045);A*=1.-.18*smoothstep(.35,.5,noi(p*34.));gl=.06;} else if(m<9.5)A=vec3(.16,.02,.02); else {A=vec3(.92,.90,.84);gl=.3;}
  if((m>2.5&&m<3.5)||(m>6.5&&m<7.5)){col=env(R)*A*(.55+.45*a)*mix(.5,1.,sd)*1.15+A*K*df*sd*.22+A*.06; col+=A*fr*.5;}
  else{ float soft=m<1.5?1.:0.; col=A*(K*mix(df*sd,wr*mix(.45,1.,sd),soft*.55)+F*a*(.6+.4*n.y)*1.4)+A*soft*vec3(.5,.35,.2)*pow(max(dot(n,L)*.5+.5,0.),2.)*.12;
    col+=gl*K*pow(max(dot(R,L),0.),sp)*sd; col+=vec3(1.,.58,.22)*rim*(m>4.5&&m<5.5?.25:.62)*a; col+=A*fr*.35; if(m>5.5&&m<6.5)col+=env(R)*.5; }
  float al=1.; if(part<.5&&p.y<-.45&&m<1.5){ float k=smoothstep(-.45,-1.42,p.y); float w=noi(vec3(p.xy*5.+vec2(p.y*2.,0),1.)); al=mix(1.,.50+.4*w,k*.85)*mix(1.,smoothstep(0.,.55,max(dot(n,v),0.)),k*.9); col=mix(col,S2*(.55+.7*wr),k*.55); }
  col=col*(2.51*col+.03)/(col*(2.43*col+.59)+.14); col=pow(clamp(col,0.,1.),vec3(1./2.2)); gl_FragColor=vec4(col*al,al);}
