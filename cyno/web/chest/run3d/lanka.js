/* Sights along the line: Sri Lanka by the sea, and IIT and Cynocor in the city.
   These are only to look at. The finds that count are in secrets.js. */
import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { paint, texture, overlay, wind } from './surfaces.js';
import { seeded } from './geo.js';

// ---------- pictures ----------
/* Three travel posters side by side: Sigiriya, the Nine Arch Bridge, and the lighthouse at Galle Fort. */
const posters = (grime) => texture(paint(1080, 540, (g) => {
  const W = 360, H = 540, r = seeded(5);
  const sky = (x, a, b) => { const v = g.createLinearGradient(0, 0, 0, H); v.addColorStop(0, a); v.addColorStop(1, b); g.fillStyle = v; g.fillRect(x, 0, W, H); };
  const trees = (x, y, c, n = 60, s = 22) => { for (let i = 0; i < n; i++) { g.fillStyle = `hsl(${c + r(-10, 10)},${r(34, 52)}%,${r(20, 34)}%)`; g.beginPath(); g.arc(x + r(0, W), y + r(0, 70), r(s * 0.5, s), 0, 7); g.fill(); } };
  g.save(); g.beginPath(); g.rect(0, 0, W, H); g.clip();
  sky(0, '#f4b860', '#fbe6bd'); g.fillStyle = '#fff3cf'; g.beginPath(); g.arc(270, 120, 42, 0, 7); g.fill();
  g.fillStyle = '#a8542f'; g.beginPath(); g.moveTo(74, 372); g.lineTo(88, 232); g.quadraticCurveTo(98, 196, 140, 190); g.lineTo(236, 186); g.quadraticCurveTo(276, 192, 280, 240); g.lineTo(296, 372); g.fill();
  g.fillStyle = 'rgba(92,38,20,.5)'; for (let i = 0; i < 16; i++) g.fillRect(92 + i * 12, r(200, 250), r(2, 6), r(60, 150));
  g.fillStyle = '#5b7a36'; g.beginPath(); g.ellipse(188, 190, 62, 9, 0, 0, 7); g.fill(); trees(0, 350, 110); g.restore();
  g.save(); g.beginPath(); g.rect(W, 0, W, H); g.clip();
  sky(W, '#8fc4d6', '#e8f2dd'); g.fillStyle = '#6fa06a'; g.beginPath(); g.moveTo(W, 250); g.quadraticCurveTo(W + 120, 150, W + 220, 230); g.quadraticCurveTo(W + 300, 180, W * 2, 220); g.lineTo(W * 2, H); g.lineTo(W, H); g.fill();
  trees(W, 250, 120, 50, 26);
  g.fillStyle = '#b98f6a'; g.fillRect(W, 268, W, 150); g.fillStyle = '#4f7d45'; for (let i = 0; i < 9; i++) { const x = W + 5 + i * 39.5; g.beginPath(); g.arc(x + 15, 314, 14.5, Math.PI, 0); g.lineTo(x + 29.5, 418); g.lineTo(x + 0.5, 418); g.fill(); }
  g.fillStyle = '#8a6748'; g.fillRect(W, 262, W, 9); g.fillStyle = '#1f59a5'; for (let i = 0; i < 4; i++) { g.beginPath(); g.roundRect(W + 40 + i * 66, 236, 62, 26, 5); g.fill(); g.fillStyle = '#f4efd9'; for (let k = 0; k < 4; k++) g.fillRect(W + 46 + i * 66 + k * 14, 242, 9, 8); g.fillStyle = '#1f59a5'; }
  trees(W, 400, 130, 40, 20); g.restore();
  g.save(); g.beginPath(); g.rect(W * 2, 0, W, H); g.clip();
  sky(W * 2, '#57b4cf', '#f6e7c4'); g.fillStyle = '#2b8fb0'; g.fillRect(W * 2, 330, W, 110);
  g.fillStyle = '#c8ab7c'; g.beginPath(); g.moveTo(W * 2, 350); g.lineTo(W * 2 + 250, 338); g.lineTo(W * 2 + 300, 440); g.lineTo(W * 2, 440); g.fill(); g.strokeStyle = 'rgba(110,80,44,.6)'; g.lineWidth = 2; for (let y = 362; y < 440; y += 16) { g.beginPath(); g.moveTo(W * 2, y); g.lineTo(W * 2 + 280, y - 6); g.stroke(); }
  g.fillStyle = '#fbfaf4'; g.beginPath(); g.moveTo(W * 2 + 142, 342); g.lineTo(W * 2 + 154, 168); g.lineTo(W * 2 + 194, 168); g.lineTo(W * 2 + 206, 342); g.fill(); g.fillRect(W * 2 + 146, 158, 56, 10); g.fillStyle = '#33424d'; g.fillRect(W * 2 + 158, 130, 32, 28); g.fillStyle = '#b8392e'; g.beginPath(); g.arc(W * 2 + 174, 130, 19, Math.PI, 0); g.fill(); g.restore();
  [['SIGIRIYA', 'Lion Rock'], ['ELLA', 'Nine Arch Bridge'], ['GALLE', 'The old fort']].forEach(([a, b], i) => {
    g.fillStyle = '#fbf3df'; g.fillRect(i * W, 440, W, 100); g.fillStyle = '#22313a'; g.textAlign = 'center'; g.font = '800 52px system-ui, sans-serif'; g.fillText(a, i * W + W / 2, 492); g.font = '600 24px system-ui, sans-serif'; g.fillText(b, i * W + W / 2, 524);
    g.strokeStyle = '#fbf3df'; g.lineWidth = 14; g.strokeRect(i * W + 7, 7, W - 14, H - 14);
  });
  overlay(g, grime, 0.22);
}), { repeat: false });

/* A lit sign with the Cynocor wolf and wordmark (both are the company's own artwork). */
const cynocorSign = (wolf, word) => texture(paint(1024, 160, (g, w, h) => {
  g.fillStyle = '#05080c'; g.fillRect(0, 0, w, h);
  g.strokeStyle = '#2f9bff'; g.lineWidth = 6; g.strokeRect(8, 8, w - 16, h - 16);
  if (wolf) g.drawImage(wolf, 180, 26, 108 * (wolf.width / wolf.height), 108);
  if (word) g.drawImage(word, 330, 30, 100 * (word.width / word.height), 100);
}), { repeat: false });
const iitSign = () => texture(paint(1024, 200, (g, w, h) => {
  g.fillStyle = '#0d2238'; g.fillRect(0, 0, w, h); g.fillStyle = '#fff'; g.textAlign = 'center'; g.textBaseline = 'middle';
  g.font = '800 112px system-ui, sans-serif'; g.fillText('IIT', 170, h / 2 + 4); g.fillRect(304, 36, 5, h - 72);
  g.textAlign = 'left'; g.font = '700 54px system-ui, sans-serif'; g.fillText('Informatics Institute', 344, 76); g.fillText('of Technology', 344, 136);
}), { repeat: false });

// ---------- along the line ----------
/* B: batches by material, loop: the repeating stretch, B.cloth is matte and two-sided. */
export function addSights({ B, loop, track, grime, wolf, word, flag }) {
  const r = seeded(94), flat = (map, o = {}) => track(new THREE.MeshStandardMaterial({ map: track(map), roughness: 0.6, ...o }));
  const plate = (mat, w, h, x, y, z, ry = 0) => { const m = new THREE.Mesh(track(new THREE.PlaneGeometry(w, h)), mat); m.position.set(x, y, z); m.rotation.y = ry; loop.add(m); return m; };
  /* Places parts of a figure that stands at x, y, z and faces 'turn'. */
  const figure = (x, y, z, turn) => {
    const base = new THREE.Matrix4().makeRotationY(turn).setPosition(x, y, z);
    return (k, g, a, b, c, col, rx = 0, rz = 0) => B[k].put(g, new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(rx, 0, rz)).setPosition(a, b, c).premultiply(base), col);
  };
  const lit = (map, power) => track(new THREE.MeshBasicMaterial({ map: track(map), color: new THREE.Color(power, power, power) }));

  // Stilt fishermen, as on the south coast
  for (const [x, z] of [[-13.5, -46], [-15.8, -50], [-13.9, -55.5], [-16.5, -61], [-14.2, -148], [-16.4, -153]]) {
    const at = figure(x, -0.5, z, r(-0.5, 0.5));
    at('cloth', new THREE.CylinderGeometry(0.035, 0.05, 4.4, 7), 0, 0.2, 0, '#4a3524'); at('cloth', new THREE.CylinderGeometry(0.03, 0.03, 0.95, 6), 0, 0.72, 0, '#4a3524', 0, Math.PI / 2);
    at('cloth', new THREE.CapsuleGeometry(0.17, 0.42, 4, 9), 0, 1.25, 0.04, '#6b4630', 0.16); at('cloth', new THREE.SphereGeometry(0.125, 12, 9), 0, 1.74, -0.04, '#5b3a27');
    at('cloth', new THREE.ConeGeometry(0.33, 0.17, 14), 0, 1.88, -0.04, '#c9a566'); at('cloth', new RoundedBoxGeometry(0.40, 0.26, 0.5, 2, 0.1), 0, 0.90, -0.10, ['#b8402f', '#2e6a8c', '#d7a63a', '#3f7d53'][Math.floor(r(0, 4))]);
    for (const k of [-0.11, 0.11]) at('cloth', new THREE.CapsuleGeometry(0.055, 0.5, 3, 7), k, 0.55, -0.32, '#5b3a27', 0.1);
    at('cloth', new THREE.CapsuleGeometry(0.045, 0.5, 3, 7), 0.17, 1.33, -0.24, '#6b4630', -1.25); at('cloth', new THREE.CylinderGeometry(0.008, 0.016, 2.7, 5), 0.17, 1.85, -1.66, '#3a2a1c', -1.15);
  }
  // Oruwa: sailing canoes with an outrigger
  for (const [x, z, s] of [[-38, -96, 1.5], [-62, -190, 2], [-46, -222, 1.6]]) {
    const hull = new THREE.SphereGeometry(1, 18, 10, 0, Math.PI * 2, Math.PI / 2, Math.PI / 2); hull.scale(0.42 * s, 0.7 * s, 3.4 * s);
    B.cloth.at(hull, x, -1.45, z, '#6a4428'); B.cloth.at(new THREE.CapsuleGeometry(0.13 * s, 3.2 * s, 4, 8), x + 2 * s, -1.78, z, '#5a3a22', Math.PI / 2);
    for (const k of [-0.9, 0.9]) B.cloth.at(new THREE.CylinderGeometry(0.05 * s, 0.05 * s, 2.1 * s, 6), x + s, -1.35, z + k * s, '#4a3020', 0, 0, Math.PI / 2);
    B.cloth.at(new THREE.CylinderGeometry(0.05 * s, 0.07 * s, 4.6 * s, 7), x, 0.8 * s, z, '#4a3020');
    const sail = new THREE.Shape([[0, 0], [2.5, 0.5], [0.2, 3.7]].map(([a, b]) => new THREE.Vector2(a * s, b * s))); B.cloth.at(new THREE.ShapeGeometry(sail), x + 0.1, -0.9 + 0.35 * s, z, '#c9743a', 0, 0.35);
  }
  // Kites, as over Galle Face Green
  for (let i = 0; i < 9; i++) {
    const x = r(-21, -7.5), y = r(11, 21), z = -r(6, 234), s = r(0.9, 1.7), c = ['#e2372f', '#f2b92b', '#2a7fd0', '#36a35c', '#e0609b'][i % 5], tilt = r(-0.35, 0.35);
    const k = new THREE.Shape([[0, 1.05], [0.72, 0.2], [0, -1.15], [-0.72, 0.2]].map(([a, b]) => new THREE.Vector2(a * s, b * s)));
    B.cloth.at(new THREE.ShapeGeometry(k), x, y, z, c, 0, 0, tilt);
    const half = new THREE.Shape([[0, 1.05], [0.72, 0.2], [0, -1.15]].map(([a, b]) => new THREE.Vector2(a * s, b * s)));   // two colours and a cane frame
    B.cloth.at(new THREE.ShapeGeometry(half), x, y, z + 0.02, '#fdf6e6', 0, 0, tilt);
    const spar = new THREE.PlaneGeometry(1.44 * s, 0.05 * s); spar.translate(0, 0.2 * s, 0); B.cloth.at(spar, x, y, z + 0.04, '#4a3524', 0, 0, tilt);
    for (let j = 0; j < 7; j++) B.cloth.at(new THREE.PlaneGeometry(0.28 * s, 0.13 * s), x + Math.sin(tilt) * (1.3 + j * 0.42) * s + Math.sin(j * 1.1 + i) * 0.16, y - Math.cos(tilt) * (1.3 + j * 0.42) * s, z, j % 2 ? '#ffffff' : c, 0, 0, j);
  }
  // The national flag at the station
  {
    const x = 5.15, z = -50.4, geo = track(new THREE.PlaneGeometry(2.3, 1.15, 24, 6)); geo.translate(1.15, 0, 0);
    const mat = flat(flag, { side: THREE.DoubleSide, roughness: 0.8 });
    mat.onBeforeCompile = (s) => {
      s.uniforms.uWind = wind;
      s.vertexShader = s.vertexShader.replace('#include <common>', '#include <common>\nuniform float uWind;').replace('#include <begin_vertex>', '#include <begin_vertex>\nfloat k = position.x / 2.3; transformed.z += sin(position.x * 3.2 - uWind * 4.6) * 0.17 * k; transformed.y += sin(position.x * 2.1 - uWind * 3.4) * 0.05 * k;');
    };
    const f = new THREE.Mesh(geo, mat); f.position.set(x, 6.0, z); f.castShadow = true; loop.add(f);
    B.metal.at(new THREE.CylinderGeometry(0.035, 0.055, 6.8, 10), x, 3.3, z, '#e8eaec'); B.metal.at(new THREE.SphereGeometry(0.08, 12, 8), x, 6.74, z, '#d9b24a');
  }
  // Vesak lanterns under the platform roof
  for (let i = 0, z = -57; z > -102; z -= 3.5, i++) {
    const x = 5.35, y = 3.28, c = [[3.4, 0.7, 0.5], [3.4, 2.1, 0.4], [0.5, 2.6, 1.0], [0.6, 1.3, 3.6], [3.0, 0.7, 2.2]][i % 5];
    B.glow.at(new THREE.SphereGeometry(0.21, 8, 4), x, y, z, new THREE.Color(...c)); B.metal.at(new THREE.CylinderGeometry(0.006, 0.006, 0.45, 4), x, y + 0.42, z, '#2a2a2a');
    for (let k = 0; k < 4; k++) B.cloth.at(new THREE.PlaneGeometry(0.05, 0.42), x + Math.cos(k * 1.57) * 0.12, y - 0.36, z + Math.sin(k * 1.57) * 0.12, k % 2 ? '#ffffff' : new THREE.Color(...c).multiplyScalar(0.3), 0, k * 1.57);
  }
  // Thambili stall behind the wall
  for (const z of [-20, -138]) {
    const x = 7.05;
    for (const a of [-0.75, 0.75]) for (const b of [-0.6, 0.6]) B.cloth.at(new THREE.CylinderGeometry(0.04, 0.04, 2.5, 6), x + a, 1.45, z + b, '#5a4028');
    const roof = new THREE.ConeGeometry(1.55, 0.7, 4, 1, true); roof.rotateY(Math.PI / 4); B.cloth.at(roof, x, 3.0, z, '#a58a55');
    B.cloth.at(new RoundedBoxGeometry(1.5, 0.9, 1.0, 2, 0.04), x, 0.68, z, '#7a5836');
    for (let i = 0; i < 26; i++) { const g = new THREE.SphereGeometry(0.135, 8, 5); g.scale(1, 1.2, 1); B.paint.at(g, x + r(-0.6, 0.6), 1.25 + r(0, 0.26), z + r(-0.36, 0.36), i % 7 ? '#ee8a1c' : '#c9a02c'); }
    for (let i = 0; i < 12; i++) { const g = new THREE.SphereGeometry(0.13, 8, 5); g.scale(1, 1.2, 1); B.paint.at(g, x - 0.62 + r(-0.16, 0.16), 2.2 + r(-0.3, 0.3), z + 0.62 + r(-0.12, 0.12), '#ee8a1c'); }
  }
  // Peacocks on the wall
  for (const [z, turn] of [[-15, 0.5], [-122, -0.4], [-207, 0.8]]) {
    const put = figure(5.55, 1.04, z, turn), at = (g, a, b, c, col, rx) => put('paint', g, a, b, c, col, rx);
    const body = new THREE.SphereGeometry(0.15, 14, 10); body.scale(0.85, 0.85, 1.45); at(body, 0, 0.30, 0, '#124f8f');
    at(new THREE.CapsuleGeometry(0.05, 0.26, 4, 9), 0, 0.50, 0.19, '#0f5fae', -0.25); at(new THREE.SphereGeometry(0.066, 12, 9), 0, 0.68, 0.16, '#0f5fae'); at(new THREE.ConeGeometry(0.02, 0.07, 7), 0, 0.68, 0.245, '#d8cfae', Math.PI / 2);
    for (const k of [-0.03, 0, 0.03]) { at(new THREE.CylinderGeometry(0.004, 0.004, 0.09, 4), k, 0.77, 0.15, '#20303a'); at(new THREE.SphereGeometry(0.013, 6, 5), k, 0.82, 0.15, '#1b8f9a'); }
    for (const k of [-0.045, 0.045]) at(new THREE.CylinderGeometry(0.01, 0.01, 0.2, 5), k, 0.09, 0, '#6b5a48');
    const tail = new THREE.SphereGeometry(0.16, 14, 8); tail.scale(1.5, 0.26, 4.6); at(tail, 0, 0.13, -0.84, '#1b6f4a', -0.28);
    for (const k of [-1, 1]) { const wing = new THREE.SphereGeometry(0.13, 12, 8); wing.scale(0.34, 0.66, 1.35); at(wing, k * 0.115, 0.31, -0.05, '#a8916c', -0.15); }
    for (let i = 0; i < 15; i++) { const s = (i % 3 - 1) * 0.115, d = -0.40 - Math.floor(i / 3) * 0.21, h = 0.235 + (d + 0.40) * 0.27; for (const [q, col, up] of [[0.05, '#c9a23a', 0], [0.032, '#1f8f8a', 0.012], [0.018, '#1b2f9c', 0.022]]) { const g = new THREE.SphereGeometry(q, 7, 3, 0, Math.PI * 2, 0, Math.PI / 2); g.scale(1, 0.4, 1.2); at(g, s, h + up, d, col, -0.28); } }
  }
  // Travel posters beside the line
  const art = flat(posters(grime), { roughness: 0.4 }); art.emissive.set('#fff'); art.emissiveMap = art.map; art.emissiveIntensity = 0.38;   // lit from behind, like a station poster case
  for (const [i, z] of [[1, -33], [0, -114], [2, -198]]) {
    const p = plate(art, 1.5, 2.25, 6.15, 2.9, z), uv = p.geometry.getAttribute('uv'); for (let k = 0; k < 4; k++) uv.setX(k, (i + uv.getX(k)) / 3);
    p.castShadow = true; B.metal.at(new RoundedBoxGeometry(1.64, 2.39, 0.07, 2, 0.02), 6.15, 2.9, z - 0.045, '#23292e'); for (const k of [-0.6, 0.6]) B.metal.at(new THREE.CylinderGeometry(0.04, 0.04, 1.8, 8), 6.15 + k, 0.9, z - 0.04, '#23292e');
  }
  // Cynocor on the footbridge
  plate(lit(cynocorSign(wolf, word), 1.9), 6.4, 1.0, 0, 6.15, -166.68); B.metal.at(new RoundedBoxGeometry(6.56, 1.14, 0.12, 2, 0.03), 0, 6.15, -166.76, '#14181c');

  const iit = lit(iitSign(), 1.7);
  return {
    /* IIT's name on the front of a building: across the facade, and on an edge sign you can read from the track. */
    nameBuilding(face, z, top) {
      plate(iit, 9.2, 1.8, face - 0.08, 5.3, z, -Math.PI / 2);
      plate(iit, 7.6, 1.48, face - 3.95, 11.4, z + 6.2); B.metal.at(new RoundedBoxGeometry(7.76, 1.62, 0.14, 2, 0.03), face - 3.95, 11.4, z + 6.12, '#14181c');
    },
  };
}
