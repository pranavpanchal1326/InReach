/* 2.2 lakh startups in. One letter out.
   Every point is a startup, placed by city cluster and the corridors between
   cities, so India's shape emerges the way it does in a night-lights map.
   No border is drawn. As you scroll, the points that don't make each cut
   fall away, the survivors brighten, threads of evidence converge, and the
   last one rises off the map: the letter. Counts are illustrative. */

import * as THREE from 'three';
import { gsap } from 'gsap';
import { ScrollTrigger } from 'gsap/ScrollTrigger';

gsap.registerPlugin(ScrollTrigger);

// [lat, lon, weight, tech] · weight sets how many points, tech how likely to survive the cuts
const CITIES = [
  [12.97, 77.59, 22, 3.2], [28.61, 77.21, 19, 2.2], [19.07, 72.88, 16, 2.4], [17.39, 78.49, 9, 2.4],
  [18.52, 73.86, 8, 2.6], [13.08, 80.27, 7, 2.0], [23.02, 72.57, 5, 1.4], [22.57, 88.36, 4.5, 1.2],
  [26.91, 75.79, 3.2, 1.0], [9.93, 76.27, 2.4, 1.4], [26.85, 80.95, 2.2, 0.8], [30.73, 76.78, 2.2, 1.1],
  [22.72, 75.86, 2.2, 1.1], [20.30, 85.82, 1.6, 0.9], [26.14, 91.74, 1.2, 0.7], [11.02, 76.96, 1.6, 1.2],
  [8.52, 76.94, 1.3, 1.2], [21.15, 79.09, 1.2, 0.8], [21.17, 72.83, 1.6, 0.9], [23.26, 77.41, 1.1, 0.8],
  [25.59, 85.14, 1.0, 0.6], [17.69, 83.22, 1.1, 0.8], [15.49, 73.83, 1.0, 0.9], [12.30, 76.64, 1.0, 1.1],
  [30.32, 78.03, 0.9, 0.8], [22.31, 73.18, 1.0, 0.8], [12.91, 74.86, 0.9, 0.9], [23.34, 85.31, 0.7, 0.6],
  [21.25, 81.63, 0.7, 0.6], [34.08, 74.80, 0.45, 0.5], [9.93, 78.12, 0.8, 0.7], [20.0, 73.79, 0.8, 0.7],
  [26.45, 80.33, 0.8, 0.6], [25.32, 82.97, 0.6, 0.5], [31.63, 74.87, 0.5, 0.5], [26.24, 73.02, 0.5, 0.5],
  [24.58, 73.71, 0.45, 0.6], [26.73, 88.40, 0.4, 0.5], [24.82, 93.94, 0.3, 0.4], [25.58, 91.89, 0.3, 0.5],
  [23.83, 91.29, 0.25, 0.4], [11.94, 79.81, 0.4, 0.6], [15.36, 75.12, 0.5, 0.7], [16.51, 80.65, 0.6, 0.7],
  [10.79, 78.70, 0.5, 0.6], [26.22, 78.18, 0.4, 0.5], [32.73, 74.86, 0.4, 0.5], [30.90, 75.85, 0.6, 0.6],
  [22.30, 70.80, 0.6, 0.6], [19.88, 75.34, 0.5, 0.6], [11.26, 75.78, 0.5, 0.7], [10.53, 76.21, 0.4, 0.6],
  [34.16, 77.58, 0.15, 0.3], [27.18, 78.01, 0.4, 0.4], [25.44, 81.85, 0.4, 0.4], [28.98, 77.71, 0.5, 0.5],
];

// corridors: towns strung between cities (lat/lon pairs), with spread in degrees and share of points
const CORRIDORS = [
  [[31.63, 74.87], [28.61, 77.21], 0.7, 4], [[28.61, 77.21], [26.85, 80.95], 0.8, 5], [[26.85, 80.95], [25.59, 85.14], 0.8, 5],
  [[25.59, 85.14], [22.57, 88.36], 0.8, 4], [[19.07, 72.88], [15.49, 73.83], 0.45, 2.5], [[15.49, 73.83], [9.93, 76.27], 0.4, 3],
  [[9.93, 76.27], [8.52, 76.94], 0.3, 1.5], [[22.57, 88.36], [20.30, 85.82], 0.6, 1.8], [[20.30, 85.82], [17.69, 83.22], 0.55, 1.6],
  [[17.69, 83.22], [13.08, 80.27], 0.6, 2.2], [[18.52, 73.86], [17.39, 78.49], 0.9, 2.4], [[17.39, 78.49], [12.97, 77.59], 0.9, 2.6],
  [[12.97, 77.59], [13.08, 80.27], 0.6, 1.8], [[12.97, 77.59], [9.93, 78.12], 0.9, 2.2], [[23.02, 72.57], [22.30, 70.80], 0.6, 1.2],
  [[23.02, 72.57], [21.17, 72.83], 0.5, 1.4], [[22.72, 75.86], [21.15, 79.09], 0.9, 1.6], [[21.15, 79.09], [21.25, 81.63], 0.7, 1],
  [[26.91, 75.79], [26.24, 73.02], 1.0, 1.1], [[26.91, 75.79], [28.61, 77.21], 0.7, 1.6], [[30.73, 76.78], [34.08, 74.80], 0.7, 0.9],
  [[26.14, 91.74], [24.82, 93.94], 0.7, 0.6], [[19.07, 72.88], [18.52, 73.86], 0.4, 1.6], [[23.26, 77.41], [26.22, 78.18], 0.9, 1],
  [[21.17, 72.83], [19.07, 72.88], 0.4, 1.4], [[20.0, 73.79], [21.15, 79.09], 1.0, 1.2],
];

/* a faint dust of small towns, so the peninsula reads as a country. Points
   only, kept south of 30°N: nothing traces the northern frontier. */
const DUST = [
  [68.9, 23.6], [70.1, 21.1], [72.6, 21.3], [72.9, 19.1], [73.5, 16.6], [74.4, 14.0], [75.3, 11.6], [76.3, 9.1],
  [77.3, 8.3], [78.2, 9.1], [79.3, 10.4], [79.9, 11.9], [80.3, 13.6], [80.3, 15.6], [82.3, 16.7], [84.6, 18.9],
  [86.6, 20.4], [87.4, 21.6], [88.4, 22.2], [88.3, 26.2], [84.2, 27.2], [81.2, 28.3], [79.2, 29.4], [77.6, 30.0],
  [75.4, 30.0], [74.4, 29.6], [72.6, 27.9], [70.6, 26.5], [70.1, 25.0],
];
function inDust(lon, lat) {
  let inside = false;
  for (let i = 0, j = DUST.length - 1; i < DUST.length; j = i++) {
    const [xi, yi] = DUST[i], [xj, yj] = DUST[j];
    if ((yi > lat) !== (yj > lat) && lon < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

const COUNTS = [0, 1284, 312, 24, 1];      // survivors at each stage after the first
const N = 23000;
const LAT0 = 22.6, LON0 = 80.6, K = 0.105, COSL = Math.cos(LAT0 * Math.PI / 180);
const project = (lat, lon) => [(lon - LON0) * COSL * K, (lat - LAT0) * K];

function rng(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6D2B79F5) >>> 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
function gauss(r) { let u = 0, v = 0; while (u === 0) u = r(); while (v === 0) v = r(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v); }

function buildPoints() {
  const r = rng(20260212);
  const pos = new Float32Array(N * 3);
  const stage = new Float32Array(N);
  const seed = new Float32Array(N);
  const tech = new Float32Array(N);

  const cityTotal = CITIES.reduce((n, c) => n + c[2], 0);
  const corrTotal = CORRIDORS.reduce((n, c) => n + c[3], 0);
  const cityShare = 0.5, dustShare = 0.24;

  // index 0 is the one: the founder in Bengaluru
  const [bx, by] = project(12.97, 77.59);
  pos.set([bx, by, 0.02], 0); tech[0] = 99; seed[0] = 0.5;

  for (let i = 1; i < N; i++) {
    let lat, lon, t;
    const roll = r();
    if (roll < dustShare) {
      do { lon = 68.8 + r() * 19.8; lat = 8.2 + r() * 21.9; } while (!inDust(lon, lat));
      t = 0.12;
    } else if (roll < dustShare + cityShare) {
      let pick = r() * cityTotal, c = CITIES[0];
      for (const city of CITIES) { pick -= city[2]; if (pick <= 0) { c = city; break; } }
      const spread = 0.1 + Math.sqrt(c[2]) * 0.085;
      const tight = r() < 0.55 ? 0.45 : 1;          // a dense core and a looser ring
      lat = c[0] + gauss(r) * spread * tight;
      lon = c[1] + gauss(r) * spread * tight;
      t = c[3] * (tight < 1 ? 1.15 : 0.85);
    } else {
      let pick = r() * corrTotal, c = CORRIDORS[0];
      for (const cor of CORRIDORS) { pick -= cor[3]; if (pick <= 0) { c = cor; break; } }
      const f = r();
      lat = c[0][0] + (c[1][0] - c[0][0]) * f + gauss(r) * c[2] * 0.55;
      lon = c[0][1] + (c[1][1] - c[0][1]) * f + gauss(r) * c[2] * 0.55;
      t = 0.35;
    }
    const [x, y] = project(lat, lon);
    pos[i * 3] = x; pos[i * 3 + 1] = y; pos[i * 3 + 2] = (r() - 0.5) * 0.03;
    seed[i] = r();
    tech[i] = t;
  }

  // weighted pick without replacement: key = u^(1/w), highest keys survive longest
  const order = Array.from({ length: N - 1 }, (_, k) => k + 1)
    .map((i) => [i, Math.pow(r(), 1 / tech[i])])
    .sort((a, b) => b[1] - a[1])
    .map((e) => e[0]);
  stage[0] = 4;
  let cursor = 0;
  for (let s = 3; s >= 1; s--) {
    const take = COUNTS[s] - (s < 4 ? COUNTS[s + 1] : 0);
    for (let k = 0; k < take; k++) stage[order[cursor++]] = s;
  }
  return { pos, stage, seed, survivors: order.slice(0, COUNTS[3] - 1) };
}

const POINT_VERT = /* glsl */ `
attribute float aStage;
attribute float aSeed;
uniform float uProgress;
uniform float uTime;
uniform float uSize;
uniform vec3  uFocus;
varying float vAlpha;
varying float vHeat;
void main() {
  vec3 p = position;
  float s = aStage;
  float dieAt = s + 0.32 + aSeed * 0.34;
  float die = smoothstep(dieAt, dieAt + 0.4, uProgress);
  float heat = clamp(min(uProgress, s + 0.45) / 4.45, 0.0, 1.0);

  p.z -= die * die * (0.5 + aSeed * 1.1);
  p.xy += (vec2(fract(aSeed * 91.7), fract(aSeed * 47.3)) - 0.5) * die * 0.18;

  float lift = 0.0;
  if (s > 3.5) {
    lift = smoothstep(3.3, 4.3, uProgress);
    p = mix(p, uFocus, lift * lift * (3.0 - 2.0 * lift));
  }

  vec4 mv = modelViewMatrix * vec4(p, 1.0);
  gl_Position = projectionMatrix * mv;
  float tw = 0.74 + 0.26 * sin(uTime * (0.7 + aSeed * 2.4) + aSeed * 61.0);
  float size = (1.0 + heat * 2.6) * (1.0 + lift * 2.4);
  gl_PointSize = uSize * size / -mv.z;
  vAlpha = (0.3 + 0.7 * heat) * mix(tw, 1.0, heat) * (1.0 - die);
  vHeat = max(heat, lift);
}
`;

const POINT_FRAG = /* glsl */ `
uniform vec3 uCool;
varying float vAlpha;
varying float vHeat;
void main() {
  vec2 c = gl_PointCoord - 0.5;
  float d = length(c);
  if (d > 0.5) discard;
  float halo = smoothstep(0.5, 0.0, d);
  float core = smoothstep(0.16, 0.0, d);
  vec3 col = mix(uCool, vec3(1.0), clamp(core * 0.9 + vHeat * 0.5, 0.0, 1.0));
  gl_FragColor = vec4(col, (halo * halo * 0.85 + core) * vAlpha);
}
`;

const LINE_VERT = /* glsl */ `
attribute float aEnd;
attribute float aSeed;
uniform float uProgress;
uniform vec3  uFocus;
uniform vec3  uOrigin;
varying float vT;
varying float vSeed;
void main() {
  vec3 p = position;
  if (aEnd > 0.5) {
    float lift = smoothstep(3.3, 4.3, uProgress);
    p = mix(uOrigin, uFocus, lift * lift * (3.0 - 2.0 * lift));
  }
  vT = aEnd;
  vSeed = aSeed;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
}
`;

const LINE_FRAG = /* glsl */ `
uniform float uProgress;
uniform float uTime;
varying float vT;
varying float vSeed;
void main() {
  float on = smoothstep(2.75, 3.25, uProgress) * (1.0 - smoothstep(3.55 + vSeed * 0.3, 3.95 + vSeed * 0.3, uProgress));
  float pulse = 0.35 + 0.65 * smoothstep(0.75, 1.0, fract(vT * 3.0 - uTime * 0.55 - vSeed));
  gl_FragColor = vec4(vec3(0.62, 0.8, 1.0), on * pulse * 0.55);
}
`;

export function mountField(section, { reduced = false } = {}) {
  const canvas = section.querySelector('.field-gl');
  const pin = section.querySelector('.field-pin');
  const stagesEl = Array.from(section.querySelectorAll('.field-stages li'));
  const letter = section.querySelector('.field-letter');

  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false, powerPreference: 'high-performance' });
  } catch (err) {
    section.classList.add('no-gl');
    return null;
  }
  renderer.setClearColor(0x06122E, 1);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 50);
  const map = new THREE.Group();
  map.rotation.x = -0.52;
  scene.add(map);

  const { pos, stage, seed, survivors } = buildPoints();
  const origin = new THREE.Vector3(pos[0], pos[1], pos[2]);
  // the map's horizontal extent, so a narrow screen can fit all of it
  let minX = Infinity, maxX = -Infinity;
  for (let i = 0; i < pos.length; i += 3) { if (pos[i] < minX) minX = pos[i]; if (pos[i] > maxX) maxX = pos[i]; }
  const mapHalfW = (maxX - minX) / 2, mapCX = (maxX + minX) / 2;
  const WIDE_DIR = new THREE.Vector3(0, -2.6, 5.6);
  const WIDE_D = WIDE_DIR.length();
  WIDE_DIR.normalize();
  const focus = new THREE.Vector3(pos[0], pos[1] + 0.05, 0.85);

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setAttribute('aStage', new THREE.BufferAttribute(stage, 1));
  geo.setAttribute('aSeed', new THREE.BufferAttribute(seed, 1));

  const shared = {
    uProgress: { value: 0 },
    uTime: { value: 0 },
    uFocus: { value: focus },
  };
  const pointMat = new THREE.ShaderMaterial({
    vertexShader: POINT_VERT, fragmentShader: POINT_FRAG,
    uniforms: { ...shared, uSize: { value: 30 }, uCool: { value: new THREE.Color(0x7FB8FF) } },
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  });
  map.add(new THREE.Points(geo, pointMat));

  // evidence threads: each of the 24 to the one
  const lp = new Float32Array(survivors.length * 6);
  const le = new Float32Array(survivors.length * 2);
  const ls = new Float32Array(survivors.length * 2);
  survivors.forEach((i, k) => {
    lp.set([pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2], origin.x, origin.y, origin.z], k * 6);
    le.set([0, 1], k * 2);
    ls.set([seed[i], seed[i]], k * 2);
  });
  const lineGeo = new THREE.BufferGeometry();
  lineGeo.setAttribute('position', new THREE.BufferAttribute(lp, 3));
  lineGeo.setAttribute('aEnd', new THREE.BufferAttribute(le, 1));
  lineGeo.setAttribute('aSeed', new THREE.BufferAttribute(ls, 1));
  const lineMat = new THREE.ShaderMaterial({
    vertexShader: LINE_VERT, fragmentShader: LINE_FRAG,
    uniforms: { ...shared, uOrigin: { value: origin } },
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  });
  map.add(new THREE.LineSegments(lineGeo, lineMat));

  // camera path: the whole country, then in toward Bengaluru
  const wide = new THREE.Vector3(), close = new THREE.Vector3();
  const lookWide = new THREE.Vector3(), lookClose = new THREE.Vector3();
  const tmp = new THREE.Vector3(), look = new THREE.Vector3();
  let narrowView = false;

  function frame() {
    const w = Math.max(1, pin.clientWidth), h = Math.max(1, pin.clientHeight);
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    narrowView = w < 900;
    camera.fov = narrowView ? 40 : 30;
    camera.updateProjectionMatrix();
    // on wide screens the map sits right of the copy; on narrow ones it is centred and the
    // opening shot pulls back until the whole country fits the width
    map.position.set(narrowView ? -mapCX : 1.05, narrowView ? -0.25 : -0.05, 0);
    map.updateMatrixWorld();
    lookWide.set(narrowView ? 0 : map.position.x, map.position.y + 0.05, 0);
    const fitD = (mapHalfW * 1.08) / (Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) * camera.aspect);
    const wideD = narrowView ? Math.max(WIDE_D, fitD) : WIDE_D;
    wide.copy(lookWide).addScaledVector(WIDE_DIR, wideD);
    pointMat.uniforms.uSize.value = (narrowView ? 22 : 30) * renderer.getPixelRatio() * (h / 900) * Math.sqrt(wideD / WIDE_D);
    const bw = origin.clone().applyMatrix4(map.matrixWorld);
    const fw = focus.clone().applyMatrix4(map.matrixWorld);
    lookClose.copy(fw).lerp(bw, 0.35);
    close.set(lookClose.x - (narrowView ? 0 : 0.55), lookClose.y - 1.35, lookClose.z + 2.35);

    // pan (camera and target together) until the one point sits where the letter has room
    const want = narrowView ? [0, -0.08] : [0.2, -0.12];
    const th = Math.tan(THREE.MathUtils.degToRad(camera.fov / 2));
    const right = new THREE.Vector3(), up = new THREE.Vector3(), shift = new THREE.Vector3();
    for (let k = 0; k < 3; k++) {
      camera.position.copy(close);
      camera.lookAt(lookClose);
      camera.updateMatrixWorld();
      const ndc = fw.clone().project(camera);
      const depth = fw.clone().applyMatrix4(camera.matrixWorldInverse).z * -1;
      right.setFromMatrixColumn(camera.matrixWorld, 0);
      up.setFromMatrixColumn(camera.matrixWorld, 1);
      shift.copy(right).multiplyScalar(-(want[0] - ndc.x) * depth * th * camera.aspect)
        .addScaledVector(up, -(want[1] - ndc.y) * depth * th);
      close.add(shift);
      lookClose.add(shift);
    }
  }

  // without motion, show the finished frame: the one point, its letter, every count lit
  let progress = reduced ? 4.45 : 0;
  let time = 0, raf = 0, visible = false, last = 0, active = -1;

  function setStage(i) {
    if (i === active) return;
    active = i;
    stagesEl.forEach((li, k) => {
      li.classList.toggle('is-on', k === i);
      li.classList.toggle('is-past', k < i);
    });
    section.dataset.stage = String(i);
  }

  function render() {
    const p = progress;
    const c = smooth(clamp01((p - 0.4) / 3.9));
    tmp.copy(wide).lerp(close, c);
    look.copy(lookWide).lerp(lookClose, c);
    camera.position.copy(tmp);
    camera.lookAt(look);
    map.rotation.z = Math.sin(time * 0.07) * 0.025;
    shared.uProgress.value = p;
    shared.uTime.value = time;
    renderer.render(scene, camera);

    if (letter) {
      const fw = focus.clone().applyMatrix4(map.matrixWorld).project(camera);
      const x = (fw.x * 0.5 + 0.5) * pin.clientWidth;
      const y = (-fw.y * 0.5 + 0.5) * pin.clientHeight;
      letter.style.setProperty('--x', x.toFixed(1) + 'px');
      letter.style.setProperty('--y', y.toFixed(1) + 'px');
      letter.style.setProperty('--o', smooth(clamp01((p - 4.05) / 0.3)).toFixed(3));
    }
    if (!reduced) setStage(Math.min(4, Math.max(0, Math.floor(p + 0.12))));
  }

  function loop(now) {
    raf = requestAnimationFrame(loop);
    const dt = Math.min(0.1, (now - last) / 1000);
    last = now;
    time += dt;
    render();
  }
  function start() { if (!raf && !reduced) { last = performance.now(); raf = requestAnimationFrame(loop); } }
  function stop() { cancelAnimationFrame(raf); raf = 0; }

  new IntersectionObserver(([e]) => { visible = e.isIntersecting; if (visible && !document.hidden) start(); else stop(); }).observe(section);
  document.addEventListener('visibilitychange', () => { if (document.hidden) stop(); else if (visible) start(); });
  new ResizeObserver(() => { frame(); render(); }).observe(pin);

  frame();
  render();
  section.classList.add('has-gl');

  if (!reduced) {
    ScrollTrigger.create({
      trigger: pin,
      pin,
      start: 'top top',
      end: () => '+=' + Math.round(window.innerHeight * 3.4),
      scrub: 0.6,
      onUpdate: (st) => { progress = st.progress * 4.45; if (!raf) render(); },
      invalidateOnRefresh: true,
    });
  } else {
    section.dataset.stage = '4';
    stagesEl.forEach((li) => li.classList.add('is-on'));
  }

  return { render };
}

const clamp01 = (v) => Math.min(1, Math.max(0, v));
const smooth = (t) => t * t * (3 - 2 * t);
