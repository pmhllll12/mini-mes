// 효과음과 배경 음악. 소리 파일 없이 WebAudio로 만든다. 첫 클릭 뒤에만 소리를 낼 수 있다
let ctx = null, master, music, timer = null, step = 0, on = localStorage.getItem('fg-sound') !== 'off';
export function start() {
  if (ctx) { ctx.resume(); return; }
  const A = window.AudioContext || window.webkitAudioContext; if (!A) return;
  ctx = new A(); master = ctx.createGain(); master.gain.value = on ? .5 : 0; master.connect(ctx.destination);
  music = ctx.createGain(); music.gain.value = .22; music.connect(master);
  // 느린 네 화음을 되풀이하는 마림바풍 반주
  const chords = [[60, 64, 67, 71], [57, 60, 64, 67], [65, 69, 72, 76], [55, 59, 62, 69]], order = [0, 2, 1, 3, 2, 1, 3, 2];
  timer = setInterval(() => { if (document.hidden || !on) return; const c = chords[Math.floor(step / 16) % 4], k = step % 16;
    if (k % 2 === 0 || k === 7) tone(c[order[(k >> 1) % 8]] + 12, .35, 'sine', .3, 0, music); if (k % 8 === 0) tone(c[0] - 12, .9, 'triangle', .35, 0, music); step++; }, 190);
}
export const isOn = () => on;
export function toggle() { on = !on; localStorage.setItem('fg-sound', on ? 'on' : 'off'); start(); if (ctx) master.gain.setTargetAtTime(on ? .5 : 0, ctx.currentTime, .03); return on; }
function tone(note, len, type = 'sine', vol = .3, delay = 0, out = master, slide = 0) {
  if (!ctx) return; const t = ctx.currentTime + delay, o = ctx.createOscillator(), g = ctx.createGain(), f = 440 * 2 ** ((note - 69) / 12);
  o.type = type; o.frequency.setValueAtTime(f, t); if (slide) o.frequency.exponentialRampToValueAtTime(f * slide, t + len);
  g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(vol, t + .008); g.gain.exponentialRampToValueAtTime(.001, t + len); o.connect(g).connect(out); o.start(t); o.stop(t + len + .02);
}
function noise(len, freq, vol) {
  if (!ctx) return; const n = Math.floor(ctx.sampleRate * len), b = ctx.createBuffer(1, n, ctx.sampleRate), d = b.getChannelData(0); for (let i = 0; i < n; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / n) ** 2;
  const s = ctx.createBufferSource(), f = ctx.createBiquadFilter(), g = ctx.createGain(); s.buffer = b; f.type = 'lowpass'; f.frequency.value = freq; g.gain.value = vol; s.connect(f).connect(g).connect(master); s.start();
}
export const sfx = {
  tap: () => tone(79, .07, 'triangle', .2), pick: () => { tone(72, .09, 'triangle', .25); tone(79, .12, 'triangle', .25, .06); }, off: () => tone(65, .1, 'triangle', .2),
  go: () => [60, 67, 72].forEach((n, i) => tone(n, .22, 'triangle', .3, i * .07)), coin: () => { tone(88, .09, 'square', .1); tone(93, .3, 'square', .1, .07); },
  boom: () => { noise(.9, 700, 1); tone(38, .7, 'sine', .8, 0, master, .5); [0, .28, .56].forEach(d => tone(76, .16, 'square', .1, .3 + d)); },
  fix: () => [76, 80, 83].forEach((n, i) => tone(n, .14, 'triangle', .25, i * .06)), bad: () => { tone(58, .22, 'triangle', .35); tone(53, .35, 'triangle', .35, .16); },
  alarm: () => [0, .2].forEach(d => { tone(81, .15, 'square', .09, d); tone(76, .15, 'square', .07, d + .1); }),
  truck: () => noise(.8, 260, .5), badge: () => [72, 76, 79, 84].forEach((n, i) => tone(n, .28, 'triangle', .28, i * .08)),
  win: () => [60, 64, 67, 72, 76, 79, 84].forEach((n, i) => tone(n, .5, 'triangle', .3, i * .1)), lose: () => [64, 60, 57, 52].forEach((n, i) => tone(n, .5, 'triangle', .3, i * .2)),
};
