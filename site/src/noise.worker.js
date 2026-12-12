/* Bakes a tileable 3D cloud-noise volume off the main thread.
   R: Perlin-Worley (billowy cumulus shape)   G: Worley fbm (detail erosion)
   Both tile on every axis, so the shader can drift through them forever. */

function hash3(x, y, z, seed) {
  let h = (x * 374761393 + y * 668265263 + z * 2147483647 + seed * 974711) | 0;
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}

const mod = (a, n) => ((a % n) + n) % n;
const fade = (t) => t * t * t * (t * (t * 6 - 15) + 10);

// tileable gradient noise, period p cells per unit
function perlin(x, y, z, p, seed) {
  const xi = Math.floor(x), yi = Math.floor(y), zi = Math.floor(z);
  const xf = x - xi, yf = y - yi, zf = z - zi;
  const u = fade(xf), v = fade(yf), w = fade(zf);
  let out = 0;
  for (let c = 0; c < 8; c++) {
    const dx = c & 1, dy = (c >> 1) & 1, dz = (c >> 2) & 1;
    const gx = mod(xi + dx, p), gy = mod(yi + dy, p), gz = mod(zi + dz, p);
    const a = hash3(gx, gy, gz, seed) * Math.PI * 2;
    const b = Math.acos(2 * hash3(gx, gy, gz, seed + 17) - 1);
    const vx = Math.sin(b) * Math.cos(a), vy = Math.sin(b) * Math.sin(a), vz = Math.cos(b);
    const d = vx * (xf - dx) + vy * (yf - dy) + vz * (zf - dz);
    out += d * (dx ? u : 1 - u) * (dy ? v : 1 - v) * (dz ? w : 1 - w);
  }
  return out; // about -0.9..0.9
}

// tileable cellular noise: 1 - distance to nearest feature point
function worley(x, y, z, p, seed) {
  const xi = Math.floor(x), yi = Math.floor(y), zi = Math.floor(z);
  let best = 9;
  for (let k = -1; k <= 1; k++) for (let j = -1; j <= 1; j++) for (let i = -1; i <= 1; i++) {
    const cx = xi + i, cy = yi + j, cz = zi + k;
    const wx = mod(cx, p), wy = mod(cy, p), wz = mod(cz, p);
    const fx = cx + hash3(wx, wy, wz, seed) - x;
    const fy = cy + hash3(wx, wy, wz, seed + 31) - y;
    const fz = cz + hash3(wx, wy, wz, seed + 67) - z;
    const d = fx * fx + fy * fy + fz * fz;
    if (d < best) best = d;
  }
  return 1 - Math.min(1, Math.sqrt(best));
}

self.onmessage = (e) => {
  const N = e.data.size || 64;
  const out = new Uint8Array(N * N * N * 2);
  let o = 0;
  for (let z = 0; z < N; z++) {
    for (let y = 0; y < N; y++) {
      for (let x = 0; x < N; x++) {
        const u = (x + 0.5) / N, v = (y + 0.5) / N, w = (z + 0.5) / N;

        const pf = perlin(u * 4, v * 4, w * 4, 4, 1) * 0.6
                 + perlin(u * 8, v * 8, w * 8, 8, 2) * 0.28
                 + perlin(u * 16, v * 16, w * 16, 16, 3) * 0.12;
        const pn = Math.min(1, Math.max(0, pf * 0.9 + 0.5));

        const w1 = worley(u * 4, v * 4, w * 4, 4, 11);
        const w2 = worley(u * 8, v * 8, w * 8, 8, 12);
        const w3 = worley(u * 16, v * 16, w * 16, 16, 13);
        const wf = w1 * 0.625 + w2 * 0.25 + w3 * 0.125;

        // Perlin-Worley: perlin remapped into [worley, 1]
        const pw = Math.min(1, Math.max(0, wf + pn * (1 - wf) - 0.18) / 0.82);

        const d1 = worley(u * 6, v * 6, w * 6, 6, 21);
        const d2 = worley(u * 12, v * 12, w * 12, 12, 22);
        const d3 = worley(u * 24, v * 24, w * 24, 24, 23);
        const df = d1 * 0.625 + d2 * 0.25 + d3 * 0.125;

        out[o++] = Math.round(pw * 255);
        out[o++] = Math.round(df * 255);
      }
    }
  }
  self.postMessage({ size: N, data: out }, [out.buffer]);
};
