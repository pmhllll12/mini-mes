// 3D 공장 (play.html). 게임 규칙은 모르고, play.js가 알려 준 상태와 하루 결과를 그리기만 한다.
// 좌표: x 오른쪽, y 위, z 앞(카메라 쪽). 모든 모양은 코드로 만든다 (외부 모델·그림 파일 없음)
import * as T from './vendor/three.module.min.js';

export const EQ = ['EQ-001', 'EQ-002', 'EQ-003'];
const MX = [-6.2, 0, 6.2], MZ = -2.6, BELT_Z = 1.5, BELT_END = 11.2, GATE_X = 9;
export const C = {
  grass: 0x8ccf7e, soil: 0xb98a5e, road: 0x57636f, line: 0xf6f1dc, floor: 0xe9e2d3, tile: 0xddd4c1, wall: 0xf7f0e2,
  trim: 0x2f6f73, yellow: 0xffc23d, orange: 0xff7a45, dark: 0x2b3a42, steel: 0x8fa3ad, light: 0xdfe8ea,
  crate: 0xc98d53, box: 0xffd9a0, tape: 0xe2734a, teal: 0x37a6a0, red: 0xe5483d, green: 0x46c37b,
};
export const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v)), lerp = (a, b, t) => a + (b - a) * t;
const ease = t => t < .5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2, rand = (a, b) => a + Math.random() * (b - a);

const mats = new Map();
export function mat(color, opt = {}) {
  const key = color + JSON.stringify(opt);
  if (!mats.has(key)) mats.set(key, new T.MeshStandardMaterial({ color, roughness: .78, metalness: .02, ...opt }));
  return mats.get(key);
}
// 모서리가 둥근 상자 (장난감 같은 느낌은 대부분 여기서 나온다)
const boxes = new Map();
function rbox(w, h, d, r = .12) {
  r = Math.min(r, w / 2.01, h / 2.01, d / 2.01);
  const key = [w, h, d, r].join();
  if (!boxes.has(key)) {
    const s = new T.Shape(), x = w / 2 - r, y = h / 2 - r;
    s.moveTo(-x, -y); s.lineTo(x, -y); s.lineTo(x, y); s.lineTo(-x, y); s.closePath();
    const g = new T.ExtrudeGeometry(s, { depth: Math.max(.001, d - 2 * r), bevelEnabled: true, bevelSize: r, bevelThickness: r, bevelSegments: 3 });
    g.translate(0, 0, -(d - 2 * r) / 2);
    boxes.set(key, g);
  }
  return boxes.get(key);
}
export function add(parent, geo, material, x = 0, y = 0, z = 0, cast = true) {
  const m = new T.Mesh(geo, typeof material === 'number' ? mat(material) : material);
  m.position.set(x, y, z); m.castShadow = cast; m.receiveShadow = true; parent.add(m); return m;
}
export const box = (p, w, h, d, c, x, y, z, r) => add(p, rbox(w, h, d, r), c, x, y + h / 2, z);   // y는 바닥 높이
export const cyl = (p, r1, r2, h, c, x, y, z, n = 20) => add(p, new T.CylinderGeometry(r1, r2, h, n), c, x, y + h / 2, z);

// 현장 모드에서 지나갈 수 없는 자리: 네모 {x0,x1,z0,z1} 또는 원 {x,z,r}. h는 카메라를 가리는 높이
const solids = [];
const solid = (x, z, w, d, h) => solids.push({ x0: x - w / 2, x1: x + w / 2, z0: z - d / 2, z1: z + d / 2, h });

export function textPlane(text, w, h, { bg = null, fg = '#2b3a42', size = 100 } = {}) {
  const cv = document.createElement('canvas'), k = 256 / Math.max(w, h);
  cv.width = Math.round(w * k * 2); cv.height = Math.round(h * k * 2);
  const tex = new T.CanvasTexture(cv); tex.colorSpace = T.SRGBColorSpace; tex.anisotropy = 4;
  const draw = (t, f = fg, b = bg) => {
    const g = cv.getContext('2d'); g.clearRect(0, 0, cv.width, cv.height);
    if (b) { g.fillStyle = b; g.fillRect(0, 0, cv.width, cv.height); }
    g.fillStyle = f; g.font = `${size}px Jua, "Malgun Gothic", sans-serif`; g.textAlign = 'center'; g.textBaseline = 'middle';
    g.fillText(t, cv.width / 2, cv.height / 2 + size * .06); tex.needsUpdate = true;
  };
  draw(text);
  const m = new T.Mesh(new T.PlaneGeometry(w, h), new T.MeshBasicMaterial({ map: tex, transparent: !bg }));
  m.draw = draw; return m;
}

// ---------- 배경 ----------
function buildIsland(scene, lamps) {
  const g = new T.Group(); scene.add(g);
  box(g, 38, 1.2, 25, C.grass, 0, -1.25, .5, .5);
  box(g, 37, 2.4, 24, C.soil, 0, -3.3, .5, 1);
  box(g, 29, 2.4, 17, 0x9c7049, 1, -5.2, .5, 1.1);
  add(g, new T.BoxGeometry(37.9, .06, 3.6), C.road, 0, 0, 8.1, false);
  for (let x = -17; x <= 17; x += 3.4) add(g, new T.BoxGeometry(1.5, .02, .14), C.line, x, .04, 8.1, false);
  add(g, new T.BoxGeometry(5, .05, 3), C.road, 13.3, 0, 5.4, false);
  add(g, new T.BoxGeometry(5, .05, 3), C.road, -12.4, 0, 5.4, false);
  // 공장 바닥과 타일
  box(g, 28.6, .25, 11.6, C.floor, 0, -.05, -1.1, .1);
  for (let i = 0; i < 14; i++) for (let j = 0; j < 5; j++) if ((i + j) % 2) add(g, new T.BoxGeometry(2, .012, 2.2), C.tile, -13 + i * 2, .206, -5.5 + j * 2.2, false);
  for (const x of [-8.6, 8.6]) for (let k = 0; k < 9; k++) add(g, new T.BoxGeometry(.18, .014, .5), k % 2 ? C.dark : C.yellow, x, .215, -4.4 + k * .5, false);
  // 뒤와 왼쪽 벽
  box(g, 28.6, 4.4, .35, C.wall, 0, .2, -6.8, .06);
  box(g, .35, 4.4, 7, C.wall, -14.2, .2, -3.4, .06);
  box(g, 29, .3, .6, C.trim, 0, 4.55, -6.8, .08); box(g, .6, .3, 7.2, C.trim, -14.2, 4.55, -3.4, .08);
  const glass = new T.MeshStandardMaterial({ color: 0xa9dbe6, emissive: 0xffd27a, emissiveIntensity: 0, roughness: .25 });
  lamps.push(glass);
  for (const x of [-11.2, -3.1, 3.1, 11.4]) { box(g, 2.7, 1.9, .2, C.trim, x, 1.7, -6.62, .05); add(g, new T.BoxGeometry(2.3, 1.5, .1), glass, x, 2.65, -6.5, false); box(g, .1, 1.5, .12, C.trim, x, 1.9, -6.44, .02); }
  for (const z of [-5, -2]) { box(g, .2, 1.9, 2, C.trim, -14.02, 1.7, z, .05); add(g, new T.BoxGeometry(.1, 1.5, 1.6), glass, -13.9, 2.65, z, false); }
  solid(0, -6.8, 28.6, .35, 4.6); solid(-14.2, -3.4, .35, 7, 4.6);
  // 간판
  box(g, 8.4, 1.9, .4, C.trim, 0, 4.9, -6.8, .15);
  const sign = textPlane('AI 공장장', 7.8, 1.5, { fg: '#fff3cf', size: 82 }); sign.position.set(0, 5.86, -6.57); g.add(sign);
  // 굴뚝과 물탱크
  cyl(g, .55, .7, 6.4, C.light, -10.5, 0, -8.6); cyl(g, .58, .6, .7, C.red, -10.5, 5, -8.6); cyl(g, .6, .62, .5, C.red, -10.5, 3.4, -8.6);
  cyl(g, 1.5, 1.5, 2.6, C.teal, 10.6, 2.2, -9); add(g, new T.ConeGeometry(1.65, .9, 20), C.trim, 10.6, 5.2, -9);
  for (const [a, b] of [[-1, -1], [1, -1], [-1, 1], [1, 1]]) cyl(g, .1, .1, 2.4, C.dark, 10.6 + a, 0, -9 + b * .9, 8);
  solids.push({ x: -10.5, z: -8.6, r: .7, h: 6.4 }); solid(10.6, -9, 2.3, 2.1, 5);
  // 나무, 덤불, 가로등
  const tree = (x, z, s = 1, c = 0x4fae6a) => { const t = new T.Group(); t.position.set(x, -.05, z); t.scale.setScalar(s); g.add(t); solids.push({ x, z, r: .3 * s, h: 0 }); cyl(t, .16, .22, 1, 0x8c6239, 0, 0, 0, 8);
    add(t, new T.IcosahedronGeometry(1, 1), mat(c, { flatShading: true }), 0, 1.8, 0); add(t, new T.IcosahedronGeometry(.68, 1), mat(0x6cc67c, { flatShading: true }), .5, 2.5, .2); };
  tree(-17, -7, 1.3); tree(-16, -3.4, .9, 0x5fb873); tree(-17.2, 2.4, 1.05); tree(16.8, -6.5, 1.25); tree(17.2, -2, 1); tree(16.4, 1.7, .75, 0x5fb873);
  tree(-5, -9.6, 1, 0x5fb873); tree(1.6, -9.9, 1.25); tree(5.6, -9.3, .85); tree(-8, 11.4, .8); tree(3, 11.6, .7, 0x5fb873); tree(15.6, 11.3, .9);
  for (let i = 0; i < 26; i++) add(g, new T.IcosahedronGeometry(rand(.16, .34), 0), mat([0x6cc67c, 0x4fae6a, 0xffd3dc, 0xfff0a8][i % 4], { flatShading: true }), rand(-18, 18), .02, i % 2 ? rand(10.5, 12.2) : rand(-11, -10.2));
  const bulb = new T.MeshStandardMaterial({ color: 0xfff4d6, emissive: 0xffc76b, emissiveIntensity: 0 }); lamps.push(bulb);
  for (const x of [-15, -5, 5, 15.8]) { solids.push({ x, z: 10.4, r: .14, h: 0 }); cyl(g, .07, .1, 3, C.dark, x, 0, 10.4, 8); box(g, .1, .1, 1, C.dark, x, 2.9, 10, .03); add(g, new T.SphereGeometry(.2, 12, 8), bulb, x, 2.82, 9.6, false); }
  const glow = [-7, 7].map(x => { const l = new T.PointLight(0xffc27a, 0, 22, 1.5); l.position.set(x, 4.2, 1); scene.add(l); return l; });
  return glow;
}
function buildClouds(scene) {
  const m = new T.MeshStandardMaterial({ color: 0xffffff, roughness: 1, emissive: 0xffffff, emissiveIntensity: .12 });
  return [[-24, 7, -20, 1.5], [6, 10, -27, 2], [26, 6, -17, 1.4], [-32, -7, -9, 1.7], [31, -8, 1, 1.9], [-15, -10, 11, 1.4], [18, -11, 14, 1.3]].map(([x, y, z, s]) => {
    const g = new T.Group(); g.position.set(x, y, z); g.scale.setScalar(s); scene.add(g);
    for (const [a, b, r] of [[0, 0, 1.2], [1.3, -.2, .9], [-1.3, -.25, .85], [.5, .55, .8]]) { const p = new T.Mesh(new T.IcosahedronGeometry(r, 2), m); p.position.set(a, b, 0); g.add(p); }
    g.userData.v = rand(.1, .28); return g;
  });
}

// ---------- 기계 ----------
function buildMachine(scene, i) {
  const g = new T.Group(); g.position.set(MX[i], .2, MZ); g.userData.eq = i; scene.add(g); solid(MX[i], MZ, 4.3, 3.3, 4.6); solid(MX[i] + .8, -.15, 1.3, 1.7, .8);
  const body = new T.MeshStandardMaterial({ color: C.yellow, roughness: .55 }), top = new T.Group(); g.add(top);
  box(g, 4.3, .4, 3.3, C.dark, 0, 0, 0, .1);
  box(g, 3.8, 2.1, 2.7, body, 0, .4, 0, .22);
  box(g, 3.9, .22, 2.8, C.trim, 0, 1.02, 0, .06);
  box(g, 1.5, .85, .9, C.dark, .8, .5, 1.45, .1);                                       // 제품이 나오는 입구
  const num = textPlane(String(i + 1), 1, 1, { size: 380 }); num.position.set(-1.05, 1.86, 1.365); g.add(num);
  const screen = textPlane('0', 1.45, .62, { bg: '#1d3238', fg: '#8ff0c0', size: 130 }); screen.position.set(.8, 1.93, 1.365); g.add(screen);
  const spin = [], bob = [];
  if (i === 0) {                                                                           // 프레스
    for (const x of [-1.3, 1.3]) cyl(top, .16, .16, 2, C.steel, x, 2.4, 0);
    box(top, 3.3, .6, 1.7, body, 0, 4.2, 0, .15);
    const head = new T.Group(); top.add(head); box(head, 2, .5, 1.3, C.orange, 0, 3.05, 0, .1); cyl(head, .22, .22, 1.1, C.light, 0, 3.4, 0); bob.push(head);
    box(top, 1.9, .2, 1.3, C.dark, 0, 2.45, 0, .05);
  } else if (i === 1) {                                                                    // 톱니바퀴
    const wheel = (r, x, y, c, dir) => { const w = new T.Group(); w.position.set(x, y, .15); top.add(w);
      const d = add(w, new T.CylinderGeometry(r, r, .55, 28), c); d.rotation.x = Math.PI / 2; const h = add(w, new T.CylinderGeometry(r * .35, r * .35, .7, 16), C.light); h.rotation.x = Math.PI / 2;
      const n = Math.round(r * 9); for (let k = 0; k < n; k++) { const a = k / n * Math.PI * 2, t = add(w, rbox(.26, .3, .5, .05), c, Math.cos(a) * (r + .08), Math.sin(a) * (r + .08)); t.rotation.z = a - Math.PI / 2; } spin.push([w, dir]); };
    box(top, 3, .3, 1.4, C.dark, 0, 2.45, 0, .08); wheel(1.1, -.55, 3.75, C.orange, 1.6); wheel(.62, 1.27, 3.45, C.teal, -2.8);
    box(top, .3, 1.9, .5, body, -.55, 2.5, -.45, .08);
  } else {                                                                                 // 로봇 팔
    cyl(top, .75, .9, .5, C.dark, -.5, 2.45, 0);
    const arm = new T.Group(); arm.position.set(-.5, 2.9, 0); top.add(arm); box(arm, .6, 1.8, .6, C.orange, 0, 0, 0, .14); add(arm, new T.SphereGeometry(.42, 16, 12), C.light, 0, 1.8, 0);
    const fore = new T.Group(); fore.position.set(0, 1.8, 0); arm.add(fore); const f = box(fore, 1.7, .42, .42, C.orange, .85, -.2, 0, .12); f.castShadow = true;
    box(fore, .3, .7, .55, C.dark, 1.7, -.6, 0, .06); g.userData.arm = [arm, fore];
    box(top, 1, .5, 1.3, C.box, 1.15, 2.45, 0, .06);
  }
  const lampMat = new T.MeshStandardMaterial({ color: 0xffffff, emissive: C.green, emissiveIntensity: 1.4 });
  cyl(g, .07, .07, .9, C.dark, -1.6, 2.45, -.95, 8); add(g, new T.SphereGeometry(.24, 16, 12), lampMat, -1.6, 3.5, -.95, false);
  // 현장 모드의 경광등: 도는 불빛 두 갈래 (이상이 났을 때만 보인다)
  const beacon = new T.Group(), ray = new T.MeshBasicMaterial({ color: 0xff3b2f, transparent: true, opacity: .34, depthWrite: false, side: T.DoubleSide }); beacon.position.set(-1.6, 3.5, -.95); beacon.visible = false; g.add(beacon);
  for (const s of [-1, 1]) { const c = add(beacon, new T.ConeGeometry(.75, 2.6, 20, 1, true), ray, s * 1.35, 0, 0, false); c.rotation.z = s * Math.PI / 2; c.receiveShadow = false; }
  const ring = new T.Mesh(new T.RingGeometry(2.85, 3.1, 48), new T.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0 }));
  ring.rotation.x = -Math.PI / 2; ring.position.y = .04; ring.scale.y = .85; g.add(ring);
  // 제품이 벨트까지 내려오는 짧은 벨트
  box(scene, 1.3, .55, 1.7, C.dark, MX[i] + .8, .2, -.15, .08); box(scene, 1, .06, 1.7, C.steel, MX[i] + .8, .73, -.15, .02);
  return { g, body, top, spin, bob, screen, lampMat, ring, beacon, alert: false, state: 'idle', alarm: false, phase: i * 1.7, speed: 0, shown: '' };
}

function buildRobot(scene, color) {
  const g = new T.Group(); scene.add(g);
  const b = new T.Group(); g.add(b);
  const legs = [-.17, .17].map(x => { const l = new T.Group(); l.position.set(x, .42, 0); b.add(l); box(l, .2, .42, .26, C.dark, 0, -.42, 0, .06); return l; });
  box(b, .8, .72, .58, color, 0, .4, 0, .2); box(b, .84, .1, .62, C.yellow, 0, .62, 0, .04);
  box(b, .78, .6, .62, C.light, 0, 1.18, 0, .2); box(b, .6, .3, .1, C.dark, 0, 1.33, .29, .04);
  for (const x of [-.14, .14]) add(b, new T.SphereGeometry(.06, 10, 8), mat(0x9ff5d0, { emissive: 0x6ff0bb, emissiveIntensity: 1 }), x, 1.48, .345, false);
  add(b, new T.SphereGeometry(.44, 20, 10, 0, Math.PI * 2, 0, Math.PI / 2), C.yellow, 0, 1.68, 0); cyl(b, .55, .55, .06, C.yellow, 0, 1.66, .06);
  const arms = [-.5, .5].map(x => { const a = new T.Group(); a.position.set(x, 1, 0); b.add(a); box(a, .19, .56, .22, color, 0, -.52, 0, .08); add(a, new T.SphereGeometry(.13, 10, 8), C.light, 0, -.56, 0); return a; });
  const wrench = box(arms[1], .1, .7, .1, C.steel, 0, -1.1, .1, .03); wrench.visible = false;
  return { g, b, legs, arms, wrench, home: new T.Vector3(), goal: new T.Vector3(), mode: 'idle', t: rand(0, 9), wait: rand(1, 4), face: 0 };
}

function buildTruck(scene, color, label) {
  const g = new T.Group(); scene.add(g); g.visible = false;                                // 앞은 +x
  box(g, 4.1, .3, 1.7, C.dark, 0, .45, 0, .08);
  box(g, 2.9, 1.9, 1.8, C.light, -.6, .75, 0, .14); box(g, 2.94, .35, 1.84, color, -.6, 1, 0, .06);
  box(g, 1.15, 1.45, 1.7, color, 1.5, .7, 0, .22); box(g, .3, .6, 1.4, 0x9fd6e4, 1.98, 1.3, 0, .08);
  for (const z of [-.5, .5]) add(g, new T.SphereGeometry(.14, 10, 8), mat(0xfff0c0, { emissive: 0xffd983, emissiveIntensity: .9 }), 2.06, .95, z, false);
  const wheels = []; for (const x of [-1.4, 1.4]) for (const z of [-.85, .85]) { const w = add(g, new T.CylinderGeometry(.42, .42, .3, 16), C.dark, x, .42, z); w.rotation.x = Math.PI / 2; wheels.push(w); }
  const t = textPlane(label, 2.2, .8, { size: 105 }); t.position.set(-.6, 2.02, .93); g.add(t);
  return { g, wheels };
}

// ---------- 세계 ----------
export function createWorld(canvas, { calm = false } = {}) {
  const renderer = new T.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' });
  renderer.shadowMap.enabled = true; renderer.shadowMap.type = T.PCFSoftShadowMap;
  renderer.toneMapping = T.NeutralToneMapping; renderer.toneMappingExposure = .82;
  const scene = new T.Scene(), camera = new T.PerspectiveCamera(30, 1, 1, 400);

  const sky = new T.Mesh(new T.SphereGeometry(130, 24, 16), new T.ShaderMaterial({
    side: T.BackSide, depthWrite: false, uniforms: { a: { value: new T.Color() }, b: { value: new T.Color() } },
    vertexShader: 'varying vec3 p;void main(){p=normalize(position);gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',
    fragmentShader: 'uniform vec3 a;uniform vec3 b;varying vec3 p;void main(){gl_FragColor=vec4(mix(b,a,smoothstep(-.8,-.2,p.y)),1.);\n#include <colorspace_fragment>\n}',
  })); scene.add(sky);
  const hemi = new T.HemisphereLight(0xffffff, 0xc9b48f, 1.5), sun = new T.DirectionalLight(0xffffff, 2.6);
  sun.castShadow = true; sun.shadow.mapSize.set(2048, 2048); sun.shadow.bias = -.0004; sun.shadow.normalBias = .04;
  Object.assign(sun.shadow.camera, { left: -22, right: 22, top: 17, bottom: -17, near: 5, far: 80 });
  scene.add(hemi, sun, sun.target);

  const lampMats = [], glow = buildIsland(scene, lampMats), clouds = buildClouds(scene);
  const machines = EQ.map((_, i) => buildMachine(scene, i));

  // 벨트와 검사대
  box(scene, 20.4, .5, 1.5, C.dark, 1.2, .2, BELT_Z, .1); box(scene, 20.2, .07, 1.2, C.steel, 1.2, .68, BELT_Z, .02);
  solid(1.2, BELT_Z, 20.4, 1.5, .75); solid(GATE_X, BELT_Z, .9, 2.5, 2.8);
  const slats = new T.InstancedMesh(new T.BoxGeometry(.1, .03, 1.16), mat(0x718690), 34); scene.add(slats); let beltPos = 0;
  const gate = new T.Group(); gate.position.set(GATE_X, .2, BELT_Z); scene.add(gate);
  for (const z of [-1, 1]) box(gate, .5, 2.3, .35, C.teal, 0, 0, z, .08); box(gate, .9, .55, 2.5, C.teal, 0, 2.1, 0, .14);
  const gateSign = textPlane('검사', .8, .4, { fg: '#ffffff', size: 180 }); gateSign.position.set(.47, 2.37, 0); gateSign.rotation.y = Math.PI / 2; gate.add(gateSign);
  const gateSign2 = textPlane('검사', .85, .42, { fg: '#ffffff', size: 180 }); gateSign2.position.set(0, 2.37, 1.27); gate.add(gateSign2);
  const beam = new T.Mesh(new T.BoxGeometry(.06, 1.35, 1.6), new T.MeshBasicMaterial({ color: 0x6dffb6, transparent: true, opacity: 0, depthWrite: false })); beam.position.set(0, 1.35, 0); gate.add(beam);

  // 쌓인 자재와 제품
  const tmp = new T.Object3D();
  function stack(color, stripe, x, z, cols, rows) {
    const n = cols * rows * 5, m = new T.InstancedMesh(rbox(.82, .66, .82, .06), mat(color), n), s = new T.InstancedMesh(new T.BoxGeometry(.84, .12, .84), mat(stripe), n);
    for (const k of [m, s]) { k.castShadow = k.receiveShadow = true; k.count = 0; k.frustumCulled = false; scene.add(k); }
    box(scene, cols * .92 + .2, .14, rows * .92 + .2, 0xa5713f, x + (cols - 1) * .46, .2, z + (rows - 1) * .46, .04); solid(x + (cols - 1) * .46, z + (rows - 1) * .46, cols * .92 + .2, rows * .92 + .2, 2.4);
    for (let i = 0; i < n; i++) { const l = Math.floor(i / (cols * rows)), r = i % (cols * rows);
      tmp.position.set(x + (r % cols) * .92, .67 + l * .67, z + Math.floor(r / cols) * .92); tmp.rotation.set(0, ((i * 37) % 7 - 3) * .015, 0); tmp.updateMatrix(); m.setMatrixAt(i, tmp.matrix); s.setMatrixAt(i, tmp.matrix); }
    let shown = 0; return { set: v => { shown = v; }, step: dt => { const c = m.count, d = clamp(Math.ceil(shown / 10), 0, n); if (c !== d) { m.count = s.count = c + Math.sign(d - c) * Math.min(Math.abs(d - c), Math.ceil(dt * 60)); } } };
  }
  const matStack = stack(C.crate, 0x9c6a3a, -12.8, -4.6, 3, 5), prodStack = stack(C.box, C.tape, 11.9, -2.9, 3, 5);

  // 벨트 위 제품
  const MAXP = 60, parcels = [], pm = new T.InstancedMesh(rbox(.7, .56, .7, .06), mat(C.box), MAXP), ps = new T.InstancedMesh(new T.BoxGeometry(.72, .1, .72), mat(C.tape), MAXP);
  for (const k of [pm, ps]) { k.castShadow = true; k.count = 0; k.frustumCulled = false; scene.add(k); }

  // 연기·불꽃·꽃가루
  const MAXF = 260, fx = [], fm = new T.InstancedMesh(new T.IcosahedronGeometry(1, 1), new T.MeshStandardMaterial({ roughness: 1 }), MAXF); fm.frustumCulled = false; fm.count = 0; scene.add(fm);
  fm.setColorAt(0, new T.Color(1, 1, 1));
  function puff(p, { color = 0xffffff, size = .3, v = [0, 1.4, 0], life = 1.4, g = 0, spread = .5, grow = 1 } = {}) {
    if (fx.length >= MAXF) fx.shift();
    fx.push({ p: new T.Vector3(p.x + rand(-spread, spread) * .5, p.y, p.z + rand(-spread, spread) * .5), v: new T.Vector3(v[0] + rand(-spread, spread), v[1] * rand(.7, 1.2), v[2] + rand(-spread, spread)), c: new T.Color(color), size: size * rand(.7, 1.2), life, max: life, g, grow });
  }
  const above = (i, y = 3) => new T.Vector3(MX[i], y, MZ);

  const robots = [C.orange, C.teal, 0x6b7fd7].map((c, i) => { const r = buildRobot(scene, c); r.home.set(MX[i] - 1.7, .2, .15); r.g.position.copy(r.home); r.goal.copy(r.home); return r; });
  const hauler = buildRobot(scene, 0xd76b9b); hauler.home.set(11.4, .2, 4); hauler.g.position.copy(hauler.home); hauler.goal.copy(hauler.home); robots.push(hauler);
  const shipTruck = buildTruck(scene, C.teal, '납품'), supplyTruck = buildTruck(scene, C.orange, '자재'), jobs = [];

  // 트럭: 길에서 들어와 서 있다가 나간다
  function drive(truck, stopX, stay, onStop) {
    for (let i = jobs.length - 1; i >= 0; i--) if (jobs[i].truck === truck) jobs.splice(i, 1);
    jobs.push({ truck, stopX, stay, onStop, t: 0, from: -30, to: 30 });
  }

  // ---------- 시간대 ----------
  const SKY = [[0, 0xffd6b0, 0xbfe3e6, 0xffd9b5, 2.1, 1.35], [.2, 0x5dbfe8, 0xd9f3f2, 0xfff3dc, 2.8, 1.6], [.6, 0x86b9e6, 0xffe2b8, 0xffd59a, 2.6, 1.4], [.78, 0x6d6fb0, 0xffa477, 0xff9a62, 1.7, 1.05], [1, 0x1c2b57, 0x46608f, 0x9db7ff, .75, .8]]
    .map(([t, a, b, s, i, h]) => ({ t, a: new T.Color(a), b: new T.Color(b), s: new T.Color(s), i, h }));
  let clock = .22, clockGoal = .22;
  function applyClock() {
    let k = 0; while (k < SKY.length - 2 && SKY[k + 1].t < clock) k++;
    const A = SKY[k], B = SKY[k + 1], f = clamp((clock - A.t) / (B.t - A.t));
    sky.material.uniforms.a.value.lerpColors(A.a, B.a, f); sky.material.uniforms.b.value.lerpColors(A.b, B.b, f);
    sun.color.lerpColors(A.s, B.s, f); sun.intensity = lerp(A.i, B.i, f); hemi.intensity = lerp(A.h, B.h, f);
    const a = lerp(-.95, .95, clock); sun.position.set(Math.sin(a) * 26, 12 + Math.cos(a) * 22, 17);
    const night = clamp((clock - .68) / .22); lampMats.forEach(m => { m.emissiveIntensity = night * 1.5; }); glow.forEach(l => { l.intensity = night * 60; });
  }

  // ---------- 카메라 ----------
  const HOME = { x: .4, y: .9, z: .6, theta: .42, phi: .98, r: 45 };
  const cam = { ...HOME }, goal = { ...HOME }; let zoom = 1, inset = { left: 0, right: 0, bottom: 0, top: 0 }, shake = 0, orbit = false, focusI = null, freeAspect = 1.6, driver = null;   // driver: 현장 모드에서 카메라를 넘겨받는 쪽 {fov, update(dt, camera)}
  function resize() {
    const w = canvas.clientWidth || innerWidth, h = canvas.clientHeight || innerHeight;
    renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 1.75)); renderer.setSize(w, h, false);
    const fw = Math.max(80, w - inset.right - inset.left), fh = Math.max(80, h - inset.bottom - inset.top); freeAspect = fw / fh;
    // 패널에 가려지지 않는 영역의 가운데에 공장이 오도록 화면을 민다
    camera.fov = driver ? driver.fov : 30 * clamp(h / fh, 1, 2.6); camera.near = driver ? .2 : 1; camera.aspect = w / h; camera.setViewOffset(w, h, (inset.right - inset.left) / 2, (inset.bottom - inset.top) / 2, w, h); camera.updateProjectionMatrix();
  }
  function applyCamera(dt) {
    if (driver) { driver.update(dt, camera); sky.position.copy(camera.position); return; }
    if (orbit && !drag) goal.theta += dt * .07;
    const k = 1 - Math.exp(-dt * 5); for (const q of ['x', 'y', 'z', 'theta', 'phi', 'r']) cam[q] = lerp(cam[q], goal[q], k);
    const r = cam.r * zoom * Math.max(1, (focusI === null ? 1.36 : 1) / freeAspect), s = Math.sin(cam.phi);
    camera.position.set(cam.x + r * s * Math.sin(cam.theta), cam.y + r * Math.cos(cam.phi), cam.z + r * s * Math.cos(cam.theta));
    if (shake > 0 && !calm) { camera.position.x += rand(-1, 1) * shake; camera.position.y += rand(-1, 1) * shake; } shake = Math.max(0, shake - dt * 1.2);
    camera.lookAt(cam.x, cam.y, cam.z); sky.position.copy(camera.position);   // 멀리 물러나도 하늘 밖으로 나가지 않게
  }
  function focus(i) {
    focusI = i; zoom = 1;
    if (i === null) Object.assign(goal, HOME); else Object.assign(goal, { x: MX[i], y: 1.9, z: MZ + 1, theta: .3, phi: 1.08, r: 21 });
    machines.forEach((m, k) => { m.selected = k === i; });
  }
  const ptrs = new Map(); let drag = false, moved = 0, pinch = 0, picker = () => {};
  canvas.addEventListener('pointerdown', e => { canvas.setPointerCapture(e.pointerId); if (driver) return; ptrs.set(e.pointerId, [e.clientX, e.clientY]); drag = true; if (ptrs.size === 1) moved = 0; pinch = 0; });
  canvas.addEventListener('pointermove', e => {
    const p = ptrs.get(e.pointerId); if (!p) return; const dx = e.clientX - p[0], dy = e.clientY - p[1]; ptrs.set(e.pointerId, [e.clientX, e.clientY]); moved += Math.abs(dx) + Math.abs(dy);
    if (ptrs.size === 1) { goal.theta = goal.theta - dx * .006; goal.phi = clamp(goal.phi - dy * .004, .45, 1.32); }
    else { const [a, b] = [...ptrs.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]); if (pinch) zoom = clamp(zoom * pinch / d, .5, 1.5); pinch = d; }
  });
  const ray = new T.Raycaster();
  const up = e => { if (!ptrs.delete(e.pointerId)) return; drag = ptrs.size > 0; pinch = 0; if (e.type === 'pointerup' && !drag && moved < 8) {
    const b = canvas.getBoundingClientRect(); ray.setFromCamera(new T.Vector2((e.clientX - b.left) / b.width * 2 - 1, 1 - (e.clientY - b.top) / b.height * 2), camera);
    let hit = ray.intersectObjects(machines.map(m => m.g), true)[0]?.object; while (hit && hit.userData.eq === undefined) hit = hit.parent; picker(hit ? hit.userData.eq : null); } };
  canvas.addEventListener('pointerup', up); canvas.addEventListener('pointercancel', up);
  canvas.addEventListener('wheel', e => { e.preventDefault(); if (!driver) zoom = clamp(zoom * Math.exp(e.deltaY * .001), .5, 1.5); }, { passive: false });

  // ---------- 상태 ----------
  let inspection = 'none', run = null, time = 0, party = 0;
  function setMachine(i, state, alarm = machines[i].alarm) {
    const m = machines[i], r = robots[i]; m.state = state; m.alarm = alarm;
    m.body.color.set(state === 'down' ? 0x9aa5a8 : C.yellow);
    r.mode = state === 'fix' || state === 'down' ? 'fix' : 'idle'; r.wrench.visible = r.mode === 'fix';
    if (r.mode === 'fix') r.goal.set(MX[i] - .9, .2, -.45);
  }
  function screenText(i, t, bad) { const m = machines[i], k = t + bad; if (m.shown !== k) { m.shown = k; m.screen.draw(t, bad ? '#ff9a8c' : '#8ff0c0', '#1d3238'); } }

  function setAlert(i, on) {                                                               // 현장 모드의 이상 표시 (30일 게임의 설비 상태는 건드리지 않는다)
    const m = machines[i]; if (m.alert === on) return; m.alert = on; m.beacon.visible = on;
    if (on) { m.before = m.shown; m.shown = ''; m.screen.draw('이상!', '#ff9a8c', '#1d3238'); m.ring.material.color.set(C.red); }
    else { m.ring.material.color.set(0xffffff); const bad = m.before.endsWith('true'); screenText(i, m.before.replace(/(true|false|undefined)$/, ''), bad); }
  }

  function setMorning({ equipment, material, stock }) {                                   // 아침: 결정을 기다리는 공장
    EQ.forEach((id, i) => { const e = equipment[id]; setMachine(i, e.available ? 'idle' : 'down', e.wear_alarm); screenText(i, e.available ? '준비' : '수리 중', !e.available); });
    matStack.set(material); prodStack.set(stock); clockGoal = .22; parcels.length = 0;
  }
  // 하루를 보여 준다. o = {produced, shipped, breakdowns:[i], services:[i], down:[i], materialAfter, stockBefore, stockAfter}
  function playDay(o, { seconds = 6.5, onProgress = () => {}, onEvent = () => {} } = {}) {
    focus(null);
    EQ.forEach((id, i) => { setMachine(i, o.services.includes(i) ? 'fix' : o.down.includes(i) ? 'down' : o.produced[id] ? 'run' : 'idle', false);
      screenText(i, o.services.includes(i) ? '정비' : o.down.includes(i) ? '수리 중' : o.produced[id] ? '0' : '쉼', o.down.includes(i)); });
    matStack.set(o.materialAfter);
    return new Promise(done => { run = { o, t: 0, seconds, onProgress, onEvent, done, spawned: [0, 0, 0], fired: new Set() }; });
  }
  function stepRun(dt) {
    const R = run, o = R.o; R.t += dt; const p = clamp(R.t / R.seconds); clock = clockGoal = lerp(.22, 1, p);
    const once = (key, at, fn) => { if (p >= at && !R.fired.has(key)) { R.fired.add(key); fn(); } };
    const made = {};
    EQ.forEach((id, i) => {
      const q = o.produced[id], broke = o.breakdowns.includes(i), end = broke ? .42 : .74, f = clamp((p - .04) / (end - .04)); made[id] = Math.round(q * f);
      if (q && !(broke && p > end)) screenText(i, String(made[id]));
      const n = Math.max(q ? 1 : 0, Math.round(q / 11)); while (R.spawned[i] < Math.floor(n * f + .001)) { R.spawned[i]++; parcels.push({ i, d: 0 }); }
      if (broke) once('b' + i, .44, () => { setMachine(i, 'down'); screenText(i, '고장!', true); shake = .5; for (let k = 0; k < 26; k++) puff(above(i, 3), { color: [0xff7a45, 0xffc23d, 0x4b5156][k % 3], size: .42, v: [0, 3, 0], spread: 3.4, life: 1.5 }); R.onEvent('breakdown', i); });
      if (o.services.includes(i)) once('s' + i, .7, () => { setMachine(i, 'idle'); screenText(i, '완료!'); for (let k = 0; k < 14; k++) puff(above(i, 3.4), { color: [0x8ff0c0, 0xffffff][k % 2], size: .16, v: [0, 2.4, 0], spread: 2, life: 1.1 }); R.onEvent('service', i); });
    });
    prodStack.set(p < .82 ? lerp(o.stockBefore, o.stockAfter + o.shipped, clamp((p - .2) / .6)) : o.stockAfter);
    if (o.shipped) { once('truck', .34, () => drive(shipTruck, 13.3, R.seconds * .32)); once('ship', .83, () => R.onEvent('ship')); }
    R.onProgress(p, made);
    if (p >= 1) { run = null; EQ.forEach((_, i) => { if (machines[i].state === 'run') setMachine(i, 'idle'); }); R.done(); }
  }

  function frame(dt) {
    time += dt; if (run) stepRun(dt); else clock = lerp(clock, clockGoal, 1 - Math.exp(-dt * 2.2)); applyClock();
    let running = false;
    machines.forEach((m, i) => {
      const on = m.state === 'run'; running ||= on; m.speed = lerp(m.speed, on ? 1 : 0, 1 - Math.exp(-dt * 4)); m.phase += dt * m.speed * 6;
      m.spin.forEach(([w, d]) => { w.rotation.z += dt * d * m.speed; }); m.bob.forEach(h => { h.position.y = -.42 * Math.abs(Math.sin(m.phase * .8)) ** 3; });
      if (m.g.userData.arm) { const [a, f] = m.g.userData.arm; a.rotation.y = Math.sin(m.phase * .35) * .9 * m.speed; a.rotation.z = -.15; f.rotation.z = -.25 + Math.sin(m.phase * .7) * .4 * m.speed; }
      m.top.position.x = on && !calm ? Math.sin(m.phase * 6) * .018 * (m.alarm ? 3 : 1) : 0;
      m.g.rotation.z = lerp(m.g.rotation.z, m.state === 'down' ? .035 : 0, .1);
      const blink = Math.sin(time * 7) > 0, c = m.state === 'down' || m.alert ? C.red : m.state === 'fix' || m.alarm ? 0xffa524 : on ? C.green : 0x9fd8c0;
      m.lampMat.color.set(c); m.lampMat.emissive.set(c); m.lampMat.emissiveIntensity = (m.state === 'down' || m.alarm || (m.alert && !calm)) && !blink ? .15 : 1.3;
      m.ring.material.opacity = lerp(m.ring.material.opacity, m.alert ? .75 : m.selected ? .85 : 0, .15); if (m.alert) m.beacon.rotation.y += dt * (calm ? .8 : 4.5);
      if (on && Math.random() < dt * 5) puff(above(i, 5), { color: 0xf4f1ea, size: .22, v: [.3, 1.5, 0], life: 1.6 });
      if (m.state === 'down' && Math.random() < dt * 7) puff(above(i, 2.8), { color: 0x565d61, size: .42, v: [.3, 1.8, 0], life: 2 });
      if (m.alarm && m.state !== 'down' && Math.random() < dt * 2.4) puff(above(i, 3), { color: 0xffffff, size: .2, v: [0, 1.8, 0], life: .9 });
      if (m.state === 'fix' && Math.random() < dt * 16) puff(new T.Vector3(MX[i] - .7, 1.7, -1), { color: 0xffc23d, size: .07, v: [0, 2.2, 1.3], g: 8, life: .6, spread: 1.6 });
    });
    if (running) { beltPos = (beltPos + dt * 4) % .6; if (Math.random() < dt * 3) puff(new T.Vector3(-10.5, 6.6, -8.6), { color: 0xffffff, size: .55, v: [.7, 1.4, 0], life: 3 }); }
    for (let k = 0; k < 34; k++) { tmp.position.set(-8.8 + k * .6 + beltPos, .765, BELT_Z); tmp.rotation.set(0, 0, 0); tmp.scale.setScalar(1); tmp.updateMatrix(); slats.setMatrixAt(k, tmp.matrix); } slats.instanceMatrix.needsUpdate = true;
    // 제품 이동: 입구 → 벨트 → 검사대 → 쌓는 곳
    const v = 9.5 * (run ? 6.5 / run.seconds : 1);
    let near = false;
    for (let k = parcels.length - 1; k >= 0; k--) { const q = parcels[k]; q.d += dt * v; if (q.d > (BELT_END - MX[q.i] - .8) + 2.4) parcels.splice(k, 1); }
    const count = Math.min(MAXP, parcels.length); pm.count = ps.count = count;
    for (let k = 0; k < count; k++) { const q = parcels[k], z0 = -1, down = BELT_Z - z0; const z = q.d < down ? z0 + q.d : BELT_Z, x = MX[q.i] + .8 + Math.max(0, q.d - down);
      if (Math.abs(x - GATE_X) < .8) near = true; tmp.position.set(Math.min(x, BELT_END + .4), 1.05, z); tmp.rotation.set(0, 0, 0); tmp.updateMatrix(); pm.setMatrixAt(k, tmp.matrix); ps.setMatrixAt(k, tmp.matrix); }
    pm.instanceMatrix.needsUpdate = ps.instanceMatrix.needsUpdate = true;
    beam.material.color.set(inspection === 'full' ? 0x6dffb6 : 0x6fc8ff);
    beam.material.opacity = inspection === 'none' ? 0 : inspection === 'full' ? (near ? .7 : .32) : (Math.sin(time * 5) > .3 ? .42 : .06);
    matStack.step(dt); prodStack.step(dt);
    // 트럭
    for (let k = jobs.length - 1; k >= 0; k--) { const j = jobs[k], IN = 1.5, OUT = 1.6; j.t += dt * (run ? 6.5 / run.seconds : 1); const g = j.truck.g; g.visible = true; let x, z = 5.7, near01;
      if (j.t < IN) { const f = 1 - (1 - j.t / IN) ** 2; x = lerp(j.from, j.stopX, f); near01 = clamp((f - .72) / .28); }
      else if (j.t < IN + j.stay) { x = j.stopX; near01 = 1; if (!j.stopped) { j.stopped = true; j.onStop?.(); } }
      else { const f = clamp((j.t - IN - j.stay) / OUT) ** 2; x = lerp(j.stopX, j.to, f); near01 = 1 - clamp(f / .22); if (f >= 1) { g.visible = false; jobs.splice(k, 1); } }
      z = lerp(8.1, 5.7, ease(near01)); const px = g.position.x; g.position.set(x, .05 + (calm ? 0 : Math.sin(time * 22) * .012), z);
      j.truck.wheels.forEach(w => { w.rotation.y -= (x - px) * 2.2; }); g.rotation.y = near01 > 0 && near01 < 1 ? (j.t < IN ? .22 : -.22) * Math.sin(near01 * Math.PI) : 0; }
    // 로봇
    robots.forEach((r, i) => { r.t += dt; const pos = r.g.position; const d = Math.hypot(r.goal.x - pos.x, r.goal.z - pos.z);
      if (party > 0) { r.b.position.y = Math.abs(Math.sin(r.t * 7 + i)) * .5; r.arms.forEach((a, k) => { a.rotation.z = (k ? 1 : -1) * 2.6; }); r.g.rotation.y = lerp(r.g.rotation.y, cam.theta, .1); return; }
      r.arms.forEach(a => { a.rotation.z = 0; });
      if (d > .08) { const s = Math.min(d, dt * 2.4); pos.x += (r.goal.x - pos.x) / d * s; pos.z += (r.goal.z - pos.z) / d * s; const a = Math.atan2(r.goal.x - pos.x, r.goal.z - pos.z);
        r.g.rotation.y += Math.atan2(Math.sin(a - r.g.rotation.y), Math.cos(a - r.g.rotation.y)) * Math.min(1, dt * 9); const w = Math.sin(r.t * 13) * .6; r.legs[0].rotation.x = w; r.legs[1].rotation.x = -w; r.arms[0].rotation.x = -w; r.arms[1].rotation.x = w; r.b.position.y = Math.abs(w) * .08; }
      else { r.legs.forEach(l => { l.rotation.x = 0; }); r.b.position.y = Math.sin(r.t * 2.4) * .025; r.arms[0].rotation.x = Math.sin(r.t * 1.7) * .1;
        if (r.mode === 'fix') { r.g.rotation.y = Math.PI + .2; r.arms[1].rotation.x = -1.6 + Math.sin(r.t * 11) * .5; }
        else { r.arms[1].rotation.x = 0; r.wait -= dt; if (r.wait < 0) { r.wait = rand(2, 5); r.goal.set(r.home.x + rand(-1, .7), .2, r.home.z + (i === 3 ? rand(-.6, .3) : rand(-.25, .3))); } } } });
    clouds.forEach(c => { c.position.x += c.userData.v * dt; if (c.position.x > 42) c.position.x = -42; });
    if (party > 0) { party -= dt; if (Math.random() < dt * 60) puff(new T.Vector3(rand(-11, 11), 8.5, rand(-3, 5)), { color: [0xffc23d, 0xff7a45, 0x37a6a0, 0xffffff, 0xd76b9b][Math.floor(rand(0, 5))], size: .14, v: [0, .4, 0], g: 4, life: 2.6, spread: 2 }); }
    fm.count = fx.length; for (let k = fx.length - 1; k >= 0; k--) if ((fx[k].life -= dt) <= 0) fx.splice(k, 1); fm.count = fx.length;
    fx.forEach((f, k) => { f.v.y -= f.g * dt; f.p.addScaledVector(f.v, dt); const a = f.life / f.max; tmp.position.copy(f.p); tmp.rotation.set(0, 0, 0); tmp.scale.setScalar(f.size * Math.min(1, a * 2.2) * (1 + (1 - a) * (f.g ? 0 : f.grow))); tmp.updateMatrix(); fm.setMatrixAt(k, tmp.matrix); fm.setColorAt(k, f.c); });
    tmp.scale.setScalar(1); fm.instanceMatrix.needsUpdate = true; fm.instanceColor.needsUpdate = true;
    applyCamera(dt); renderer.render(scene, camera);
  }
  let last = performance.now(), onFrame = () => {};
  renderer.setAnimationLoop(() => { const now = performance.now(), dt = Math.min(.1, (now - last) / 1000); last = now; frame(dt); onFrame(); });
  addEventListener('resize', resize); resize(); applyClock();

  const vec = new T.Vector3();
  const project = (x, y, z) => { vec.set(x, y, z).project(camera); const w = canvas.clientWidth, h = canvas.clientHeight; return [(vec.x + 1) / 2 * w, (1 - vec.y) / 2 * h]; };
  // 트럭을 앞에 둔다: 밀려나더라도 마지막에는 벽과 설비 밖에 있도록. 로봇은 설비 앞 좁은 통로를 막으므로 지나갈 수 있게 뺀다
  const obstacles = () => [...[shipTruck, supplyTruck].filter(t => t.g.visible).map(({ g: { position: p } }) => ({ x0: p.x - 2.1, x1: p.x + 2.2, z0: p.z - 1, z1: p.z + 1, h: 2.7 })), ...solids];
  return {
    setAlert, machineAt: i => [MX[i], MZ],
    machineGaps: (x, z) => MX.map(m => Math.hypot(Math.max(0, Math.abs(x - m) - 2.15), Math.max(0, Math.abs(z - MZ) - 1.65))),   // 설비마다 옆면까지의 거리
    scene, obstacles, setDriver: d => { driver = d; ptrs.clear(); drag = false; resize(); },
    setMorning, playDay, focus, setInspection: v => { inspection = v; }, setInset: v => { inset = { ...inset, ...v }; resize(); },
    setOrbit: v => { orbit = v; }, onPick: f => { picker = f; }, onFrame: f => { onFrame = f; },
    deliver: onStop => drive(supplyTruck, -12.4, 1.2, onStop), celebrate: s => { party = s; },
    machinePos: i => project(MX[i], 5.6, MZ), shipPos: () => project(13.3, 3.6, 5.7),
    hurry: k => { if (run) { run.t = run.t / run.seconds * k; run.seconds = k; } },
  };
}
