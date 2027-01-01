/* Cynobot as it is designed: white shell, black joints, blue trim, face display and chest screen.
   Every rigid part is skinned to one bone, so the whole body costs three draw calls. */
import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { Batch } from './geo.js';
import { wornShell, castMetal } from './surfaces.js';
import { gradCap } from './props.js';

const HIP_Y = 0.93, THIGH = 0.40, SHIN = 0.39, SOLE = 0.14;
const BLUE = '#2f9bff';

const box = (w, h, d, r = 0.02) => new RoundedBoxGeometry(w, h, d, 2, Math.min(r, w / 2.01, h / 2.01, d / 2.01));
const tube = (r, h, seg = 20, r2 = r) => new THREE.CylinderGeometry(r, r2, h, seg);
const ring = (r, t) => new THREE.TorusGeometry(r, t, 8, 28);

function canvasTexture(w, h, draw) {
  const c = document.createElement('canvas');
  c.width = w; c.height = h;
  const g = c.getContext('2d');
  draw(g, w, h);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  return { texture: t, redraw(fn) { fn(g, w, h); t.needsUpdate = true; } };
}

const FACES = {
  happy(g, w, h) { eyes(g, w, h); smile(g, w, h, 0.07); },
  wow(g, w, h) { eyes(g, w, h, 1.16); g.beginPath(); g.ellipse(w / 2, h * 0.74, w * 0.035, h * 0.055, 0, 0, 7); g.stroke(); },
  /* eyes closed in a smile, for the bow */
  bow(g, w, h) { for (const x of [0.3, 0.7]) { g.beginPath(); g.arc(w * x, h * 0.52, h * 0.15, Math.PI * 1.12, Math.PI * 1.88); g.stroke(); } smile(g, w, h, 0.07); },
  /* pack mode */
  wolf(g, w, h) {
    for (const k of [-1, 1]) { const x = w * (0.5 + k * 0.2); g.beginPath(); g.moveTo(x - k * w * 0.085, h * 0.54); g.quadraticCurveTo(x - k * w * 0.01, h * 0.36, x + k * w * 0.115, h * 0.30); g.quadraticCurveTo(x + k * w * 0.085, h * 0.56, x - k * w * 0.085, h * 0.54); g.stroke(); }
    g.beginPath(); g.moveTo(w * 0.36, h * 0.72); g.lineTo(w * 0.43, h * 0.78); g.lineTo(w * 0.46, h * 0.70); g.lineTo(w * 0.5, h * 0.77); g.lineTo(w * 0.54, h * 0.70); g.lineTo(w * 0.57, h * 0.78); g.lineTo(w * 0.64, h * 0.72); g.stroke();
  },
  dizzy(g, w, h) {
    for (const x of [0.3, 0.7]) {
      const cx = w * x, cy = h * 0.45, r = h * 0.13;
      g.beginPath(); g.moveTo(cx - r, cy - r); g.lineTo(cx + r, cy + r); g.moveTo(cx + r, cy - r); g.lineTo(cx - r, cy + r); g.stroke();
    }
    smile(g, w, h, -0.06);
  },
};
function eyes(g, w, h, k = 1) { for (const x of [0.3, 0.7]) { g.beginPath(); g.arc(w * x, h * 0.45, h * 0.155 * k, 0, 7); g.stroke(); } }
function smile(g, w, h, bend) { g.beginPath(); g.moveTo(w * 0.43, h * 0.72); g.quadraticCurveTo(w * 0.5, h * (0.72 + bend * 2), w * 0.57, h * 0.72); g.stroke(); }
function drawFace(name, red) {
  return (g, w, h) => {
    g.fillStyle = '#020409'; g.fillRect(0, 0, w, h);
    g.lineCap = 'round'; g.lineWidth = h * 0.05;
    g.strokeStyle = red ? '#ff4a52' : '#4db4ff'; g.shadowColor = red ? '#ff1226' : '#1e7dff'; g.shadowBlur = h * 0.11;
    FACES[name](g, w, h);
    g.shadowBlur = 0; g.lineWidth = h * 0.018; g.strokeStyle = red ? '#ffe0dc' : '#d8f1ff';
    FACES[name](g, w, h);
  };
}

export function createRobot(track) {
  const worn = wornShell(); Object.values(worn).forEach(track);
  const shell = track(new THREE.MeshPhysicalMaterial({ ...worn, color: '#eef1f4', roughness: 0.72, metalness: 0, clearcoat: 0.55, clearcoatRoughness: 0.2, vertexColors: true }));
  const dark = track(new THREE.MeshStandardMaterial({ color: '#15181c', roughness: 0.46, metalness: 0.6, normalMap: track(castMetal()), vertexColors: true }));
  const glow = track(new THREE.MeshStandardMaterial({ color: '#06121f', emissive: BLUE, emissiveIntensity: 2.6, roughness: 0.4 }));

  // ---------- skeleton ----------
  const root = new THREE.Group();
  const bones = {};
  const bone = (name, parent, x, y, z) => {
    const b = new THREE.Bone();
    b.name = name; b.position.set(x, y, z);
    (parent ? bones[parent] : root).add(b);
    bones[name] = b;
  };
  bone('hips', null, 0, HIP_Y, 0);
  bone('spine', 'hips', 0, 0.13, 0);
  bone('head', 'spine', 0, 0.57, 0);
  for (const [n, k] of [['L', -1], ['R', 1]]) {
    bone('arm' + n, 'spine', k * 0.285, 0.44, 0);
    bone('fore' + n, 'arm' + n, 0, -0.30, 0);
    bone('thigh' + n, 'hips', k * 0.115, 0, 0);
    bone('shin' + n, 'thigh' + n, 0, -THIGH, 0);
    bone('foot' + n, 'shin' + n, 0, -SHIN, 0);
  }
  root.updateMatrixWorld(true);
  const order = Object.values(bones);

  // ---------- parts ----------
  const batches = { shell: new Batch(true), dark: new Batch(true), glow: new Batch(true) };
  const m = new THREE.Matrix4(), q = new THREE.Quaternion(), e = new THREE.Euler();
  const add = (kind, name, geo, x, y, z, rx = 0, ry = 0, rz = 0, color) => {
    m.compose(new THREE.Vector3(x, y, z), q.setFromEuler(e.set(rx, ry, rz)), new THREE.Vector3(1, 1, 1));
    m.premultiply(bones[name].matrixWorld);
    batches[kind].add(geo, m, color, order.indexOf(bones[name]));
  };
  const H = Math.PI / 2;
  const bolts = (name, w, h, z, x = 0, y = 0) => {
    for (const a of [-1, 1]) for (const b of [-1, 1]) add('dark', name, tube(0.0065, 0.008, 8), x + a * w, y + b * h, z, H);
  };

  // hips
  add('dark', 'hips', box(0.30, 0.13, 0.19, 0.03), 0, 0.05, 0);
  add('dark', 'hips', box(0.12, 0.14, 0.15, 0.03), 0, -0.03, 0);
  add('glow', 'hips', box(0.11, 0.011, 0.01, 0.004), 0, 0.075, -0.097);
  // torso
  add('shell', 'spine', box(0.44, 0.40, 0.29, 0.045), 0, 0.27, 0);
  add('shell', 'spine', box(0.39, 0.12, 0.25, 0.04), 0, 0.07, 0);
  add('dark', 'spine', box(0.295, 0.275, 0.02, 0.012), 0, 0.29, -0.143);
  for (const k of [-1, 1]) {
    add('glow', 'spine', box(0.008, 0.25, 0.010, 0.003), k * 0.221, 0.27, -0.10);
    add('glow', 'spine', box(0.008, 0.25, 0.010, 0.003), k * 0.221, 0.27, 0.10);
  }
  bolts('spine', 0.185, 0.16, -0.146, 0, 0.27);
  // back: panel seam, cooling vents, status light
  add('shell', 'spine', box(0.34, 0.30, 0.03, 0.014), 0, 0.28, 0.142, 0, 0, 0, '#dfe4e9');
  for (let i = 0; i < 4; i++) add('dark', 'spine', box(0.17, 0.011, 0.01, 0.004), 0, 0.165 + i * 0.021, 0.156);
  bolts('spine', 0.15, 0.13, 0.157, 0, 0.28);
  add('glow', 'spine', box(0.20, 0.010, 0.008, 0.003), 0, 0.062, 0.127);
  // neck and head
  add('dark', 'head', tube(0.062, 0.09), 0, -0.065, 0);
  add('dark', 'head', tube(0.09, 0.03), 0, -0.03, 0);
  add('shell', 'head', box(0.47, 0.34, 0.32, 0.075), 0, 0.15, 0);
  add('dark', 'head', box(0.405, 0.272, 0.03, 0.045), 0, 0.15, -0.151);
  for (const k of [-1, 1]) {
    add('dark', 'head', tube(0.088, 0.035, 28), k * 0.244, 0.155, 0, 0, 0, H);
    add('glow', 'head', ring(0.058, 0.0085), k * 0.262, 0.155, 0, 0, H);
    add('dark', 'head', tube(0.034, 0.02, 20), k * 0.262, 0.155, 0, 0, 0, H);
  }
  add('dark', 'head', box(0.20, 0.012, 0.05, 0.005), 0, 0.319, 0.02);
  add('glow', 'head', box(0.13, 0.009, 0.008, 0.003), 0, 0.06, 0.158);
  // arms and legs
  for (const [n, k] of [['L', -1], ['R', 1]]) {
    add('dark', 'arm' + n, box(0.115, 0.115, 0.14, 0.04), 0, 0, 0);
    add('glow', 'arm' + n, ring(0.044, 0.006), k * 0.058, 0, 0, 0, H);
    add('shell', 'arm' + n, box(0.105, 0.185, 0.125, 0.026), 0, -0.145, 0);
    add('dark', 'fore' + n, tube(0.047, 0.10), 0, 0, 0, 0, 0, H);
    add('shell', 'fore' + n, box(0.098, 0.20, 0.115, 0.026), 0, -0.145, 0);
    add('glow', 'fore' + n, box(0.006, 0.13, 0.008, 0.002), k * 0.050, -0.145, 0.03);
    add('dark', 'fore' + n, tube(0.030, 0.05), 0, -0.262, 0);
    add('dark', 'fore' + n, box(0.062, 0.078, 0.078, 0.022), 0, -0.315, 0);
    for (let i = 0; i < 3; i++) add('dark', 'fore' + n, box(0.044, 0.052, 0.018, 0.008), -k * 0.010, -0.362, -0.026 + i * 0.026, 0, 0, k * 0.45);
    bolts('fore' + n, 0.034, 0.078, 0.058, 0, -0.145);

    add('dark', 'thigh' + n, tube(0.068, 0.13), 0, 0, 0, 0, 0, H);
    add('shell', 'thigh' + n, box(0.145, 0.29, 0.155, 0.032), 0, -0.195, -0.012);
    add('dark', 'thigh' + n, box(0.105, 0.24, 0.035, 0.014), 0, -0.195, 0.060);
    add('glow', 'thigh' + n, box(0.006, 0.20, 0.009, 0.002), k * 0.0735, -0.195, 0.02);
    add('dark', 'shin' + n, tube(0.056, 0.125, 24), 0, 0, 0, 0, 0, H);
    add('glow', 'shin' + n, ring(0.034, 0.006), k * 0.064, 0, 0, 0, H);
    add('shell', 'shin' + n, box(0.135, 0.27, 0.145, 0.030), 0, -0.195, -0.008, 0, 0, 0, '#ece5da');
    add('dark', 'shin' + n, box(0.095, 0.22, 0.032, 0.012), 0, -0.195, 0.058);
    add('glow', 'shin' + n, box(0.006, 0.17, 0.009, 0.002), k * 0.0685, -0.195, 0.02);
    add('dark', 'foot' + n, tube(0.040, 0.11), 0, 0, 0, 0, 0, H);
    add('shell', 'foot' + n, box(0.150, 0.082, 0.225, 0.034), 0, -0.064, -0.055, 0, 0, 0, '#cdbda8');
    add('dark', 'foot' + n, box(0.140, 0.062, 0.095, 0.020), 0, -0.070, 0.055);
    add('dark', 'foot' + n, box(0.152, 0.026, 0.290, 0.011), 0, -0.117, -0.025);
  }

  const skeleton = new THREE.Skeleton(order);
  const body = [];
  for (const [kind, mat] of [['shell', shell], ['dark', dark], ['glow', glow]]) {
    const mesh = new THREE.SkinnedMesh(track(batches[kind].build()), mat);
    mesh.bind(skeleton, new THREE.Matrix4());
    mesh.castShadow = kind !== 'glow'; mesh.receiveShadow = true; mesh.frustumCulled = false;
    root.add(mesh); body.push(mesh);
  }

  // ---------- screens ----------
  const face = canvasTexture(512, 340, drawFace('happy'));
  const chest = canvasTexture(256, 256, (g, w, h) => {
    const bg = g.createLinearGradient(0, 0, w, h); bg.addColorStop(0, '#07101c'); bg.addColorStop(1, '#020409');
    g.fillStyle = bg; g.fillRect(0, 0, w, h);
    g.fillStyle = '#6cc4ff'; g.shadowColor = '#1e7dff'; g.shadowBlur = 18;
    g.font = '700 78px system-ui, sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle';
    g.fillText('AI', w / 2, h / 2);
  });
  const screen = (tex, w, h, parent, y, z) => {
    const mat = track(new THREE.MeshBasicMaterial({ map: track(tex), color: new THREE.Color(1.8, 1.8, 1.8) }));
    const p = new THREE.Mesh(track(new THREE.PlaneGeometry(w, h)), mat);
    p.position.set(0, y, z); p.rotation.y = Math.PI;
    bones[parent].add(p);
  };
  screen(face.texture, 0.365, 0.235, 'head', 0.15, -0.1668);
  screen(chest.texture, 0.265, 0.245, 'spine', 0.29, -0.1538);
  // The wolf on the back is what the player looks at for the whole run.
  const logoMat = track(new THREE.MeshStandardMaterial({ color: '#1a1e24', transparent: true, opacity: 0, roughness: 0.5, polygonOffset: true, polygonOffsetFactor: -2 }));
  new THREE.TextureLoader().load(new URL('./assets/wolf.png', import.meta.url).href, (t) => { logoMat.alphaMap = track(t); logoMat.opacity = 1; logoMat.needsUpdate = true; }, undefined, () => {});
  const logo = new THREE.Mesh(track(new THREE.PlaneGeometry(0.135, 0.135)), logoMat);
  logo.position.set(0, 0.335, 0.1585);
  bones.spine.add(logo);

  // ---------- things it can put on ----------
  const capParts = new Batch(); gradCap(capParts);
  const cap = new THREE.Mesh(track(capParts.build()), track(new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.75 })));
  cap.position.set(0, 0.375, 0.01); cap.rotation.set(0.07, 0.5, 0.05); cap.scale.setScalar(1.22); cap.castShadow = true; cap.visible = false; bones.head.add(cap);
  const aura = new THREE.Mesh(track(new THREE.SphereGeometry(1.12, 32, 22)), track(new THREE.ShaderMaterial({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, uniforms: { uC: { value: new THREE.Color() } },
    vertexShader: 'varying float f; void main(){ vec3 n = normalize(normalMatrix * normal); vec4 p = modelViewMatrix * vec4(position, 1.0); f = pow(1.0 - abs(dot(n, normalize(-p.xyz))), 2.6); gl_Position = projectionMatrix * p; }',
    fragmentShader: 'uniform vec3 uC; varying float f; void main(){ gl_FragColor = vec4(uC * f, 1.0); }' })));
  aura.position.y = 1; aura.frustumCulled = false; root.add(aura);

  // ---------- poses ----------
  const B = bones;
  const pose = { stride: 0, jump: 0, slide: 0, fall: 0, lean: 0, bow: 0 };
  let bowT = 0, pack = false;
  let phase = 0, mood = 'happy';
  const mix = THREE.MathUtils.lerp;
  const ease = (v, target, rate, dt) => v + (target - v) * (1 - Math.exp(-rate * dt));

  function setMood(name) { const n = pack && (name === 'happy' || name === 'wow') ? 'wolf' : name; if (n !== mood) { mood = n; face.redraw(drawFace(n, pack)); } }

  /* mode: idle | run | crashed.  s: the game state from sim.js */
  function update(dt, mode, s) {
    const air = mode === 'run' && !s.onGround, slide = mode === 'run' && s.onGround && s.slideT > 0;
    pose.stride = ease(pose.stride, mode === 'run' && !air && !slide ? 1 : 0, 14, dt);
    pose.jump = ease(pose.jump, air ? 1 : 0, 16, dt);
    pose.slide = ease(pose.slide, slide ? 1 : 0, 18, dt);
    pose.fall = ease(pose.fall, mode === 'crashed' ? 1 : 0, 9, dt);
    pose.lean = ease(pose.lean, mode === 'run' ? THREE.MathUtils.clamp(-s.vx * 0.030, -0.34, 0.34) : 0, 14, dt);
    const fast = Math.min(1, (s.speed - 14) / 24);
    phase += dt * Math.PI * 2 * (1.55 + fast * 0.55);
    const t = performance.now() / 1000;
    const S = pose.stride, J = pose.jump, D = pose.slide, F = pose.fall;
    const idle = Math.max(0, 1 - S - J - D - F);
    if (bowT > 0) { bowT -= dt; if (bowT <= 0) setMood('happy'); }
    pose.bow = ease(pose.bow, bowT > 0 && mode === 'idle' ? 1 : 0, 8, dt);
    const A = pose.bow;

    let drop = 0;  // how far the lower foot is from the hips: keeps soles on the ground, never under it
    for (const [n, off] of [['L', 0], ['R', Math.PI]]) {
      const p = phase + off, swing = Math.sin(p), fwd = Math.cos(p);
      const first = n === 'L';
      const hip = S * (0.22 + 0.80 * swing) + J * (first ? 1.25 : 0.25) + D * (first ? 1.50 : 1.15) + F * (first ? 0.9 : 0.5);
      const knee = S * (0.28 + 1.45 * Math.max(0, fwd) ** 1.3) + J * (first ? 1.55 : 1.15) + D * (first ? 0.18 : 1.75) + F * 0.7;
      B['thigh' + n].rotation.set(hip, 0, 0);
      B['shin' + n].rotation.set(-knee, 0, 0);
      const ankle = -hip + knee;                       // flat foot...
      B['foot' + n].rotation.set(S * THREE.MathUtils.clamp(ankle, -0.5, 0.35) + J * -0.35 + D * 0.15 + idle * ankle, 0, 0);
      const a = hip, b = hip - knee;
      drop = Math.max(drop, THIGH * Math.cos(a) + SHIN * Math.cos(b) + SOLE - 0.005);
      const arm = S * (-0.95 * swing) + J * (first ? 1.5 : -0.7) + D * (first ? -0.9 : 0.5) + F * 1.2 + idle * Math.sin(t * 1.6 + off) * 0.03;
      const out = (first ? -1 : 1) * (0.10 + J * 0.55 + D * 0.35 + F * 0.6);
      B['arm' + n].rotation.set(arm, 0, out);
      B['fore' + n].rotation.set(S * (1.45 - 0.25 * swing) + J * 0.7 + D * 0.5 + F * 0.5 + idle * 0.15, 0, 0);
      if (A > 0.001) {   // palms together in front of the chest
        const k = first ? -1 : 1;
        B['arm' + n].rotation.set(mix(arm, 0.62, A), 0, mix(out, k * 0.02, A)); B['fore' + n].rotation.set(mix(0.15, 1.95, A), 0, -k * 0.94 * A);
      }
    }
    const bounce = S * 0.055 * Math.abs(Math.cos(phase));
    const hipsY = mix(mix(drop + bounce, HIP_Y - 0.02, J), 0.27, D);
    B.hips.position.y = mix(hipsY, 0.50, F);
    B.hips.rotation.set(S * -0.16 + D * 0.72 + F * 0.95 + J * -0.12, S * 0.13 * Math.sin(phase), pose.lean);
    B.spine.rotation.set(D * 0.10 + S * -0.06, S * -0.26 * Math.sin(phase), pose.lean * 0.25);
    B.head.rotation.set(S * 0.17 - D * 0.55 - F * 0.3 + idle * Math.sin(t * 1.1) * 0.03, S * 0.12 * Math.sin(phase), -pose.lean * 0.9 + idle * Math.sin(t * 0.8) * 0.05);

    B.spine.rotation.x -= A * 0.16; B.head.rotation.x -= A * 0.24;
    const c = aura.material.uniforms.uC.value, glowK = 0.8 + Math.sin(t * 7) * 0.2;
    c.setRGB(0, 0, 0); if (s.shield) c.setRGB(1.9, 0.85, 0.16).multiplyScalar(glowK);
    if (s.magnetT > 0) { const m = glowK * Math.min(1, s.magnetT); c.r += 0.35 * m; c.g += 0.95 * m; c.b += 2.1 * m; }
    aura.visible = c.r + c.g + c.b > 0.01;

    root.position.set(s.x, mode === 'run' ? s.y : 0, F * 1.25);   // a crash knocks it back, clear of what it hit
    root.rotation.y = pose.lean * 0.5;
    root.visible = !(s.safeT > 0 && mode === 'run' && Math.floor(s.safeT * 11) % 2 === 0);
  }

  return {
    root, update, setMood, bones,
    bow() { bowT = 1.7; setMood('bow'); },
    wearCap() { cap.visible = true; },
    joinPack() { pack = true; bowT = 0; glow.emissive.set('#ff2a3c'); mood = ''; setMood('wolf'); },
  };
}
