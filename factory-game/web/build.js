// 공장 짓기의 조작과 표시. 생산 계산과 놓을 수 있는지의 최종 판정은 서버(build.py)가 하고, 여기서는 고른 칸을 보내고 받은 상태를 보여 준다
import { createBuildWorld, SIZE } from './build3d.js';
import { createPlayer } from './player.js';
import * as snd from './sound.js';
const { sfx } = snd, $ = id => document.getElementById(id), esc = s => String(s ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
const store = { get: (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } }, set: (k, v) => localStorage.setItem(k, JSON.stringify(v)) };
const POLL = 500, STEP = [[1, 0], [0, 1], [-1, 0], [0, -1]], DIR_TEXT = ['오른쪽', '아래쪽', '왼쪽', '위쪽'], coarse = matchMedia('(pointer:coarse)').matches;

let world, player, rules, id = null, state = null, timer = 0, sent = 0, taken = 0, offline = false, busy = false, lastAt = 0;
let tool = null, dir = 0, drag = null, hover = null, picked = null, walking = false, util = false, note = null, acting = false, shownActs = '';
const at = (x, y) => state?.units.find(u => u.x === x && u.y === y);

function toast(text, kind = '') { const d = document.createElement('div'); d.className = kind; d.textContent = text; $('toasts').append(d); while ($('toasts').children.length > 3) $('toasts').firstChild.remove(); setTimeout(() => d.remove(), 3700); }
async function api(path, body) {
  const r = await fetch('/api/build' + path, body === undefined ? { cache: 'no-store' } : { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({ error: '서버 응답을 읽지 못했습니다.' }));
  if (!r.ok) throw Object.assign(new Error(j.error || '서버 오류가 났습니다.'), { status: r.status }); return j;
}

// ---------- 서버와 맞추기 ----------
// 저장: { layout, progress: { level, got, shipped } }. 1단계 때는 배치 목록만 저장했다
async function openPlant() {
  const old = store.get('fg-build', {}), saved = Array.isArray(old) ? { layout: old } : old; let s;
  try { s = await api('', saved); }
  catch (e) { if (e.status !== 400 || !saved.layout) throw e; store.set('fg-build-broken', saved); store.set('fg-build', {}); s = await api('', {}); toast('저장한 공장을 읽지 못해 새로 시작합니다', 'bad'); }
  id = s.id; rules = s.rules; state = null; taken = ++sent; return s;
}
function take(s, n) {                                                                      // 먼저 물은 것의 늦은 답은 버린다
  if (n < taken) return; taken = n; const now = performance.now(), old = state; state = s;
  world.setUnits(s.units); world.setItems(s.items, old ? (now - lastAt) / 1000 : .1); lastAt = now;
  if (old && s.level > old.level) celebrate(old, s);
  if (old) for (const u of s.units) if (u.fault && !old.units.some(o => o.fault?.id === u.fault.id)) { sfx.bad(); toast(`${rules.kinds[u.kind].name}가 고장 났어요. 눌러서 고쳐 주세요`, 'bad'); }
  save(s); drawGoals(); drawUtil(); drawTools(); drawMarks(); drawInfo(); drawGhost();
}
function save(s) { store.set('fg-build', { layout: s.units.filter(u => !rules.kinds[u.kind].fixed).map(({ kind, x, y, dir, wear }) => ({ kind, x, y, dir, ...(wear ? { wear } : {}) })), progress: { level: s.level, got: s.got, shipped: s.shipped } }); }
async function poll() {
  clearTimeout(timer);
  if (!busy && !document.hidden) {
    const n = ++sent;
    try { take(await api('/' + id), n); offline = false; }
    catch (e) {
      if (e.status === 404) { try { const s = await openPlant(); take(s, ++sent); toast('서버가 다시 켜져 공장을 새로 열었어요. 배치와 목표는 그대로예요'); } catch { /* 다음 차례에 다시 */ } }
      else if (!offline) { offline = true; toast('서버와 연결이 끊겼습니다. 다시 시도하고 있어요.', 'bad'); }
    }
  }
  timer = setTimeout(poll, POLL);
}
let queue = Promise.resolve();
const send = ops => queue = queue.then(() => post(ops));                                    // 빠르게 연달아 놓아도 차례대로 보낸다
async function post(ops) {
  if (!ops.length) return false; busy = true; const n = ++sent;
  try { const s = await api('/' + id, { ops }); take(s, Math.max(n, ++sent)); return true; }
  catch (e) { sfx.bad(); toast(e.status === 404 ? '공장을 다시 여는 중이에요. 잠시 뒤 다시 놓아 주세요.' : e.status ? e.message : '서버에 연결하지 못했습니다.', 'bad'); return false; }
  finally { busy = false; }
}

// ---------- 표시 ----------
function drawGoals() {
  const g = state.goal; $('goal-n').textContent = g ? `납품 목표 ${state.level + 1}/${rules.levels}` : '모든 목표 달성!'; $('goal-text').textContent = g ? g.text : '공장을 자유롭게 키워 보세요.';
  $('goal-bar').style.width = (g ? g.have / g.need * 100 : 100) + '%'; $('goal-have').textContent = g ? `${g.rate ? '최근 1분 ' : ''}${rules.items[g.item]} ${g.have} / ${g.need}` : '';
  $('goal-opens').textContent = g?.opens.length ? '채우면 열림: ' + g.opens.map(k => rules.kinds[k].name).join(', ') : '';
  const open = new Set(state.unlocked), seen = k => state.shipped[k] || k === 'plate' || Object.entries(rules.kinds).some(([n, v]) => v.makes === k && open.has(n));
  $('shipped').innerHTML = Object.entries(rules.items).filter(([k]) => seen(k)).map(([k, n]) => `<div><dt>${n}</dt><dd>${state.shipped[k]}</dd><small>분당 ${state.per_minute[k]}</small></div>`).join('');
}
// 새 설비가 열리면 무엇을 하는지 알려 준다. 공장은 계속 돌아가고, 도구를 고르면 닫힌다
const recipe = k => { const v = rules.kinds[k]; return v.makes ? `${v.needs.length ? v.needs.map(([n, c]) => `${rules.items[n]} ${c}`).join(' + ') + ' → ' : ''}${rules.items[v.makes]} 1` : { belt: '끌어서 잇기', splitter: '세 갈래로 나누기' }[k]; };
const ABOUT = { press2: '가공기보다 거의 두 배 빠릅니다. 놓여 있는 가공기 위에 그대로 놓으면 바뀝니다.', splitter: '뒤에서 받아 앞과 양옆으로 번갈아 내보냅니다. 한 줄을 여러 설비에 나눠 줄 때 씁니다.', copper: '왼쪽 아래 투입구에서 구리가 나오기 시작합니다.' };
function celebrate(old, s) {
  sfx.win(); const fresh = s.unlocked.filter(k => !old.unlocked.includes(k)); const wear = s.wearing && !old.wearing; if (!fresh.length && !wear) return toast(s.goal ? '목표 달성! 다음 목표로 넘어갑니다' : '모든 목표를 달성했어요!', 'gold');
  $('unlock').innerHTML = `<h3>목표 달성! 새로 열렸어요</h3><ul>${fresh.map(k => `<li><strong>${esc(rules.kinds[k].name)}</strong><span>${ABOUT[k] || `${recipe(k)}, ${rules.kinds[k].seconds}초`}</span></li>`).join('')}${wear ? `<li><strong>설비가 닳기 시작합니다</strong><span>오래 돌리면 고장 나 멈춥니다. 노란 "정비 필요"가 뜨면 설비를 눌러 미리 정비하세요. 고장 나면 센서값을 보고 고치면 됩니다.</span></li>` : ''}</ul><button class="big">좋아요</button>`; $('unlock').hidden = false;
}
// 열린 도구만 보인다. 더 빠른 설비가 열리면 같은 묶음의 옛 설비 자리를 대신한다
const TOOLS = [['belt', '1'], ['press', '2'], ['assembler', '3'], ['splitter', '4'], ['winder', '5'], ['maker', '6'], ['remove', 'X']];
let shownTools = '';
const real = t => t === 'press' && state?.unlocked.includes('press2') ? 'press2' : t;
function drawTools() {
  const list = TOOLS.filter(([t]) => t === 'remove' || state.unlocked.includes(t)), key = list.map(([t]) => real(t)).join() + tool + dir; if (key === shownTools) return; shownTools = key;
  $('hotbar').innerHTML = list.map(([t, k]) => `<button data-tool="${t}" aria-pressed="${tool === t}"><b>${k}</b><strong>${t === 'remove' ? '철거' : rules.kinds[real(t)].name}</strong><small>${t === 'remove' ? '끌어서 여러 칸' : recipe(real(t))}</small></button>`).join('') + `<button id="b-rotate"><b>R</b><strong>돌리기</strong><small id="dir-text">${DIR_TEXT[dir]}</small></button>`;
}
const lack = u => u.stock.filter(([, have, need]) => have < need).map(([k]) => rules.items[k]).join(', ');
const statusText = u => u.status === 'broken' ? '고장으로 멈춤' : u.status === 'care' ? '정비하는 중' : u.status === 'closed' ? '아직 열리지 않았습니다. 납품 목표를 채우면 열립니다.' : u.status === 'working' ? '일하는 중' : u.status === 'blocked' ? '나갈 곳이 막힘' : `${lack(u)} 기다리는 중`;
const marks = new Map();
const worn = u => u.wear !== undefined && !u.fault && !u.rest && u.wear >= rules.life * rules.care_at, slow = u => state.bottleneck?.[0] === u.x && state.bottleneck[1] === u.y;
// 설비 위의 말풍선 [모양, 글]. 고장과 정비가 먼저고, 가동률 보기를 켜면 나머지는 숫자로 바뀐다
function mark(u) {
  if (u.fault) return ['broken', '고장!']; if (u.rest) return ['care', `정비 중 ${Math.ceil(u.rest)}초`];
  if (util && u.share && u.status !== 'closed') return slow(u) ? ['slow', `느린 곳 ${u.share.working}%`] : ['rate', u.share.working + '%'];
  if (worn(u)) return ['worn', '정비 필요']; return !u.stock || u.status === 'working' ? null : [u.status, u.status === 'blocked' ? '막힘' : lack(u) + ' 필요'];
}
function drawMarks() {
  const want = new Map(state.units.map(u => [u.x + ',' + u.y, u, mark(u)]).filter(([, , m]) => m).map(([k, u, m]) => [k, [u, m]]));
  for (const [k, m] of marks) if (!want.has(k)) { m.d.remove(); marks.delete(k); }
  for (const [k, [u, [cls, text]]] of want) { let m = marks.get(k); if (!m) { m = { d: document.createElement('div') }; m.d.onclick = () => inspect(m.u); $('marks').append(m.d); marks.set(k, m); } m.u = u; if (m.d.className !== cls) m.d.className = cls; if (m.d.textContent !== text) m.d.textContent = text; }
}
function drawUtil() {                                                                      // 가동률 보기를 켰을 때 목표 창 아래의 설명
  $('util').hidden = !util; document.body.classList.toggle('util', util); if (!util) return; const b = state.bottleneck && at(...state.bottleneck), k = b && rules.kinds[b.kind], c = state.upkeep, up = b?.kind === 'press' && state.unlocked.includes('press2');
  $('util').innerHTML = `<h3>${b ? `느린 곳: ${esc(k.name)}` : '느린 곳 없음'}</h3><p>${!b ? '출하가 이어지고 30초쯤 지나면 쉬지 않고 일하는 설비를 찾아 줍니다.' : k.fixed ? '투입구가 낼 수 있는 만큼 다 내고 있습니다. 다른 투입구도 이어 보세요.' : `쉬지 않고 일하는데도 모자랍니다. ${up ? '고속 가공기로 바꾸거나 ' : ''}한 대 더 놓아 나눠 맡겨 보세요.`}</p>`
    + (state.wearing ? `<p class="up">고장 ${c.faults}번, 평균 조치 ${c.mttr_sec === null ? '-' : c.mttr_sec + '초'}, 미리 정비 ${c.cared}번</p>` : '');
}
function placeMarks() { for (const m of marks.values()) { const p = world.screen(m.u.x, m.u.y); m.d.hidden = !p; if (p) m.d.style.transform = `translate(calc(${p[0].toFixed(1)}px - 50%),calc(${p[1].toFixed(1)}px - 100%))`; } }
function drawInfo() {
  const u = picked && at(picked.x, picked.y); if (!u) { picked = null; $('info').hidden = true; return; }
  const k = rules.kinds[u.kind], name = n => rules.items[n]; let body = '';
  if (u.kind === 'belt') body = `<p>${DIR_TEXT[u.dir]}으로 1초에 한 칸씩 옮깁니다.</p>`;
  else if (u.kind === 'ship') body = '<p>들어온 물건을 모두 출하합니다. 어느 쪽에서든 넣을 수 있습니다.</p>';
  else if (u.kind === 'splitter') body = `<p>${ABOUT.splitter}</p>`;
  else if (u.fault) body = `<p><strong>${u.fault.seconds}초째 멈춰 있습니다</strong></p>`;
  else {
    const s = u.share;
    body = `<p>${k.needs.length ? k.needs.map(([n, c]) => `${name(n)} ${c}`).join(' + ') + ' → ' : ''}${name(k.makes)} 1, ${k.seconds}초</p>` + (u.stock ? `<p>안에 있는 재료: ${u.stock.map(([n, c]) => `${name(n)} ${c}`).join(', ')}</p><div class="bar"><i style="width:${u.progress * 100}%"></i></div>` : '') + `<p><strong>${u.stock || u.status !== 'waiting' ? statusText(u) : '준비 중'}</strong></p>`
      + (s && u.status !== 'closed' ? `<div class="share" aria-hidden="true">${['working', 'waiting', 'blocked', 'stopped'].map(x => `<i class="${x}" style="flex:${s[x]}"></i>`).join('')}</div><p class="legend">최근 1분: 일함 ${s.working}%, 기다림 ${s.waiting}%, 막힘 ${s.blocked}%${s.stopped ? `, 멈춤 ${s.stopped}%` : ''}</p>` : '')
      + (u.wear === undefined ? '' : `<p>닳은 정도 ${Math.round(u.wear / rules.life * 100)}% (70%부터 고장 날 수 있음)</p><div class="bar wear${worn(u) ? ' high' : ''}"><i style="width:${u.wear / rules.life * 100}%"></i></div>`);
  }
  const top = `<h3>${esc(k.name)}</h3>${body}`; if ($('info-top').dataset.html !== top) { $('info-top').innerHTML = top; $('info-top').dataset.html = top; }
  $('i-meters').innerHTML = u.fault ? u.fault.sensors.map(s => `<li class="${s.state}"><span>${s.label}</span><strong>${s.value.toFixed(1)}${s.unit}</strong><em>${{ ok: '정상', high: '높음', low: '낮음' }[s.state]}</em><small>정상 ${s.normal[0]}~${s.normal[1]}</small></li>`).join('') : '';
  // 단추는 내용이 바뀔 때만 다시 그린다 (0.5초마다 그리면 누르는 중에 사라진다)
  const canCare = !u.fault && !u.rest && u.wear !== undefined, text = note ? note.text : u.fault ? '센서값을 보고 알맞은 조치를 고르세요.' : '', key = JSON.stringify([picked, u.fault?.actions, !!u.rest, canCare, note, acting]);
  if (key !== shownActs) {
    shownActs = key; $('i-note').className = note?.kind || ''; $('i-note').textContent = text; $('i-note').hidden = !text;
    $('i-acts').innerHTML = u.fault ? u.fault.actions.map((a, i) => `<button data-act="${esc(a.id)}" ${a.tried || u.rest || acting ? 'disabled' : ''} class="${a.tried ? 'tried' : ''}"><b>${i + 1}</b>${esc(a.text)}</button>`).join('') : canCare ? `<button data-care ${acting ? 'disabled' : ''}>미리 정비하기 (${rules.care_seconds}초 멈춤)</button>` : '';
  }
  $('info').hidden = false;
}
function inspect(c) { if (tool) choose(tool); picked = c && at(c.x, c.y) ? { x: c.x, y: c.y } : null; note = null; $('unlock').hidden = true; if (state) drawInfo(); }
function inspectNext() {                                                                   // E: 고장 난 설비, 없으면 가장 많이 닳은 설비를 연다
  const list = state?.units.filter(u => u.fault || worn(u)).sort((a, b) => !!b.fault - !!a.fault || b.wear - a.wear) || []; if (!list.length) return toast('고치거나 정비할 설비가 없어요');
  const i = list.findIndex(u => u.x === picked?.x && u.y === picked?.y); inspect(list[(i + 1) % list.length]); sfx.tap();
}
async function upkeep(what, extra = {}) {                                                  // 고장 조치(fix)와 미리 정비(care). 맞았는지는 서버가 정한다
  const c = picked; if (!c || acting) return; acting = true; drawInfo(); const same = () => picked?.x === c.x && picked?.y === c.y;
  await (queue = queue.then(async () => {
    busy = true; const n = ++sent;
    try {
      const s = await api('/' + id, { [what]: { x: c.x, y: c.y, ...extra } }), r = s.result;
      if (what === 'care') { sfx.pick(); if (same()) note = null; } else { r.correct ? sfx.badge() : sfx.bad(); const text = r.correct ? `해결! 원인은 ${r.cause}입니다. ${r.message} (${Math.round(r.seconds)}초)` : r.message; if (same()) note = { kind: r.correct ? 'good' : 'wrong', text }; else toast(text, r.correct ? 'gold' : 'bad'); }
      acting = false; take(s, Math.max(n, ++sent));
    } catch (e) { sfx.bad(); toast(e.status === 404 ? '공장을 다시 여는 중이에요. 잠시 뒤 다시 눌러 주세요.' : e.status ? e.message : '서버에 연결하지 못했습니다.', 'bad'); }
    finally { busy = false; acting = false; if (state) drawInfo(); }
  }));
}
function setUtil(on) { util = on; $('b-util').setAttribute('aria-pressed', on); $('b-util').textContent = on ? '가동률 끄기' : '가동률 보기'; $('b-util').blur(); store.set('fg-build-util', on); if (state) { drawUtil(); drawMarks(); } }

// ---------- 놓기와 철거 ----------
// 컨베이어는 끌어간 길을 따라 방향이 정해진다. 설비에서 시작하면 그 옆 칸부터, 설비나 다른 컨베이어에서 끝나면 그쪽으로 이어진다
function plan() {
  if (!tool) return [];
  const path = drag?.path || (hover ? [hover] : []); if (!path.length) return [];
  if (tool === 'remove') return path.map(c => { const u = at(c.x, c.y); return { ...c, dir: 0, kind: null, ok: !!u && !rules.kinds[u.kind].fixed, op: 'remove' }; });
  if (tool !== 'belt') { const kind = real(tool), c = path.at(-1), u = at(c.x, c.y), g = rules.kinds[kind].group; return [{ ...c, dir: u && u.kind !== kind && g ? u.dir : dir, kind, ok: !u || u.kind === kind || (!!g && rules.kinds[u.kind].group === g), op: 'place' }]; }   // 더 빠른 설비로 바꿀 때는 방향을 그대로 둔다
  const out = [];
  path.forEach((c, i) => {
    const u = at(c.x, c.y), next = path[i + 1], prev = path[i - 1], last = path.length > 1 && !next; if (u && (u.kind !== 'belt' || last)) { if (path.length === 1) out.push({ ...c, dir, kind: 'belt', ok: u.kind === 'belt', op: 'place' }); return; }
    const [a, b] = next ? [c, next] : prev ? [prev, c] : []; out.push({ ...c, dir: a ? STEP.findIndex(([x, y]) => x === b.x - a.x && y === b.y - a.y) : dir, kind: 'belt', ok: true, op: 'place' });
  });
  return out;
}
function drawGhost() { world.setGhost(tool ? plan() : []); }
function extend(c) {                                                                       // 끌어간 칸까지 한 칸씩 잇는다. 되돌아오면 줄인다
  const p = drag.path; let e = p.at(-1);
  while (e.x !== c.x || e.y !== c.y) {
    const dx = Math.sign(c.x - e.x), dy = Math.sign(c.y - e.y), n = Math.abs(c.x - e.x) >= Math.abs(c.y - e.y) ? { x: e.x + dx, y: e.y } : { x: e.x, y: e.y + dy };
    const back = p.findIndex(q => q.x === n.x && q.y === n.y); if (back >= 0) p.length = back + 1;
    else { const u = at(e.x, e.y); if (tool === 'belt' && p.length > 1 && u && u.kind !== 'belt') return; p.push(n); }   // 설비를 뚫고 지나가지 않는다
    e = p.at(-1);
  }
}
async function commit() {
  const cells = plan(), good = cells.filter(c => c.ok); drag = null;
  if (!good.length) { if (cells.length) { sfx.bad(); toast(tool === 'remove' ? '철거할 것이 없어요' : '여기에는 놓을 수 없어요', 'bad'); } return drawGhost(); }
  const removed = tool === 'remove'; if (await send(good.map(({ op, kind, x, y, dir }) => op === 'remove' ? { op, x, y } : { op, kind, x, y, dir }))) removed ? sfx.off() : sfx.pick(); drawGhost();
}
function choose(t) { tool = tool === t ? null : t; drag = null; picked = null; note = null; $('unlock').hidden = true; snd.start(); sfx.tap(); if (state) drawTools(); document.body.classList.toggle('tool', !!tool); tip(); drawInfo(); drawGhost(); }
function rotate() { dir = (dir + 1) % 4; if (state) drawTools(); sfx.tap(); drawGhost(); }
function tip() {
  $('btip').innerHTML = tool === 'belt' ? '바닥을 <b>끌어서</b> 잇기, <b>오른쪽 끌기</b> 시점 회전, <b>Esc</b> 그만' : tool === 'remove' ? '없앨 칸을 <b>누르거나 끌기</b>, <b>Esc</b> 그만' : tool ? '바닥을 <b>눌러</b> 놓기, <b>R</b> 돌리기, <b>Esc</b> 그만'
    : walking ? '<b>WASD</b> 이동, <b>Shift</b> 달리기, <b>끌기</b> 시점 회전, <b>숫자</b> 도구, <b>B</b> 가동률, <b>E</b> 정비, <b>V</b> 위에서 보기' : '<b>숫자</b> 도구 고르기, 설비를 누르면 상태 보기, <b>B</b> 가동률, <b>E</b> 정비할 설비, <b>V</b> 걸어 다니기';
}
function setWalk(on) { walking = on; on ? player.start() : player.stop(); document.body.classList.toggle('field', on); $('b-view').textContent = on ? '위에서 보기' : '걸어 다니기'; $('b-view').setAttribute('aria-pressed', !on); $('b-view').blur(); store.set('fg-build-walk', on); tip(); }

function bind() {
  const canvas = $('world'); let press = null;
  // 도구를 들었을 때의 왼쪽 버튼(손가락 하나)은 짓기에 쓰고, 나머지는 작업자의 시점 회전으로 넘긴다
  addEventListener('pointerdown', e => {
    if (e.target !== canvas) return; snd.start(); if (tool && drag) { e.stopPropagation(); return; }
    if (!tool || e.button !== 0) { press = e.button === 0 ? { x: e.clientX, y: e.clientY } : null; return; }
    e.stopPropagation(); const c = world.cellAt(e.clientX, e.clientY); if (!c || !state) return; hover = c; drag = { id: e.pointerId, path: [c] }; try { canvas.setPointerCapture(e.pointerId); } catch { /* 이미 뗀 손가락 */ } drawGhost();
  }, true);
  addEventListener('pointermove', e => {
    if (e.target !== canvas && drag?.id !== e.pointerId) { if (hover && !drag) { hover = null; drawGhost(); } return; }
    if (!tool) return; const c = world.cellAt(e.clientX, e.clientY);
    if (drag) { if (e.pointerId !== drag.id) return; if (c) { tool === 'belt' || tool === 'remove' ? extend(c) : drag.path = [c]; drawGhost(); } return; }
    if (e.pointerType === 'mouse' && (c?.x !== hover?.x || c?.y !== hover?.y)) { hover = c; drawGhost(); }
  }, true);
  addEventListener('pointerup', e => {
    if (drag?.id === e.pointerId) { if (e.pointerType !== 'mouse') hover = null; commit(); return; }
    if (press && e.target === canvas && !tool && Math.hypot(e.clientX - press.x, e.clientY - press.y) < 7) { const c = world.cellAt(e.clientX, e.clientY); inspect(c); } press = null;
  }, true);
  addEventListener('pointercancel', e => { if (drag?.id === e.pointerId) { drag = null; drawGhost(); } }, true);
  canvas.addEventListener('contextmenu', e => e.preventDefault());
  $('hotbar').addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; b.blur(); b.dataset.tool ? choose(b.dataset.tool) : rotate(); });
  $('b-view').onclick = () => { snd.start(); sfx.tap(); setWalk(!walking); };
  $('b-util').onclick = () => { snd.start(); sfx.tap(); setUtil(!util); };
  $('i-acts').addEventListener('click', e => { const b = e.target.closest('button'), u = picked && at(picked.x, picked.y); if (!b || !u) return; 'care' in b.dataset ? upkeep('care') : u.fault && upkeep('fix', { id: u.fault.id, action: b.dataset.act }); });
  $('info-x').onclick = () => { sfx.tap(); inspect(null); };
  $('b-clear').onclick = async () => { $('b-clear').blur(); const all = state?.units.filter(u => !rules.kinds[u.kind].fixed) || []; if (all.length && confirm('지은 것을 모두 치울까요? 되돌릴 수 없습니다.') && await send(all.map(({ x, y }) => ({ op: 'remove', x, y })))) toast('공장을 비웠어요'); };
  $('b-reset').onclick = async () => { $('b-reset').blur(); if (!confirm('목표와 공장을 모두 지우고 처음부터 시작할까요? 되돌릴 수 없습니다.')) return;
    busy = true; try { await queue; const before = store.get('fg-build', {}); store.set('fg-build', {}); try { take(await openPlant(), ++sent); if (tool) choose(tool); toast('처음부터 시작합니다'); } catch (e) { store.set('fg-build', before); toast(e.status ? e.message : '서버에 연결하지 못했습니다.', 'bad'); } } finally { busy = false; } };
  $('unlock').addEventListener('click', e => { if (e.target.closest('button')) { $('unlock').hidden = true; sfx.tap(); } });
  $('b-sound').onclick = () => { snd.toggle(); soundIcon(); };
  addEventListener('keydown', e => {
    if (e.repeat || e.ctrlKey || e.metaKey || e.altKey) return; const n = e.code === 'KeyX' ? 'X' : /^(?:Digit|Numpad)([1-6])$/.exec(e.code)?.[1], t = n && TOOLS.find(([, k]) => k === n)[0];
    if (t) { if (t === 'remove' || state?.unlocked.includes(t)) choose(t); else toast(`${rules.kinds[t].name}는 아직 열리지 않았어요`); } else if (e.code === 'KeyR') rotate(); else if (e.code === 'KeyV') setWalk(!walking); else if (e.code === 'KeyB') setUtil(!util); else if (e.code === 'KeyE') inspectNext();
    else if (e.code === 'Escape') { if (drag) { drag = null; drawGhost(); } else if (tool) choose(tool); else { picked = null; $('unlock').hidden = true; if (state) drawInfo(); } }
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });
}
function soundIcon() { $('b-sound').innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M4 9.500v5h3.500L12 18.500v-13L7.500 9.500z" fill="currentColor"/>${snd.isOn() ? '<path d="M15.500 9a4 4 0 0 1 0 6M18 6.500a8 8 0 0 1 0 11"/>' : '<path d="M16 9.500l5 5M21 9.500l-5 5"/>'}</svg>`; $('b-sound').setAttribute('aria-pressed', snd.isOn()); }

async function main() {
  await Promise.race([document.fonts.load('40px Jua', '공장 출하'), new Promise(r => setTimeout(r, 2500))]).catch(() => {});
  let first; for (;;) { try { first = await openPlant(); break; } catch (e) { toast(e.status ? e.message : '서버에 연결하지 못했습니다. 다시 시도하고 있어요.', 'bad'); await new Promise(r => setTimeout(r, 4000)); } }
  const W = rules.width * SIZE, H = rules.height * SIZE;
  try { world = createBuildWorld($('world'), { width: rules.width, height: rules.height, calm: matchMedia('(prefers-reduced-motion:reduce)').matches }); }
  catch (e) { console.error(e); toast('이 브라우저에서는 3D 화면을 켤 수 없습니다. 크롬이나 엣지 최신 버전으로 열어 주세요.', 'bad'); return; }
  player = createPlayer(world, $('world'), { joy: $('joy'), run: $('b-run'), limit: { x0: -W / 2 - 8, x1: W / 2 + 8, z0: -H / 2 - .5, z1: H / 2 + 6 }, floor: p => Math.abs(p.x) < W / 2 + 1.2 && Math.abs(p.z) < H / 2 + 1.2, spawn: [-1, H / 2 + .4] });
  bind(); soundIcon(); world.onFrame(placeMarks); util = store.get('fg-build-util', false); take(first, ++sent); setUtil(util); setWalk(store.get('fg-build-walk', !coarse)); poll();
}
main();
