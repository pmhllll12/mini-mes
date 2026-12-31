// 현장 모드의 설비 이상: 상태 받아 오기, 방향 표시, 경보, 점검 패널.
// 이상 발생과 정답 판정은 서버(field.py)가 하고, 여기서는 받은 것을 보여 주고 고른 조치를 보낸다
import { EQ } from './world.js';
import { sfx } from './sound.js';

const POLL = 1000, RUSH_POLL = 500, NEAR = 3.9, FAR = 5;                                                    // 점검할 수 있는 거리(벨트 바로 앞에서도 되게), 패널이 닫히는 거리 (m)
const $ = id => document.getElementById(id), esc = s => String(s ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
const name = i => i + 1 + '호기', clockText = s => s >= 60 ? `${Math.floor(s / 60)}분 ${Math.round(s % 60)}초` : Math.round(s) + '초';
const ARROW = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2l8 18-8-4.500L4 20z" fill="currentColor"/></svg>';

export function createField(world, player, { api, toast, store, onLost }) {
  let run = null, state = null, timer = 0, offline = false, sending = false, beepAt = 0, hintAt = 0;
  let open = null, view = null, note = null, near = null, shown = '', asked = 0;                      // open: 점검 중인 설비 번호, note: 마지막 조치 결과

  const url = (g, eq = null) => `/${g.id}/field?` + new URLSearchParams({ ...(eq === null ? {} : { inspect: EQ[eq] }), ...(g.rush ? { rush: 1 } : {}) });   // run: 지금 현장 {id, rush}. 바뀌면 옛 응답을 버린다
  const incident = i => state?.equipment[EQ[i]].incident;
  function take(next) {                                                                    // 늦게 도착한 옛 응답은 버린다
    if (state && next.clock < state.clock) return false;
    EQ.forEach((eq, i) => {
      const now = next.equipment[eq].incident, was = state?.equipment[eq].incident;
      if (now && now.id !== was?.id) { toast(`${name(i)}에 이상이 생겼어요`, 'bad'); if (open === i) note = null; }
      world.setAlert(i, !!now);
    });
    state = next; if (open !== null && next.inspection?.equipment_id === EQ[open]) view = next.inspection;
    drawAlerts(); drawPanel(); if (next.rush) drawRush(next.rush); return true;
  }
  async function poll() {
    clearTimeout(timer); const mine = run, eq = open; if (!mine) return;
    try { const s = await api(url(mine, eq)); if (run !== mine) return; offline = false; take(s); }
    catch (e) {
      if (run !== mine) return; if (e.status === 404) return onLost(e.message);
      if (e.status && eq !== null && open === eq) { closePanel(); toast(e.message, 'bad'); } else if (!offline) { offline = true; toast(e.status ? e.message : '서버와 연결이 끊겼습니다. 다시 시도하고 있어요.', 'bad'); }
    }
    clearTimeout(timer); if (!state?.rush?.result) timer = setTimeout(poll, mine.rush ? RUSH_POLL : POLL);
  }

  // ---------- 방향 표시 ----------
  const rows = EQ.map((_, i) => { const d = document.createElement('div'); d.className = 'alert'; d.hidden = true; d.innerHTML = `<i>${ARROW}</i><strong>${name(i)} 이상</strong><span></span>`; $('alerts').append(d); return { d, arrow: d.firstChild, text: d.lastChild }; });
  function drawAlerts() {
    rows.forEach((r, i) => { const inc = incident(i), e = state?.equipment[EQ[i]]; r.d.hidden = !inc; if (!inc) return;
      r.d.classList.toggle('drop', inc.dropping); r.text.textContent = `${clockText(inc.elapsed_sec)}째, 가동률 ${Math.round(e.availability)}%, 품질 ${Math.round(e.quality)}%`; });
  }

  // ---------- 점검 패널 ----------
  const LEVEL = { ok: '정상', high: '높음', low: '낮음' };
  function drawPanel() {
    if (open === null || !view) return; 
    const meters = [...view.sensors.map(s => [s.label, `${s.value.toFixed(1)}${s.unit}`, `정상 ${s.normal[0]}~${s.normal[1]}`, s.state]),
      ...view.levels.map(l => [l.label, l.value.toFixed(1) + '%', '', l.state])];
    $('i-meters').innerHTML = meters.map(([l, v, n, s]) => `<li class="${s}"><span>${l}</span><strong>${v}</strong><em>${LEVEL[s]}</em><small>${n}</small></li>`).join('');
    // 버튼은 내용이 바뀔 때만 다시 그린다 (1초마다 그리면 누르는 중에 사라지고 초점을 잃는다)
    const key = JSON.stringify([open, view.actions, note, sending]); if (key === shown) return; shown = key;
    $('i-title').textContent = `${name(open)} 점검`;
    $('i-note').className = note?.kind || ''; $('i-note').textContent = note?.text || (view.actions.length ? '센서값을 보고 알맞은 조치를 고르세요.' : '이상이 없습니다.');
    $('i-acts').innerHTML = view.actions.map((a, k) => `<button data-act="${esc(a.id)}" ${a.tried || sending ? 'disabled' : ''}><b>${k + 1}</b>${esc(a.text)}</button>`).join('');
  }
  async function openPanel(i) {
    if (open === i) return; closeHistory(); open = i; view = note = null; shown = ''; sfx.tap(); $('i-title').textContent = `${name(i)} 점검`; $('i-meters').innerHTML = $('i-acts').innerHTML = ''; $('i-note').className = ''; $('i-note').textContent = '센서값을 읽고 있어요.';
    $('inspectbox').hidden = false; await poll();
  }
  function tooFar() {                                                                      // E를 눌렀는데 점검할 수 없으면 까닭을 알려 준다
    const p = player.position, gaps = world.machineGaps(p.x, p.z), i = pick(gaps); if (!state || performance.now() < hintAt) return; hintAt = performance.now() + 1500;
    toast(gaps[i] <= NEAR ? `${name(i)}는 수리 중이라 점검할 수 없어요` : `${name(i)}에 더 가까이 가세요 (${Math.ceil(gaps[i] - NEAR)}m 더)`);
  }
  // 가까운 설비. 점검할 수 있는 거리에 여럿 있으면 이상이 난 쪽을 먼저 고른다
  const pick = gaps => gaps.map((d, i) => [d <= NEAR && !!incident(i) ? 0 : d <= NEAR && state?.equipment[EQ[i]].available ? 1 : 2, d, i]).sort((a, b) => a[0] - b[0] || a[1] - b[1])[0][2];
  function closePanel() { if (open === null) return false; open = view = note = null; $('inspectbox').hidden = true; return true; }
  async function act(action) {
    const i = open, inc = view?.incident_id, mine = run; if (sending || i === null || !inc || !view.actions.some(a => a.id === action && !a.tried)) return;
    sending = true; drawPanel();
    try {
      const out = await api(url(mine), { incident_id: inc, action }); if (run !== mine) return; const r = out.result;
      if (open === i) note = r.correct ? { kind: 'good', text: `해결! 원인은 ${r.cause}입니다. ${r.message} (${clockText(r.duration_sec)}, 조치 ${r.attempts}번)${r.points ? ` +${r.points}점` : ''}` } : { kind: 'wrong', text: r.message };
      else toast(r.correct ? `${name(i)} 해결` : r.message, r.correct ? 'gold' : 'bad');
      r.correct ? sfx.badge() : sfx.bad(); sending = false; take(out);
    } catch (e) { if (run !== mine) return; if (e.status === 404) return onLost(e.message); toast(e.status ? e.message : '서버에 연결하지 못했습니다. 다시 눌러 주세요.', 'bad'); }
    finally { sending = false; if (run === mine) { drawPanel(); if (!state?.rush?.result) poll(); } }
  }

  // ---------- 조치 이력 ----------
  const mttr = (label, m) => `<div><span>${label}</span><strong>${m?.count ? clockText(m.mttr_sec) : '-'}</strong><small>${m ? m.count + '건' : '불러오지 못함'}</small></div>`;
  const when = t => new Date(t).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit', hour12: false });
  function drawHistory(h) {
    $('hi-body').innerHTML = `<h4>평균 조치 시간(MTTR)</h4><div class="mttr">${mttr('이번 판', h.play)}${mttr('전체 플레이어', h.all)}</div>`
      + (h.saved ? '' : '<p class="unsaved">저장소에 연결하지 못해 이번 판의 이력만 보여 줍니다.</p>')
      + (h.items.length ? `<h4>이번 판의 최근 조치</h4><ol>${h.items.map(r => `<li class="${r.result === 'first_try' ? 'good' : 'retry'}"><b>${name(EQ.indexOf(r.equipment_id))}</b><strong>${esc(r.cause)}</strong><em>${clockText(r.duration_sec)}</em><small>${when(r.started_at)} 발생, ${r.result === 'first_try' ? '한 번에 해결' : r.actions.length + '번째에 해결'}</small><small>${r.actions.map(esc).join(' → ')}</small></li>`).join('')}</ol>`
        : '<p>아직 조치한 이상이 없습니다. 이상을 해결하면 여기에 쌓입니다.</p>');
  }
  function closeHistory() { if ($('historybox').hidden) return false; $('historybox').hidden = true; $('b-history').setAttribute('aria-expanded', false); return true; }
  async function toggleHistory() {
    $('b-history').blur(); if (closeHistory()) return; closePanel(); sfx.tap(); const mine = run, ask = ++asked;
    $('historybox').hidden = false; $('b-history').setAttribute('aria-expanded', true); $('hi-body').innerHTML = '<p>이력을 불러오고 있어요.</p>';
    try { const h = await api(`/${mine.id}/field/history`); if (run === mine && ask === asked) drawHistory(h); }
    catch (e) { if (run !== mine || ask !== asked) return; if (e.status === 404) return onLost(e.message); $('hi-body').innerHTML = '<p>이력을 불러오지 못했습니다. 닫았다가 다시 열어 주세요.</p>'; }
  }

  // ---------- 3분 출동 ----------
  // 시간, 점수, 별은 서버(rush.py)가 정한다. 남은 시간만 다음 응답이 올 때까지 화면에서 이어서 센다
  const best = () => store.get('fg-rush', null), stars = n => [0, 1, 2].map(i => i < n ? '<b>★</b>' : '★').join('');
  let syncAt = 0, tick = -1;
  function drawRush(r) {
    syncAt = performance.now(); $('r-score').textContent = r.score.toLocaleString('ko-KR'); $('r-combo').textContent = r.combo; $('r-mult').textContent = r.multiplier > 1 ? `점수 ${r.multiplier}배` : '';
    $('r-plant').textContent = Math.round(r.plant) + '%'; $('r-bar').style.width = Math.max(0, (r.plant - r.fail_at) / (95 - r.fail_at) * 100) + '%'; $('r-plant').parentElement.classList.toggle('danger', r.plant < r.fail_at + 12);
    if (r.result) endRush(r.result);
  }
  function setRush(on) { document.body.classList.toggle('rushing', on); $('b-rush').textContent = on ? '그만하기' : '3분 출동'; $('b-rush').blur(); }
  function enterShift(game, rush) {                                                        // 평소 현장과 출동을 오갈 때 화면에 남은 것을 비운다
    clearTimeout(timer); closePanel(); closeHistory(); run = { id: game, rush }; state = null; near = null; beepAt = 0; offline = sending = false; tick = -1; setRush(rush);
    rows.forEach(r => { r.d.hidden = true; }); EQ.forEach((_, i) => world.setAlert(i, false));
  }
  function rushCard(html) { $('rushbox').innerHTML = html; $('rushbox').hidden = false; $('rushbox').querySelector('[data-rush=go]').focus({ preventScroll: true }); }
  function closeRushCard() { if ($('rushbox').hidden) return false; $('rushbox').hidden = true; if (run?.rush) { enterShift(run.id, false); poll(); } return true; }
  function askRush() {
    closePanel(); closeHistory(); const b = best();
    rushCard(`<h3>3분 출동</h3><div class="stars">${stars(b?.stars || 0)}</div><p>${b ? `최고 기록 ${b.score.toLocaleString('ko-KR')}점` : '아직 기록이 없습니다'}</p>
      <ul><li>3분 동안 설비 이상을 최대한 많이 고치세요.</li><li>빨리 고칠수록, 한 번에 맞히는 것이 이어질수록 점수가 커집니다.</li><li>공장 가동률이 60%까지 떨어지면 바로 끝납니다.</li></ul>
      <div class="acts"><button class="big alt" data-rush="close">닫기</button><button class="big" data-rush="go">출동!</button></div><button class="link" data-rush="board">순위 보기</button><div id="r-board"></div>`);
  }
  async function startRush() {
    const from = run; $('rushbox').querySelectorAll('button').forEach(b => { b.disabled = true; });
    try { const s = await api(`/${from.id}/rush`, {}); if (run !== from) return; $('rushbox').hidden = true; enterShift(from.id, true); sfx.go(); take(s); poll(); }
    catch (e) { if (run !== from) return; if (e.status === 404) return onLost(e.message); toast(e.status ? e.message : '서버에 연결하지 못했습니다.', 'bad'); $('rushbox').querySelectorAll('button').forEach(b => { b.disabled = false; }); }
  }
  function endRush(r) {
    if (!$('rushbox').hidden) return; clearTimeout(timer); closePanel(); const old = best(), record = r.score > (old?.score || 0); if (record) store.set('fg-rush', { score: r.score, stars: Math.max(r.stars, old?.stars || 0) }); else if (r.stars > (old?.stars || 0)) store.set('fg-rush', { ...old, stars: r.stars });
    r.stars ? sfx.win() : sfx.lose();
    rushCard(`<h3>${r.reason === 'time' ? '출동 완료!' : '공장이 멈췄습니다'}</h3><div class="stars">${stars(r.stars)}</div><p class="sum">${r.score.toLocaleString('ko-KR')}점</p><p>${record ? '새 최고 기록!' : `최고 기록 ${(old?.score || 0).toLocaleString('ko-KR')}점`}</p>
      <dl><dt>해결한 이상</dt><dd>${r.solved}건</dd><dt>한 번에 맞힘</dt><dd>${r.first_try}건 (최대 ${r.best_combo}연속)</dd><dt>평균 조치 시간</dt><dd>${r.mttr_sec === null ? '-' : clockText(r.mttr_sec)}</dd>${r.slowest ? `<dt>가장 오래 걸린 이상</dt><dd>${name(EQ.indexOf(r.slowest.equipment_id))} ${esc(r.slowest.cause)}, ${clockText(r.slowest.duration_sec)}</dd>` : ''}${r.bonus ? `<dt>가동률 보너스</dt><dd>+${r.bonus}점</dd>` : ''}</dl>
      <form id="r-form"><label for="r-name">순위표에 올릴 이름</label><div><input id="r-name" maxlength="16" autocomplete="off" placeholder="2~16자" value="${esc(store.get('fg-name', ''))}"><button data-rush="save">순위 등록</button></div><small>누구나 볼 수 있으니 실명은 쓰지 마세요.</small></form><div id="r-board"></div>
      ${r.stars === 0 ? '<p>설비 여러 대를 오래 두면 가동률이 빠르게 떨어집니다. 먼저 난 이상부터 고쳐 보세요.</p>' : ''}<div class="acts"><button class="big alt" data-rush="close">현장으로</button><button class="big" data-rush="go">다시 출동</button></div>`);
  }
  $('b-rush').onclick = () => { sfx.tap(); if (run?.rush) { enterShift(run.id, false); poll(); toast('출동을 그만뒀습니다'); } else askRush(); };
  // 순위: 점수는 서버가 가진 것을 쓰고 이름만 보낸다. 이름마다 최고 기록 하나만 보인다
  const rankRow = (r, me) => `<li class="${me ? 'me' : ''}"><b>${r.rank}</b><strong>${esc(r.nickname)}</strong><em>${r.score.toLocaleString('ko-KR')}점</em></li>`;
  function drawBoard(b) {
    const tab = (p, t) => `<button data-period="${p}" aria-pressed="${b.period === p}">${t}</button>`, mine = r => b.me?.rank === r.rank;
    $('r-board').innerHTML = `<div class="tabs">${tab('week', '이번 주')}${tab('all', '전체')}</div>`
      + (b.items.length ? `<ol>${b.items.map(r => rankRow(r, mine(r))).join('')}${b.me && !b.items.some(mine) ? '<li class="gap">⋯</li>' + rankRow(b.me, true) : ''}</ol><small>${b.players}명 참가, 이름마다 최고 기록</small>` : '<p>아직 기록이 없습니다. 첫 번째로 올려 보세요!</p>');
  }
  async function board(period, name) {                                                     // name이 있으면 등록하고, 없으면 보기만 한다
    const mine = run, box = $('r-board'), ask = ++asked, buttons = $('rushbox').querySelectorAll('[data-rush=save],[data-rush=board],[data-period]'); buttons.forEach(b => { b.disabled = true; });
    try {
      const out = await api(`/${mine.id}/rush/board?period=${period}`, name === undefined ? undefined : { name }); if (run !== mine || ask !== asked || !box.isConnected) return;
      if (name !== undefined) { store.set('fg-name', name); $('r-form').remove(); sfx.badge(); } $('rushbox').querySelector('[data-rush=board]')?.remove();
      drawBoard(out); box.scrollIntoView({ block: 'nearest' });
    } catch (e) { if (run !== mine || ask !== asked || !box.isConnected) return; if (e.status === 404) return onLost(e.message); toast(e.status ? e.message : '서버에 연결하지 못했습니다.', 'bad'); buttons.forEach(b => { b.disabled = false; }); }
  }
  $('rushbox').addEventListener('click', e => { const b = e.target.closest('[data-rush],[data-period]'); if (!b || b.dataset.rush === 'save') return; if (b.dataset.rush === 'go') return startRush(); sfx.tap(); if (b.dataset.rush === 'close') closeRushCard(); else board(b.dataset.period || 'week'); });
  $('rushbox').addEventListener('submit', e => { e.preventDefault(); const name = $('r-name').value.trim(); if (name.length < 2) { toast('이름을 2자 이상 써 주세요', 'bad'); $('r-name').focus(); } else if (!$('r-form').querySelector('button').disabled) board('week', name); });
  $('rushbox').addEventListener('keydown', e => { if (e.target.id === 'r-name' && e.code !== 'Escape') e.stopPropagation(); });   // 이름을 쓰는 동안 WASD가 이동 키로 먹히지 않게

  $('b-history').onclick = toggleHistory; $('hi-close').onclick = closeHistory;
  $('i-acts').addEventListener('click', e => { const b = e.target.closest('[data-act]'); if (b) act(b.dataset.act); });
  $('i-close').onclick = closePanel; $('b-inspect').onclick = () => { $('b-inspect').blur(); if (near !== null) openPanel(near); };
  addEventListener('keydown', e => { if (!run || !$('rushbox').hidden || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.code === 'KeyE') { e.preventDefault(); if (open !== null) closePanel(); else if (near !== null) openPanel(near); else tooFar(); }
    else if (e.code === 'KeyH' && !run.rush) { e.preventDefault(); toggleHistory(); }
    else if (/^(Digit|Numpad)[123]$/.test(e.code) && open !== null) { const a = view?.actions[Number(e.code.at(-1)) - 1]; if (a) act(a.id); } });

  return {
    // Esc: 열린 창부터 닫는다. 출동 중에는 실수로 나가지 않도록 여기서 멈춘다
    escape() { if (closeRushCard() || closePanel() || closeHistory()) return true; if (run?.rush) toast("출동을 끝내려면 '그만하기'를 누르세요"); return !!run?.rush; },
    start(game) { enterShift(game, false); $('alerts').hidden = false; poll(); },
    stop() { run = null; clearTimeout(timer); closePanel(); closeHistory(); $('rushbox').hidden = true; setRush(false); near = null; state = null; sending = false; $('alerts').hidden = $('b-inspect').hidden = true; rows.forEach(r => { r.d.hidden = true; }); EQ.forEach((_, i) => world.setAlert(i, false)); },
    frame() {                                                                              // 화면을 그릴 때마다: 화살표, 점검 안내, 경보음
      if (!run) return; const p = player.position;
      if (state?.rush && !state.rush.result) { const left = Math.ceil(Math.max(0, state.rush.left_sec - Math.min(3, (performance.now() - syncAt) / 1000))); if (left !== tick) { tick = left; $('r-time').textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`; $('r-time').parentElement.classList.toggle('danger', left <= 10); if (left > 0 && left <= 5) sfx.tap(); } }
      rows.forEach((r, i) => { if (!r.d.hidden) r.arrow.style.transform = `rotate(${player.heading(...world.machineAt(i)).toFixed(3)}rad)`; });
      const gaps = world.machineGaps(p.x, p.z), i = pick(gaps), ok = gaps[i] <= NEAR && state?.equipment[EQ[i]].available; near = ok ? i : null;
      if (open !== null && (gaps[open] > FAR || (near !== null && near !== open && incident(near)))) closePanel();   // 고장 난 다른 설비 앞에 서면 앞의 창을 닫아 바로 점검할 수 있게
      $('b-inspect').hidden = !ok || open !== null || !$('rushbox').hidden; if (ok && $('b-inspect').dataset.eq !== String(i)) { $('b-inspect').dataset.eq = i; $('b-inspect').innerHTML = `<b>E</b> ${name(i)} 점검`; }
      const now = performance.now(); if (now > beepAt && EQ.some((_, k) => incident(k) && !incident(k).inspected)) { beepAt = now + 1500; sfx.alarm(); }   // 점검을 시작하면 그 설비의 경보음은 멈춘다
    },
  };
}
