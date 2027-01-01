/* Surfaces made in code: building fronts, leaves, grass, worn paint. Photographed textures are in
   assets/. Here they are also mixed into the drawn ones, so nothing is a flat, clean colour. */
import * as THREE from 'three';
import { seeded } from './geo.js';

export function paint(w, h, draw) {
  const c = document.createElement('canvas');
  c.width = w; c.height = h;
  draw(c.getContext('2d', { willReadFrequently: true }), w, h);
  return c;
}
export function texture(c, { srgb = true, repeat = true } = {}) {
  const t = new THREE.CanvasTexture(c);
  if (srgb) t.colorSpace = THREE.SRGBColorSpace;
  if (repeat) t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.anisotropy = 8;
  return t;
}

/* Turns a height drawing (white = raised) into a normal map, so light catches every edge. */
export function depth(canvas, strength = 2, repeat = true) {
  const w = canvas.width, h = canvas.height, src = canvas.getContext('2d').getImageData(0, 0, w, h).data, out = new Uint8Array(w * h * 4);
  for (let y = 0; y < h; y++) {
    const up = ((y - 1 + h) % h) * w, down = ((y + 1) % h) * w, row = y * w;
    for (let x = 0; x < w; x++) {
      const dx = (src[(row + (x - 1 + w) % w) * 4] - src[(row + (x + 1) % w) * 4]) / 255 * strength;
      const dy = (src[(down + x) * 4] - src[(up + x) * 4]) / 255 * strength;
      const k = 127 / Math.sqrt(dx * dx + dy * dy + 1), i = ((h - 1 - y) * w + x) * 4;   // data textures start at the bottom
      out[i] = 128 + dx * k; out[i + 1] = 128 + dy * k; out[i + 2] = 128 + k; out[i + 3] = 255;
    }
  }
  const t = new THREE.DataTexture(out, w, h);
  t.magFilter = THREE.LinearFilter; t.minFilter = THREE.LinearMipmapLinearFilter; t.generateMipmaps = true; t.anisotropy = 8;
  if (repeat) t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.needsUpdate = true;
  return t;
}

/* Lays a photograph over a drawing. 'multiply' keeps the drawing's colour and adds the photo's dirt. */
export function overlay(g, image, alpha, mode = 'multiply', w = g.canvas.width, h = g.canvas.height) {
  if (!image) return;
  g.save(); g.globalAlpha = alpha; g.globalCompositeOperation = mode; g.drawImage(image, 0, 0, w, h); g.restore();
}
/* Rain streaks running down from an edge. */
export function streaks(g, r, n, x0, x1, y, len, color = '40,30,22', strength = 0.3) {
  for (let i = 0; i < n; i++) {
    const x = r(x0, x1), l = r(0.3, 1) * len, v = g.createLinearGradient(0, y, 0, y + l), a = r(0.25, 1) * strength;
    v.addColorStop(0, `rgba(${color},${a})`); v.addColorStop(1, `rgba(${color},0)`);
    g.fillStyle = v; g.fillRect(x, y, r(1.5, 7), l);
  }
}

// ---------- shader add-ons ----------
function patch(mat, key, vertex, fragment, uniforms = {}) {
  mat.onBeforeCompile = (s) => {
    Object.assign(s.uniforms, uniforms);
    for (const [a, b] of vertex) s.vertexShader = s.vertexShader.replace(a, b);
    for (const [a, b] of fragment) s.fragmentShader = s.fragmentShader.replace(a, b);
  };
  mat.customProgramCacheKey = () => key;
  return mat;
}
/* Large soft patches of light and dark, so a repeating texture stops looking like tiles. */
export const patchy = (mat, size = 0.083, amount = 0.55) => patch(mat, `patchy${size}${amount}`, [], [['#include <map_fragment>', `#include <map_fragment>
  { float big = texture2D(map, vMapUv * ${size.toFixed(4)}).g + texture2D(map, vMapUv.yx * ${(size * 2.7).toFixed(4)} + 0.37).g;
    float mean = textureLod(map, vMapUv, 12.0).g * 2.0;
    diffuseColor.rgb *= mix(1.0, clamp(big / max(mean, 0.01), 0.45, 1.6), ${amount.toFixed(2)}); }`]]);
/* Every copy of an instanced object reads a different part of its texture. */
export const shuffled = (mat) => patch(mat, 'shuffled', [['#include <uv_vertex>', `#include <uv_vertex>
  #ifdef USE_INSTANCING
    vec2 shift = fract(instanceMatrix[3].xz * vec2(0.731, 0.417));
    #ifdef USE_MAP
      vMapUv += shift;
    #endif
    #ifdef USE_NORMALMAP
      vNormalMapUv += shift;
    #endif
    #ifdef USE_ROUGHNESSMAP
      vRoughnessMapUv += shift;
    #endif
    #ifdef USE_AOMAP
      vAoMapUv += shift;
    #endif
  #endif`]], []);
/* Leaves move in the sea breeze: more at the tips, and not all together. */
export const wind = { value: 0 };
export const swaying = (mat, from, reach) => patch(mat, `sway${from}${reach}`, [['#include <common>', '#include <common>\nuniform float uWind;'], ['#include <begin_vertex>', `#include <begin_vertex>
  #ifdef USE_INSTANCING
    { float k = max(0.0, length(position.xz) * 0.5 + position.y - ${from.toFixed(2)}) * ${reach.toFixed(3)};
      float p = instanceMatrix[3].x * 1.7 + instanceMatrix[3].z * 0.6 + position.x * 0.9;
      transformed.x += sin(uWind * 1.7 + p) * k; transformed.y += sin(uWind * 2.3 + p * 1.3) * k * 0.5; transformed.z += cos(uWind * 1.3 + p) * k * 0.6; }
  #endif`]], [], { uWind: wind });

// ---------- building fronts ----------
/* 4 floors x 4 bays (12.8 m square). Colour, surface, lit windows and height share one layout.
   style 0: flats with balconies, 1: glass office, 2: older block. */
export function facade(style, photo) {
  const N = 1024, cell = N / 4, r = seeded(style * 991 + 5);
  const [col, surf, lit, hgt] = [0, 1, 2, 3].map(() => paint(N, N, () => {}).getContext('2d', { willReadFrequently: true }));
  col.fillStyle = ['#e4dfd6', '#8d959c', '#d6ccba'][style]; col.fillRect(0, 0, N, N);
  surf.fillStyle = 'rgb(0,225,0)'; surf.fillRect(0, 0, N, N);
  lit.fillStyle = '#000'; lit.fillRect(0, 0, N, N);
  hgt.fillStyle = '#b0b0b0'; hgt.fillRect(0, 0, N, N);
  if (style !== 1) { overlay(col, photo.plaster, 0.3); overlay(col, photo.concrete, 0.25); overlay(hgt, photo.plaster, 0.16); }
  const sink = (x, y, w, h, v) => { hgt.fillStyle = v; hgt.fillRect(x, y, w, h); };
  const glass = (x, y, w, h, on) => {
    const k = r(0.7, 1.15), g = col.createLinearGradient(x, y, x + w * 0.3, y + h);
    g.addColorStop(0, `rgb(${50 * k},${64 * k},${76 * k})`); g.addColorStop(1, `rgb(${16 * k},${22 * k},${29 * k})`);
    col.fillStyle = g; col.fillRect(x, y, w, h);
    surf.fillStyle = `rgb(0,${Math.round(r(12, 42))},${style === 1 ? 205 : 120})`; surf.fillRect(x, y, w, h);
    sink(x, y, w, h, '#484848');
    if (on) {
      const warm = lit.createLinearGradient(x, y, x, y + h);
      warm.addColorStop(0, '#ffcf8a'); warm.addColorStop(1, '#7a481c');
      lit.fillStyle = warm; lit.globalAlpha = r(0.4, 1); lit.fillRect(x, y, w, h); lit.globalAlpha = 1;
      if (style !== 1 && r() < 0.6) { lit.fillStyle = 'rgba(0,0,0,.55)'; lit.fillRect(x + w * r(0.1, 0.6), y + h * 0.35, w * 0.16, h * 0.65); }   // someone at home
    } else if (r() < 0.55 && style !== 1) {      // curtain with folds
      const cw = w * r(0.25, 0.5), tone = [[226, 218, 204], [150, 96, 78], [120, 140, 150]][Math.floor(r(0, 3))];
      for (let i = 0; i < 9; i++) { const s = 0.72 + 0.28 * Math.sin(i * 2.1); col.fillStyle = `rgba(${tone.map((v) => v * s).join(',')},.62)`; col.fillRect(x + (cw / 9) * i, y, cw / 9 + 1, h); }
    }
    col.fillStyle = 'rgba(0,0,0,.42)'; col.fillRect(x, y, w, 9); col.fillStyle = 'rgba(0,0,0,.24)'; col.fillRect(x, y, 6, h);   // shade of the reveal
  };
  const frame = (x, y, w, h, c, t = 5) => { for (const [g, s] of [[col, c], [hgt, '#8c8c8c'], [surf, 'rgb(0,120,0)']]) { g.strokeStyle = s; g.lineWidth = t; g.strokeRect(x, y, w, h); } };
  for (let f = 0; f < 4; f++) for (let b = 0; b < 4; b++) {
    const x = b * cell, y = f * cell, on = r() < (style === 1 ? 0.16 : 0.22);
    if (style === 1) {
      for (let k = 0; k < 2; k++) glass(x + k * cell / 2 + 5, y + 46, cell / 2 - 10, cell - 52, on && k === 0);
      const g = col.createLinearGradient(0, y, 0, y + 40); g.addColorStop(0, '#6d767e'); g.addColorStop(1, '#4b535a');
      col.fillStyle = g; col.fillRect(x, y, cell, 40); sink(x, y, cell, 40, '#d8d8d8');
      col.fillStyle = 'rgba(0,0,0,.4)'; col.fillRect(x, y + 40, cell, 8);
    } else if (style === 0) {
      col.fillStyle = 'rgba(20,18,16,.42)'; col.fillRect(x + 26, y + 34, cell - 52, cell - 44); sink(x + 26, y + 34, cell - 52, cell - 44, '#808080');
      glass(x + 42, y + 56, cell * 0.36, cell - 70, on); glass(x + 52 + cell * 0.36, y + 56, cell * 0.28, cell - 70, false);
      frame(x + 42, y + 56, cell * 0.36, cell - 70, '#efe9dd'); frame(x + 52 + cell * 0.36, y + 56, cell * 0.28, cell - 70, '#efe9dd');
      streaks(col, r, 7, x + 4, x + cell - 8, y + 2, 120);
    } else {
      glass(x + 66, y + 66, cell - 132, cell * 0.46, on); frame(x + 66, y + 66, cell - 132, cell * 0.46, '#e6dcc9', 7);
      for (const [g, c] of [[col, '#e6dcc9'], [hgt, '#8c8c8c']]) { g.fillStyle = c; g.fillRect(x + cell / 2 - 3, y + 66, 6, cell * 0.46); }
      col.fillStyle = '#ddd0ba'; col.fillRect(x + 50, y + 44, cell - 100, 16); sink(x + 50, y + 44, cell - 100, 16, '#ffffff');
      col.fillStyle = 'rgba(0,0,0,.36)'; col.fillRect(x + 56, y + 60, cell - 112, 13);
      col.fillStyle = '#cdbfa8'; col.fillRect(x + 56, y + 66 + cell * 0.46, cell - 112, 8); sink(x + 56, y + 66 + cell * 0.46, cell - 112, 8, '#e8e8e8');
      if (r() < 0.45) {
        col.fillStyle = '#c3c5c2'; col.fillRect(x + 84, y + 200, 74, 42); sink(x + 84, y + 200, 74, 42, '#f4f4f4');
        col.fillStyle = '#3f4443'; col.beginPath(); col.arc(x + 112, y + 221, 16, 0, 7); col.fill();
        col.strokeStyle = '#8d9290'; col.lineWidth = 2; for (let i = 4; i < 16; i += 4) { col.beginPath(); col.arc(x + 112, y + 221, i, 0, 7); col.stroke(); }
        streaks(col, r, 5, x + 86, x + 154, y + 242, 70, '90,52,24', 0.5);
      }
      streaks(col, r, 9, x + 60, x + cell - 66, y + 192, 60); streaks(col, r, 4, x, x + cell, y, 190, '52,44,34', 0.22);
    }
  }
  return { map: texture(col.canvas), surface: texture(surf.canvas, { srgb: false }), lights: texture(lit.canvas), normal: depth(hgt.canvas, style === 1 ? 1.6 : 2.6) };
}

/* Six lit shop windows side by side: shelves, people, a door and a name board. */
export const SHOPS = 6;
export function shopFronts() {
  const W = 2048, H = 400, w = W / SHOPS, r = seeded(63), names = ['BAKERY', 'TEA HOUSE', 'BOOKS', 'PHARMACY', 'PHONES', 'JUICE BAR'];
  const boards = ['#7a2f24', '#2c5b45', '#274a72', '#e9e6dc', '#1d2024', '#c9742b'];
  const draw = (lit) => paint(W, H, (g) => {
    for (let i = 0; i < SHOPS; i++) {
      const x = i * w, warm = i === 3 || i === 4 ? [214, 228, 236] : [255, 208, 146];
      g.fillStyle = lit ? '#000' : '#2a2622'; g.fillRect(x, 0, w, H);
      const v = g.createLinearGradient(0, 84, 0, H); v.addColorStop(0, `rgb(${warm.map((c) => c * 0.95)})`); v.addColorStop(0.55, `rgb(${warm.map((c) => c * 0.55)})`); v.addColorStop(1, `rgb(${warm.map((c) => c * 0.22)})`);
      g.fillStyle = v; g.fillRect(x + 12, 84, w - 24, H - 96);
      for (let s = 0; s < 4; s++) {                       // shelves of goods
        const y = 168 + s * 52; g.fillStyle = 'rgba(40,26,16,.85)'; g.fillRect(x + 20, y, w * 0.56, 5);
        for (let p = x + 22; p < x + w * 0.56; ) { const q = r(7, 19), t = r(14, 38); g.fillStyle = `hsla(${r(0, 360)},${r(20, 62)}%,${r(22, 62)}%,.9)`; g.fillRect(p, y - t, q - 2, t); p += q; }
      }
      for (let k = 0; k < 2; k++) { const px = x + r(0.2, 0.9) * w; g.fillStyle = 'rgba(14,11,9,.82)'; g.beginPath(); g.arc(px, 226, 13, 0, 7); g.fill(); g.beginPath(); g.roundRect(px - 21, 241, 42, 150, 14); g.fill(); }
      g.fillStyle = lit ? '#000' : '#1b1917'; for (const a of [0.02, 0.64, 0.965]) g.fillRect(x + w * a, 84, 8, H); g.fillRect(x, 130, w, 6); g.fillRect(x, H - 16, w, 16);
      g.fillStyle = lit ? '#1a1a1a' : boards[i]; g.fillRect(x + 8, 8, w - 16, 70);
      g.fillStyle = boards[i] === '#e9e6dc' ? (lit ? '#2f8a5a' : '#1c6b41') : (lit ? '#ffe2b0' : '#f7ead0'); g.font = '800 42px system-ui, sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText(names[i], x + w / 2, 45, w - 50);
    }
  });
  return { map: texture(draw(false)), lights: texture(draw(true)) };
}

// ---------- plants ----------
export const frond = () => texture(paint(256, 512, (g, w, h) => {
  const r = seeded(31);
  for (let i = 0; i < 86; i++) {
    const t = i / 86, y = h * (0.97 - t * 0.93), reach = w * 0.49 * Math.sin(Math.PI * (0.16 + t * 0.80)) ** 0.7;
    for (const k of [-1, 1]) {
      const old = r() < 0.1, s = r(0.65, 1.25), c = old ? [134, 112, 52] : [58, 96, 34];
      const end = [w / 2 + k * reach * r(0.86, 1), y - h * r(0.045, 0.10)], v = g.createLinearGradient(w / 2, y, ...end);
      v.addColorStop(0, `rgb(${c.map((q) => q * s * 0.72).join(',')})`); v.addColorStop(1, `rgb(${c.map((q) => q * s * 1.25).join(',')})`);
      g.strokeStyle = v; g.lineWidth = r(3.6, 5.8) * (1 - t * 0.45);
      g.beginPath(); g.moveTo(w / 2, y); g.quadraticCurveTo(w / 2 + k * reach * 0.6, y - h * 0.035, ...end); g.stroke();
    }
  }
  g.strokeStyle = '#a89a58'; g.lineWidth = 7; g.beginPath(); g.moveTo(w / 2, h); g.lineTo(w / 2, h * 0.03); g.stroke();
}), { repeat: false });

export const grassBlades = () => texture(paint(512, 256, (g, w, h) => {
  const r = seeded(12);
  for (let i = 0; i < 190; i++) {
    const x = r(0.06, 0.94) * w, tall = h * r(0.35, 0.96) * (1 - Math.abs(x / w - 0.5) * 0.9), lean = r(-46, 46), s = r(0.6, 1.25);
    const c = r() < 0.28 ? [168, 146, 84] : [88, 112, 42], v = g.createLinearGradient(0, h, 0, h - tall);
    v.addColorStop(0, `rgb(${c.map((q) => q * s * 0.5).join(',')})`); v.addColorStop(1, `rgb(${c.map((q) => q * s * 1.2).join(',')})`);
    g.fillStyle = v; g.beginPath(); g.moveTo(x - 3.4, h); g.quadraticCurveTo(x + lean * 0.3, h - tall * 0.6, x + lean, h - tall); g.quadraticCurveTo(x + lean * 0.3 + 4, h - tall * 0.55, x + 3.4, h); g.fill();
  }
}), { repeat: false });

/* A leafy branch with a few hibiscus flowers. */
export const leaves = () => texture(paint(512, 512, (g, w, h) => {
  const r = seeded(44), leaf = (x, y, size, a, c) => {
    g.save(); g.translate(x, y); g.rotate(a);
    const v = g.createLinearGradient(-size * 0.3, 0, size * 0.3, 0);
    v.addColorStop(0, `rgb(${c.map((q) => q * 0.72).join(',')})`); v.addColorStop(0.49, `rgb(${c.join(',')})`); v.addColorStop(0.52, `rgb(${c.map((q) => q * 1.3).join(',')})`); v.addColorStop(1, `rgb(${c.map((q) => q * 0.9).join(',')})`);
    g.fillStyle = v; g.beginPath(); g.moveTo(0, size); g.quadraticCurveTo(size * 0.52, 0, 0, -size); g.quadraticCurveTo(-size * 0.52, 0, 0, size); g.fill(); g.restore();
  };
  for (let i = 0; i < 250; i++) { const a = r(0, 6.28), d = Math.sqrt(r()) * w * 0.43, s = 0.45 + 0.75 * (i / 250); leaf(w / 2 + Math.cos(a) * d, h / 2 + Math.sin(a) * d, r(20, 36), a + Math.PI / 2 + r(-0.7, 0.7), [70 * s, 108 * s, 40 * s]); }
  for (let i = 0; i < 9; i++) { const a = r(0, 6.28), d = r(0.1, 0.36) * w, x = w / 2 + Math.cos(a) * d, y = h / 2 + Math.sin(a) * d; for (let k = 0; k < 5; k++) { g.fillStyle = k % 2 ? '#d8324a' : '#e8506a'; g.beginPath(); g.ellipse(x + Math.cos(k * 1.257) * 9, y + Math.sin(k * 1.257) * 9, 11, 8, k * 1.257, 0, 7); g.fill(); } g.fillStyle = '#f6d873'; g.beginPath(); g.arc(x, y, 4, 0, 7); g.fill(); }
}), { repeat: false });

// ---------- metal and paint ----------
/* Rail tops: polished by wheels, with fine lines along the rail. */
export const polished = () => texture(paint(64, 512, (g, w, h) => {
  const r = seeded(3);
  g.fillStyle = 'rgb(0,58,255)'; g.fillRect(0, 0, w, h);
  for (let i = 0; i < 260; i++) { const v = Math.round(r(28, 130)); g.fillStyle = `rgba(0,${v},255,.5)`; g.fillRect(r(0, w), r(0, h), r(1, 3), r(30, 300)); }
}), { srgb: false });

/* Handled plastic for the robot: a fine seam round each panel, scuffs, and smudges you only see in the shine. */
export function wornShell() {
  const S = 512, r = seeded(8);
  const height = paint(S, S, (g) => {
    g.fillStyle = '#b4b4b4'; g.fillRect(0, 0, S, S);
    g.strokeStyle = '#3c3c3c'; g.lineWidth = 5; g.beginPath(); g.roundRect(46, 46, S - 92, S - 92, 34); g.stroke();
    for (let i = 0; i < 2600; i++) { g.fillStyle = `rgba(${r() < 0.5 ? '255,255,255' : '0,0,0'},.05)`; g.fillRect(r(0, S), r(0, S), 2, 2); }
  });
  const color = paint(S, S, (g) => {
    g.fillStyle = '#fff'; g.fillRect(0, 0, S, S);
    g.strokeStyle = 'rgba(70,74,80,.55)'; g.lineWidth = 4; g.beginPath(); g.roundRect(46, 46, S - 92, S - 92, 34); g.stroke();
    for (let i = 0; i < 44; i++) { const x = r(0, S), y = r(0, S); g.strokeStyle = `rgba(96,92,88,${r(0.06, 0.26)})`; g.lineWidth = r(0.6, 1.8); g.beginPath(); g.moveTo(x, y); g.lineTo(x + r(-60, 60), y + r(-26, 26)); g.stroke(); }
    const dirt = g.createLinearGradient(0, S * 0.7, 0, S); dirt.addColorStop(0, 'rgba(120,100,78,0)'); dirt.addColorStop(1, 'rgba(120,100,78,.20)'); g.fillStyle = dirt; g.fillRect(0, 0, S, S);
  });
  const rough = paint(S, S, (g) => {
    g.fillStyle = 'rgb(0,150,0)'; g.fillRect(0, 0, S, S);
    for (let i = 0; i < 60; i++) { const x = r(0, S), y = r(0, S), q = r(20, 90), v = g.createRadialGradient(x, y, 0, x, y, q), k = r() < 0.5 ? 220 : 95; v.addColorStop(0, `rgba(0,${k},0,.45)`); v.addColorStop(1, `rgba(0,${k},0,0)`); g.fillStyle = v; g.fillRect(x - q, y - q, q * 2, q * 2); }
    for (let i = 0; i < 70; i++) { const x = r(0, S), y = r(0, S); g.strokeStyle = 'rgba(0,245,0,.5)'; g.lineWidth = 1; g.beginPath(); g.moveTo(x, y); g.lineTo(x + r(-80, 80), y + r(-40, 40)); g.stroke(); }
  });
  return { map: texture(color), roughnessMap: texture(rough, { srgb: false }), normalMap: depth(height, 1.1) };
}
/* Cast metal: a fine grain that breaks up reflections. */
export function castMetal() {
  const r = seeded(21);
  return depth(paint(256, 256, (g, w) => { g.fillStyle = '#808080'; g.fillRect(0, 0, w, w); for (let i = 0; i < 9000; i++) { g.fillStyle = `rgba(${r() < 0.5 ? '255,255,255' : '0,0,0'},.16)`; g.fillRect(r(0, w), r(0, w), r(1, 3), r(1, 3)); } }), 1.3);
}
