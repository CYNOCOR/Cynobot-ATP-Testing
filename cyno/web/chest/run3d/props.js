/* Things on the track: trains, barriers, low beams, batteries, and sparks and dust. */
import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { Batch, seeded } from './geo.js';
import { paint, texture, overlay, streaks, depth, castMetal } from './surfaces.js';
import { BEAM_BOTTOM, BARRIER_TOP } from './sim.js';

const CAR = 2.06, TOP = 3.02, FLOOR = 0.42;
const LIVERIES = [
  { name: 'YAL DEVI', to: 'JAFFNA', body: '#2463b4', band: '#f1f4f6', stripe: '#e8b323' },
  { name: 'UDARATA MENIKE', to: 'BADULLA', body: '#bd2f30', band: '#efe6d2', stripe: '#2b2f33' },
  { name: 'RUHUNU KUMARI', to: 'MATARA', body: '#dfe5ea', band: '#1f6f78', stripe: '#ef7d32' },
];

const round = (g, x, y, w, h, r) => { g.beginPath(); g.roundRect(x, y, w, h, r); g.fill(); };

/* The side of a 10 m length of carriage, with the roof along the top edge. Colour, surface, lights
   and height share the layout: windows sit back, ribs and rivets stand out, dirt runs down. */
const ROOF = 0.115;   // share of the picture used by the roof
function sideMaps(l, photo) {
  const W = 2048, H = 512, windows = [150, 420, 690, 1130, 1400, 1670], doors = [905, 1888], top = H * ROOF, r = seeded(40);
  const plain = (c) => (g) => { g.fillStyle = c; g.fillRect(0, 0, W, H); };
  const color = paint(W, H, (g) => {
    plain(l.body)(g);
    g.fillStyle = l.band; g.fillRect(0, 158, W, 168);
    g.fillStyle = l.stripe; g.fillRect(0, 332, W, 13);
    for (const x of windows) { g.fillStyle = '#15181b'; round(g, x, 170, 216, 132, 18); const v = g.createLinearGradient(x, 179, x + 60, 293); v.addColorStop(0, '#3a4a56'); v.addColorStop(1, '#161f27'); g.fillStyle = v; round(g, x + 9, 179, 198, 114, 12); g.fillStyle = '#9ba3a8'; g.fillRect(x + 9, 212, 198, 4); }
    for (const x of doors) {
      g.fillStyle = l.body; g.fillRect(x, 130, 176, 350);
      g.strokeStyle = 'rgba(0,0,0,.6)'; g.lineWidth = 5; g.strokeRect(x, 130, 88, 350); g.strokeRect(x + 88, 130, 88, 350);
      g.fillStyle = '#1c262e'; round(g, x + 15, 170, 58, 142, 10); round(g, x + 103, 170, 58, 142, 10);
      g.fillStyle = '#c9a53a'; g.fillRect(x + 78, 330, 4, 54); g.fillRect(x + 94, 330, 4, 54);
    }
    g.fillStyle = l.band; g.font = '700 44px system-ui, sans-serif'; g.fillText(l.name, 1150, 402);
    g.font = '600 30px system-ui, sans-serif'; g.fillText('S14 · 927', 230, 398);
    // Weather: photographed grime, streaks from every sill, brake dust low down, soot from the roof.
    for (let x = 0; x < W; x += H) { g.save(); g.globalCompositeOperation = 'multiply'; g.globalAlpha = 0.26; g.drawImage(photo.sleeper, x, 0, H, H); g.globalAlpha = 0.15; g.drawImage(photo.concrete, x, 0, H, H); g.restore(); }
    streaks(g, r, 90, 0, W, top, 110, '34,28,24', 0.34);
    for (const x of windows) streaks(g, r, 9, x + 4, x + 206, 302, 130, '70,48,30', 0.4);
    const dirt = g.createLinearGradient(0, 350, 0, H); dirt.addColorStop(0, 'rgba(92,62,38,0)'); dirt.addColorStop(1, 'rgba(92,62,38,.78)');
    g.fillStyle = dirt; g.fillRect(0, 350, W, H);
    for (let i = 0; i < 26; i++) { const x = r(0, W), y = r(350, 490); g.globalAlpha = r(0.4, 0.9); g.drawImage(photo.rust, r(0, 300), r(0, 300), 60, 60, x, y, r(6, 26), r(4, 14)); } g.globalAlpha = 1;
    g.fillStyle = '#8b9196'; g.fillRect(0, 0, W, top); for (let x = 0; x < W; x += H) { g.save(); g.globalCompositeOperation = 'multiply'; g.globalAlpha = 0.75; g.drawImage(photo.sleeper, x, 0, H, top); g.restore(); }
  });
  const surface = paint(W, H, (g) => {
    plain('rgb(0,96,36)')(g);
    for (let i = 0; i < 260; i++) { g.fillStyle = `rgba(0,${r() < 0.6 ? 190 : 50},30,.22)`; g.fillRect(r(0, W), r(0, H), r(20, 160), r(4, 40)); }
    g.fillStyle = 'rgb(0,16,150)';
    for (const x of windows) round(g, x + 9, 179, 198, 114, 12);
    for (const x of doors) { round(g, x + 15, 170, 58, 142, 10); round(g, x + 103, 170, 58, 142, 10); }
    const dirt = g.createLinearGradient(0, 340, 0, H); dirt.addColorStop(0, 'rgba(0,225,0,0)'); dirt.addColorStop(1, 'rgba(0,225,0,.95)');
    g.fillStyle = dirt; g.fillRect(0, 340, W, H); g.fillStyle = 'rgb(0,200,60)'; g.fillRect(0, 0, W, top);
  });
  const lights = paint(W / 2, H / 2, (g) => {
    g.scale(0.5, 0.5); plain('#000')(g);
    for (const x of windows) { const v = g.createLinearGradient(0, 179, 0, 293); v.addColorStop(0, '#ffdca6'); v.addColorStop(1, '#5e4020'); g.fillStyle = v; round(g, x + 9, 179, 198, 114, 12); g.fillStyle = 'rgba(0,0,0,.6)'; for (let i = 0; i < 3; i++) if (r() < 0.6) { const px = x + 30 + i * 62; g.beginPath(); g.arc(px, 246, 13, 0, 7); g.fill(); g.fillRect(px - 19, 259, 38, 40); } }
  });
  const height = paint(W / 2, H / 2, (g) => {
    g.scale(0.5, 0.5); plain('#a0a0a0')(g);
    for (let y = 356; y < 470; y += 15) { g.fillStyle = '#e2e2e2'; g.fillRect(0, y, W, 6); }     // pressed ribs under the windows
    for (let x = 0; x < W; x += 256) { g.fillStyle = '#4c4c4c'; g.fillRect(x, top, 4, H); g.fillStyle = '#f4f4f4'; for (let y = 76; y < H; y += 20) { g.beginPath(); g.arc(x - 9, y, 3, 0, 7); g.arc(x + 13, y, 3, 0, 7); g.fill(); } }
    for (const x of windows) { g.fillStyle = '#d8d8d8'; round(g, x, 170, 216, 132, 18); g.fillStyle = '#585858'; round(g, x + 9, 179, 198, 114, 12); }
    for (const x of doors) { g.fillStyle = '#6a6a6a'; g.fillRect(x, 130, 176, 350); g.fillStyle = '#8e8e8e'; g.fillRect(x + 6, 136, 78, 340); g.fillRect(x + 92, 136, 78, 340); g.fillStyle = '#505050'; round(g, x + 15, 170, 58, 142, 10); round(g, x + 103, 170, 58, 142, 10); }
    g.fillStyle = '#909090'; g.fillRect(0, 0, W, top); g.fillStyle = '#e0e0e0'; for (let x = 0; x < W; x += 51.2) g.fillRect(x, 0, 12, top);
  });
  return { map: texture(color), surface: texture(surface, { srgb: false }), lights: texture(lights), normal: depth(height, 2.4) };
}

/* The cab: windscreen with wipers, route display, headlights, number. */
function frontMaps(l, photo) {
  const S = 512, lamp = [[92, 372], [420, 372]], r = seeded(17);
  const screen = (g) => round(g, 66, 96, 380, 178, 30);
  const color = paint(S, S, (g) => {
    g.fillStyle = l.body; g.fillRect(0, 0, S, S);
    g.fillStyle = '#e9b62d'; g.beginPath(); g.moveTo(0, 300); g.lineTo(256, 420); g.lineTo(512, 300); g.lineTo(512, 352); g.lineTo(256, 472); g.lineTo(0, 352); g.fill();
    overlay(g, photo.sleeper, 0.3); overlay(g, photo.concrete, 0.15);
    g.fillStyle = '#0c0f12'; round(g, 50, 20, 412, 268, 42);
    const v = g.createLinearGradient(66, 96, 300, 274); v.addColorStop(0, '#34444f'); v.addColorStop(0.5, '#1a242c'); v.addColorStop(1, '#10171d'); g.fillStyle = v; screen(g);
    g.fillStyle = '#2b333a'; g.beginPath(); g.arc(160, 232, 20, Math.PI, 0); g.fill(); g.fillRect(132, 232, 56, 44);      // the driver
    g.fillStyle = '#0c0f12'; g.fillRect(252, 96, 8, 178);
    g.strokeStyle = '#050607'; g.lineWidth = 5; for (const [x, t] of [[150, 214], [360, 300]]) { g.beginPath(); g.moveTo(x, 284); g.lineTo(t, 158); g.stroke(); }
    for (const [x, y] of lamp) { g.fillStyle = '#14171a'; round(g, x - 46, y - 30, 92, 60, 24); }
    g.fillStyle = '#f2f0e8'; g.font = '700 30px system-ui, sans-serif'; g.textAlign = 'center'; g.fillText('927', 256, 346);
    for (let y = 436; y < 500; y += 12) { g.fillStyle = 'rgba(0,0,0,.5)'; g.fillRect(196, y, 120, 6); }
    streaks(g, r, 34, 20, 492, 290, 170, '58,40,26', 0.42);
    const dirt = g.createLinearGradient(0, 380, 0, S); dirt.addColorStop(0, 'rgba(92,62,38,0)'); dirt.addColorStop(1, 'rgba(92,62,38,.7)'); g.fillStyle = dirt; g.fillRect(0, 380, S, S);
    for (let i = 0; i < 90; i++) { g.fillStyle = `rgba(30,24,18,${r(0.1, 0.4)})`; g.beginPath(); g.arc(r(0, S), r(60, S), r(0.6, 2.2), 0, 7); g.fill(); }   // insects and grit
  });
  const surface = paint(S, S, (g) => { g.fillStyle = 'rgb(0,104,34)'; g.fillRect(0, 0, S, S); for (let i = 0; i < 90; i++) { g.fillStyle = `rgba(0,${r() < 0.6 ? 200 : 50},30,.25)`; g.fillRect(r(0, S), r(0, S), r(20, 90), r(4, 30)); } g.fillStyle = 'rgb(0,18,150)'; screen(g); });
  const lights = paint(S, S, (g) => {
    g.fillStyle = '#000'; g.fillRect(0, 0, S, S);
    g.fillStyle = '#ff9a2e'; g.font = '700 40px ui-monospace, monospace'; g.textAlign = 'center'; g.fillText(l.to, 256, 74);
    g.globalCompositeOperation = 'destination-out'; for (let y = 36; y < 84; y += 4) { g.fillStyle = 'rgba(0,0,0,.6)'; g.fillRect(50, y, 412, 1); } g.globalCompositeOperation = 'source-over';
    for (const [x, y] of lamp) for (const k of [-18, 20]) {
      const v = g.createRadialGradient(x + k, y, 2, x + k, y, 19); v.addColorStop(0, '#fff'); v.addColorStop(0.55, '#fff4d6'); v.addColorStop(1, '#3a2c12');
      g.fillStyle = v; g.beginPath(); g.arc(x + k, y, 18, 0, 7); g.fill();
    }
  });
  const height = paint(S, S, (g) => {
    g.fillStyle = '#a0a0a0'; g.fillRect(0, 0, S, S); g.fillStyle = '#d0d0d0'; round(g, 50, 20, 412, 268, 42); g.fillStyle = '#606060'; screen(g);
    for (const [x, y] of lamp) { g.fillStyle = '#e0e0e0'; round(g, x - 50, y - 34, 100, 68, 26); g.fillStyle = '#606060'; round(g, x - 42, y - 26, 84, 52, 20); }
    for (let y = 436; y < 500; y += 12) { g.fillStyle = '#505050'; g.fillRect(196, y, 120, 6); }
    g.fillStyle = '#f0f0f0'; for (let x = 20; x < S; x += 24) { g.beginPath(); g.arc(x, 302, 3, 0, 7); g.arc(x, 502, 3, 0, 7); g.fill(); }
  });
  return { map: texture(color), surface: texture(surface, { srgb: false }), lights: texture(lights), normal: depth(height, 2, false) };
}

/* Painted warning boards: chipped, dusty, rust showing at the scratches. */
const stripes = (a, b, photo) => texture(paint(1024, 128, (g, w, h) => {
  const r = seeded(91);
  g.fillStyle = a; g.fillRect(0, 0, w, h); g.fillStyle = b;
  for (let x = -h; x < w + h; x += 128) { g.beginPath(); g.moveTo(x, h); g.lineTo(x + h, 0); g.lineTo(x + h + 64, 0); g.lineTo(x + 64, h); g.fill(); }
  for (let x = 0; x < w; x += 256) { g.save(); g.globalCompositeOperation = 'multiply'; g.globalAlpha = 0.28; g.drawImage(photo.sleeper, x, 0, 256, 256); g.restore(); }
  for (let i = 0; i < 70; i++) { const q = r(3, 22); g.globalAlpha = r(0.5, 1); g.drawImage(photo.rust, r(0, 400), r(0, 400), 50, 50, r() < 0.6 ? r(0, w) : r(0, 1) < 0.5 ? r(0, 30) : w - r(0, 30), r() < 0.5 ? r(0, 14) : h - r(0, 20), q * 1.6, q * 0.6); }
  g.globalAlpha = 1; streaks(g, r, 40, 0, w, 0, 120, '70,44,24', 0.2);
}));

/* A graduation cap, used as a find and on Cynobot's head. */
export function gradCap(b, y = 0) {
  b.at(new THREE.CylinderGeometry(0.17, 0.185, 0.13, 24), 0, y, 0, '#14171c');
  b.at(new RoundedBoxGeometry(0.52, 0.022, 0.52, 2, 0.01), 0, y + 0.075, 0, '#1a1e25');
  b.at(new THREE.SphereGeometry(0.022, 10, 8), 0, y + 0.093, 0, '#e9b62d');
  b.at(new THREE.BoxGeometry(0.27, 0.008, 0.012), 0.13, y + 0.091, 0, '#e9b62d'); b.at(new THREE.CylinderGeometry(0.008, 0.008, 0.17, 6), 0.262, y + 0.012, 0, '#e9b62d'); b.at(new THREE.CylinderGeometry(0.017, 0.026, 0.085, 10), 0.262, y - 0.105, 0, '#e9b62d');
}

export function createProps(scene, track, photo, wolf) {
  const grain = track(castMetal());
  // ---------- trains ----------
  const dark = track(new THREE.MeshStandardMaterial({ color: '#fff', vertexColors: true, roughness: 0.7, metalness: 0.5, normalMap: grain }));
  const glow = track(new THREE.MeshBasicMaterial({ vertexColors: true }));
  const looks = LIVERIES.map((l) => {
    const mk = (m, power) => { Object.values(m).forEach(track); return track(new THREE.MeshStandardMaterial({ map: m.map, roughnessMap: m.surface, metalnessMap: m.surface, normalMap: m.normal, roughness: 1, metalness: 1, emissive: '#fff', emissiveMap: m.lights, emissiveIntensity: power, envMapIntensity: 1.15 })); };
    return { side: mk(sideMaps(l, photo), 0.7), front: mk(frontMaps(l, photo), 5) };
  });
  const outline = (w, h, r) => {
    const s = new THREE.Shape(), x = w / 2;
    s.moveTo(-x, 0); s.lineTo(x, 0); s.lineTo(x, h - r); s.quadraticCurveTo(x, h - r * 0.25, x - r * 1.1, h); s.lineTo(-x + r * 1.1, h); s.quadraticCurveTo(-x, h - r * 0.25, -x, h - r); s.lineTo(-x, 0);
    return s;
  };
  const shapes = new Map();
  function trainShapes(len) {
    if (shapes.has(len)) return shapes.get(len);
    const H = TOP - FLOOR, bevel = 0.12, flat = len - bevel * 2;
    const hull = new THREE.ExtrudeGeometry(outline(CAR - bevel * 2, H - bevel * 2, 0.34), { depth: flat, bevelEnabled: true, bevelSize: bevel, bevelThickness: bevel, bevelSegments: 4, curveSegments: 8 });
    hull.translate(0, FLOOR + bevel, -flat / 2);
    const p = hull.getAttribute('position'), nor = hull.getAttribute('normal'), uv = hull.getAttribute('uv');
    for (let i = 0; i < p.count; i++) {
      const roof = nor.getY(i) > 0.75, end = Math.abs(nor.getZ(i)) > 0.7;
      uv.setXY(i, end ? 0.004 : p.getZ(i) / (nor.getX(i) > 0 ? -10 : 10),   // so lettering reads the right way on both sides
        roof ? 1 - ROOF * (0.08 + 0.84 * (p.getX(i) / CAR + 0.5)) : Math.min(0.985 - ROOF, ((p.getY(i) - FLOOR) / H) * (1 - ROOF)));
    }
    const under = new Batch();
    under.at(new THREE.BoxGeometry(CAR - 0.3, 0.34, len - 0.5), 0, 0.40, 0, '#1b1d20');
    for (const e of [-1, 1]) {
      const z = e * (len / 2 - 2.3);
      under.at(new THREE.BoxGeometry(1.85, 0.20, 2.5), 0, 0.36, z, '#2a2c2f');
      for (const w of [-0.85, 0.85]) under.at(new THREE.CylinderGeometry(0.33, 0.33, 1.56, 20), 0, 0.50, z + w, '#5b5048', 0, 0, Math.PI / 2);
      under.at(new THREE.BoxGeometry(1.7, 0.36, 0.10), 0, 0.33, e * (len / 2 + 0.02), '#25282b');
      for (const k of [-0.62, 0.62]) under.at(new THREE.CylinderGeometry(0.10, 0.10, 0.22, 14), k, 0.58, e * (len / 2 + 0.10), '#3a3d40', Math.PI / 2);
    }
    for (let z = -len / 2 + 3; z < len / 2 - 1.5; z += 4.6) {
      under.at(new RoundedBoxGeometry(1.25, 0.20, 2.2, 2, 0.06), 0, TOP + 0.07, z, '#a9b0b5');
      for (const k of [-0.32, 0.32]) under.at(new THREE.CylinderGeometry(0.24, 0.24, 0.03, 18), 0, TOP + 0.18, z + k * 2, '#34383c');
    }
    const g = { hull: track(hull), under: track(under.build()) };
    shapes.set(len, g);
    return g;
  }
  const frontGeo = (() => {
    const g = new THREE.ShapeGeometry(outline(CAR - 0.27, TOP - FLOOR - 0.27, 0.34), 10), p = g.getAttribute('position'), uv = g.getAttribute('uv');
    for (let i = 0; i < p.count; i++) uv.setXY(i, p.getX(i) / (CAR - 0.27) + 0.5, p.getY(i) / (TOP - FLOOR - 0.27));
    return track(g);
  })();
  function makeTrain(o) {
    const len = Math.round(o.half * 2), g = trainShapes(len), look = looks[o.style], grp = new THREE.Group();
    const hull = new THREE.Mesh(g.hull, look.side), under = new THREE.Mesh(g.under, dark), front = new THREE.Mesh(frontGeo, look.front);
    front.position.set(0, FLOOR + 0.135, len / 2 + 0.006);
    hull.castShadow = under.castShadow = true; hull.receiveShadow = front.receiveShadow = true;
    grp.add(hull, under, front);
    return grp;
  }

  // ---------- barrier and beam ----------
  const redWhite = track(new THREE.MeshStandardMaterial({ map: track(stripes('#f3f1ec', '#c8201f', photo)), roughness: 0.62 }));
  const blackYellow = track(new THREE.MeshStandardMaterial({ map: track(stripes('#f3b81c', '#17181a', photo)), roughness: 0.45 }));
  function solid(parts, mat) { const m = new THREE.Mesh(track(parts.build()), mat); m.castShadow = m.receiveShadow = true; return m; }
  const barrier = new THREE.Group();
  {
    const board = new Batch(), frame = new Batch(), lamp = new Batch();
    for (const y of [BARRIER_TOP - 0.14, 0.36]) board.at(new RoundedBoxGeometry(2.1, 0.22, 0.05, 2, 0.012), 0, y, 0.03);
    for (const x of [-0.82, 0.82]) {
      for (const k of [-1, 1]) frame.at(new THREE.BoxGeometry(0.05, 0.84, 0.05), x, 0.40, k * 0.14, '#8d949a', k * 0.28);
      frame.at(new THREE.BoxGeometry(0.16, 0.05, 0.62), x, 0.025, 0, '#3a3f44');
      frame.at(new THREE.CylinderGeometry(0.035, 0.05, 0.05, 14), x, BARRIER_TOP - 0.01, 0.03, '#23272b');
      lamp.at(new THREE.SphereGeometry(0.055, 14, 10), x, BARRIER_TOP + 0.06, 0.03, new THREE.Color(6, 2.0, 0.2));
    }
    barrier.add(solid(board, redWhite), solid(frame, dark), new THREE.Mesh(track(lamp.build()), glow));
  }
  const beam = new THREE.Group();
  {
    const bar = new Batch(), frame = new Batch(), lamp = new Batch(), y = BEAM_BOTTOM + 0.24;
    bar.at(new RoundedBoxGeometry(2.3, 0.40, 0.16, 2, 0.03), 0, y, 0);
    for (const x of [-1.16, 1.16]) {
      frame.at(new THREE.BoxGeometry(0.10, 2.1, 0.12), x, 1.05, 0, '#474e55');
      frame.at(new THREE.BoxGeometry(0.26, 0.06, 0.55), x, 0.03, 0, '#33383d');
      frame.at(new THREE.BoxGeometry(0.06, 0.9, 0.06), x, 0.42, 0.18, '#474e55', -0.45);
    }
    frame.at(new THREE.BoxGeometry(2.42, 0.10, 0.12), 0, 2.08, 0, '#474e55');
    frame.at(new RoundedBoxGeometry(0.62, 0.34, 0.08, 2, 0.03), 0, 1.84, 0.02, '#14171a');
    const arrow = new THREE.Shape(); arrow.moveTo(-0.15, 0.07); arrow.lineTo(0, -0.08); arrow.lineTo(0.15, 0.07); arrow.lineTo(0.08, 0.07); arrow.lineTo(0, -0.005); arrow.lineTo(-0.08, 0.07);
    for (const k of [0.055, -0.045]) lamp.at(new THREE.ShapeGeometry(arrow), 0, 1.84 + k, 0.068, new THREE.Color(0.5, 4.5, 7));
    beam.add(solid(bar, blackYellow), solid(frame, dark), new THREE.Mesh(track(lamp.build()), glow));
  }

  const make = { train: makeTrain, barrier: () => barrier.clone(), beam: () => beam.clone() };
  const live = new Map();

  // ---------- batteries ----------
  const MAX = 70, tmp = new THREE.Object3D();
  const caps = new Batch();
  for (const k of [-1, 1]) { caps.at(new THREE.CylinderGeometry(0.15, 0.15, 0.07, 18), 0, k * 0.20, 0, '#c9d0d6'); caps.at(new THREE.TorusGeometry(0.15, 0.014, 4, 18), 0, k * 0.168, 0, '#6f777e', Math.PI / 2); }
  caps.at(new THREE.CylinderGeometry(0.06, 0.06, 0.06, 16), 0, 0.26, 0, '#c9d0d6');
  const batteryParts = [
    [caps.build(), new THREE.MeshStandardMaterial({ vertexColors: true, metalness: 1, roughness: 0.24 })],
    [new THREE.CylinderGeometry(0.092, 0.092, 0.33, 20), new THREE.MeshBasicMaterial({ color: new THREE.Color(0.25, 3.4, 0.85) })],
    [new THREE.CylinderGeometry(0.138, 0.138, 0.33, 24, 1, true), new THREE.MeshPhysicalMaterial({ color: '#b8ffd0', transparent: true, opacity: 0.26, roughness: 0.04, clearcoat: 1, depthWrite: false })],
  ].map(([g, m], i) => {
    const mesh = new THREE.InstancedMesh(track(g), track(m), MAX);
    mesh.frustumCulled = false; mesh.castShadow = i === 0; mesh.count = 0; scene.add(mesh);
    return mesh;
  });

  // ---------- the rare finds ----------
  const finds = {};
  {
    const shine = new THREE.MeshPhysicalMaterial({ vertexColors: true, roughness: 0.4, clearcoat: 0.8, clearcoatRoughness: 0.15 }), silver = new THREE.MeshStandardMaterial({ vertexColors: true, metalness: 1, roughness: 0.22 });
    track(shine); track(silver);
    const cap = new Batch(); gradCap(cap); finds.gradcap = solid(cap, shine); finds.gradcap.scale.setScalar(1.25);
    const nut = new Batch(), shell = new THREE.SphereGeometry(0.27, 24, 18); shell.scale(1, 1.14, 1);
    nut.at(shell, 0, 0, 0, '#f08a17'); nut.at(new THREE.CylinderGeometry(0.115, 0.14, 0.05, 18), 0, 0.29, 0, '#f6ecd2'); nut.at(new THREE.CylinderGeometry(0.085, 0.085, 0.012, 18), 0, 0.318, 0, '#cfe0d2');
    nut.at(new THREE.CylinderGeometry(0.014, 0.014, 0.36, 8), 0.05, 0.44, 0, '#e23b3b', 0, 0, -0.28); nut.at(new THREE.ConeGeometry(0.1, 0.08, 6), 0, -0.31, 0, '#6a8a3a', Math.PI);
    finds.thambili = solid(nut, shine);
    const medal = new Batch(); medal.at(new THREE.CylinderGeometry(0.30, 0.30, 0.045, 40), 0, 0, 0, '#dfe5ea', Math.PI / 2); medal.at(new THREE.TorusGeometry(0.30, 0.028, 10, 44), 0, 0, 0, '#8fc4ff');
    finds.wolf = solid(medal, silver);
    const face = track(new THREE.MeshBasicMaterial({ color: '#0d1620', alphaMap: wolf, transparent: true, depthWrite: false }));
    for (const k of [0, Math.PI]) { const m = new THREE.Mesh(track(new THREE.PlaneGeometry(0.34, 0.41)), face); m.rotation.y = k; m.position.z = k ? -0.026 : 0.026; finds.wolf.add(m); }
  }
  // a soft halo, so a rare find is seen from far off
  const halo = track(new THREE.ShaderMaterial({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, uniforms: { uC: { value: new THREE.Color() } },
    vertexShader: 'varying vec2 v; void main(){ v = uv; vec4 p = modelViewMatrix * vec4(0.0, 0.0, 0.0, 1.0); p.xy += position.xy; gl_Position = projectionMatrix * p; }',
    fragmentShader: 'uniform vec3 uC; varying vec2 v; void main(){ float d = length(v - 0.5) * 2.0; gl_FragColor = vec4(uC * pow(max(0.0, 1.0 - d), 2.2), 1.0); }' }));
  const haloMesh = new THREE.Mesh(track(new THREE.PlaneGeometry(2.3, 2.3)), halo); haloMesh.visible = false; scene.add(haloMesh);
  const TINT = { gradcap: [0.5, 0.9, 2.2], thambili: [2.2, 1.0, 0.2], wolf: [1.1, 1.6, 2.2] };
  for (const f of Object.values(finds)) { f.visible = false; scene.add(f); }

  // ---------- sparks (they add light) and dust (it covers) in one draw ----------
  const P = 260, grains = Array.from({ length: P }, () => ({ life: 0 }));
  const attr = { position: new Float32Array(P * 3), aColor: new Float32Array(P * 4), aSize: new Float32Array(P) };
  const pg = track(new THREE.BufferGeometry());
  for (const [k, a] of Object.entries(attr)) pg.setAttribute(k, new THREE.BufferAttribute(a, a.length / P).setUsage(THREE.DynamicDrawUsage));
  const points = new THREE.Points(pg, track(new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneMinusSrcAlphaFactor, uniforms: { uScale: { value: 1 } },
    vertexShader: 'attribute vec4 aColor; attribute float aSize; uniform float uScale; varying vec4 vC; void main(){ vC = aColor; vec4 p = modelViewMatrix * vec4(position,1.0); gl_PointSize = aSize * uScale / max(0.1, -p.z); gl_Position = projectionMatrix * p; }',
    fragmentShader: `varying vec4 vC; void main(){ float d = length(gl_PointCoord - 0.5) * 2.0; float f = smoothstep(1.0, 0.0, d); gl_FragColor = vec4(vC.rgb * f, vC.a * f);
      #include <tonemapping_fragment>
      #include <colorspace_fragment>
    }`,
  })));
  points.frustumCulled = false; scene.add(points);
  let next = 0;
  const color = new THREE.Color();
  function puff(kind, x, y, z, n, hex, spread = 3, up = 3) {
    for (let i = 0; i < n; i++) {
      const g = grains[next]; next = (next + 1) % P;
      const dust = kind === 'dust';
      color.set(hex).multiplyScalar(dust ? 1 : 5);
      Object.assign(g, { x: x + (Math.random() - 0.5) * 0.3, y: y + Math.random() * 0.1, z: z + (Math.random() - 0.5) * 0.3,
        vx: (Math.random() - 0.5) * spread, vy: Math.random() * up, vz: (Math.random() - 0.3) * spread,
        life: 1, rate: 1 / (dust ? 0.35 + Math.random() * 0.35 : 0.25 + Math.random() * 0.4), size: dust ? 0.3 + Math.random() * 0.35 : 0.06 + Math.random() * 0.08, dust, r: color.r, g: color.g, b: color.b });
    }
  }

  return {
    puff,
    /* One of everything, out of sight, so the graphics card prepares it before the run starts. */
    samples() {
      const g = new THREE.Group();
      for (const style of [0, 1, 2]) g.add(makeTrain({ half: [8, 11, 8][style], style }));
      g.add(barrier.clone(), beam.clone(), ...Object.values(finds).map((f) => { const c = f.clone(); c.visible = true; return c; }));
      return g;
    },
    setPixelScale(v) { points.material.uniforms.uScale.value = v; },
    update(dt, s, dz) {
      const seen = new Set();
      for (const o of s.obstacles) {
        let mesh = live.get(o.id);
        if (!mesh) { mesh = make[o.kind](o); mesh.position.x = o.x; scene.add(mesh); live.set(o.id, mesh); }
        mesh.position.z = o.z;
        if (o.extra) mesh.position.y = Math.sin(o.z * 1.3) * 0.006;
        seen.add(o.id);
      }
      for (const [id, mesh] of live) if (!seen.has(id)) { scene.remove(mesh); live.delete(id); }

      const rare = s.pickups.find((p) => p.kind);
      for (const [k, f] of Object.entries(finds)) {
        f.visible = Boolean(rare) && rare.kind === k;
        if (f.visible) { f.position.set(rare.x, rare.y + Math.sin(rare.t * 2.6) * 0.09, rare.z); f.rotation.set(k === 'gradcap' ? 0.75 : 0.12, rare.t * 1.9, 0, 'XYZ'); }
      }
      haloMesh.visible = Boolean(rare);
      if (rare) { haloMesh.position.set(rare.x, rare.y, rare.z - 0.35); halo.uniforms.uC.value.setRGB(...TINT[rare.kind]).multiplyScalar(0.55 + Math.sin(rare.t * 4) * 0.12); }

      const cells = s.pickups.filter((p) => !p.kind), n = Math.min(MAX, cells.length);
      for (let i = 0; i < n; i++) {
        const p = cells[i];
        tmp.position.set(p.x, p.y + (p.pull ? 0 : Math.sin(p.t * 3.2) * 0.06), p.z);
        tmp.rotation.set(0.22, p.t * 2.2, 0.16); tmp.scale.setScalar(p.pull ? 0.8 : 1.12); tmp.updateMatrix();
        for (const b of batteryParts) b.setMatrixAt(i, tmp.matrix);
      }
      for (const b of batteryParts) { b.count = n; b.instanceMatrix.needsUpdate = true; }

      grains.forEach((g, i) => {
        if (g.life > 0) {
          g.life -= g.rate * dt; g.vy -= (g.dust ? 1.5 : 11) * dt;
          g.x += g.vx * dt; g.y = Math.max(0.04, g.y + g.vy * dt); g.z += g.vz * dt + dz * (g.dust ? 0.85 : 0.6);
        }
        const f = Math.max(0, g.life || 0), a = g.dust ? f * 0.22 : f;
        attr.position.set([g.x || 0, g.y || 0, g.z || 0], i * 3);
        attr.aColor.set(f ? [g.r * a, g.g * a, g.b * a, g.dust ? a : 0] : [0, 0, 0, 0], i * 4);
        attr.aSize[i] = f ? g.size * (g.dust ? 1.8 - f : 1) : 0;
      });
      for (const k of Object.keys(attr)) pg.getAttribute(k).needsUpdate = true;
    },
  };
}
