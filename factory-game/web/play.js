// 사람이 하는 게임의 화면과 조작. 규칙 계산은 전부 서버(engine.py)가 하고, 여기서는 결정을 모아 보내고 결과를 보여 준다.
import { createWorld, EQ } from './world.js';
import { createPlayer } from './player.js';
import { createField } from './field.js';
import * as snd from './sound.js';
const { sfx } = snd;
const $ = id => document.getElementById(id), esc = s => String(s ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
const num = n => Math.round(n).toLocaleString('ko-KR'), man = n => num(n / 1e4) + '만 원', signed = n => (n > 0 ? '+' : n < 0 ? '−' : '') + num(Math.abs(n) / 1e4) + '만 원';
const STAGES = 30, calm = matchMedia('(prefers-reduced-motion:reduce)').matches;
const store = { get: (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } }, set: (k, v) => localStorage.setItem(k, JSON.stringify(v)) };

let world, player, field, G = null, plan = null, busy = false, stage = clamp(store.get('fg-stage', 1)), coachStep = -1, reportNext = null;
function clamp(n) { return Math.min(STAGES, Math.max(1, Number(n) || 1)); }

async function api(path, body) {
  const r = await fetch('/api/play' + path, body === undefined ? { cache: 'no-store' } : { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({ error: '서버 응답을 읽지 못했습니다.' }));
  if (!r.ok) throw Object.assign(new Error(j.error || '서버 오류가 났습니다.'), { status: r.status }); return j;
}
function toast(text, kind = '') { const d = document.createElement('div'); d.className = kind; d.textContent = text; $('toasts').append(d); setTimeout(() => d.remove(), 3700); }
function pop(text, [x, y], cls = '') { const d = document.createElement('div'); d.className = 'pop ' + cls; d.textContent = text; $('pops').append(d); d.style.transform = `translate(calc(${x}px - 50%),${y}px)`; setTimeout(() => d.remove(), 2000); }

// ---------- 처음 화면 ----------
const starRow = n => [0, 1, 2].map(i => i < n ? '<b>★</b>' : '★').join('');
function drawTitle() {
  const best = store.get('fg-best', {})[stage]; $('st-n').textContent = stage; $('st-stars').innerHTML = starRow(best?.stars || 0);
  $('st-best').textContent = best ? `최고 기록 ${signed(best.profit)}` : '아직 기록이 없습니다'; $('st-').disabled = stage === 1; $('st+').disabled = stage === STAGES;
  const save = store.get('fg-save', null); $('resume').hidden = !save; $('start').classList.toggle('alt', !!save); $('start').textContent = save ? '새로 시작하기' : '시작하기';
  if (save) $('resume').textContent = `공장 ${save.seed}, ${save.day}일차 이어하기`;
}
function showTitle() { setField(false); G = null; document.body.className = 'on-title'; $('end').hidden = $('report').hidden = true; $('labels').innerHTML = ''; labels.length = 0; world.focus(null); world.setOrbit(true); layout(); drawTitle(); }
async function begin(load) {
  if (busy) return; busy = true; snd.start(); sfx.go();
  try { enter(await load()); } catch (e) { if (e.status === 404) store.set('fg-save', null); toast(e.status ? e.message : '서버에 연결하지 못했습니다.', 'bad'); drawTitle(); } finally { busy = false; }
}
function enter(state) {
  G = { ...state, streak: 0, onTime: 0, badges: new Set() }; plan = null;
  for (const h of G.history) tally(h.result, true);
  if (G.done) { store.set('fg-save', null); return showTitle(); }
  document.body.className = ''; $('end').hidden = true; world.setOrbit(false); layout(); morning();
  coachStep = store.get('fg-coach', false) ? -1 : 0; coach();
}

// ---------- 아침: 결정 ----------
const T = () => G.today, up = id => T().equipment[id].available, running = () => EQ.filter(id => up(id) && !plan.fix.has(id));
const name = id => EQ.indexOf(id) + 1 + '호기';
function morning() {
  const t = T(), old = plan;
  plan = { qty: Object.fromEntries(EQ.map(id => [id, old ? old.qty[id] : 70])), fix: new Set(), inspect: old?.inspect || 'sample', orders: new Set(), buy: 0 };
  store.set('fg-save', { id: G.id, seed: G.seed, day: t.day });
  world.setMorning({ equipment: t.equipment, material: t.material, stock: t.product_stock }); world.setInspection(plan.inspect);
  document.body.classList.remove('busy'); layout(); hud(); drawPanel(); document.querySelector('.scroll').scrollTop = 0;
}
function hud(day = T()?.day) {
  const n = G.history.length, cash = n ? G.history[n - 1].result.cash : G.rules.start_cash; $('h-stage').textContent = G.seed; $('h-day').textContent = day ?? n; $('h-bar').style.width = n / G.rules.days * 100 + '%';
  $('h-cash').textContent = man(cash); const r = G.rival_cash.at(-1), d = r === undefined ? null : cash - r; $('h-rival').textContent = d === null ? '첫날' : signed(d); $('h-rival').className = d === null ? '' : d >= 0 ? 'up' : 'down';
}
const due = o => { const d = o.due_day - T().day; return d <= 0 ? '오늘까지' : d === 1 ? '내일까지' : d + '일 뒤까지'; };
// 납기 난이도: 이미 받은 주문과 함께 만들 수 있는지 (설비 능력의 85%만 쓴다고 보고 계산)
function pressure(extra) {
  const t = T(), list = [...t.open_orders.map(o => [o.due_day, o.remaining]), ...t.new_orders.filter(o => plan.orders.has(o.order_id) || o === extra).map(o => [o.due_day, o.qty])].sort((a, b) => a[0] - b[0]);
  let sum = 0, worst = 0; for (const [d, q] of list) { sum += q; if (extra && d < extra.due_day) continue; worst = Math.max(worst, sum / Math.max(1, t.product_stock + 85 * (running().length + 3 * (d - t.day)))); } return worst;
}
function health(id) {
  const e = T().equipment[id], v = e.last_report?.vibration;
  if (!e.available) return `<b class="down">고장 수리 중</b>, ${e.back_on_day}일차에 복귀`;
  if (e.wear_alarm) return `<b class="down">위험! 떨림이 심해요</b>`;
  const since = e.days_since_service === T().day ? '아직 정비 안 함' : `정비한 지 ${e.days_since_service}일`; return v === undefined ? since : v > 5 ? `<b class="down">떨림 ${v.toFixed(1)}</b>, ${since}` : v > 4 ? `<b class="rush">떨림 ${v.toFixed(1)}</b>, ${since}` : `떨림 ${v.toFixed(1)} (좋음), ${since}`;
}
function drawPanel() {
  const t = T(), R = G.rules;
  $('orders').innerHTML = t.new_orders.map(o => { const on = plan.orders.has(o.order_id), p = pressure(o), tag = p > 1 ? ['bad', '무리'] : p > .75 ? ['mid', '빠듯'] : ['', '여유'];
    return `<button class="order" data-order="${esc(o.order_id)}" aria-pressed="${on}"><strong>${o.qty}개${o.rush ? ' <span class="rush">급한 주문</span>' : ''}</strong><span class="won">${man(o.qty * o.unit_price)}</span><span>${due(o)}<span class="tag ${tag[0]}">${tag[1]}</span></span><span class="state">${on ? '받았어요' : '누르면 받기'}</span></button>`; }).join('') || '<p class="empty">오늘은 새 주문이 없습니다.</p>';
  $('open').innerHTML = t.open_orders.map(o => `<div class="openrow"><span>만드는 중, <b>${o.remaining}개</b> 남음</span><span>${due(o)}</span></div>`).join('');
  $('machines').innerHTML = EQ.map(id => { const ok = up(id), fix = plan.fix.has(id), q = ok && !fix ? plan.qty[id] : 0;
    return `<div class="mc" data-eq="${id}"><div class="top"><strong>${name(id)}</strong><span class="hp">${health(id)}</span>${ok ? `<button class="fix" data-fix="${id}" aria-pressed="${fix}">${fix ? '정비 예약' : '정비'}</button>` : ''}</div>${ok && !fix ? `<div class="slide"><input type="range" min="0" max="${R.capacity_per_day}" step="10" value="${q}" data-qty="${id}" aria-label="${name(id)} 생산량" style="--v:${q}%"><output>${q}개</output></div>` : ok ? `<p class="sub">오늘은 쉬면서 정비합니다. ${man(R.maintenance_cost)}이 들어요.</p>` : ''}</div>`; }).join('');
  $('inspect').innerHTML = [['none', '안 함'], ['sample', '조금'], ['full', '전부']].map(([k, l]) => `<button role="radio" data-inspect="${k}" aria-checked="${plan.inspect === k}">${l}</button>`).join('');
  $('inspect-hint').textContent = { none: '돈은 안 들지만 불량이 나가면 1개에 4만 원을 물어줍니다.', sample: '5개 중 1개만 봅니다. 불량이 늘고 있는지 알 수 있어요.', full: '모두 봅니다. 1개에 1,000원씩 들어요.' }[plan.inspect];
  drawTotals();
}
function drawTotals() {
  const t = T(), R = G.rules, make = running().reduce((s, id) => s + plan.qty[id], 0), coming = t.material_in_transit.reduce((s, m) => s + m.qty, 0), used = Math.min(make, t.material);
  $('mat-n').textContent = plan.buy + '개'; $('mat-').disabled = !plan.buy; $('mat+').disabled = plan.buy + 50 > R.max_material_order || (plan.buy + 50) * R.material_cost > t.cash;
  const late = t.supplier_delay_until; $('mat-hint').innerHTML = `지금 ${num(t.material)}개 있고 ${coming ? `${num(coming)}개가 오는 중` : '오는 자재는 없음'}. 사면 ${late ? `<b class="down">공급이 늦어 ${R.material_lead_days + R.material_delay_days}일 뒤</b>` : R.material_lead_days + '일 뒤'}에 와요.`;
  const cost = plan.buy * R.material_cost + used * R.processing_cost + plan.fix.size * R.maintenance_cost + Math.round(used * R.inspection_rate[plan.inspect]) * R.inspection_cost + R.fixed_cost_per_day;
  $('cost').textContent = man(cost);
  $('warn').textContent = make > t.material ? `자재가 ${num(make - t.material)}개 모자라 다 못 만들어요.` : cost > t.cash ? '현금보다 많이 써요. 파산할 수 있습니다.' : plan.orders.size && pressure() > 1 ? '받은 주문이 많아 납기에 늦을 수 있어요.'
    : t.days_left > R.material_lead_days + 1 && t.material + coming + plan.buy - used < make * 2 && make ? '자재가 곧 떨어져요. 미리 사 두세요.' : '';
}
$('panel').addEventListener('click', e => {
  if (busy) return; const b = e.target.closest('button'), card = e.target.closest('.mc');
  if (b?.dataset.order) { const k = b.dataset.order, on = !plan.orders.has(k); on ? plan.orders.add(k) : plan.orders.delete(k); on ? sfx.pick() : sfx.off(); refresh(`[data-order="${k}"]`); }
  else if (b?.dataset.fix) { const k = b.dataset.fix, on = !plan.fix.has(k); on ? plan.fix.add(k) : plan.fix.delete(k); on ? sfx.fix() : sfx.off(); refresh(`[data-fix="${k}"]`); }
  else if (b?.dataset.inspect) { plan.inspect = b.dataset.inspect; world.setInspection(plan.inspect); sfx.tap(); refresh(`[data-inspect="${plan.inspect}"]`); }
  else if (b?.id === 'mat-' || b?.id === 'mat+') { plan.buy = Math.max(0, plan.buy + (b.id === 'mat+' ? 50 : -50)); sfx.tap(); drawTotals(); }
  else if (b?.id === 'go') runDay();
  else if (card && e.target.tagName !== 'INPUT') select(EQ.indexOf(card.dataset.eq));
});
function refresh(sel) { drawPanel(); mark(); document.querySelector('#panel ' + sel)?.focus({ preventScroll: true }); }
$('panel').addEventListener('input', e => { const id = e.target.dataset.qty; if (!id) return; plan.qty[id] = Number(e.target.value); e.target.style.setProperty('--v', e.target.value + '%'); e.target.nextElementSibling.textContent = e.target.value + '개'; drawTotals(); });
$('panel').addEventListener('change', e => { if (e.target.dataset.qty) refresh(`[data-qty="${e.target.dataset.qty}"]`); });
let selected = null;
function mark() { document.querySelectorAll('.mc').forEach((c, i) => c.classList.toggle('sel', i === selected)); }
function select(i) { selected = i === selected ? null : i; world.focus(selected); mark(); sfx.tap(); if (selected !== null) document.querySelectorAll('.mc')[selected]?.scrollIntoView({ block: 'nearest', behavior: calm ? 'auto' : 'smooth' }); }

// ---------- 하루 진행 ----------
async function runDay() {
  if (busy || !G || G.done) return; busy = true; $('go').disabled = true; endCoach(); sfx.go();
  const t = T(), body = { production: Object.fromEntries(running().map(id => [id, plan.qty[id]])), maintenance: [...plan.fix], inspection: plan.inspect, accept_orders: [...plan.orders], buy_material: plan.buy };
  let out;
  try { out = await api('/' + G.id, body); } catch (e) {
    busy = false; $('go').disabled = false;
    if (e.status === 404) { store.set('fg-save', null); toast(e.message, 'bad'); return showTitle(); }
    toast(e.status ? e.message : '서버에 연결하지 못했습니다. 다시 눌러 주세요.', 'bad');
    // 응답만 잃어버렸을 수 있다. 같은 날을 두 번 보내지 않게 서버의 상태에 맞춘다
    if (!e.status) try { const s = await api('/' + G.id); if (s.history.length > G.history.length) enter(s); } catch { /* 다음에 다시 누르면 된다 */ }
    return;
  }
  const r = out.result, type = k => r.events.filter(e => e.type === k), idx = k => type(k).map(e => EQ.indexOf(e.equipment_id)), made = EQ.reduce((s, id) => s + r.produced[id], 0);
  G.history.push({ decision: body, result: r }); G.rival_cash = out.rival_cash; G.done = out.done; G.summary = out.summary; G.rival_profit = out.rival_profit; G.today = out.today;
  selected = null; document.body.classList.add('busy'); layout(); $('fast').hidden = false;
  const stockAfter = out.today ? out.today.product_stock : Math.max(0, t.product_stock + made - r.shipped);
  await world.playDay({ produced: r.produced, shipped: r.shipped, breakdowns: idx('breakdown'), services: idx('maintenance'), down: EQ.map((_, i) => i).filter(i => !t.equipment[EQ[i]].available), materialAfter: t.material - made, stockBefore: t.product_stock, stockAfter }, {
    seconds: 6.5,
    onEvent: (k, i) => {
      if (k === 'breakdown') { sfx.boom(); pop('고장! ' + signed(-G.rules.repair_cost), world.machinePos(i), 'down'); }
      if (k === 'service') { sfx.fix(); pop('정비 완료', world.machinePos(i), 'up'); }
      if (k === 'ship') { sfx.truck(); if (r.money.revenue) { sfx.coin(); pop('+' + man(r.money.revenue), world.shipPos(), 'up'); } }
    },
  });
  $('fast').hidden = true; const badges = tally(r); hud(r.day); report(r, () => {
    if (G.done) return finish(); const got = out.today.material - (t.material - made); $('go').disabled = false; busy = false; morning();
    if (got > 0) { world.deliver(); sfx.truck(); toast(`자재 ${num(got)}개가 도착했어요`); }
    if (out.today.supplier_delay_until && !t.supplier_delay_until) toast('자재 공급이 늦어지고 있어요', 'bad');
    if (out.today.new_orders.some(o => o.rush)) toast('급한 주문이 들어왔어요');
  });
  badges.forEach((b, i) => setTimeout(() => { toast('달성! ' + b, 'gold'); sfx.badge(); }, 500 + i * 900));
}
const MONEY = [['revenue', '판매'], ['material', '자재 구입'], ['processing', '가공비'], ['fixed', '공장 유지비'], ['maintenance', '정비'], ['repair', '고장 수리'], ['inspection', '검사'], ['claims', '불량 배상'], ['late_penalty', '납기 위약금'], ['holding', '창고 보관']];
function report(r, next) {
  const ev = r.events.map(e => ({ breakdown: () => `<li class="down">${name(e.equipment_id)}가 고장 났어요. ${e.back_on_day}일차에 돌아옵니다.</li>`, order_done: () => '<li class="up">주문 하나를 제때 납품했어요.</li>', order_late: () => `<li class="down">납기를 놓쳤어요. ${e.short_qty}개를 못 보냈습니다.</li>`, claims: () => `<li class="down">불량 ${e.qty}개가 손님에게 나갔어요.</li>`, bankrupt: () => '<li class="down">현금이 바닥났어요.</li>' }[e.type]?.() || '')).join('');
  $('report').innerHTML = `<h3>${r.day}일차 결과</h3><div class="sum ${r.day_profit >= 0 ? 'up' : 'down'}">${signed(r.day_profit)}</div><ul class="ev">${ev}</ul><dl>${MONEY.filter(([k]) => r.money[k]).map(([k, l]) => `<dt>${l}</dt><dd>${signed(r.money[k])}</dd>`).join('')}</dl><button class="big">${G.done ? '최종 결과 보기' : '다음 날'}</button>`;
  $('report').hidden = false; layout(); r.day_profit >= 0 ? sfx.coin() : sfx.bad(); const b = $('report').querySelector('button'); b.focus({ preventScroll: true });
  reportNext = () => { reportNext = null; $('report').hidden = true; next(); }; b.onclick = () => reportNext?.();
}
function tally(r, quiet = false) {
  const got = [], give = (k, text) => { if (!G.badges.has(k)) { G.badges.add(k); if (!quiet) got.push(text); } }, has = k => r.events.some(e => e.type === k);
  G.streak = has('breakdown') ? 0 : G.streak + 1; G.onTime += r.events.filter(e => e.type === 'order_done').length;
  if (G.onTime) give('first', '첫 납품'); if (G.onTime >= 10) give('ten', '제때 납품 10건'); if (G.streak >= 7) give('s7', '7일 동안 고장 없음'); if (G.streak >= 15) give('s15', '15일 동안 고장 없음');
  if (r.day_profit >= 2e6) give('big', '하루 200만 원 벌기'); return got;
}
// ---------- 끝 ----------
function finish() {
  const s = G.summary, goals = [['흑자로 끝내기', !s.bankrupt && s.profit > 0], ['500만 원 넘게 벌기', s.profit >= 5e6], [`라이벌 이기기 (라이벌 ${signed(G.rival_profit)})`, s.profit > G.rival_profit]], stars = s.bankrupt ? 0 : goals.filter(g => g[1]).length;
  const best = store.get('fg-best', {}), old = best[G.seed], record = !s.bankrupt && (!old || s.profit > old.profit); if (record) best[G.seed] = { profit: s.profit, stars: Math.max(stars, old?.stars || 0) }; store.set('fg-best', best); store.set('fg-save', null);
  const mine = [G.rules.start_cash, ...G.history.map(h => h.result.cash)], rival = [G.rules.start_cash, ...G.rival_cash], all = [...mine, ...rival], lo = Math.min(...all), hi = Math.max(...all), line = a => a.map((v, i) => `${(14 + i / 30 * 412).toFixed(1)},${(112 - (v - lo) / (hi - lo || 1) * 96).toFixed(1)}`).join(' ');
  $('end').innerHTML = `<h3>${s.bankrupt ? '파산했어요' : stars === 3 ? '최고의 공장장!' : '30일이 끝났어요'}</h3><div class="stars" role="img" aria-label="별 3개 중 ${stars}개">${starRow(stars)}</div><div class="sum ${s.profit >= 0 ? 'up' : 'down'}">${signed(s.profit)}</div>${record && old ? '<p class="up"><b>최고 기록을 깼어요!</b></p>' : ''}
    <ul>${goals.map(([t, ok]) => `<li class="${ok ? 'ok' : ''}">${t}</li>`).join('')}</ul><svg viewBox="0 0 440 136" role="img" aria-label="날짜별 현금 비교"><polyline points="${line(rival)}" fill="none" stroke="#9aa5a8" stroke-width="3" stroke-dasharray="6 5"/><polyline points="${line(mine)}" fill="none" stroke="#ff7a45" stroke-width="5" stroke-linejoin="round" stroke-linecap="round"/><g font-size="13" fill="#2b3a42"><path d="M14 129h22" stroke="#ff7a45" stroke-width="5"/><text x="42" y="133">내 현금</text><path d="M104 129h22" stroke="#9aa5a8" stroke-width="3" stroke-dasharray="6 5"/><text x="132" y="133">라이벌 현금</text></g></svg>
    <p class="facts">${num(s.produced)}개 생산, 제때 납품 ${s.orders_on_time}건, 늦은 납품 ${s.orders_late}건, 고장 ${s.breakdowns}번</p><div class="acts"><button class="big alt" data-act="again">다시 도전</button><button class="big" data-act="next">${G.seed < STAGES ? '다음 공장' : '처음으로'}</button></div>`;
  $('end').hidden = false; stars ? (sfx.win(), world.celebrate(stars * 3)) : sfx.lose(); busy = false; $('go').disabled = false; $('end').querySelector('[data-act=next]').focus({ preventScroll: true });
}
$('end').onclick = e => { const a = e.target.dataset.act; if (!a) return; const seed = G.seed; if (a === 'again') return begin(() => api('', { stage: seed })); stage = clamp(seed + 1); store.set('fg-stage', stage); showTitle(); };

// ---------- 처음 하는 사람 안내 ----------
const COACH = [['s-orders', '주문을 눌러 받으세요. "여유"가 붙은 것부터 고르면 안전해요.'], ['s-machines', '많이 돌리면 빨리 닳아요. 떨림이 5에 가까우면 정비하세요.'], ['s-inspect', '검사를 하면 불량이 손님에게 덜 나갑니다.'], ['s-material', '제품 1개에 자재 1개가 들어요. 이틀 뒤에 오니 미리 사세요.'], [null, '다 정했으면 "하루 시작"을 누르세요!']];
function coach() {
  document.querySelectorAll('section.lit').forEach(s => s.classList.remove('lit')); const c = COACH[coachStep]; $('coach').hidden = !c; if (!c) return;
  $('coach').innerHTML = `<p>${esc(c[1])}</p><button>${coachStep < COACH.length - 1 ? '다음' : '알겠어요'}</button>`; $('coach').querySelector('button').onclick = () => { sfx.tap(); if (++coachStep >= COACH.length) endCoach(); else coach(); };
  if (c[0]) { $(c[0]).classList.add('lit'); $(c[0]).scrollIntoView({ block: 'nearest', behavior: calm ? 'auto' : 'smooth' }); }
}
function endCoach() { if (coachStep >= 0) store.set('fg-coach', true); coachStep = -1; coach(); }

// ---------- 현장 모드 ----------
// 하루를 시작하기 전에만 켤 수 있다. 켜져 있는 동안 날짜는 흐르지 않고 결정 패널은 숨는다
function setField(on) {
  if (player.active === on || (on && (!G || busy || G.done))) return;
  if (on) { selected = null; world.focus(null); mark(); player.start(); field.start(G.id); } else { field.stop(); player.stop(); }
  document.body.classList.toggle('field', on); $('b-field').textContent = on ? '현장 나가기' : '현장 모드'; $('b-field').setAttribute('aria-pressed', on); $('b-field').blur(); layout();
}

// ---------- 화면 배치 ----------
function layout() {
  const small = innerWidth <= 760, title = document.body.classList.contains('on-title'), field = document.body.classList.contains('field'), open = !title && !field && !document.body.classList.contains('busy');
  const px = parseInt(getComputedStyle(document.documentElement).getPropertyValue('--panel'), 10);
  if (field) return world.setInset({ left: 0, right: 0, bottom: 0, top: 0 });
  world.setInset(small ? { left: 0, right: 0, bottom: title ? innerHeight * .5 : open ? innerHeight * .52 : 0, top: title ? 0 : 70 } : { left: title ? Math.min(innerWidth * .36, 520) : 0, right: title ? 0 : open || !$('report').hidden ? px + 14 : 0, bottom: 0, top: 0 });
}
const labels = [];
function drawLabels() {
  if (!G || !G.today || player.active || document.body.classList.contains('busy')) { if (labels.length) { $('labels').innerHTML = ''; labels.length = 0; } return; }
  if (!labels.length) EQ.forEach(() => { const d = document.createElement('div'); $('labels').append(d); labels.push(d); });
  EQ.forEach((id, i) => { const e = T().equipment[id], [x, y] = world.machinePos(i), text = (innerWidth <= 760 ? '' : `${i + 1}호기 `) + (!e.available ? '수리 중' : plan.fix.has(id) ? '정비 예약' : e.wear_alarm ? '위험!' : plan.qty[id] ? plan.qty[id] + '개' : '쉼');
    const cls = 'lab' + (!e.available ? ' dead' : e.wear_alarm || plan.fix.has(id) ? ' hot' : ''); if (labels[i].textContent !== text) labels[i].textContent = text; if (labels[i].className !== cls) labels[i].className = cls; labels[i].style.transform = `translate(calc(${x.toFixed(1)}px - 50%),${y.toFixed(1)}px)`; });
}
function soundIcon() { $('b-sound').innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M4 9.500v5h3.500L12 18.500v-13L7.500 9.500z" fill="currentColor"/>${snd.isOn() ? '<path d="M15.500 9a4 4 0 0 1 0 6M18 6.500a8 8 0 0 1 0 11"/>' : '<path d="M16 9.500l5 5M21 9.500l-5 5"/>'}</svg>`; $('b-sound').setAttribute('aria-pressed', snd.isOn()); }

async function main() {
  await Promise.race([Promise.all([document.fonts.load('40px Jua', '공장'), document.fonts.load('40px Jua', 'AI 1')]), new Promise(r => setTimeout(r, 2500))]).catch(() => {});
  try { world = createWorld($('world'), { calm }); } catch (e) { console.error(e); $('title').innerHTML = '<h1>AI 공장장</h1><p class="lead">이 브라우저에서는 3D 화면을 켤 수 없습니다. 크롬이나 엣지 최신 버전으로 열어 주세요.</p><a href="/league">AI 리그 구경하기</a>'; return; }
  player = createPlayer(world, $('world'), { joy: $('joy'), run: $('b-run') });
  field = createField(world, player, { api, toast, store, onLost: text => { store.set('fg-save', null); toast(text, 'bad'); showTitle(); } });
  world.onPick(i => { if (G && !player.active && !busy && !document.body.classList.contains('busy')) { if (i === null) { if (selected !== null) select(selected); } else select(i); } }); world.onFrame(() => { drawLabels(); field.frame(); }); addEventListener('resize', layout);
  $('st-').onclick = () => { stage = clamp(stage - 1); store.set('fg-stage', stage); sfx.tap(); drawTitle(); }; $('st+').onclick = () => { stage = clamp(stage + 1); store.set('fg-stage', stage); sfx.tap(); drawTitle(); };
  $('start').onclick = () => begin(() => api('', { stage })); $('resume').onclick = () => begin(() => api('/' + store.get('fg-save', {}).id));
  $('b-sound').onclick = () => { snd.toggle(); soundIcon(); }; $('b-field').onclick = () => { sfx.tap(); setField(!player.active); }; $('b-help').onclick = () => { if (!busy) { setField(false); coachStep = 0; coach(); } }; $('b-home').onclick = () => { if (!busy) showTitle(); }; $('fast').onclick = () => { world.hurry(1.6); $('fast').hidden = true; };
  addEventListener('keydown', e => { if (player.active) { if (e.code === 'Escape' && !field.escape()) setField(false); return; } if (e.repeat || !['Space', 'Enter'].includes(e.code) || e.target.closest?.('button,a')) return; if (reportNext) { e.preventDefault(); reportNext(); } else if (G && !busy && !G.done && !document.body.classList.contains('on-title')) { e.preventDefault(); runDay(); } });
  soundIcon(); showTitle();
}
main();
