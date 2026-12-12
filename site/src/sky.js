/* A sea of cloud, ray-marched.
   One fullscreen shader per sky: a direction-derived gradient with a separate
   sun halo and disk, and a slab of volumetric cumulus lit by the same sun.
   The camera uses an off-axis frustum so the horizon lands exactly where the
   layout wants it, with verticals kept straight.
   Renders at reduced resolution (clouds are soft), caps at 30fps, pauses when
   off screen or hidden, steps quality down if the GPU struggles, and draws a
   single still frame for reduced motion. */

import * as THREE from 'three';

let noiseJob = null;
function bakeNoise() {
  if (!noiseJob) {
    noiseJob = new Promise((resolve, reject) => {
      const worker = new Worker(new URL('./noise.worker.js', import.meta.url), { type: 'module' });
      worker.onmessage = (e) => { resolve(e.data); worker.terminate(); };
      worker.onerror = (err) => { reject(err); worker.terminate(); };
      worker.postMessage({ size: 64 });
    });
  }
  return noiseJob;
}

const VERT = /* glsl */ `
in vec3 position;
in vec2 uv;
out vec2 vUv;
void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }
`;

const FRAG = /* glsl */ `
precision highp float;
precision highp sampler3D;

uniform sampler3D uNoise;
uniform vec2  uRes;
uniform float uTime;
uniform float uHz;
uniform float uFov;
uniform float uCamY;
uniform float uYaw;
uniform float uPitch;
uniform vec3  uSunDir;
uniform vec3  uSunCol;
uniform vec3  uZenith;
uniform vec3  uMid;
uniform vec3  uHorizon;
uniform vec3  uAmbTop;
uniform vec3  uAmbBot;
uniform vec3  uHaze;
uniform vec3  uDeep;
uniform float uCoverage;
uniform float uDensity;
uniform float uAbsorb;
uniform float uExposure;
uniform float uSunDisk;
uniform float uWind;
uniform int   uSteps;
uniform float uPix;
uniform float uG;

in vec2 vUv;
out vec4 fragColor;

const float TOP = 1.0;
const float PI = 3.14159265;

float remap(float v, float a, float b, float c, float d) { return c + (v - a) / (b - a) * (d - c); }
float hg(float c, float g) { float g2 = g * g; return (1.0 - g2) / (4.0 * PI * pow(1.0 + g2 - 2.0 * g * c, 1.5)); }

float density(vec3 p, bool cheap, float lod) {
  float h = clamp(p.y / TOP, 0.0, 1.0);
  vec3 drift = vec3(uTime * 0.011, 0.0, uTime * 0.004) * uWind;
  float shape = textureLod(uNoise, p * vec3(0.21, 0.34, 0.21) + drift, lod).r;
  float prof = smoothstep(0.0, 0.2, h) * smoothstep(1.0, 0.48, h);
  float d = remap(shape * prof, 1.0 - uCoverage, 1.0, 0.0, 1.0);
  if (d <= 0.0) return 0.0;
  if (!cheap) {
    float det = textureLod(uNoise, p * 1.05 + drift * 2.2, lod + 2.3).g;
    float e = mix(1.0 - det, det, smoothstep(0.15, 0.7, h)) * 0.4;
    d = remap(d, e, 1.0, 0.0, 1.0);
  }
  return clamp(d, 0.0, 1.0) * uDensity;
}

vec3 skyColor(vec3 rd, float mu) {
  float up = rd.y;
  vec3 c;
  if (up >= 0.0) {
    // the bright band hugs the horizon, as it does from altitude; the copy
    // above it sits on deep blue so white text keeps its contrast
    c = mix(uHorizon, uMid, pow(smoothstep(0.0, 0.075, up), 0.6));
    c = mix(c, uZenith, smoothstep(0.03, 0.18, up));
    c *= 1.0 - 0.14 * smoothstep(0.17, 0.7, up);
  } else {
    c = mix(uHorizon, uDeep, smoothstep(0.0, 0.22, -up));
  }
  float m = max(mu, 0.0);
  // the wide glow hugs the horizon, as a real sunset does, instead of ringing the sun
  float hug = exp(-max(rd.y, 0.0) * 9.0);
  c += uSunCol * (pow(m, 5.0) * 0.05 * hug + pow(m, 42.0) * 0.16 * hug);
  c += uSunCol * smoothstep(0.99955, 0.99982, mu) * uSunDisk * 5.0;
  return c;
}

// identity below the knee, so the designed sky colours land exactly;
// bright cloud tops roll off to white instead of clipping to a hue
vec3 tonemap(vec3 c) {
  const float k = 0.78;
  vec3 over = max(c - k, 0.0);
  return min(c, vec3(k)) + (1.0 - k) * (1.0 - exp(-over / (1.0 - k)));
}

void main() {
  vec2 ndc = vUv * 2.0 - 1.0;
  float aspect = uRes.x / uRes.y;
  vec3 rd = normalize(vec3(ndc.x * aspect * uFov, (ndc.y - uHz) * uFov + uPitch, 1.0));
  float cy = cos(uYaw), sy = sin(uYaw);
  rd.xz = mat2(cy, sy, -sy, cy) * rd.xz;
  vec3 ro = vec3(0.0, uCamY, uTime * 0.016 * uWind);

  float ign = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715))));
  float mu = dot(rd, uSunDir);
  vec3 sky = skyColor(rd, mu);
  vec3 col = sky;

  if (rd.y < -0.0004) {
    float t0 = (TOP - ro.y) / rd.y;
    float tFar = 80.0;
    if (t0 < tFar) {
      // grazing rays need a long path to reach the dense middle of the layer
      float t1 = min(min(-ro.y / rd.y, t0 + 24.0), tFar);
      // quadratic spacing: fine where a grazing ray first meets the tops,
      // coarse deep in the layer where it is already opaque
      float span = t1 - t0;
      float invN = 1.0 / float(uSteps);
      // per-pixel jitter trades slice contours for fine grain; the canvas's 1px blur removes the grain
      float jit = ign;
      float ph = mix(hg(mu, uG), hg(mu, -0.2), 0.32) * 4.0 * PI;
      float T = 1.0;
      vec3 S = vec3(0.0);
      for (int i = 0; i < 64; i++) {
        if (i >= uSteps || T < 0.015) break;
        float u = (float(i) + jit) * invN;
        float t = t0 + span * u * u;
        float dt = span * 2.0 * u * invN + 0.002;
        vec3 p = ro + rd * t;
        // past ~12 units the erosion detail is sub-pixel and only adds fur
        // filter the noise to the pixel's footprint, which stretches in depth at grazing angles
        float lod = clamp(log2(t * uPix * 13.4 / max(-rd.y, 0.025)), 0.0, 4.0);
        float d = density(p, t > 12.0, lod);
        if (d > 0.001) {
          float ld = 0.0, ls = 0.055;
          vec3 lp = p;
          for (int j = 0; j < 4; j++) { lp += uSunDir * ls; ld += density(lp, true, lod + 0.5) * ls; ls *= 1.9; }
          float beer = exp(-ld * uAbsorb);
          float powder = 1.0 - exp(-d * 3.0);
          float h = clamp(p.y / TOP, 0.0, 1.0);
          vec3 amb = mix(uAmbBot, uAmbTop, h);
          vec3 L = uSunCol * beer * ph * mix(1.0, powder * 1.6, 0.55) + amb * (0.42 + 0.58 * h);
          float Ts = exp(-d * 18.0 * dt);
          S += T * L * (1.0 - Ts);
          T *= Ts;
        }
      }
      col = sky * T + S;
      float fog = 1.0 - exp(-t0 * 0.022);
      col = mix(col, uHaze, fog * 0.86);
    }
  }

  col = tonemap(col * uExposure);
  col = pow(col, vec3(1.0 / 2.2));
  col += (ign - 0.5) / 255.0;
  fragColor = vec4(col, 1.0);
}
`;

const lin = (hex) => new THREE.Color().setHex(hex);   // sRGB hex → linear working colour
const scaled = (hex, k) => lin(hex).multiplyScalar(k);

export const SKIES = {
  // clear late morning: sun high on the left and a little behind, so tops have a lit side and a blue side
  day: {
    sun: [-0.78, 0.52, -0.34], sunCol: [1.0, 0.96, 0.9], sunI: 2.0,
    zenith: 0x0F52C6, mid: 0x2E7EE0, horizon: 0xCFE6FF, haze: 0xCBE2FB, deep: 0x5D8DD2,
    ambTop: 0x9DC0F0, ambBot: 0x45659F, ambI: 0.8,
    coverage: 0.42, density: 1.0, absorb: 7.0, exposure: 0.95, camY: 1.3, fov: 0.5, disk: 0, wind: 1,
  },
  // after sunset: the sun just under the cloud horizon. A gold band, steel-blue
  // sky that never passes through violet, and backlit clouds whose shadowed
  // faces stay dark enough to carry the footer
  dusk: {
    sun: [0.0, -0.012, 1.0], sunCol: [1.0, 0.64, 0.34], sunI: 3.0, g: 0.4,
    zenith: 0x143E8C, mid: 0x4A84C2, horizon: 0xFFD9A2, haze: 0xE8B486, deep: 0x1E2A50,
    ambTop: 0x6A86BE, ambBot: 0x26315A, ambI: 0.5,
    coverage: 0.45, density: 1.0, absorb: 7.0, exposure: 0.95, camY: 1.3, fov: 0.55, disk: 0, wind: 0.75,
  },
};

const coarse = () => window.matchMedia('(pointer: coarse)').matches || window.innerWidth < 760;

export function mountSky(canvas, options) {
  const { sky = 'day', host = canvas.parentElement, horizon, reduced = false, onScroll } = options;
  const P = SKIES[sky];

  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ canvas, antialias: false, alpha: false, depth: false, stencil: false, powerPreference: 'high-performance' });
  } catch (err) {
    return null;
  }
  if (!renderer.capabilities.isWebGL2) { renderer.dispose(); return null; }
  renderer.setPixelRatio(1);
  renderer.autoClear = false;

  const tiers = coarse()
    ? [{ scale: 0.42, steps: 30 }, { scale: 0.34, steps: 24 }, { scale: 0.28, steps: 20 }]
    : [{ scale: 0.55, steps: 56 }, { scale: 0.48, steps: 44 }, { scale: 0.38, steps: 32 }, { scale: 0.3, steps: 24 }];
  let tier = 0;

  const sunDir = new THREE.Vector3(...P.sun).normalize();
  const uniforms = {
    uNoise: { value: null },
    uRes: { value: new THREE.Vector2(1, 1) },
    uTime: { value: 0 },
    uHz: { value: 0 },
    uFov: { value: P.fov },
    uCamY: { value: P.camY },
    uYaw: { value: 0 },
    uPitch: { value: 0 },
    uSunDir: { value: sunDir },
    uSunCol: { value: new THREE.Vector3(...P.sunCol).multiplyScalar(P.sunI) },
    uZenith: { value: lin(P.zenith) },
    uMid: { value: lin(P.mid) },
    uHorizon: { value: lin(P.horizon) },
    uAmbTop: { value: scaled(P.ambTop, P.ambI) },
    uAmbBot: { value: scaled(P.ambBot, P.ambI) },
    uHaze: { value: lin(P.haze) },
    uDeep: { value: lin(P.deep) },
    uCoverage: { value: P.coverage },
    uDensity: { value: P.density },
    uAbsorb: { value: P.absorb },
    uExposure: { value: P.exposure },
    uSunDisk: { value: P.disk },
    uWind: { value: P.wind },
    uSteps: { value: tiers[0].steps },
    uPix: { value: 0.001 },
    uG: { value: P.g ?? 0.62 },
  };

  const material = new THREE.RawShaderMaterial({ vertexShader: VERT, fragmentShader: FRAG, uniforms, glslVersion: THREE.GLSL3, depthTest: false, depthWrite: false });
  const scene = new THREE.Scene();
  const quad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), material);
  quad.frustumCulled = false;
  scene.add(quad);
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);

  let cssW = 1, cssH = 1;
  function size() {
    cssW = Math.max(1, canvas.clientWidth);
    cssH = Math.max(1, canvas.clientHeight);
    const s = tiers[tier].scale;
    renderer.setSize(Math.round(cssW * s), Math.round(cssH * s), false);
    uniforms.uRes.value.set(Math.round(cssW * s), Math.round(cssH * s));
    uniforms.uPix.value = (2 * P.fov) / Math.max(1, Math.round(cssH * s));
    uniforms.uSteps.value = tiers[tier].steps;
    const hz = horizon ? horizon(cssH) : cssH * 0.55;
    uniforms.uHz.value = 1 - (2 * hz) / cssH;
  }

  // pointer: a degree or so of yaw, eased
  let yawTarget = 0;
  const onPointer = (e) => { yawTarget = (e.clientX / window.innerWidth - 0.5) * 0.05; };
  if (!reduced) window.addEventListener('pointermove', onPointer, { passive: true });

  let ready = false, visible = false, raf = 0, last = 0, clock = 0;
  const deltas = [];

  function draw() {
    if (onScroll) onScroll(uniforms, P);
    uniforms.uYaw.value += (yawTarget - uniforms.uYaw.value) * 0.06;
    renderer.render(scene, camera);
  }

  function loop(now) {
    raf = requestAnimationFrame(loop);
    const dt = now - last;
    if (dt < 1000 / 30 - 3) return;
    last = now;
    if (dt < 250) clock += dt / 1000;
    uniforms.uTime.value = clock + 40;   // start mid-drift so the first frame is composed

    // if frames keep arriving late, step down a tier
    deltas.push(dt);
    if (deltas.length > 24) {
      deltas.shift();
      const avg = deltas.reduce((a, b) => a + b, 0) / deltas.length;
      if (avg > 52 && tier < tiers.length - 1) { tier++; deltas.length = 0; size(); }
    }
    draw();
  }

  function start() {
    if (raf || !ready || reduced) return;
    last = performance.now();
    raf = requestAnimationFrame(loop);
  }
  function stop() { cancelAnimationFrame(raf); raf = 0; }

  const io = new IntersectionObserver(([e]) => {
    visible = e.isIntersecting;
    if (visible && !document.hidden) start(); else stop();
  }, { rootMargin: '120px' });
  io.observe(host);

  const onVis = () => { if (document.hidden) stop(); else if (visible) start(); };
  document.addEventListener('visibilitychange', onVis);

  const ro = new ResizeObserver(() => { size(); if (ready && (reduced || !raf)) { uniforms.uTime.value = clock + 40; draw(); } });
  ro.observe(canvas);

  canvas.addEventListener('webglcontextlost', (e) => { e.preventDefault(); stop(); host.classList.remove('has-gl'); canvas.classList.remove('is-live'); });

  size();
  bakeNoise().then(({ size: n, data }) => {
    const tex = new THREE.Data3DTexture(data, n, n, n);
    tex.format = THREE.RGFormat;
    tex.type = THREE.UnsignedByteType;
    tex.magFilter = THREE.LinearFilter;
    tex.minFilter = THREE.LinearMipmapLinearFilter;
    tex.generateMipmaps = true;
    tex.wrapS = tex.wrapT = tex.wrapR = THREE.RepeatWrapping;
    tex.unpackAlignment = 1;
    tex.generateMipmaps = false;
    tex.needsUpdate = true;
    uniforms.uNoise.value = tex;
    ready = true;
    uniforms.uTime.value = clock + 40;
    draw();
    canvas.classList.add('is-live');
    host.classList.add('has-gl');
    if (visible) start();
  }).catch(() => { /* the CSS sky stays */ });

  return {
    uniforms,
    redraw: () => { if (ready) draw(); },
    resize: () => { size(); if (ready) draw(); },
    destroy() {
      stop(); io.disconnect(); ro.disconnect();
      window.removeEventListener('pointermove', onPointer);
      document.removeEventListener('visibilitychange', onVis);
      material.dispose(); quad.geometry.dispose(); renderer.dispose();
    },
  };
}
