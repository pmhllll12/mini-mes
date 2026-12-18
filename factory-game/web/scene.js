// 공장 바닥 그림 (재생 화면 replay.html과 실시간 화면 live.html이 같이 쓴다)
// scene(day)는 기록 한 날({observation, decision, result, opinions, analysis})을 받아 SVG 안쪽 내용을 돌려준다
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';');
const unit=id=>Number(id.split('-')[1])+'호기';
// 그림: 비스듬히 내려다본 공장 바닥 한 장. 바닥 칸 (x, y)와 높이 z를 화면 좌표로 바꿔 그린다
const TW=30,TH=15,OX=292,OY=150,MX=[3.4,6.9,10.4],GX=16,GY=9;
const P=(x,y,z=0)=>[OX+(x-y)*TW,OY+(x+y)*TH-z],pt=a=>a.map(p=>p.map(v=>v.toFixed(1)).join(',')).join(' ');
const poly=(a,fill,more='')=>`<polygon points="${pt(a)}" fill="${fill}" ${more}/>`;
// 상자 하나: 윗면, 앞면(왼쪽 아래), 옆면(오른쪽 아래)만 보인다. c = [윗면, 앞면, 옆면]
function cube(x,y,z,w,d,h,c,more=''){
  return `<g ${more}>${poly([P(x,y+d,z),P(x+w,y+d,z),P(x+w,y+d,z+h),P(x,y+d,z+h)],c[1])}${poly([P(x+w,y,z),P(x+w,y+d,z),P(x+w,y+d,z+h),P(x+w,y,z+h)],c[2])}${poly([P(x,y,z+h),P(x+w,y,z+h),P(x+w,y+d,z+h),P(x,y+d,z+h)],c[0])}</g>`;
}
const CRATE=['#ecbd86','#d99a5b','#b97a3e'],STEEL=['#5b7880','#3d5b64','#2c4850'];
const textW=s=>[...s].reduce((a,ch)=>a+(ch.charCodeAt(0)>255?15.5:9),0);
// 말풍선 이름표. p는 꼬리 끝이 가리키는 점
function tag([x,y],text,bg='#173540',fg='#fff'){
  const w=textW(text)+24;
  return `<g transform="translate(${x.toFixed(1)},${y.toFixed(1)})"><rect x="${-w/2}" y="-35" width="${w}" height="28" rx="14" fill="${bg}" stroke="#fff" stroke-width="2"/><path d="M-6 -8l6 8 6-8z" fill="${bg}"/><text y="-15.500" text-anchor="middle" font-size="15" font-weight="700" fill="${fg}">${esc(text)}</text></g>`;
}
// 작업자 로봇. 발끝이 (x, y)
function worker([x,y]){
  return `<g transform="translate(${x.toFixed(1)},${y.toFixed(1)})"><path d="M-7 0v-14M7 0v-14" stroke="#22414c" stroke-width="6" stroke-linecap="round"/><rect x="-12" y="-36" width="24" height="24" rx="6" fill="#e8703a"/><path d="M-12 -26h24" stroke="#ffe08a" stroke-width="3"/><rect x="-11" y="-56" width="22" height="18" rx="6" fill="#dbe6e9"/><rect x="-7" y="-51" width="14" height="7" rx="3.500" fill="#14262d"/><circle cx="-3" cy="-47.500" r="1.800" fill="#9ff0bd"/><circle cx="3" cy="-47.500" r="1.800" fill="#9ff0bd"/><path d="M-12 -55a12 10 0 0 1 24 0z" fill="#f6bd3a"/><path d="M-14 -55h28" stroke="#f6bd3a" stroke-width="3" stroke-linecap="round"/><g class="wrench"><path d="M-10 -28l-14 -12" stroke="#e8703a" stroke-width="6" stroke-linecap="round"/><path d="M-24 -40l-6 -10" stroke="#dfe7e9" stroke-width="4" stroke-linecap="round"/><circle cx="-31" cy="-53" r="4.500" fill="none" stroke="#dfe7e9" stroke-width="3.500"/></g></g>`;
}
// 설비 한 대. state = run, fix, down, idle
function machine(x,y,n,state,made,alarm){
  const down=state==='down',run=state==='run';
  const body=down?['#b9c3c6','#9aa5a8','#7b878b']:['#ffd978','#f6bd3a','#d4981a'];
  const lamp=down?'#ff5a4d':alarm||!run?'#ffb02e':'#4fd98a';
  let g=cube(x,y,0,2,2,8,['#2c4850','#14262d','#0e1d22'])+cube(x+.12,y+.12,8,1.76,1.76,60,body);
  // 앞면 계기판과 큰 번호
  g+=poly([P(x+.95,y+1.88,26),P(x+1.65,y+1.88,26),P(x+1.65,y+1.88,52),P(x+.95,y+1.88,52)],'#14262d');
  const [sx,sy]=P(x+1.3,y+1.88,39);g+=`<text x="${sx}" y="${sy+6}" text-anchor="middle" font-size="16" font-weight="800" fill="${down?'#ff8d82':'#9ff0bd'}">${down?'!!':made}</text>`;
  const [nx,ny]=P(x+.5,y+1.88,36);g+=`<text x="${nx}" y="${ny+10}" text-anchor="middle" font-size="28" font-weight="800" fill="#14262d">${n}</text>`;
  // 위의 재료 투입구와 도는 팬
  g+=cube(x+.35,y+.3,68,.7,.7,20,down?['#a7b2b5','#8a9699','#6f7b7f']:['#f2c75a','#d4981a','#b07c12']);
  const [fx,fy]=P(x+1.35,y+1.35,68);
  const blades=Array.from({length:4},(_,i)=>`<rect x="-3" y="-13" width="6" height="26" rx="3" transform="rotate(${i*45})"/>`).join('');
  g+=`<g transform="translate(${fx},${fy}) scale(1,.5)"><circle r="16" fill="#14262d"/><g class="${run?'spin':''}" fill="${down?'#7b878b':'#dfe7e9'}">${blades}<circle r="5" fill="#14262d"/></g></g>`;
  // 경광등
  const [lx,ly]=P(x+1.6,y+.4,68);
  g+=`<path d="M${lx} ${ly}v-22" stroke="#14262d" stroke-width="3"/><circle class="${down||alarm?'blink':''}" cx="${lx}" cy="${ly-28}" r="8" fill="${lamp}" stroke="#14262d" stroke-width="2.500"/>`;
  if(down){const [cx,cy]=P(x+.7,y+.6,92);g+=`<g fill="#dbe3e5">${[0,-.8,-1.6].map((t,i)=>`<circle class="smoke" style="animation-delay:${t}s" cx="${cx+i*9-9}" cy="${cy-i*2}" r="${11+i}"/>`).join('')}</g>`}
  return g;
}
// 회의실: 담당 AI들, AI 하나, 또는 규칙 제어반
function office(d){
  const ops=Object.keys(d.opinions||{}),ai=d.analysis!=null;
  const who=ops.length?[...ops.map(k=>HAT[k]||'#7d949b'),'#2a78d6']:[ai?'#2a78d6':null];
  let g=cube(1,7.6,0,2.9,.75,22,['#a27b55','#8a6a4a','#6e5238']);
  const backs=who.map((h,i)=>{const [x,y]=P(who.length>1?1.3+i*2.3/(who.length-1):2.4,7.4,22);
    return `<svg x="${(x-22).toFixed(1)}" y="${(y-50).toFixed(1)}" width="44" height="44" viewBox="0 0 72 72">${face(h).replace(/^<svg[^>]*>|<\/svg>$/g,'')}</svg>`}).join('');
  const [tx,ty]=P(2.45,7.95,84);
  return backs+g+tag([tx,ty],ops.length?'AI 팀 회의':ai?'AI 공장장':'규칙 제어반','#2a78d6');
}
function scene(d){
  const o=d.observation,c=d.decision,r=d.result,ids=Object.keys(o.equipment);
  let g='';
  for(let x=0;x<GX;x++)for(let y=0;y<GY;y++)g+=poly([P(x,y),P(x+1,y),P(x+1,y+1),P(x,y+1)],(x+y)%2?'#c3d2d4':'#cfdcde');
  // 뒤쪽 벽 두 면과 창문
  g+=poly([P(0,0),P(0,GY),P(0,GY,100),P(0,0,100)],'#22454f')+poly([P(0,0),P(GX,0),P(GX,0,100),P(0,0,100)],'#2b525e');
  g+=poly([P(0,0,100),P(GX,0,100),P(GX,-.25,100),P(0,-.25,100)],'#1a3740')+poly([P(0,0,100),P(0,GY,100),P(-.25,GY,100),P(-.25,0,100)],'#1a3740');
  for(const wx of [3,6.5,10,13.5])g+=poly([P(wx,0,48),P(wx+1.5,0,48),P(wx+1.5,0,86),P(wx,0,86)],'#a9dbe6')+`<path d="M${P(wx+.75,0,48)} L${P(wx+.75,0,86)} M${P(wx,0,67)} L${P(wx+1.5,0,67)}" stroke="#22454f" stroke-width="3" fill="none"/>`;
  for(const wy of [2,5.5])g+=poly([P(0,wy,48),P(0,wy+1.4,48),P(0,wy+1.4,86),P(0,wy,86)],'#94c6d1');
  // 노란 안전선
  g+=`<path d="M${P(.2,6.4)} L${P(GX-.2,6.4)}" stroke="#f6bd3a" stroke-width="4" stroke-dasharray="12 9" fill="none"/>`;
  // 재료 창고: 상자 하나에 120개쯤
  const mat=Math.min(9,Math.ceil(o.material/120));
  g+=cube(.35,1,0,1.6,3.1,6,STEEL);
  for(let col=0;col<3;col++)for(let lv=0;lv<3;lv++)if(col*3+lv<mat)g+=cube(.55,1.2+col*.98,6+lv*24,1.2,.82,22,CRATE);
  g+=tag(P(1.15,1.1,108),`재료 ${o.material.toLocaleString()}개`);
  // 설비 세 대
  const states=ids.map(id=>{const m=o.equipment[id],broke=r.events.some(e=>e.type==='breakdown'&&e.equipment_id===id);
    return broke||!m.available?'down':c.maintenance.includes(id)?'fix':c.production[id]>0?'run':'idle'});
  ids.forEach((id,i)=>{g+=machine(MX[i],1.55,Number(id.split('-')[1]),states[i],r.produced[id]??0,o.equipment[id].wear_alarm);
    if(states[i]==='fix'||states[i]==='down')g+=worker(P(MX[i]+2.55,3))});
  // 컨베이어와 그 위를 지나가는 제품 상자
  g+=cube(2.8,4.3,0,10.6,.8,16,['#3d5b64','#22414c','#14262d']);
  const running=states.includes('run'),[ax,ay]=P(3,4.45,16),[bx,by]=P(13,4.45,16);
  g+=`<path class="${running?'belt':''}" d="M${P(2.8,4.7,16)} L${P(13.4,4.7,16)}" stroke="#6d868d" stroke-width="4" stroke-dasharray="10 10" fill="none"/>`;
  const made=Object.values(r.produced).reduce((a,x)=>a+x,0),nbox=running?Math.min(6,Math.ceil(made/45)):0,still=matchMedia('(prefers-reduced-motion: reduce)').matches;
  const small=cube(0,0,0,.5,.5,14,CRATE).replace(/points="([^"]+)"/g,(_,s)=>`points="${s.split(' ').map(q=>{const [u,v]=q.split(',').map(Number);return (u-OX).toFixed(1)+','+(v-OY).toFixed(1)}).join(' ')}"`);
  for(let i=0;i<nbox;i++){const f=i/nbox;
    g+=`<g transform="translate(${(ax+(bx-ax)*f).toFixed(1)},${(ay+(by-ay)*f).toFixed(1)})">${still?small:`<g>${small}<animateMotion dur="6s" repeatCount="indefinite" begin="${(-6*f).toFixed(2)}s" path="M${(-(bx-ax)*f).toFixed(1)},${(-(by-ay)*f).toFixed(1)} L${((bx-ax)*(1-f)).toFixed(1)},${((by-ay)*(1-f)).toFixed(1)}"/></g>`}</g>`}
  // 제품 창고
  const stock=Math.min(8,Math.ceil(o.product_stock/40));
  g+=cube(14,1.2,0,1.8,1.8,6,STEEL);
  for(let col=0;col<2;col++)for(let row=0;row<2;row++)for(let lv=0;lv<2;lv++)if(lv*4+col*2+row<stock)g+=cube(14.1+row*.85,1.3+col*.85,6+lv*22,.75,.75,20,CRATE);
  g+=tag(P(15.6,3.6,4),`제품 ${o.product_stock.toLocaleString()}개`);
  // 출하 트럭
  if(r.shipped>0){
    g+=cube(12.6,7.25,10,1.75,.95,48,['#ffffff','#e6eef0','#c4d2d5'])+cube(14.35,7.25,8,.7,.95,36,['#5a9ae6','#2a78d6','#1d5ba8']);
    g+=poly([P(15.05,7.35,22),P(15.05,8.1,22),P(15.05,8.1,38),P(15.05,7.35,38)],'#bfe3ee');
    for(const wx of [13,13.9,14.7]){const [x,y]=P(wx,8.2,8);g+=`<ellipse cx="${x}" cy="${y}" rx="8" ry="9" fill="#14262d"/><ellipse cx="${x}" cy="${y}" rx="3" ry="3.500" fill="#93a9ae"/>`}
    g+=tag(P(13.9,7.8,64),`출하 ${r.shipped.toLocaleString()}개`,'#0a7040');
  }else g+=poly([P(12.6,7.25),P(15.05,7.25),P(15.05,8.2),P(12.6,8.2)],'none','stroke="#7d949b" stroke-width="2" stroke-dasharray="6 5"')+tag(P(13.8,7.7,8),'출하 없음','#7d898d');
  g+=office(d);
  // 설비 이름표는 맨 위에 그려 다른 그림에 가리지 않게 한다
  ids.forEach((id,i)=>{const s=states[i],[t,bg]={run:[`가동 ${r.produced[id]??0}개`,'#0a7040'],fix:['정비 중','#a87508'],down:['고장','#c4302b'],idle:['쉼','#7d898d']}[s];
    g+=tag(P(MX[i]+1,2.55,124),`${unit(id)} · ${t}`,bg)});
  return g;
}
// 그림: 안전모를 쓴 로봇(AI)과 제어반(규칙)
function face(hat){
  if(!hat)return '<svg viewBox="0 0 72 72" aria-hidden="true"><rect x="8" y="6" width="56" height="60" rx="7" fill="#7d949b"/><rect x="16" y="14" width="40" height="22" rx="3" fill="#14262d"/><path d="M20 29l8-6 7 4 14-9" fill="none" stroke="#9ff0bd" stroke-width="3"/><circle cx="23" cy="50" r="6" fill="#4fd98a"/><circle cx="41" cy="50" r="6" fill="#f6bd3a"/></svg>';
  return `<svg viewBox="0 0 72 72" aria-hidden="true"><rect x="12" y="26" width="48" height="38" rx="11" fill="#dbe6e9"/><path d="M6 40v12M66 40v12" stroke="#7d949b" stroke-width="6" stroke-linecap="round"/><rect x="18" y="35" width="36" height="17" rx="8" fill="#14262d"/><circle cx="28" cy="43.500" r="4" fill="#9ff0bd"/><circle cx="44" cy="43.500" r="4" fill="#9ff0bd"/><path d="M30 58h12" stroke="#7d949b" stroke-width="3" stroke-linecap="round"/><path d="M12 28a24 22 0 0 1 48 0z" fill="${hat}"/><path d="M31 7h10v21H31z" fill="#fff" opacity=".45"/><path d="M7 28h58" stroke="${hat}" stroke-width="6" stroke-linecap="round"/></svg>`;
}
const HAT={production:'#e8703a',quality:'#1f9c8d',maintenance:'#f6bd3a'};
