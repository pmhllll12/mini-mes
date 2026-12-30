// 현장 모드의 설비 이상: 상태 받아 오기, 방향 표시, 경보, 점검 패널.
// 이상 발생과 정답 판정은 서버(field.py)가 하고, 여기서는 받은 것을 보여 주고 고른 조치를 보낸다
import { EQ } from './world.js';
import { sfx } from './sound.js';

const POLL = 1000, NEAR = 3.9, FAR = 5;                                                    // 점검할 수 있는 거리(벨트 바로 앞에서도 되게), 패널이 닫히는 거리 (m)
const $ = id => document.getElementById(id), esc = s => String(s ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
const name = i => i + 1 + '호기', clockText = s => s >= 60 ? `${Math.floor(s / 60)}분 ${Math.round(s % 60)}초` : Math.round(s) + '초';
const ARROW = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2l8 18-8-4.500L4 20z" fill="currentColor"/></svg>';

export function createField(world, player, { api, toast, onLost }) {
  let id = null, state = null, timer = 0, offline = false, sending = false, beepAt = 0, hintAt = 0;
  let open = null, view = null, note = null, near = null, shown = '', asked = 0;                      // open: 점검 중인 설비 번호, note: 마지막 조치 결과

  const incident = i => state?.equipment[EQ[i]].incident;
  function take(next) {                                                                    // 늦게 도착한 옛 응답은 버린다
    if (state && next.clock < state.clock) return false;
    EQ.forEach((eq, i) => {
      const now = next.equipment[eq].incident, was = state?.equipment[eq].incident;
      if (now && now.id !== was?.id) { toast(`${name(i)}에 이상이 생겼어요`, 'bad'); if (open === i) note = null; }
      world.setAlert(i, !!now);
    });
    state = next; if (open !== null && next.inspection?.equipment_id === EQ[open]) view = next.inspection;
    drawAlerts(); drawPanel(); return true;
  }
  async function poll() {
    clearTimeout(timer); const mine = id, eq = open; if (!mine) return;
    try { const s = await api(`/${mine}/field${eq === null ? '' : '?inspect=' + EQ[eq]}`); if (id !== mine) return; offline = false; take(s); }
    catch (e) {
      if (id !== mine) return; if (e.status === 404) return onLost(e.message);
      if (e.status && asked !== null && open === asked) { closePanel(); toast(e.message, 'bad'); } else if (!offline) { offline = true; toast(e.status ? e.message : '서버와 연결이 끊겼습니다. 다시 시도하고 있어요.', 'bad'); }
    }
    clearTimeout(timer); timer = setTimeout(poll, POLL);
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
    const i = open, inc = view?.incident_id, mine = id; if (sending || i === null || !inc || !view.actions.some(a => a.id === action && !a.tried)) return;
    sending = true; drawPanel();
    try {
      const out = await api(`/${mine}/field`, { incident_id: inc, action }); if (id !== mine) return; const r = out.result;
      if (open === i) note = r.correct ? { kind: 'good', text: `해결! 원인은 ${r.cause}입니다. ${r.message} (${clockText(r.duration_sec)}, 조치 ${r.attempts}번)` } : { kind: 'wrong', text: r.message };
      else toast(r.correct ? `${name(i)} 해결` : r.message, r.correct ? 'gold' : 'bad');
      r.correct ? sfx.badge() : sfx.bad(); sending = false; take(out);
    } catch (e) { if (id !== mine) return; if (e.status === 404) return onLost(e.message); toast(e.status ? e.message : '서버에 연결하지 못했습니다. 다시 눌러 주세요.', 'bad'); }
    finally { sending = false; if (id === mine) { drawPanel(); poll(); } }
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
    $('b-history').blur(); if (closeHistory()) return; closePanel(); sfx.tap(); const mine = id, ask = ++asked;
    $('historybox').hidden = false; $('b-history').setAttribute('aria-expanded', true); $('hi-body').innerHTML = '<p>이력을 불러오고 있어요.</p>';
    try { const h = await api(`/${mine}/field/history`); if (id === mine && ask === asked) drawHistory(h); }
    catch (e) { if (id !== mine || ask !== asked) return; if (e.status === 404) return onLost(e.message); $('hi-body').innerHTML = '<p>이력을 불러오지 못했습니다. 닫았다가 다시 열어 주세요.</p>'; }
  }

  $('b-history').onclick = toggleHistory; $('hi-close').onclick = closeHistory;
  $('i-acts').addEventListener('click', e => { const b = e.target.closest('[data-act]'); if (b) act(b.dataset.act); });
  $('i-close').onclick = closePanel; $('b-inspect').onclick = () => { $('b-inspect').blur(); if (near !== null) openPanel(near); };
  addEventListener('keydown', e => { if (!id || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.code === 'KeyE') { e.preventDefault(); if (open !== null) closePanel(); else if (near !== null) openPanel(near); else tooFar(); }
    else if (e.code === 'KeyH') { e.preventDefault(); toggleHistory(); }
    else if (/^(Digit|Numpad)[123]$/.test(e.code) && open !== null) { const a = view?.actions[Number(e.code.at(-1)) - 1]; if (a) act(a.id); } });

  return {
    closePanel: () => closePanel() || closeHistory(),
    start(game) { id = game; state = null; beepAt = 0; offline = false; $('alerts').hidden = false; poll(); },
    stop() { id = null; clearTimeout(timer); closePanel(); closeHistory(); near = null; state = null; sending = false; $('alerts').hidden = $('b-inspect').hidden = true; rows.forEach(r => { r.d.hidden = true; }); EQ.forEach((_, i) => world.setAlert(i, false)); },
    frame() {                                                                              // 화면을 그릴 때마다: 화살표, 점검 안내, 경보음
      if (!id) return; const p = player.position;
      rows.forEach((r, i) => { if (!r.d.hidden) r.arrow.style.transform = `rotate(${player.heading(...world.machineAt(i)).toFixed(3)}rad)`; });
      const gaps = world.machineGaps(p.x, p.z), i = pick(gaps), ok = gaps[i] <= NEAR && state?.equipment[EQ[i]].available; near = ok ? i : null;
      if (open !== null && gaps[open] > FAR) closePanel();
      $('b-inspect').hidden = !ok || open !== null; if (ok && $('b-inspect').dataset.eq !== String(i)) { $('b-inspect').dataset.eq = i; $('b-inspect').innerHTML = `<b>E</b> ${name(i)} 점검`; }
      const now = performance.now(); if (now > beepAt && EQ.some((_, k) => incident(k) && !incident(k).inspected)) { beepAt = now + 1500; sfx.alarm(); }   // 점검을 시작하면 그 설비의 경보음은 멈춘다
    },
  };
}
