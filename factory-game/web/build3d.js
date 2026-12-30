// 공장 짓기의 3D 화면. 규칙은 모르고, build.js가 준 상태(설비, 물건 위치)를 그리기만 한다.
// 좌표: 칸 (x, y) → 3D (x, z). 한 칸은 2m. 모든 모양은 코드로 만든다
import * as T from './vendor/three.module.min.js';
import { add, box, cyl, mat, C, clamp, lerp, textPlane } from './world.js';

export const SIZE = 2;
const SIGN = { source: '철판', copper: '구리', ship: '출하' };
const FLOOR = .2, BELT = .3, YAW = d => -d * Math.PI / 2;                                    // 방향 0(오른쪽)이 +x
const COPPER = 0xc8703a, COLORS = { plate: 0xb9c7ce, part: C.teal, product: C.orange, copper: COPPER, wire: 0xe8a35c, controller: 0x6d5bd0 };
const LAMP = { working: C.green, waiting: C.yellow, blocked: C.red, closed: C.steel, broken: C.red, care: C.yellow };
const smokeGeo = new T.SphereGeometry(.3, 8, 6);

function buildKind(kind) {
  const g = new T.Group(); let lamp = null, spin = null;
  if (kind === 'belt') {
    box(g, 2, .16, 1.3, C.dark, 0, 0, 0, .04); g.userData.rails = [-.7, .7].map(z => box(g, 2, .26, .12, C.steel, 0, 0, z, .04));                // 0: 왼쪽(위), 1: 오른쪽(아래) 난간
    g.userData.stubs = [-1, 1].map(s => { const t = box(g, 1.3, .155, .42, C.dark, 0, 0, s * .8, .02); t.visible = false; return t; });
  } else if (kind === 'splitter') {
    box(g, 1.9, .16, 1.3, C.dark, 0, 0, 0, .04); box(g, 1.3, .155, 1.9, C.dark, 0, 0, 0, .04); for (const x of [-.78, .78]) for (const z of [-.78, .78]) box(g, .34, .9, .34, C.teal, x, 0, z, .06);
    box(g, 1.9, .16, 1.9, C.teal, 0, .9, 0, .05); box(g, 1.1, .06, .2, C.light, .1, 1.06, 0, .02); box(g, .2, .06, 1.3, C.light, .1, 1.06, 0, .02);
  } else if (kind === 'press' || kind === 'press2') {
    const main = kind === 'press' ? C.yellow : C.red;
    box(g, 1.8, .5, 1.8, C.trim, 0, 0, 0, .1); for (const z of [-.72, .72]) box(g, .3, 1.7, .22, main, 0, .4, z, .06); box(g, .7, .36, 1.75, main, 0, 1.9, 0, .1);
    spin = box(g, .8, .5, .95, C.steel, 0, 1.2, 0, .06); box(g, .9, .1, 1, C.dark, 0, .5, 0, .03);
  } else if (kind === 'assembler') {
    box(g, 1.8, .7, 1.8, 0x35577d, 0, 0, 0, .1); cyl(g, .5, .6, .25, C.dark, 0, .7, 0); spin = new T.Group(); spin.position.y = .95; g.add(spin);
    box(spin, .26, .9, .26, C.orange, 0, 0, 0, .06); box(spin, .95, .22, .24, C.orange, .35, .8, 0, .06); box(spin, .2, .4, .2, C.dark, .75, .45, 0, .04);
  } else if (kind === 'winder') {
    box(g, 1.8, .5, 1.8, 0x7a4a2e, 0, 0, 0, .1); for (const z of [-.7, .7]) box(g, .4, 1.3, .2, C.steel, 0, .5, z, .05); spin = new T.Group(); spin.position.y = 1.35; g.add(spin);
    for (const [r, w, c] of [[.5, 1, COPPER], [.62, .1, C.dark]]) for (const z of w === 1 ? [0] : [-.52, .52]) { const m = add(spin, new T.CylinderGeometry(r, r, w, 10), c, 0, 0, z); m.rotation.x = Math.PI / 2; } box(spin, .12, .08, 1.02, C.light, 0, .49, 0, .02);
  } else if (kind === 'maker') {
    box(g, 1.8, .7, 1.8, 0x4a3f8f, 0, 0, 0, .1); box(g, 1.2, 1.1, .3, C.light, -.1, .7, -.65, .06); box(g, 1, .7, .06, C.dark, -.1, .95, -.48, .02); spin = new T.Group(); spin.position.y = .75; g.add(spin);
    cyl(spin, .55, .55, .12, C.steel, 0, 0, 0); box(spin, .5, .3, .5, COLORS.controller, 0, .12, 0, .05); box(spin, .12, .34, .12, C.yellow, .4, .1, 0, .03);
  } else if (kind === 'source' || kind === 'copper') {
    box(g, 1.8, 1, 1.8, kind === 'copper' ? COPPER : C.crate, 0, 0, 0, .08); box(g, 1.5, .5, 1.5, C.steel, 0, 1, 0, .06); box(g, 1.1, .3, 1.1, C.light, 0, 1.5, 0, .05);
  } else {
    box(g, 1.9, .12, 1.9, C.dark, 0, 0, 0, .03); for (const z of [-.8, .8]) box(g, .24, 2.1, .24, C.teal, 0, 0, z, .05); box(g, .5, .4, 1.9, C.teal, 0, 2, 0, .08); box(g, .9, .5, .9, C.box, .3, .1, 0, .05);
  }
  const top = { press: 1.95, press2: 1.95, winder: 1.7, maker: 1.6 }[kind] ?? 1.45;
  if (kind !== 'belt' && kind !== 'splitter') { // 나가는 쪽 표시
    if (kind !== 'ship') { const a = add(g, new T.ConeGeometry(.24, .42, 3), C.light, .92, .42, 0); a.rotation.set(0, 0, -Math.PI / 2); }
    if (LAMP.working && kind !== 'ship') { lamp = add(g, new T.SphereGeometry(.15, 14, 10), new T.MeshStandardMaterial({ color: C.yellow, emissive: C.yellow, emissiveIntensity: .7 }), -.7, top + .5, -.7, false); cyl(g, .03, .03, .5, C.dark, -.7, top, -.7, 8); }
  }
  return { g, lamp, spin };
}

export function createBuildWorld(canvas, { width, height, calm }) {
  const renderer = new T.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' }), scene = new T.Scene(), camera = new T.PerspectiveCamera(55, 1, .1, 200);
  renderer.shadowMap.enabled = true; renderer.shadowMap.type = T.PCFSoftShadowMap; renderer.toneMapping = T.NeutralToneMapping; renderer.toneMappingExposure = .82;
  scene.background = new T.Color(0x8fd0e4);
  const W = width * SIZE, H = height * SIZE, sun = new T.DirectionalLight(0xffffff, 2.6); scene.add(new T.HemisphereLight(0xffffff, 0xc9b48f, 1.5), sun);
  sun.position.set(-9, 22, 12); sun.castShadow = true; sun.shadow.mapSize.set(2048, 2048); Object.assign(sun.shadow.camera, { left: -17, right: 17, top: 14, bottom: -14, near: 1, far: 60 }); sun.shadow.bias = -.0004; sun.shadow.normalBias = .04;
  const X = x => (x - (width - 1) / 2) * SIZE, Z = y => (y - (height - 1) / 2) * SIZE;

  // 땅, 바닥, 칸 선, 뒤쪽 벽
  box(scene, W + 22, .4, H + 18, C.grass, 0, -.42, 0, .2); box(scene, W + 2.4, .2, H + 2.4, C.floor, 0, 0, 0, .06);
  const lines = []; for (let i = 0; i <= width; i++) lines.push(-W / 2 + i * SIZE, 0, -H / 2, -W / 2 + i * SIZE, 0, H / 2); for (let i = 0; i <= height; i++) lines.push(-W / 2, 0, -H / 2 + i * SIZE, W / 2, 0, -H / 2 + i * SIZE);
  const lg = new T.BufferGeometry(); lg.setAttribute('position', new T.Float32BufferAttribute(lines, 3)); const grid = new T.LineSegments(lg, new T.LineBasicMaterial({ color: 0xbfb39a })); grid.position.y = FLOOR + .012; scene.add(grid);
  box(scene, W + 2.4, 2.6, .3, C.wall, 0, .2, -H / 2 - 1.05, .05); box(scene, W + 2.6, .3, .45, C.trim, 0, 2.7, -H / 2 - 1.05, .06);
  const sign = textPlane('공장 짓기', 6, 1.4, { fg: '#2f6f73', size: 84 }); sign.position.set(0, 1.55, -H / 2 - .88); scene.add(sign);

  // ---------- 설비 ----------
  const units = new Map();                                                                   // 'x,y' → { kind, dir, g, ... }
  const arrowGeo = new T.BufferGeometry(); arrowGeo.setAttribute('position', new T.Float32BufferAttribute([-.2, 0, .3, .25, 0, 0, -.2, 0, -.3], 3)); arrowGeo.computeVertexNormals();
  const arrowMat = new T.MeshBasicMaterial({ color: C.yellow, side: T.DoubleSide });
  function setUnits(list) {
    const seen = new Set();
    for (const u of list) {
      const key = u.x + ',' + u.y; seen.add(key); let m = units.get(key);
      if (m && m.kind !== u.kind) { scene.remove(m.g); m = null; }
      if (!m) {
        m = { ...buildKind(u.kind), kind: u.kind, born: calm ? 1 : 0, x: u.x, y: u.y }; m.g.position.set(X(u.x), FLOOR, Z(u.y)); scene.add(m.g); units.set(key, m);
        if (u.kind === 'belt') { m.arrows = [-.5, .5].map(x => { const a = new T.Mesh(arrowGeo, arrowMat); a.position.set(x, .172, 0); m.g.add(a); return a; }); }
        if (SIGN[u.kind]) { const t = textPlane(SIGN[u.kind], 1.7, .55, { bg: '#2b3a42', fg: '#fff', size: 120 }); t.position.y = 2.95; m.g.add(t); m.sign = t; }
      }
      if (u.status === 'broken' && !m.smoke) m.smoke = [0, 1, 2].map(() => { const s = new T.Mesh(smokeGeo, new T.MeshBasicMaterial({ color: 0x4a5358, transparent: true, depthWrite: false })); m.g.add(s); return s; });   // 고장 난 설비의 연기
      if (u.status !== 'broken' && m.smoke) { for (const s of m.smoke) { m.g.remove(s); s.material.dispose(); } m.smoke = null; }
      m.dir = u.dir; m.g.rotation.y = YAW(u.dir); m.status = u.status;
      if (m.lamp && u.status) { const c = LAMP[u.status]; m.lamp.material.color.setHex(c); m.lamp.material.emissive.setHex(c); }
    }
    // 옆에서 들어오는 줄이 있으면 그쪽 난간을 열고 바닥을 이어 준다
    const STEP = [[1, 0], [0, 1], [-1, 0], [0, -1]], by = new Map(list.map(u => [u.x + ',' + u.y, u]));
    for (const u of list) if (u.kind === 'belt') { const { rails, stubs } = units.get(u.x + ',' + u.y).g.userData;
      [3, 1].forEach((turn, i) => { const d = (u.dir + turn) % 4, n = by.get((u.x + STEP[d][0]) + ',' + (u.y + STEP[d][1])), fed = !!n && n.kind !== 'ship' && n.dir === (d + 2) % 4; rails[i].visible = !fed; stubs[i].visible = fed; }); }
    for (const [key, m] of units) if (!seen.has(key)) { scene.remove(m.g); if (m.lamp) m.lamp.material.dispose(); units.delete(key); }
  }
  // 걸어 다닐 때 막히는 자리. 컨베이어는 넘어 다닐 수 있다
  const obstacles = () => [...units.values()].filter(m => m.kind !== 'belt').map(m => ({ x0: X(m.x) - .92, x1: X(m.x) + .92, z0: Z(m.y) - .92, z1: Z(m.y) + .92, h: 2.3 }));

  // ---------- 물건 ----------
  // 서버가 0.5초마다 주는 위치 사이를 이어서 움직인다. 종류마다 한 번에 그려 물건이 많아도 가볍다
  const MAXI = 400, dummy = new T.Object3D(), meshes = {}, items = new Map(); let span = .5, clock = 0;
  const shape = { plate: new T.BoxGeometry(.72, .1, .72), part: new T.CylinderGeometry(.27, .27, .34, 6), product: new T.BoxGeometry(.58, .5, .58),
    copper: new T.BoxGeometry(.7, .2, .42), wire: new T.TorusGeometry(.24, .1, 8, 16).rotateX(Math.PI / 2), controller: new T.BoxGeometry(.7, .34, .5) }, LIFT = { plate: .06, part: .17, product: .25, copper: .1, wire: .1, controller: .17 };
  for (const k in shape) { const m = new T.InstancedMesh(shape[k], mat(COLORS[k], k === 'plate' || k === 'copper' ? { metalness: .3, roughness: .45 } : {}), MAXI); m.castShadow = true; m.count = 0; m.frustumCulled = false; scene.add(m); meshes[k] = m; }
  function setItems(list, seconds) {
    const seen = new Set(); span = clamp(seconds, .1, 1.2); clock = 0;
    for (const [id, kind, x, y] of list) { seen.add(id); const o = items.get(id); if (o) { o.fx = o.x; o.fy = o.y; o.tx = x; o.ty = y; } else items.set(id, { kind, x, y, fx: x, fy: y, tx: x, ty: y }); }
    for (const id of items.keys()) if (!seen.has(id)) items.delete(id);
  }
  function drawItems() {
    const n = Object.fromEntries(Object.keys(meshes).map(k => [k, 0])), t = Math.min(1, clock / span);
    for (const o of items.values()) {
      const dx = Math.abs(o.tx - o.fx), dy = Math.abs(o.ty - o.fy);
      if (dx > .01 && dy > .01) { // 모퉁이: 칸 가운데를 지나 꺾는다
        const alongX = Math.abs(o.fy - Math.round(o.fy)) < .01, a = alongX ? dx : dy, d = t * (dx + dy), k = Math.min(1, d / a), r = Math.max(0, d - a) / (alongX ? dy : dx);
        o.x = lerp(o.fx, o.tx, alongX ? k : r); o.y = lerp(o.fy, o.ty, alongX ? r : k);
      } else { o.x = lerp(o.fx, o.tx, t); o.y = lerp(o.fy, o.ty, t); }
      const i = n[o.kind]++; if (i >= MAXI) continue; dummy.position.set(X(o.x), FLOOR + .16 + LIFT[o.kind], Z(o.y)); dummy.updateMatrix(); meshes[o.kind].setMatrixAt(i, dummy.matrix);
    }
    for (const k in meshes) { meshes[k].count = Math.min(MAXI, n[k]); meshes[k].instanceMatrix.needsUpdate = true; }
  }

  // ---------- 놓기 전 미리 보기 ----------
  const ghost = new T.Group(); scene.add(ghost); const tint = ok => new T.MeshBasicMaterial({ color: ok ? 0x46c37b : 0xe5483d, transparent: true, opacity: .45, depthWrite: false }), OK = tint(true), NO = tint(false), pad = new T.BoxGeometry(1.94, .08, 1.94), models = {};
  function setGhost(cells) {                                                                 // [{x, y, dir, kind, ok}]
    ghost.clear();
    for (const c of cells) {
      const g = new T.Group(); g.position.set(X(c.x), FLOOR + .03, Z(c.y)); g.rotation.y = YAW(c.dir); ghost.add(g); const p = new T.Mesh(pad, c.ok ? OK : NO); g.add(p);
      if (c.kind) { const a = new T.Mesh(arrowGeo, arrowMat); a.position.set(.35, .34, 0); a.scale.setScalar(1.6); a.renderOrder = 2; g.add(a);
        if (c.kind !== 'belt') { models[c.kind] ??= buildKind(c.kind).g; const m = models[c.kind].clone(); m.traverse(o => { if (o.isMesh) { o.material = c.ok ? OK : NO; o.castShadow = false; } }); g.add(m); } }
    }
  }
  const ray = new T.Raycaster(), plane = new T.Plane(new T.Vector3(0, 1, 0), -FLOOR), hit = new T.Vector3();
  function cellAt(px, py) {
    const b = canvas.getBoundingClientRect(); ray.setFromCamera(new T.Vector2((px - b.left) / b.width * 2 - 1, 1 - (py - b.top) / b.height * 2), camera);
    if (!ray.ray.intersectPlane(plane, hit)) return null; const x = Math.round(hit.x / SIZE + (width - 1) / 2), y = Math.round(hit.z / SIZE + (height - 1) / 2);
    return x >= 0 && y >= 0 && x < width && y < height ? { x, y } : null;
  }

  // ---------- 그리기 ----------
  let driver = null, last = performance.now(), time = 0; const frames = [];
  const above = { fov: 45, update(dt, cam) {                                                 // 위에서 보기: 공장 전체가 들어오는 거리로
    const tall = cam.aspect < 1, tan = Math.tan(cam.fov * Math.PI / 360), d = Math.max((H + (tall ? 3 : 6)) / 2 / tan, (W + 1.5) / 2 / tan / cam.aspect); cam.position.set(0, d * .93, d * .4); cam.lookAt(0, 0, tall ? 0 : .8); } };
  function setDriver(d) { driver = d || above; camera.fov = driver.fov; resize(); }
  function resize() { const w = innerWidth, h = innerHeight; renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 1.75)); renderer.setSize(w, h, false); camera.aspect = w / h; driver === above && w > 760 ? camera.setViewOffset(w, h, -Math.min(140, w * .11), 0, w, h) : camera.clearViewOffset(); camera.updateProjectionMatrix(); }   // 위에서 볼 때는 왼쪽 목표 창을 피해 오른쪽으로
  addEventListener('resize', resize); setDriver(null);
  function frame(now) {
    const dt = Math.min(.05, (now - last) / 1000), real = (now - last) / 1000; last = now; time += dt; clock += real;
    for (const m of units.values()) {
      if (m.sign) m.sign.quaternion.copy(m.g.quaternion).invert().multiply(camera.quaternion);   // 표지판은 늘 카메라를 본다
      if (m.born < 1) { m.born = Math.min(1, m.born + dt * 5); m.g.scale.setScalar(.6 + .4 * m.born); }
      if (m.smoke) m.smoke.forEach((s, i) => { const t = calm ? (i + 1) / 4 : (time * .5 + i / 3) % 1; s.position.set(Math.sin(i * 2 + t * 3) * .25, 1.6 + t * 1.8, 0); s.scale.setScalar(.6 + t); s.material.opacity = .6 * (1 - t); });
      if (m.lamp && m.status === 'broken' && !calm) m.lamp.visible = time % .6 < .4; else if (m.lamp) m.lamp.visible = true;
      if (m.arrows) m.arrows.forEach((a, i) => { a.position.x = calm ? i - .5 : (time + i) % 2 - 1; a.visible = Math.abs(a.position.x) < .78; });
      if (m.spin && m.status === 'working' && !calm) { if (m.kind === 'press' || m.kind === 'press2') m.spin.position.y = 1.45 - Math.max(0, Math.sin(time * (m.kind === 'press' ? 5 : 11))) * .42; else if (m.kind === 'winder') m.spin.rotation.z = -time * 4; else if (m.kind === 'maker') m.spin.rotation.y = time * 1.6; else m.spin.rotation.y = Math.sin(time * 2.2) * 1.3; }
    }
    drawItems(); driver.update(dt, camera); for (const f of frames) f(); renderer.render(scene, camera);
  }
  renderer.setAnimationLoop(frame);

  return { scene, obstacles, setDriver, setUnits, setItems, setGhost, cellAt, X, Z, onFrame: f => frames.push(f),
    screen(x, y, up = 2.7) { const v = new T.Vector3(X(x), up, Z(y)).project(camera); return v.z < 1 ? [(v.x + 1) / 2 * innerWidth, (1 - v.y) / 2 * innerHeight] : null; } };
}
