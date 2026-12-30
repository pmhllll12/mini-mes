// 현장 모드의 작업자: 모양, 이동, 충돌, 3인칭 카메라, 화면 조이스틱.
// 입력과 표시만 맡는다. 판정이 필요한 일은 여기서 하지 않고 서버가 한다
import * as T from './vendor/three.module.min.js';
import { add, box, cyl, mat, C, clamp, lerp } from './world.js';

const RADIUS = .34, WALK = 3.4, RUN = 6.4, EYE = 1.55, FAR = 6.2;
const LIMIT = { x0: -18, x1: 18, z0: -11.2, z1: 12 };                                     // 섬 밖으로 떨어지지 않게
const KEYS = { KeyW: [0, 1], ArrowUp: [0, 1], KeyS: [0, -1], ArrowDown: [0, -1], KeyA: [-1, 0], ArrowLeft: [-1, 0], KeyD: [1, 0], ArrowRight: [1, 0] };

// 장애물(네모 x0·x1·z0·z1 또는 원 x·z·r)에 겹친 만큼 p를 밖으로 민다. 뒤에 있는 장애물이 우선이다
export function pushOut(p, r, solids, limit = LIMIT) {
  for (let n = 0; n < 3; n++) for (const s of solids) {
    const cx = s.r ? s.x : clamp(p.x, s.x0, s.x1), cz = s.r ? s.z : clamp(p.z, s.z0, s.z1);
    const dx = p.x - cx, dz = p.z - cz, d = Math.hypot(dx, dz), need = r + (s.r || 0);
    if (d >= need) continue;
    if (d > 1e-6) { p.x = cx + dx / d * need; p.z = cz + dz / d * need; }
    else if (s.r) p.x += need;
    else {                                                                                 // 네모 안쪽이면 가장 가까운 변으로
      const out = [[p.x - s.x0, 'x', s.x0 - r], [s.x1 - p.x, 'x', s.x1 + r], [p.z - s.z0, 'z', s.z0 - r], [s.z1 - p.z, 'z', s.z1 + r]].sort((a, b) => a[0] - b[0])[0];
      p[out[1]] = out[2];
    }
  }
  p.x = clamp(p.x, limit.x0, limit.x1); p.z = clamp(p.z, limit.z0, limit.z1);
}
const inside = (x, z, s, m) => s.r ? Math.hypot(x - s.x, z - s.z) < s.r + m : x > s.x0 - m && x < s.x1 + m && z > s.z0 - m && z < s.z1 + m;
const turn = (from, to, k) => from + Math.atan2(Math.sin(to - from), Math.cos(to - from)) * k;

function buildWorker() {
  const g = new T.Group(), b = new T.Group(), NAVY = 0x35577d, SKIN = 0xf0c39b, VEST = 0xff8a3d, SHINE = mat(0xf4f7d0, { emissive: 0xf4f7d0, emissiveIntensity: .25 }); g.add(b);
  const legs = [-.14, .14].map(x => { const l = new T.Group(); l.position.set(x, .72, 0); b.add(l); box(l, .22, .62, .25, NAVY, 0, -.62, 0, .07); box(l, .235, .05, .265, SHINE, 0, -.42, 0, .02); box(l, .24, .16, .38, C.dark, 0, -.72, .05, .06); return l; });
  box(b, .56, .62, .34, NAVY, 0, .68, 0, .11); box(b, .6, .44, .39, VEST, 0, .84, 0, .1); box(b, .615, .06, .405, SHINE, 0, .94, 0, .02);
  for (const x of [-.17, .17]) box(b, .06, .44, .41, SHINE, x, .85, 0, .02);
  box(b, .57, .07, .36, C.dark, 0, .74, 0, .03);                                            // 공구 벨트
  cyl(b, .09, .1, .1, SKIN, 0, 1.27, 0, 12); add(b, new T.SphereGeometry(.21, 20, 16), SKIN, 0, 1.51, 0);
  for (const x of [-.08, .08]) add(b, new T.SphereGeometry(.027, 8, 8), C.dark, x, 1.52, .192, false);
  add(b, new T.SphereGeometry(.03, 8, 8), 0xe2a77c, 0, 1.46, .21, false);
  add(b, new T.SphereGeometry(.25, 24, 12, 0, Math.PI * 2, 0, Math.PI / 2), C.yellow, 0, 1.58, 0); cyl(b, .27, .27, .035, C.yellow, 0, 1.565, 0); box(b, .3, .035, .16, C.yellow, 0, 1.565, .25, .015); box(b, .07, .05, .4, C.yellow, 0, 1.8, 0, .02);
  const arms = [-.37, .37].map(x => { const a = new T.Group(); a.position.set(x, 1.24, 0); b.add(a); box(a, .16, .5, .19, NAVY, 0, -.5, 0, .07); box(a, .175, .05, .205, SHINE, 0, -.36, 0, .02); add(a, new T.SphereGeometry(.095, 12, 10), C.light, 0, -.55, 0); return a; });
  return { g, b, legs, arms };
}

export function createPlayer(world, canvas, { joy, run, limit = LIMIT, floor = f => Math.abs(f.x) < 14.4 && f.z > -7 && f.z < 4.8, spawn = [-3.1, 4] }) {
  const me = buildWorker(), pos = me.g.position, knob = joy.firstElementChild; me.g.visible = false; world.scene.add(me.g);
  const keys = new Set(), stick = { id: null, x: 0, y: 0 }, vel = { x: 0, z: 0 }, view = { yaw: 0, pitch: .3, dist: FAR, want: FAR };
  let on = false, placed = false, stride = 0, look = null, ground = .2;
  const clear = () => { keys.clear(); stick.id = null; stick.x = stick.y = 0; look = null; knob.style.transform = ''; run.setAttribute('aria-pressed', 'false'); vel.x = vel.z = 0; };

  addEventListener('keydown', e => { if (!on || e.ctrlKey || e.metaKey || e.altKey) return; if (KEYS[e.code] || e.key === 'Shift') { keys.add(e.key === 'Shift' ? 'Shift' : e.code); e.preventDefault(); } });
  addEventListener('keyup', e => { keys.delete(e.key === 'Shift' ? 'Shift' : e.code); });
  addEventListener('blur', () => { if (on) clear(); });                                     // 창을 벗어난 사이 뗀 키가 눌린 채로 남지 않게

  canvas.addEventListener('pointerdown', e => { if (on && !look) look = { id: e.pointerId, x: e.clientX, y: e.clientY }; });
  canvas.addEventListener('pointermove', e => { if (!on || look?.id !== e.pointerId) return; view.yaw -= (e.clientX - look.x) * .0055; view.pitch = clamp(view.pitch + (e.clientY - look.y) * .004, -.05, 1.15); look.x = e.clientX; look.y = e.clientY; });
  for (const k of ['pointerup', 'pointercancel']) canvas.addEventListener(k, e => { if (look?.id === e.pointerId) look = null; });
  canvas.addEventListener('wheel', e => { if (on) view.want = clamp(view.want * Math.exp(e.deltaY * .001), 3, 9); }, { passive: true });

  const pull = e => { const b = joy.getBoundingClientRect(), R = b.width / 2; let x = (e.clientX - b.left - R) / R, y = (e.clientY - b.top - R) / R; const d = Math.hypot(x, y); if (d > 1) { x /= d; y /= d; }
    stick.x = x; stick.y = -y; knob.style.transform = `translate(${x * R * .6}px,${y * R * .6}px)`; };
  joy.addEventListener('pointerdown', e => { if (stick.id !== null) return; stick.id = e.pointerId; joy.setPointerCapture(e.pointerId); pull(e); });
  joy.addEventListener('pointermove', e => { if (e.pointerId === stick.id) pull(e); });
  for (const k of ['pointerup', 'pointercancel']) joy.addEventListener(k, e => { if (e.pointerId !== stick.id) return; stick.id = null; stick.x = stick.y = 0; knob.style.transform = ''; });
  run.addEventListener('click', () => run.setAttribute('aria-pressed', String(run.getAttribute('aria-pressed') !== 'true')));

  function move(dt) {
    let sx = stick.x, sy = stick.y; for (const k of keys) if (KEYS[k]) { sx += KEYS[k][0]; sy += KEYS[k][1]; }
    const len = Math.hypot(sx, sy), amount = len < .12 ? 0 : Math.min(1, len), fast = keys.has('Shift') || run.getAttribute('aria-pressed') === 'true', v = amount * (fast ? RUN : WALK);
    const s = Math.sin(view.yaw), c = Math.cos(view.yaw), dx = amount ? (sx * c - sy * s) / len : 0, dz = amount ? (-sx * s - sy * c) / len : 0, k = 1 - Math.exp(-dt * 12);
    vel.x = lerp(vel.x, dx * v, k); vel.z = lerp(vel.z, dz * v, k);
    const solids = world.obstacles(), far = Math.hypot(vel.x, vel.z) * dt, n = Math.max(1, Math.ceil(far / .12)), px = pos.x, pz = pos.z;
    for (let i = 0; i < n; i++) { pos.x += vel.x * dt / n; pos.z += vel.z * dt / n; pushOut(pos, RADIUS, solids, limit); }   // 빨리 달려도 얇은 벽을 건너뛰지 않게 나눠서 간다
    const inFactory = floor(pos); ground = lerp(ground, inFactory ? .2 : .02, 1 - Math.exp(-dt * 14)); pos.y = ground;
    const speed = Math.hypot(pos.x - px, pos.z - pz) / Math.max(dt, 1e-3), swing = clamp(speed / WALK, 0, 1.5); stride += dt * (4 + speed * 1.7);
    if (amount) me.g.rotation.y = turn(me.g.rotation.y, Math.atan2(dx, dz), 1 - Math.exp(-dt * 12));
    const w = Math.sin(stride) * .55 * swing; me.legs[0].rotation.x = w; me.legs[1].rotation.x = -w; me.arms[0].rotation.x = -w; me.arms[1].rotation.x = w;
    me.b.position.y = swing > .1 ? Math.abs(Math.cos(stride)) * .05 * swing : Math.sin(stride * .5) * .008; me.b.rotation.x = swing > 1.1 ? .12 : 0;
    return solids;
  }
  function follow(dt, camera, solids) {
    const cp = Math.cos(view.pitch), dir = [Math.sin(view.yaw) * cp, Math.sin(view.pitch), Math.cos(view.yaw) * cp], y0 = pos.y + EYE;
    let free = view.want;                                                                  // 머리에서 카메라까지 가리는 것이 있으면 그 앞까지만 물러난다
    for (let d = .4; d < view.want; d += .15) { const x = pos.x + dir[0] * d, y = y0 + dir[1] * d, z = pos.z + dir[2] * d; if (y < .35 || solids.some(s => y < s.h && inside(x, z, s, .22))) { free = Math.max(.6, d - .15); break; } }
    view.dist = free < view.dist ? free : lerp(view.dist, free, 1 - Math.exp(-dt * 5)); me.b.visible = view.dist > 1;
    camera.position.set(pos.x + dir[0] * view.dist, y0 + dir[1] * view.dist, pos.z + dir[2] * view.dist); camera.lookAt(pos.x, y0, pos.z);
  }
  const driver = { fov: 55, update(dt, camera) { follow(dt, camera, move(dt)); } };

  return {
    get active() { return on; }, position: pos,
    heading(x, z) { const dx = x - pos.x, dz = z - pos.z, s = Math.sin(view.yaw), c = Math.cos(view.yaw); return Math.atan2(dx * c - dz * s, -dx * s - dz * c); },   // 보는 방향을 위(0)로 둔 시계 방향 각도
    start() { if (on) return; on = true; clear(); if (!placed) { placed = true; pos.set(spawn[0], .2, spawn[1]); me.g.rotation.y = Math.PI; } pushOut(pos, RADIUS, world.obstacles(), limit); me.g.visible = true; world.setDriver(driver); },
    stop() { if (!on) return; on = false; clear(); me.g.visible = false; world.setDriver(null); },
  };
}
