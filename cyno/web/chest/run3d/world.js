/* The place: Colombo's coast railway at sunset. Sea on the left, palms and city on the right.

   Scenery is one 240 m stretch, merged by material and drawn again behind itself. Scrolling moves
   the copies, so the cost stays the same however far the robot runs. */
import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { Batch, metreBox, seeded } from './geo.js';
import { LANE_X } from './sim.js';
import { addSights } from './lanka.js';
import { shopFronts, SHOPS, paint, texture, overlay, streaks, facade, frond, grassBlades, leaves, polished, patchy, shuffled, swaying, wind } from './surfaces.js';

export const LOOP = 240;
const SEA_Y = -1.9;
const SUN_SIDE = THREE.MathUtils.degToRad(11);   // how far left of the track the sun sits
const SKY_SUN_ANGLE = 0.6289;                    // where the sun is in sky.hdr

const SKY_GLSL = /* glsl */`
  uniform sampler2D uSky; uniform float uRot;
  vec3 skyAt(vec3 d, float lod) {
    float a = (atan(d.z, d.x) + uRot) / 6.2831853 + 0.5;
    return textureLod(uSky, vec2(fract(a), asin(clamp(d.y, -1.0, 1.0)) / 3.1415927 + 0.5), lod).rgb;
  }
  // The photographed sunset is far brighter than a screen. Ease the highlights down and keep their colour.
  vec3 skyLook(vec3 d, float lod) {
    vec3 c = skyAt(d, lod);
    c = mix(vec3(dot(c, vec3(0.2126, 0.7152, 0.0722))), c, 1.3);
    return max(c, 0.0) * vec3(1.24, 1.01, 0.96) / (1.0 + 0.62 * max(c.r, max(c.g, c.b)));
  }`;

// Water surface: a sum of waves that all fit the tile exactly, so it repeats without a seam.
function waveNormals(size = 256) {
  const r = seeded(77), waves = [];
  for (let i = 0; i < 46; i++) {
    const k = 2 + Math.floor(r() ** 1.5 * 22), a = r(-1.1, 1.1) + (r() < 0.3 ? 1.4 : 0);
    const kx = Math.round(k * Math.sin(a)), ky = Math.round(k * Math.cos(a));
    if (kx || ky) waves.push([kx, ky, r(0, 6.283), 1 / Math.hypot(kx, ky) ** 1.25]);
  }
  const data = new Uint8Array(size * size * 4), T = Math.PI * 2 / size;
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
    let dx = 0, dy = 0;
    for (const [kx, ky, p, amp] of waves) { const c = Math.cos((kx * x + ky * y) * T + p) * amp; dx += kx * c; dy += ky * c; }
    const n = new THREE.Vector3(-dx * 0.11, -dy * 0.11, 1).normalize(), i = (y * size + x) * 4;
    data[i] = (n.x * 0.5 + 0.5) * 255; data[i + 1] = (n.y * 0.5 + 0.5) * 255; data[i + 2] = (n.z * 0.5 + 0.5) * 255; data[i + 3] = 255;
  }
  const t = new THREE.DataTexture(data, size, size);
  t.wrapS = t.wrapT = THREE.RepeatWrapping; t.magFilter = THREE.LinearFilter; t.minFilter = THREE.LinearMipmapLinearFilter;
  t.generateMipmaps = true; t.anisotropy = 8; t.needsUpdate = true;
  return t;
}

const boardTexture = (main, subs, dirt) => texture(paint(1024, 320, (g, w, h) => {
  g.fillStyle = '#f5f1e4'; g.fillRect(0, 0, w, h);
  g.strokeStyle = '#1c2024'; g.lineWidth = 12; g.strokeRect(16, 16, w - 32, h - 32);
  g.fillStyle = '#15191d'; g.textAlign = 'center'; g.textBaseline = 'middle';
  g.font = '800 128px system-ui, sans-serif'; g.fillText(main, w / 2, h * 0.38);
  g.font = '600 52px system-ui, "Sinhala Sangam MN", "Noto Sans Sinhala", "Noto Sans Tamil", sans-serif'; g.fillText(subs, w / 2, h * 0.76);
  overlay(g, dirt, 0.4); streaks(g, seeded(6), 26, 10, w - 10, 12, 220, '96,58,30', 0.35);
}), { repeat: false });

// ---------- shapes ----------
function palmGeometries(r) {
  const trunk = new Batch(), crown = new Batch();
  const H = 7.2, lean = 0.9, at = (t) => new THREE.Vector3(lean * t * t, H * t, 0);
  const curve = new THREE.CatmullRomCurve3([0, 0.25, 0.5, 0.75, 1].map(at));
  const tube = new THREE.TubeGeometry(curve, 14, 1, 9, false);
  const p = tube.getAttribute('position'), uv = tube.getAttribute('uv');
  for (let i = 0; i < p.count; i++) {
    const c = curve.getPointAt(uv.getX(i)), t = uv.getX(i), rad = 0.20 * (1 - t * 0.5) + 0.12 * Math.exp(-t * 16);
    p.setXYZ(i, c.x + (p.getX(i) - c.x) * rad, c.y + (p.getY(i) - c.y) * rad, c.z + (p.getZ(i) - c.z) * rad);
    uv.setXY(i, uv.getY(i), t * 6);
  }
  tube.computeVertexNormals();
  trunk.add(tube);
  const top = at(1);
  for (let i = 0; i < 17; i++) {
    const yaw = i * 2.39996, rise = r(0.15, 1.05) - (i > 11 ? 0.9 : 0), len = r(2.7, 3.5), SEG = 7, pos = [], uvs = [], idx = [], nor = [];
    for (let k = 0; k <= SEG; k++) {
      const t = k / SEG, x = len * (t - 0.10 * t * t), y = rise * x * 0.62 - 0.30 * x * x * (0.62 + 0.14 * rise) * 0.62;
      const w = 0.50 * (0.55 + 0.45 * Math.sin(Math.PI * Math.min(1, t * 1.15)));
      for (const s of [-1, 0, 1]) { pos.push(x, y - Math.abs(s) * w * 0.55, s * w); uvs.push(0.5 + s * 0.5, t); nor.push(0.15, 0.95, s * 0.3); }
      if (k < SEG) { const a = k * 3; for (const o of [0, 1]) idx.push(a + o, a + o + 1, a + o + 3, a + o + 1, a + o + 4, a + o + 3); }
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); g.setAttribute('uv', new THREE.Float32BufferAttribute(uvs, 2));
    g.setAttribute('normal', new THREE.Float32BufferAttribute(nor, 3)); g.setIndex(idx);
    const tint = new THREE.Color().setHSL(0.21 + r(-0.03, 0.02), 0.35, r(0.62, 0.9));
    crown.at(g, top.x, top.y, top.z, tint, 0, yaw, 0);
  }
  for (let i = 0; i < 5; i++) trunk.at(new THREE.SphereGeometry(0.13, 8, 6), top.x + Math.cos(i * 1.3) * 0.2, top.y - 0.16, Math.sin(i * 1.3) * 0.2, '#8a7a3c');
  return [trunk.build(), crown.build()];
}

/* A wall or slab, darker towards the ground where dirt and damp collect. */
function grimeBox(w, h, d, scale = 2.5, foot = 0.5) {
  const g = metreBox(w, h, d, scale, 4), p = g.getAttribute('position'), c = new Float32Array(p.count * 3);
  for (let i = 0; i < p.count; i++) { const t = Math.min(1, ((p.getY(i) + h / 2) / h) * 1.7), v = foot + (1 - foot) * t; c.set([v, v * (0.95 + 0.05 * t), v * (0.88 + 0.12 * t)], i * 3); }
  g.setAttribute('color', new THREE.BufferAttribute(c, 3));
  return g;
}

/* A tuk-tuk, facing +z. Body paint comes from the tint. */
function tuktuk(add, x, y, z, ry, tint) {
  const m = new THREE.Matrix4().makeRotationY(ry).setPosition(x, y, z), t = new THREE.Matrix4(), e = new THREE.Euler();
  const put = (k, g, a, b, c, col, rx = 0, rz = 0) => { t.makeRotationFromEuler(e.set(rx, 0, rz)).setPosition(a, b, c).premultiply(m); add(k, g, t, col); };
  const box = (w, h, d, q) => new RoundedBoxGeometry(w, h, d, 2, q);
  put('paint', box(1.22, 0.52, 1.25, 0.10), 0, 0.62, -0.52, tint); put('paint', box(1.16, 0.20, 1.1, 0.06), 0, 0.42, 0.45, tint);
  put('paint', box(0.84, 0.62, 0.34, 0.14), 0, 0.72, 1.02, tint, -0.18);
  put('metal', box(1.24, 0.11, 2.15, 0.05), 0, 1.66, -0.10, '#17181a'); put('metal', box(1.16, 0.62, 0.05, 0.02), 0, 1.30, -1.12, '#1d1f22');
  for (const k of [-0.56, 0.56]) { put('metal', new THREE.BoxGeometry(0.045, 0.85, 0.045), k, 1.25, 0.82, '#202327', -0.16); put('metal', new THREE.BoxGeometry(0.045, 0.72, 0.045), k, 1.28, -0.25, '#202327'); }
  put('glass', new THREE.BoxGeometry(1.02, 0.56, 0.02), 0, 1.33, 0.86, '#9fb2bd', -0.16);
  put('metal', box(1.02, 0.34, 0.16, 0.05), 0, 1.02, -0.72, '#3b2420'); put('metal', box(1.02, 0.14, 0.5, 0.05), 0, 0.86, -0.45, '#3b2420');
  for (const [a, c] of [[0, 1.1], [-0.56, -0.62], [0.56, -0.62]]) { put('metal', new THREE.CylinderGeometry(0.235, 0.235, 0.12, 20), a, 0.235, c, '#141416', 0, Math.PI / 2); put('metal', new THREE.CylinderGeometry(0.12, 0.12, 0.135, 14), a, 0.235, c, '#a5abb0', 0, Math.PI / 2); }
  put('glow', new THREE.SphereGeometry(0.085, 12, 8), 0, 0.86, 1.2, new THREE.Color(2.2, 1.9, 1.4));
}
function car(add, x, y, z, ry, tint) {
  const m = new THREE.Matrix4().makeRotationY(ry).setPosition(x, y, z), t = new THREE.Matrix4(), e = new THREE.Euler();
  const put = (k, g, a, b, c, col, rx = 0, rz = 0, r0 = 0) => { t.makeRotationFromEuler(e.set(rx, r0, rz)).setPosition(a, b, c).premultiply(m); add(k, g, t, col); };
  const side = (pts, width, q) => { const s = new THREE.Shape(pts.map(([a, b]) => new THREE.Vector2(a, b))); const g = new THREE.ExtrudeGeometry(s, { depth: width - q * 2, bevelEnabled: true, bevelSize: q, bevelThickness: q, bevelSegments: 3 }); g.translate(0, 0, -(width - q * 2) / 2); return g; };
  put('paint', side([[-2.0, 0.34], [-1.98, 0.78], [-1.35, 0.92], [1.15, 0.90], [1.92, 0.74], [2.0, 0.36]], 1.66, 0.07), 0, 0, 0, tint, 0, 0, Math.PI / 2);
  put('glass', side([[-1.42, 0.92], [-0.95, 1.36], [0.35, 1.38], [1.05, 0.92]], 1.46, 0.05), 0, 0, 0, '#1b242b', 0, 0, Math.PI / 2);
  put('paint', new RoundedBoxGeometry(1.34, 0.06, 1.28, 2, 0.03), 0, 1.44, 0.30, tint);
  for (const a of [-0.78, 0.78]) for (const c of [-1.25, 1.28]) { put('metal', new THREE.CylinderGeometry(0.31, 0.31, 0.2, 22), a, 0.31, c, '#121315', 0, Math.PI / 2); put('metal', new THREE.CylinderGeometry(0.19, 0.19, 0.215, 12), a, 0.31, c, '#b4babf', 0, Math.PI / 2); }
  for (const a of [-0.58, 0.58]) put('glow', new THREE.BoxGeometry(0.3, 0.09, 0.03), a, 0.70, 2.06, new THREE.Color(1.5, 0.08, 0.05));
}

function rockGeometry(r) {
  const g = new THREE.IcosahedronGeometry(1, 1), p = g.getAttribute('position'), v = new THREE.Vector3(), uv = [];
  const cuts = Array.from({ length: 9 }, () => [new THREE.Vector3(r(-1, 1), r(-1, 1), r(-1, 1)).normalize(), r(0.62, 0.86)]);
  for (let i = 0; i < p.count; i++) {
    v.fromBufferAttribute(p, i);
    for (const [n, d] of cuts) { const over = v.dot(n) - d; if (over > 0) v.addScaledVector(n, -over); }  // flat broken faces
    p.setXYZ(i, v.x, v.y * 0.72, v.z);
    uv.push(v.x * 0.45 + v.y * 0.2, v.z * 0.45 + v.y * 0.3);
  }
  g.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  g.computeVertexNormals();
  return g;
}

// ---------- the world ----------
export async function createWorld(scene, renderer, track, loadSky, load) {
  const names = ['ballast', 'rock', 'concrete', 'bark', 'asphalt', 'paving', 'sleeper', 'plaster', 'ground', 'rust', 'roof'];
  const [sky, ...sets] = await Promise.all([loadSky(), ...names.map(async (n) => {
    const [map, normalMap, arm] = await Promise.all([load(`${n}_diff.jpg`, true), load(`${n}_nor.jpg`), load(`${n}_arm.jpg`)]);
    return { map, normalMap, roughnessMap: arm, aoMap: arm };
  })]);
  const tex = Object.fromEntries(names.map((n, i) => [n, sets[i]]));
  const std = (o) => track(new THREE.MeshStandardMaterial({ vertexColors: true, ...o }));

  // ---- sky, environment light, sun ----
  sky.wrapS = THREE.RepeatWrapping; sky.minFilter = THREE.LinearMipmapLinearFilter; sky.generateMipmaps = true; sky.needsUpdate = true;
  track(sky);
  const sunDir = new THREE.Vector3(-Math.sin(SUN_SIDE), 0.108, -Math.cos(SUN_SIDE)).normalize();
  const rot = { value: SKY_SUN_ANGLE - Math.atan2(sunDir.z, sunDir.x) }, skyU = { value: sky };
  const domeMat = (look) => track(new THREE.ShaderMaterial({
    side: THREE.BackSide, depthWrite: false, fog: false, toneMapped: true, uniforms: { uSky: skyU, uRot: rot, uSun: { value: sunDir } },
    vertexShader: 'varying vec3 vDir; void main(){ vDir = position; vec4 p = projectionMatrix * mat4(mat3(modelViewMatrix)) * vec4(position, 1.0); gl_Position = p.xyww; }',
    fragmentShader: `${SKY_GLSL} uniform vec3 uSun; varying vec3 vDir;
      void main(){ vec3 d = normalize(vDir);
        ${look ? `float s = dot(d, uSun);
        vec3 c = skyLook(d, 0.0) + vec3(9.0, 5.2, 2.5) * smoothstep(0.99962, 0.99978, s) + vec3(1.0, 0.45, 0.14) * 0.55 * pow(max(s, 0.0), 260.0);`
        : 'vec3 c = min(skyAt(d, 0.0), vec3(9.0));   // the sun itself comes from the light below'}
        gl_FragColor = vec4(c, 1.0);
        #include <tonemapping_fragment>
        #include <colorspace_fragment>
      }`,
  }));
  const domeGeo = track(new THREE.SphereGeometry(10, 48, 32));
  const dome = new THREE.Mesh(domeGeo, domeMat(true));
  dome.frustumCulled = false; dome.renderOrder = -10;
  scene.add(dome);
  {
    const envScene = new THREE.Scene(), pm = new THREE.PMREMGenerator(renderer);
    envScene.add(new THREE.Mesh(domeGeo, domeMat(false)));
    const rt = track(pm.fromScene(envScene, 0.01, 0.1, 50));
    scene.environment = rt.texture; pm.dispose();
  }

  // ---- sea ----
  const seaU = { uSky: skyU, uRot: rot, uNor: { value: track(waveNormals()) }, uTime: { value: 0 }, uScroll: { value: 0 }, uSun: { value: sunDir } };
  const seaGeo = track(new THREE.PlaneGeometry(1400, 1500)); seaGeo.rotateX(-Math.PI / 2);
  const sea = new THREE.Mesh(seaGeo, track(new THREE.ShaderMaterial({
    uniforms: seaU,
    vertexShader: 'varying vec3 vW; void main(){ vec4 w = modelMatrix * vec4(position,1.0); vW = w.xyz; gl_Position = projectionMatrix * viewMatrix * w; }',
    fragmentShader: `${SKY_GLSL}
      uniform sampler2D uNor; uniform float uTime, uScroll; uniform vec3 uSun; varying vec3 vW;
      vec2 wave(vec2 p, float s, vec2 drift){ return texture2D(uNor, p / s + drift * uTime).xy * 2.0 - 1.0; }
      void main(){
        vec3 toCam = cameraPosition - vW; float dist = length(toCam); vec3 V = toCam / dist;
        vec2 p = vec2(vW.x, vW.z - uScroll);
        vec2 n = wave(p, 31.0, vec2(0.012, 0.018)) * 0.9 + wave(p.yx, 9.0, vec2(-0.03, 0.022)) * 0.55 + wave(p, 2.7, vec2(0.07, 0.05)) * 0.32 * exp(-dist * 0.02);
        float calm = mix(1.0, 0.30, smoothstep(20.0, 320.0, dist));
        vec3 N = normalize(vec3(n.x * 0.42 * calm, 1.0, n.y * 0.42 * calm));
        vec3 R = reflect(-V, N); R.y = abs(R.y) + 0.015; R = normalize(R);
        float F = 0.02 + 0.98 * pow(1.0 - max(dot(N, V), 0.0), 5.0);
        vec3 refl = skyLook(R, 2.0);
        float shore = smoothstep(-26.0, -7.0, vW.x);
        vec3 body = mix(vec3(0.012, 0.060, 0.085), vec3(0.05, 0.19, 0.19), shore);
        vec3 c = mix(body, refl, F);
        c += vec3(1.0, 0.62, 0.30) * pow(max(dot(R, uSun), 0.0), 380.0) * 6.0;
        // Foam where the swell meets the rocks.
        float swell = sin(uTime * 0.9 + p.y * 0.12 + n.x * 2.0) * 0.9;
        float band = smoothstep(-11.8 + swell, -8.4, vW.x) * (0.45 + 0.55 * sin(vW.x * 2.1 - uTime * 1.6 + n.y * 5.0 + p.y * 0.3));
        float lace = smoothstep(0.10, 0.62, abs(wave(p, 3.4, vec2(0.02, 0.03)).x + wave(p.yx, 5.1, vec2(0.025)).y));
        c = mix(c, vec3(1.05, 0.98, 0.92), clamp(band * lace, 0.0, 0.85));
        c = mix(c, skyLook(normalize(vec3(-V.x, 0.004, -V.z)), 1.0), smoothstep(180.0, 680.0, dist) * 0.9);
        gl_FragColor = vec4(c, 1.0);
        #include <tonemapping_fragment>
        #include <colorspace_fragment>
      }`,
  })));
  sea.position.set(-706, SEA_Y, -640);
  scene.add(sea);

  // ---- materials ----
  const bumpy = (k) => new THREE.Vector2(k, k);
  const M = {
    concrete: patchy(std({ ...tex.concrete, color: new THREE.Color(0.9, 0.95, 1.08), roughness: 1, normalScale: bumpy(1.6) })),
    plaster: patchy(std({ ...tex.plaster, color: new THREE.Color(1.5, 1.6, 1.78), roughness: 1, normalScale: bumpy(1.5) })),
    paving: patchy(std({ ...tex.paving, color: '#d9d2c8', roughness: 1, normalScale: bumpy(1.3) })),
    ground: patchy(std({ ...tex.ground, color: '#c9c6a0', roughness: 1, normalScale: bumpy(1.4) })),
    asphalt: patchy(std({ ...tex.asphalt, color: '#a8a7a8', roughness: 1, normalScale: bumpy(1.3) })),
    roof: std({ ...tex.roof, color: '#c8ccd0', roughness: 0.75, metalness: 0.5, normalScale: bumpy(1.5) }),
    rail: std({ ...tex.rust, color: '#d9b9a2', roughness: 0.95, metalness: 0.25, normalScale: bumpy(1.5) }),
    steel: (() => { const t = track(polished()); return std({ color: '#dfe3e8', roughnessMap: t, metalnessMap: t, roughness: 1, metalness: 1 }); })(),
    metal: std({ color: '#ffffff', roughness: 0.5, metalness: 0.45 }),
    paint: track(new THREE.MeshPhysicalMaterial({ vertexColors: true, roughness: 0.42, metalness: 0.1, clearcoat: 0.9, clearcoatRoughness: 0.12 })),
    glass: std({ color: '#ffffff', roughness: 0.05, metalness: 0.6 }),
    cloth: std({ color: '#ffffff', roughness: 0.9, side: THREE.DoubleSide }),
    glow: track(new THREE.MeshBasicMaterial({ vertexColors: true })),
  };
  const photo = { plaster: tex.plaster.map.image, concrete: tex.concrete.map.image };
  for (let i = 0; i < 3; i++) {
    const f = facade(i, photo); Object.values(f).forEach(track);
    M['wall' + i] = std({ map: f.map, roughnessMap: f.surface, metalnessMap: f.surface, normalMap: f.normal, metalness: 1, roughness: 1, emissiveMap: f.lights, emissive: '#ffb86b', emissiveIntensity: 1.5 });
  }
  const shop = shopFronts(); Object.values(shop).forEach(track);
  M.shop = std({ map: shop.map, emissive: '#fff', emissiveMap: shop.lights, emissiveIntensity: 1.1, roughness: 0.22 });
  const signMat = track(new THREE.MeshStandardMaterial({ map: track(boardTexture('IIT COLOMBO', 'කොළඹ  ·  கொழும்பு', photo.concrete)), roughness: 0.55 }));

  // ---- one stretch of coast ----
  // Cut into pieces, so the camera and the shadow pass can each skip what they can't see.
  const loop = new THREE.Group(), r = seeded(20261), PIECES = 6, PIECE = LOOP / PIECES;
  const pieceOf = (z) => Math.max(0, Math.min(PIECES - 1, Math.floor(-z / PIECE)));
  const B = Object.fromEntries(Object.keys(M).map((k) => {
    const parts = Array.from({ length: PIECES }, () => new Batch());
    return [k, { parts, at(geo, x, y, z, ...rest) { parts[pieceOf(z)].at(geo, x, y, z, ...rest); }, put(geo, m, color) { parts[pieceOf(m.elements[14])].add(geo, m, color); } }];
  }));
  /* Something that runs the whole way, like a rail: one length per piece. */
  const along = (batch, w, h, x, y, color, scale, foot) => { for (let i = 0; i < PIECES; i++) batch.at(foot ? grimeBox(w, h, PIECE, scale, foot) : metreBox(w, h, PIECE, scale), x, y, -PIECE * (i + 0.5), color); };
  const inst = (geo, mat, all, { cast = true, receive = true, extra = false, reach = 0, far = null } = {}) => { track(geo); for (let i = 0; i < PIECES; i++) instPiece(geo, mat, all.filter((o) => pieceOf(o.z) === i), cast, receive, extra, i, reach, far); };
  const ranged = [];   // small things are simplified or left out far away, where they are less than a pixel
  const instPiece = (geo, mat, list, cast, receive, extra, piece, reach, far) => {
    if (!list.length) return;
    const mesh = new THREE.InstancedMesh(geo, mat, list.length), m = new THREE.Matrix4(), q = new THREE.Quaternion(), e = new THREE.Euler();
    list.forEach((o, i) => {
      m.compose(new THREE.Vector3(o.x, o.y, o.z), q.setFromEuler(e.set(o.rx || 0, o.ry || 0, o.rz || 0)), new THREE.Vector3(o.sx || o.s || 1, o.sy || o.s || 1, o.sz || o.s || 1));
      mesh.setMatrixAt(i, m); mesh.setColorAt(i, new THREE.Color(o.c || '#fff'));
    });
    mesh.castShadow = cast; mesh.receiveShadow = receive; mesh.userData.extra = extra; if (reach) { mesh.userData.range = ranged.length; ranged.push({ near: geo, far, reach, piece, extra }); } mesh.computeBoundingSphere();
    loop.add(mesh);
  };
  const mid = -LOOP / 2;

  // track bed. Stones near the rails are stained by rust, those between them by oil; dust lies at the edges.
  {
    const W = 10.9, NX = 84, NZ = 60, bed = new THREE.PlaneGeometry(W, LOOP, NX, NZ); bed.rotateX(-Math.PI / 2);
    const p = bed.getAttribute('position'), uv = bed.getAttribute('uv'), c = new Float32Array(p.count * 3), q = new THREE.Color(), mark = new THREE.Color();
    for (let i = 0; i < p.count; i++) {
      const x = p.getX(i) + 0.1, row = Math.floor(i / (NX + 1)), wrap = row === NZ ? 0 : row, n = Math.sin(wrap * 1.9 + x * 2.2) * 0.5 + Math.sin(wrap * 0.63 - x * 1.1) * 0.5;
      uv.setXY(i, x / 1.8182, p.getZ(i) / 1.8182);
      const lane = LANE_X.reduce((a, l) => (Math.abs(x - l) < Math.abs(x - a) ? l : a)), off = Math.abs(x - lane);
      q.setRGB(1.18, 1.14, 1.08);
      q.lerp(mark.setRGB(0.80, 0.50, 0.33), 0.78 * Math.exp(-(((off - 0.75) / 0.17) ** 2)));
      q.lerp(mark.setRGB(0.46, 0.41, 0.37), (0.62 + 0.25 * n) * Math.exp(-((off / 0.33) ** 2)));
      const edge = THREE.MathUtils.smoothstep(Math.abs(x), 3.9, 5.0);
      q.lerp(mark.setRGB(1.30, 1.10, 0.86), edge * (0.55 + 0.25 * n));
      c.set([q.r, q.g, q.b], i * 3);
    }
    bed.setAttribute('color', new THREE.BufferAttribute(c, 3));
    const mesh = new THREE.Mesh(track(bed), patchy(std({ ...tex.ballast, color: new THREE.Color(1.02, 1.14, 1.34), roughness: 1, normalScale: bumpy(1.9) }), 0.083, 0.45));
    mesh.position.set(0.1, -0.055, mid); mesh.receiveShadow = true; loop.add(mesh);
  }

  const sleeper = new Batch();
  {
    // Ten columns, placed where the stains change. The underside is never seen, so it is left out.
    const body = metreBox(2.12, 0.11, 0.26, 1.3, 1, 10), p = body.getAttribute('position'), t = body.getAttribute('uv'), c = new Float32Array(p.count * 3), cut = [1.06, 0.95, 0.75, 0.55, 0.28, 0];
    { const under = body.groups[3], idx = Array.from(body.index.array); idx.splice(under.start, under.count); body.setIndex(idx); body.clearGroups(); }
    for (let i = 0; i < p.count; i++) {
      const x0 = p.getX(i), col = Math.round(Math.abs(x0) / 0.212), x1 = Math.sign(x0) * cut[5 - col];
      p.setX(i, x1); if (Math.abs(body.getAttribute('normal').getX(i)) < 0.5) t.setX(i, x1 / 1.3);
      if (p.getY(i) > 0) p.setZ(i, p.getZ(i) * 0.84);   // sides slope, like cast concrete
      const off = Math.abs(p.getX(i)), rust = Math.exp(-(((off - 0.75) / 0.2) ** 2)), oil = Math.exp(-((off / 0.28) ** 2)) * 0.35, low = p.getY(i) > 0 ? 1 : 0.5;
      c.set([(1 - rust * 0.34 - oil) * low, (1 - rust * 0.56 - oil) * low, (1 - rust * 0.70 - oil) * low], i * 3);
    }
    body.setAttribute('color', new THREE.BufferAttribute(c, 3)); body.computeVertexNormals();
    sleeper.at(body, 0, -0.045, 0);
    for (const k of [-1, 1]) {
      sleeper.at(new THREE.BoxGeometry(0.30, 0.018, 0.17), k * 0.75, 0.018, 0, '#7d4f36');
      for (const j of [-1, 1]) { sleeper.at(new THREE.BoxGeometry(0.055, 0.034, 0.09), k * 0.75 + j * 0.095, 0.040, 0, '#5b3826'); }
    }
  }
  const plainSleeper = new Batch().at(metreBox(2.12, 0.11, 0.25, 1.3), 0, -0.045, 0, '#d2c3b6').build();
  const sleepers = [], step = 0.75;
  for (let z = -step / 2; z > -LOOP; z -= step) for (const x of LANE_X) { const v = r(0.95, 1.35); sleepers.push({ x, y: r(-0.006, 0.004), z: z + r(-0.02, 0.02), ry: r(-0.014, 0.014), c: new THREE.Color(v, v * r(0.95, 0.99), v * r(0.86, 0.95)) }); }
  inst(sleeper.build(), shuffled(std({ ...tex.sleeper, color: new THREE.Color(1.45, 1.55, 1.72), roughness: 1, normalScale: bumpy(1.5) })), sleepers, { cast: false, reach: 62, far: track(plainSleeper) });
  for (const x of LANE_X) for (const k of [-0.75, 0.75]) {
    along(B.rail, 0.13, 0.018, x + k, 0.037, '#a98a78', 0.8);
    along(B.rail, 0.022, 0.10, x + k, 0.09, '#8f6f60', 0.8);
    along(B.rail, 0.072, 0.036, x + k, 0.148, '#ffffff', 0.8);
    along(B.steel, 0.052, 0.006, x + k, 0.1685, undefined, 2);
  }
  // Loose stones on top give the bed real edges and shadows.
  const stone = new THREE.IcosahedronGeometry(1, 0), stones = [];
  { const p = stone.getAttribute('position'), uv = []; for (let i = 0; i < p.count; i++) uv.push(p.getX(i) * 0.06 + p.getY(i) * 0.03, p.getZ(i) * 0.06); stone.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2)); }
  for (let i = 0; i < 4200; i++) {
    const lane = Math.floor(r(0, 5)), x = lane === 4 ? r(-5, 5.1) : lane === 3 ? [-5, 5][Math.floor(r(0, 2))] * r(0.78, 1) : [-3.75, -1.25, 1.25][lane] + (r() + r() - 1) * 0.42 + (r() < 0.25 ? 2.5 : 0);
    const s = r(0.020, 0.052), v = r(0.75, 1.5);
    stones.push({ x, y: -0.045, z: -r(0, LOOP), sx: s * r(0.8, 1.5), sy: s * r(0.6, 0.9), sz: s, rx: r(0, 3), ry: r(0, 3), c: new THREE.Color(v, v * 0.96, v * 0.9) });
  }
  inst(new Batch().add(stone).build(), shuffled(std({ map: tex.ballast.map, color: new THREE.Color(1.1, 1.2, 1.38), roughness: 0.95, flatShading: true })), stones, { cast: false, extra: true, reach: 70 });

  // sea side: coping wall and boulders
  along(B.concrete, 0.55, 0.42, -5.35, 0.02, '#f6efe4', 2.5, 0.45);
  along(B.concrete, 0.9, 2.6, -5.75, -1.5, '#9c9488', 2.5, 0.3);
  const rocks = [];
  for (let i = 0; i < 420; i++) {
    const t = r() ** 0.8, s = r(0.42, 1.0), v = r(0.6, 1.05) * (t > 0.66 ? 0.5 : 1);
    rocks.push({ x: -6.2 - t * 4.4, y: -0.55 - t * 1.55 + r(-0.12, 0.12), z: -r(0, LOOP), sx: s, sy: s * r(0.7, 1), sz: s * r(0.8, 1.25), rx: r(-0.6, 0.6), ry: r(0, 6), rz: r(-0.5, 0.5), c: new THREE.Color(v, v * 0.95, v * 0.88) });
  }
  inst(new Batch().add(rockGeometry(r)).build(), shuffled(std({ ...tex.rock, color: '#c9beb0', roughness: 1, normalScale: bumpy(1.8) })), rocks);

  // land side: boundary wall, pavement, road, land
  const platform = [-52, -104];
  const wallRun = (from, to) => {
    const len = from - to, c = (from + to) / 2;
    B.plaster.at(grimeBox(0.24, 1.0, len, 2.5, 0.42), 5.55, 0.45, c, '#fff6e8');
    B.concrete.at(metreBox(0.36, 0.09, len, 2.5), 5.55, 0.99, c, '#f0eadf');
  };
  wallRun(0, platform[0]); wallRun(platform[1], -LOOP);
  along(B.ground, 2.0, 0.5, 6.65, -0.02, undefined, 2);
  along(B.paving, 0.75, 0.52, 7.95, 0.0, undefined, 2);
  for (let i = 0; i < LOOP / 1.25; i++) B.concrete.at(grimeBox(0.17, 0.22, 1.24, 2.5, 0.7), 8.36, 0.19, -(i + 0.5) * 1.25, i % 2 ? '#3a3a3c' : '#ffffff');
  along(B.asphalt, 7.4, 0.2, 11.9, 0.02, undefined, 2.5);
  for (let z = -3; z > -LOOP; z -= 6) B.metal.at(new THREE.BoxGeometry(0.14, 0.01, 2.6), 11.9, 0.128, z, '#d9d2bd');
  along(B.paving, 24, 0.5, 27.5, 0.0, undefined, 2);

  // station: platform, canopy, name boards
  {
    const [a, b] = platform, len = a - b, c = (a + b) / 2;
    B.plaster.at(grimeBox(0.1, 1.0, len, 2.5, 0.4), 4.75, 0.45, c, '#f2e8d8');
    B.paving.at(metreBox(3.5, 1.0, len, 2), 6.55, 0.455, c);
    B.concrete.at(metreBox(0.34, 0.1, len, 2.5), 4.72, 0.99, c, '#efe9dd');
    B.metal.at(new THREE.BoxGeometry(0.13, 0.012, len - 1), 5.05, 1.045, c, '#e5b93a');
    for (let z = a - 4; z > b; z -= 7) {
      B.metal.at(new THREE.CylinderGeometry(0.07, 0.085, 3.0, 12), 6.7, 2.45, z, '#2d4a5e');
      B.metal.at(new THREE.BoxGeometry(3.3, 0.14, 0.10), 6.45, 3.94, z, '#2d4a5e', 0, 0, 0.05);
      for (const k of [-1, 1]) B.metal.at(new THREE.BoxGeometry(0.95, 0.07, 0.06), 6.7 + k * 0.38, 3.6, z, '#2d4a5e', 0, 0, k * 0.72);
      B.glow.at(new THREE.BoxGeometry(0.10, 0.03, 1.3), 5.9, 3.84, z - 3.5, new THREE.Color(4.2, 3.3, 2.5));
      B.metal.at(new THREE.BoxGeometry(0.5, 0.06, 1.7), 7.3, 1.45, z - 3.5, '#7a5233');
      for (const k of [-0.6, 0.6]) B.metal.at(new THREE.BoxGeometry(0.42, 0.45, 0.07), 7.3, 1.2, z - 3.5 + k, '#2a2f34');
    }
    B.roof.at(metreBox(3.7, 0.07, len - 3, 1.6), 6.45, 4.05, c, '#ffffff', 0, 0, 0.05);
    for (const z of [a - 9.5, b + 9.5]) {
      for (const k of [-1.15, 1.15]) B.metal.at(new THREE.CylinderGeometry(0.05, 0.05, 2.2, 10), 5.65, 2.05, z + k * 0, '#2a2f34');
      const s = new THREE.Mesh(track(new THREE.PlaneGeometry(2.5, 0.78)), signMat);
      s.position.set(6.35, 2.55, z + 0.06); s.castShadow = true; loop.add(s);
      B.metal.at(new THREE.BoxGeometry(2.6, 0.88, 0.07), 6.35, 2.55, z, '#2a2f34');
    }
  }

  // footbridge over the line
  {
    const z = -168, y = 5.5;
    B.concrete.at(metreBox(17.5, 0.34, 2.5, 2.5), 2.0, y, z, '#cfc7ba');
    for (const k of [-1.2, 1.2]) {
      B.metal.at(new THREE.BoxGeometry(17.5, 0.07, 0.07), 2.0, y + 1.25, z + k, '#2f5d78');
      B.metal.at(new THREE.BoxGeometry(17.5, 0.05, 0.05), 2.0, y + 0.72, z + k, '#2f5d78');
      for (let x = -6.6; x <= 10.7; x += 0.96) B.metal.at(new THREE.BoxGeometry(0.05, 1.1, 0.05), x, y + 0.7, z + k, '#2f5d78');
    }
    for (const x of [-5.35, 6.9]) B.concrete.at(metreBox(0.6, 5.6, 1.7, 2.5), x, 2.6, z, '#e2dacd');
  }

  // signals and street lamps
  for (const z of [-22, -142, -214]) {
    B.metal.at(new THREE.CylinderGeometry(0.06, 0.08, 4.2, 10), -4.55, 2.1, z, '#3a4046');
    B.metal.at(new THREE.BoxGeometry(0.34, 0.9, 0.2), -4.55, 4.0, z, '#16191c');
    B.glow.at(new THREE.CylinderGeometry(0.085, 0.085, 0.04, 16), -4.55, 3.78, z + 0.11, new THREE.Color(0.3, 6, 2.5), Math.PI / 2);
    B.metal.at(new THREE.CylinderGeometry(0.085, 0.085, 0.04, 16), -4.55, 4.16, z + 0.11, '#3a1512', Math.PI / 2);
  }
  for (let z = -14; z > -LOOP; z -= 26) {
    B.metal.at(new THREE.CylinderGeometry(0.06, 0.10, 7, 10), 8.5, 3.7, z, '#454c53');
    B.metal.at(new THREE.BoxGeometry(1.7, 0.07, 0.09), 9.25, 7.2, z, '#454c53', 0, 0, 0.1);
    B.glow.at(new THREE.BoxGeometry(0.62, 0.05, 0.2), 9.85, 7.22, z, new THREE.Color(7, 4.6, 2.4));
  }

  const [wolfArt, wordArt, flagArt] = await Promise.all(['wolf.png', 'wordmark.png', 'flag.jpg'].map((f) => load(f, true)));
  const sights = addSights({ B, loop, track, grime: photo.concrete, wolf: wolfArt.image, word: wordArt.image, flag: flagArt });

  // palms on both sides
  const [trunkGeo, crownGeo] = palmGeometries(r), palms = [];
  for (let z = -6; z > -LOOP; z -= r(8, 13)) if (z > platform[0] + 3 || z < platform[1] - 3) palms.push({ x: r(6.6, 7.6), y: 0.1, z, s: r(0.85, 1.2), ry: r(0, 6.28) });
  for (const z of [-34, -72, -79, -121, -133, -192, -226]) palms.push({ x: r(-6.5, -6.0), y: -0.5, z, s: r(0.8, 1.1), ry: r(1.6, 4.6) });
  for (let z = -3; z > -LOOP; z -= r(15, 24)) palms.push({ x: r(16.3, 17.2), y: 0.1, z, s: r(1, 1.35), ry: r(0, 6.28) });
  inst(trunkGeo, shuffled(std({ ...tex.bark, color: '#cdbca6', roughness: 1, normalScale: bumpy(1.8) })), palms);
  // Leaf edges are smoothed by the multisampled picture. Backlight shines through them a little.
  const leafy = (map, glow, from, reach) => { track(map); return swaying(std({ map, alphaTest: 0.4, alphaToCoverage: true, side: THREE.DoubleSide, roughness: 0.6, emissive: glow, emissiveMap: map, emissiveIntensity: 0.5 }), from, reach); };
  inst(crownGeo, leafy(frond(), '#6a6420', 6.6, 0.022), palms, { receive: false });

  // grass along the walls and between the tracks, shrubs behind the wall
  const upright = (w, h, n, map) => { const b = new Batch(); for (let i = 0; i < n; i++) { const g = new THREE.PlaneGeometry(w, h); g.translate(0, h / 2, 0); const nor = g.getAttribute('normal'); for (let k = 0; k < nor.count; k++) nor.setXYZ(k, 0, 1, 0); b.at(g, 0, 0, 0, undefined, 0, (i / n) * Math.PI + 0.2, 0); } return b.build(); };
  const tufts = [];
  for (let i = 0; i < 620; i++) {
    const where = r(), x = where < 0.34 ? r(-5.05, -4.5) : where < 0.66 ? r(4.95, 5.38) : where < 0.9 ? r(5.8, 7.5) : [-3.75, 3.75, -1.25, 1.25][Math.floor(r(0, 4))] + r(-0.2, 0.2), at = -r(0, LOOP), onStation = at < platform[0] + 1 && at > platform[1] - 1;
    if (x > 4.5 && onStation) continue;
    const v = r(0.75, 1.25); tufts.push({ x, y: x > 5.6 ? 0.2 : -0.06, z: at, s: where < 0.9 ? r(0.5, 1.25) : r(0.28, 0.5), ry: r(0, 3), c: new THREE.Color(v, v * r(0.9, 1), v * 0.8) });
  }
  inst(upright(0.85, 0.42, 3), leafy(grassBlades(), '#5a5a1c', 0.05, 0.07), tufts, { cast: false, extra: true, reach: 120 });
  const bush = new Batch(), shrubs = [];
  for (let i = 0; i < 9; i++) { const g = new THREE.PlaneGeometry(1.15, 1.0), nor = g.getAttribute('normal'), a = i * 2.4, tilt = (i % 3) * 0.45 - 0.35; for (let k = 0; k < nor.count; k++) nor.setXYZ(k, 0, 0.9, 0.44); bush.at(g, Math.cos(a) * 0.24, 0.46 + (i % 3) * 0.13, Math.sin(a) * 0.24, undefined, tilt, a, 0); }
  for (let at = -2; at > -LOOP; at -= r(1.5, 5)) if (at > platform[0] + 2 || at < platform[1] - 2) { const v = r(0.8, 1.2); shrubs.push({ x: r(6.0, 6.5), y: 0.2, z: at, sx: r(0.8, 1.3), sy: r(0.85, 1.35), sz: r(0.8, 1.5), ry: r(0, 6), c: new THREE.Color(v, v, v * 0.9) }); }
  inst(bush.build(), leafy(leaves(), '#3c4a14', 0.3, 0.03), shrubs);

  // parked tuk-tuks and cars
  const add = (k, g, m, c) => B[k].put(g, m, c);
  for (const [i, at] of [-11, -31, -37, -116, -129, -150, -183, -189, -206, -229].entries()) {
    const near = i % 3 !== 1, side = near ? 9.4 : 14.5, turn = near ? Math.PI : 0;
    if (i % 2 === 0) tuktuk(add, side, 0.12, at, turn + r(-0.06, 0.06), ['#b3221f', '#1f6b43', '#1d4f9a', '#d8a21c'][i / 2 % 4]);
    else car(add, side, 0.12, at, turn + r(-0.03, 0.03), ['#e8eaec', '#7c1f22', '#394650', '#b9bec2', '#20406a'][(i - 1) / 2 % 5]);
  }
  // power poles and sagging cables
  for (let pz = -3; pz > -LOOP; pz -= 24) {
    B.concrete.at(new THREE.CylinderGeometry(0.10, 0.17, 8.4, 9), 7.75, 4.2, pz, '#d8d2c6'); B.metal.at(new THREE.BoxGeometry(1.5, 0.09, 0.09), 7.75, 7.9, pz, '#4b3a2e');
    for (const k of [-0.62, 0, 0.62]) B.metal.at(new THREE.CylinderGeometry(0.035, 0.05, 0.15, 8), 7.75 + k, 8.02, pz, '#6d3a2a');
  }
  for (let at = -3; at > -LOOP; at -= 24) for (const k of [-0.62, 0, 0.62]) {
    const curve = new THREE.QuadraticBezierCurve3(new THREE.Vector3(7.75 + k, 8.1, 12), new THREE.Vector3(7.75 + k, 7.0 + k * 0.2, 0), new THREE.Vector3(7.75 + k, 8.1, -12));
    B.metal.at(new THREE.TubeGeometry(curve, 8, 0.014, 3), 0, 0, at - 12, '#101113');
  }

  // buildings along the road
  let z = 0, n = 0, named = false;
  while (z > -LOOP + 8) {
    const w = Math.min(LOOP + z, r(13, 21)), style = [0, 1, 2, 0, 2, 1, 0][n++ % 7];
    const floors = Math.floor(style === 1 ? r(8, 15) : r(4, 11)), h = floors * 3.2, d = r(11, 15), x = 18.6 + d / 2 + r(0, 1.6), c = z - w / 2;
    const tint = new THREE.Color().setHSL([0.08, 0.13, 0.55, 0.02][Math.floor(r(0, 4))], style === 1 ? 0.04 : r(0.05, 0.22), r(0.82, 0.97));
    const face = x - d / 2;
    if (style === 1 && !named) { named = true; sights.nameBuilding(face, c, h); }
    B['wall' + style].at(metreBox(d, h, w - 1.2, 12.8), x, h / 2 + 3.6, c, tint);
    B.concrete.at(metreBox(d + 0.3, 0.35, w - 0.9, 2.5), x, h + 3.75, c, '#e4dccf');
    B.plaster.at(grimeBox(d, 3.5, w - 1.2, 2.5, 0.45), x, 1.85, c, tint);
    // ground floor shops: lit glass, awnings
    for (let s = z - 2.8; s > z - w + 2.4; s -= 4.1) {
      const front = new THREE.PlaneGeometry(3.5, 2.45), uv = front.getAttribute('uv'), which = Math.floor(r(0, SHOPS));
      for (let i = 0; i < 4; i++) uv.setX(i, (which + uv.getX(i)) / SHOPS);
      B.shop.at(front, face - 0.03, 1.5, s, undefined, 0, -Math.PI / 2, 0);
      B.metal.at(new THREE.BoxGeometry(1.5, 0.06, 3.5), face - 0.7, 2.98, s, ['#b5382f', '#2f6d80', '#d8cdb8', '#3f6b4a'][Math.floor(r(0, 4))], 0, 0, 0.26);
    }
    if (style !== 1) for (let f = 1; f <= floors; f++) for (let b = c - (w - 1.2) / 2 + 1.6; b < c + (w - 1.2) / 2 - 1; b += 3.2) if (style === 0) {
      const y = 3.6 + (f - 1) * 3.2;
      B.concrete.at(new THREE.BoxGeometry(1.25, 0.14, 2.7), face - 0.6, y + 0.05, b, '#eee7da');
      B.metal.at(new THREE.BoxGeometry(0.04, 0.05, 2.7), face - 1.2, y + 1.05, b, '#3c4348');
      B.metal.at(new THREE.BoxGeometry(0.03, 0.85, 2.62), face - 1.2, y + 0.56, b, '#7f959c');
    }
    for (let k = 0; k < 2; k++) B.metal.at(new THREE.CylinderGeometry(0.75, 0.75, 1.5, 14), x + r(-3, 3), h + 4.6, c + r(-4, 4), '#20262b');
    z -= w;
  }

  for (const [k, { parts }] of Object.entries(B)) for (const b of parts) {
    if (!b.parts.length) continue;
    const mesh = new THREE.Mesh(track(b.build()), M[k]);
    mesh.castShadow = k !== 'glow' && k !== 'shop' && k !== 'steel' && k !== 'asphalt' && !k.startsWith('wall'); mesh.receiveShadow = k !== 'glow';
    loop.add(mesh);
  }
  const copies = [loop, loop.clone(), loop.clone()];
  copies.forEach((c) => scene.add(c));
  let extrasOn = true;
  const watched = copies.flatMap((c) => c.children.filter((m) => m.userData.range !== undefined).map((m) => ({ m, c, ...ranged[m.userData.range] })));

  // ---- far city, standing still on the horizon, with the Lotus Tower ----
  {
    const far = new Batch(), f = seeded(9);
    for (let i = 0; i < 46; i++) { const w = f(9, 24), h = f(18, 74) * (i % 5 ? 1 : 1.5); far.at(new THREE.BoxGeometry(w, h, w), f(22, 250), h / 2, f(-470, -290)); }
    far.at(new THREE.CylinderGeometry(3.2, 5.5, 118, 18), 58, 59, -430);
    far.at(new THREE.LatheGeometry([[3, 0], [7, 4], [13, 12], [15, 20], [11, 25], [5, 28], [2.4, 31]].map(([a, b]) => new THREE.Vector2(a, b)), 28), 58, 112, -430);
    far.at(new THREE.CylinderGeometry(0.5, 1.6, 42, 8), 58, 163, -430);
    far.at(new THREE.BoxGeometry(500, 1, 560), 256, -0.9, -480);
    const mesh = new THREE.Mesh(track(far.build()), track(new THREE.MeshBasicMaterial({ color: new THREE.Color(0.62, 0.45, 0.42), fog: false })));
    mesh.frustumCulled = false; scene.add(mesh);
  }

  return {
    sunDir, photo: { ...photo, sleeper: tex.sleeper.map.image, rust: tex.rust.map.image },
    /* Slow graphics: leave out the loose stones and grass. */
    setExtras(on) { extrasOn = on; },
    update(travelled, time, showBehind) {
      const at = travelled % LOOP;
      copies[0].position.z = at + 14; copies[1].position.z = at + 14 - LOOP; copies[2].position.z = at + 14 + LOOP;
      copies[2].visible = showBehind;
      for (const w of watched) {
        const close = -(w.c.position.z - PIECE * w.piece) < w.reach;   // distance to the near end of this piece
        if (w.far) w.m.geometry = close ? w.near : w.far;
        else w.m.visible = close && (extrasOn || !w.extra);
      }
      seaU.uTime.value = wind.value = time; seaU.uScroll.value = travelled;
    },
  };
}
