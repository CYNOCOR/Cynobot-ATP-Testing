/* Cyno Run. games.js starts it from the chest menu; index.html here runs it alone, for testing.

     const run = start(element, { level: 'easy', sound: true, onStart, onCrash, onOver, onError });
     run.pause(); run.resume(); const { score, metres, batteries, secrets } = run.stop();

   sim.js holds the rules, world.js the place, props.js the obstacles, robot.js Cynobot.
   Works offline: every file is next to this one. */
import * as THREE from 'three';
import { HDRLoader } from 'three/addons/loaders/HDRLoader.js';
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';
import { createSim } from './sim.js';
import { createWorld } from './world.js';
import { createProps } from './props.js';
import { createRobot } from './robot.js';
import { createSound } from './sound.js';
import { createSecrets, SECRETS } from './secrets.js';

const ASSETS = new URL('./assets/', import.meta.url).href;
const TIERS = [
  { name: 'high', dpr: 1.5, samples: 4, bloom: true, shadow: 2048 },
  { name: 'medium', dpr: 1, samples: 2, bloom: true, shadow: 1024 },
  { name: 'low', dpr: 1, samples: 0, bloom: false, shadow: 1024, plain: true },
  { name: 'lowest', dpr: 0.75, samples: 0, bloom: false, shadow: 0, plain: true },
];
const { clamp, lerp, smoothstep } = THREE.MathUtils;

export function start(el, opts = {}) {
  const sim = createSim({ level: opts.level, seed: opts.seed });
  const s = sim.state;
  const sfx = createSound(opts.sound !== false);

  el.classList.add('r3');
  el.innerHTML = `
    <canvas></canvas><div class="r3-shade"></div><div class="r3-hit"></div>
    <div class="r3-hud" hidden>
      <div class="r3-dist"><b>0</b><span>m</span></div>
      <div class="r3-chip"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 3h6v2h1.5A1.5 1.5 0 0 1 18 6.500V20a1.500 1.500 0 0 1-1.500 1.500h-9A1.500 1.500 0 0 1 6 20V6.500A1.500 1.500 0 0 1 7.500 5H9zM12.800 8.500 9 14h2.600l-.600 4 4-5.700h-2.700z"/></svg><b>0</b></div>
      <div class="r3-lives" aria-label="Lives"></div>
    </div>
    <div class="r3-pops"></div>
    <div class="r3-find" role="status"></div>
    <div class="r3-start" hidden><button type="button">Tap to run</button>
      <p><span>Swipe to change lane</span><span>Swipe up to jump</span><span>Swipe down to slide</span></p></div>
    <div class="r3-count" hidden></div>
    <div class="r3-load"><i></i><span>Loading</span></div>`;
  const $ = (q) => el.querySelector(q);
  const canvas = $('canvas'), hud = $('.r3-hud'), countEl = $('.r3-count'), startEl = $('.r3-start'), pops = $('.r3-pops'), loadEl = $('.r3-load'), findEl = $('.r3-find');
  const distEl = $('.r3-dist b'), batEl = $('.r3-chip b'), livesEl = $('.r3-lives');
  livesEl.innerHTML = '<i></i>'.repeat(s.lives);

  // ---------- renderer ----------
  const owned = new Set();
  const track = (x) => { owned.add(x); return x; };
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance', stencil: false });
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 0.9;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;
  const scene = new THREE.Scene();
  scene.fog = new THREE.Fog(new THREE.Color(0.98, 0.64, 0.45), 60, 228);
  scene.environmentIntensity = 0.42;
  const camera = new THREE.PerspectiveCamera(56, 1, 0.1, 1600);

  const sun = new THREE.DirectionalLight('#ffb878', 7.0);
  sun.position.set(-30, 19, -17); sun.target.position.set(0, 0, -12);
  sun.castShadow = true;
  Object.assign(sun.shadow.camera, { left: -30, right: 22, top: 24, bottom: -20, near: 1, far: 95 });
  sun.shadow.bias = -0.0004; sun.shadow.normalBias = 0.03; sun.shadow.radius = 2.2;
  const bounce = new THREE.DirectionalLight('#a9c8ff', 1.15);   // cool sky light on the side we see
  bounce.position.set(7, 9, 14);
  scene.add(sun, sun.target, bounce);

  // ---------- picture quality ----------
  const forced = TIERS.findIndex((t) => t.name === opts.quality);
  let tier = Math.max(0, forced), composer = null, bloom = null, W = 1, H = 1, stale = false;   // stale: redraw once even while paused
  function applyTier() {
    const t = TIERS[tier];
    if (composer) { composer.passes.forEach((p) => p.dispose()); composer.dispose(); composer = null; }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, t.dpr));
    world.setExtras(!t.plain);
    sun.castShadow = t.shadow > 0;
    if (t.shadow && sun.shadow.mapSize.x !== t.shadow) { sun.shadow.mapSize.set(t.shadow, t.shadow); if (sun.shadow.map) { sun.shadow.map.dispose(); sun.shadow.map = null; } }
    if (t.bloom) {
      composer = new EffectComposer(renderer, new THREE.WebGLRenderTarget(4, 4, { type: THREE.HalfFloatType, samples: t.samples }));
      composer.addPass(new RenderPass(scene, camera));
      bloom = new UnrealBloomPass(new THREE.Vector2(4, 4), 0.30, 0.55, 1.5);
      composer.addPass(bloom); composer.addPass(new OutputPass());
    }
    resize();
  }
  function resize() {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return;   // hidden while Cynobot answers a question
    W = r.width; H = r.height; stale = true;
    renderer.setSize(W, H, false);
    camera.aspect = W / H; camera.updateProjectionMatrix();
    if (composer) { composer.setPixelRatio(renderer.getPixelRatio()); composer.setSize(W, H); }
    if (props) props.setPixelScale(renderer.getPixelRatio() * H / (2 * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2))));
  }
  const draw = () => (composer ? composer.render() : renderer.render(scene, camera));

  /* If the robot's PC can't keep up, step the picture down. If that doesn't help, something else
     is the limit (a 30 Hz screen, for example), so go back to the better picture and leave it. */
  const meter = { time: 0, frames: 0, before: 0, done: forced >= 0 };
  function watchSpeed(raw) {
    if (meter.done || mode !== 'run' || raw > 0.25) return;
    meter.time += raw; meter.frames++;
    if (meter.time < 2.5) return;
    const avg = meter.time / meter.frames;
    meter.time = meter.frames = 0;
    if (meter.before && avg > meter.before * 0.92) { tier = Math.max(0, tier - 1); meter.done = true; applyTier(); return; }
    meter.before = 0;
    if (avg > 0.0215 && tier < TIERS.length - 1) { meter.before = avg; tier++; applyTier(); }
  }

  // ---------- game flow ----------
  let mode = 'load'; // load | ready | count | run | crashed | paused | over
  let world = null, props = null, robot = null, resumeTo = null, holdAtReady = false;
  let clock = 0, count = 0, shown = 0, crashT = 0, camT = 0, shake = 0, dip = 0, stepT = 0, stopped = false, roll = 0;
  const look = new THREE.Vector3();

  function setMode(m) {
    mode = m;
    startEl.hidden = m !== 'ready'; el.classList.toggle('waiting', m === 'ready');
    hud.hidden = m === 'load' || m === 'ready';
    if (m !== 'count' && m !== 'paused') countEl.hidden = true;
  }
  function countDown(secs) { count = secs; shown = 0; setMode('count'); }
  function pop(text, kind, ms = 700) {
    const v = new THREE.Vector3(s.x, s.y + 2.1, 0).project(camera), n = document.createElement('div');
    n.className = kind; n.textContent = text;
    n.style.left = `${(v.x * 0.5 + 0.5) * W}px`; n.style.top = `${(0.5 - v.y * 0.5) * H}px`;
    n.style.animationDuration = `${ms}ms`; pops.appendChild(n); setTimeout(() => n.remove(), ms);
  }
  let hudKey = '';
  function syncHud() {
    const key = `${sim.metres()}|${s.batteries}|${s.lives}`;
    if (key === hudKey) return;
    hudKey = key;
    distEl.textContent = sim.metres(); batEl.textContent = s.batteries;
    [...livesEl.children].forEach((n, i) => n.classList.toggle('lost', i >= s.lives));
  }
  // ---------- easter eggs (secrets.js has the list) ----------
  let findTimer = null;
  const secrets = createSecrets((x, n) => {
    findEl.innerHTML = `<small>${x.group} secret ${n} of ${SECRETS.length}</small><b></b><span></span>`;
    findEl.querySelector('b').textContent = x.name; findEl.querySelector('span').textContent = x.note;
    findEl.classList.add('show'); clearTimeout(findTimer); findTimer = setTimeout(() => findEl.classList.remove('show'), 3600);
    sfx.secret();
  });
  const result = () => ({ ...sim.result(), secrets: secrets.list() });
  let taps = [];
  function tapRobot() {
    const now = performance.now();
    taps = taps.filter((t) => now - t < 3200); taps.push(now);
    if (taps.length >= 5 && !secrets.has('pack')) { robot.joinPack(); sfx.howl(); pop('Awoooo!', 'good', 1900); secrets.find('pack'); return; }
    if (secrets.has('pack')) return;
    robot.bow(); sfx.ayubowan(); if (taps.length === 1) pop('ආයුබෝවන් · வணக்கம்', 'hello', 1900);
    secrets.find('ayubowan');
  }
  const ray = new THREE.Raycaster(), reach = new THREE.Box3(new THREE.Vector3(-0.42, 0, -0.35), new THREE.Vector3(0.42, 2, 0.35)), point = new THREE.Vector2(), spot = new THREE.Vector3();
  function onRobot(e) {
    const q = el.getBoundingClientRect();
    ray.setFromCamera(point.set(((e.clientX - q.left) / q.width) * 2 - 1, 1 - ((e.clientY - q.top) / q.height) * 2), camera);
    return Boolean(ray.ray.intersectBox(reach, spot));
  }

  const on = {
    special(e) {
      props.puff('spark', e.x, e.y, 0, 26, { gradcap: '#7fb4ff', thambili: '#ffa13c', wolf: '#bfe0ff' }[e.kind], 5, 4.5);
      if (e.kind === 'gradcap') { robot.wearCap(); pop('+50', 'good'); } else if (e.kind === 'wolf') sfx.howl(); else pop('One free hit', 'good');
      if (!secrets.find(e.kind)) sfx.secret();
    },
    shielded() { sfx.shielded(); shake = 0.5; props.puff('spark', s.x, 1.1, -0.2, 30, '#ffa13c', 7, 6); pop('Saved by thambili!', 'good', 1100); },
    jump() { sfx.jump(); props.puff('dust', s.x, 0.05, 0.1, 7, '#c9b49a', 2.4, 1.2); },
    land(e) { dip = e.hard ? 0.26 : 0.13; sfx.land(); props.puff('dust', s.x, 0.05, 0, e.hard ? 14 : 8, '#c9b49a', 3.4, 1.3); },
    swipe() { sfx.swipe(); },
    slide() { sfx.slide(); },
    drop() { sfx.slide(); },
    stumble() { sfx.bump(); shake = 0.35; props.puff('spark', s.x, 1.1, 0, 14, '#ffb45a', 5, 3); pop('Careful!', 'warn'); },
    near() { sfx.near(); pop('Close!', 'near'); },
    battery(e) { sfx.battery(e.combo - 1); props.puff('spark', e.x, e.y, 0, 9, '#5dff9a', 3.6, 3.2); if (e.combo % 5 === 0) pop(`${e.combo} in a row`, 'good'); },
    crash(e) {
      sfx.crash(); shake = 0.9; crashT = 1.25; robot.setMood('dizzy');
      props.puff('spark', s.x, 1.1, -0.3, 34, '#ffae42', 8, 7); props.puff('dust', s.x, 0.2, 0, 22, '#c9b49a', 5, 2.4);
      setMode('crashed');
      if (e.lives > 0 && opts.onCrash) opts.onCrash(e.lives);
    },
  };

  function update(dt) {
    clock += dt;
    let dz = 0;
    if (mode === 'count') {
      count -= dt;
      const n = Math.ceil(count / 0.65);
      if (n !== shown && n > 0) { shown = n; countEl.hidden = false; countEl.textContent = n; countEl.style.animation = 'none'; void countEl.offsetWidth; countEl.style.animation = ''; sfx.tick(); }
      if (count <= 0) { setMode('run'); sfx.go(); robot.setMood('happy'); }
    } else if (mode === 'run') {
      const before = s.travelled;
      for (const e of sim.advance(dt)) on[e.type]?.(e);
      dz = s.travelled - before;
      if (sim.metres() >= 94) secrets.find('dial94');
      if (sim.metres() >= 404) secrets.find('notfound');
      if (s.batteries >= 22) secrets.find('class22');
      // feet kicking up grit, sparks from a slide
      stepT += dt;
      if (mode === 'run' && s.onGround && stepT > (s.slideT > 0 ? 0.02 : 0.15)) {
        stepT = 0;
        if (s.slideT > 0) props.puff('spark', s.x, 0.08, 0.1, 2, '#ffb45a', 2.5, 2);
        else props.puff('dust', s.x, 0.03, 0.25, 1, '#b9a58c', 0.8, 0.7);
      }
    } else if (mode === 'crashed') {
      crashT -= dt;
      if (crashT <= 0) {
        if (s.lives > 0) { sim.recover(); robot.setMood('wow'); countDown(1.95); }
        else { setMode('over'); findEl.classList.remove('show'); opts.onOver && opts.onOver(result()); }
      }
    }
    camT = clamp(camT + dt * (mode === 'ready' ? -3 : 0.85), 0, 1);
    shake = Math.max(0, shake - dt * 2.2); dip *= Math.exp(-dt * 8);
    world.update(s.travelled, clock, camT < 0.98);
    props.update(dt, s, dz);
    robot.update(dt, mode === 'run' ? 'run' : mode === 'crashed' || mode === 'over' ? 'crashed' : 'idle', s);
    moveCamera(dt);
    syncHud();
  }

  function moveCamera(dt) {
    const tall = clamp(1.1 - camera.aspect, 0, 0.6), t = smoothstep(camT, 0, 1);
    const fast = clamp((s.speed - sim.level.speed) / (sim.level.max - sim.level.speed), 0, 1);
    // Ready: in front of Cynobot, so you meet the face. Then swing round behind and give chase.
    const swing = Math.sin(clock * 0.35) * 0.28 - 0.42, angle = lerp(Math.PI + swing, 0, t), dist = lerp(3.3 + tall * 1.3, 4.9 + tall * 2.6, t);
    const height = lerp(1.45, 2.75 + tall * 0.9 + s.y * 0.30 - dip, t);
    camera.position.set(Math.sin(angle) * dist + s.x * lerp(1, 0.72, t) + (Math.random() - 0.5) * shake * 0.22, height + (Math.random() - 0.5) * shake * 0.18, Math.cos(angle) * dist);
    look.set(s.x * lerp(1, 0.55, t), lerp(1.06, 1.05 + s.y * 0.2, t), lerp(0, -7, t));
    camera.lookAt(look);
    roll += (clamp(-s.vx * 0.0045, -0.05, 0.05) * t - roll) * (1 - Math.exp(-dt * 8));
    camera.rotation.z += roll;
    const fov = lerp(46, 54 + tall * 18 + fast * 9, t);
    if (Math.abs(fov - camera.fov) > 0.02) { camera.fov = fov; camera.updateProjectionMatrix(); }
  }

  // ---------- touch and keys ----------
  const hit = $('.r3-hit');
  let touch = null;
  function begin() { if (mode === 'ready') { sfx.unlock(); robot.setMood('wow'); countDown(1.95); opts.onStart && opts.onStart(); } }
  const act = (a) => { if (mode === 'run') sim.input(a); };
  function down(e) { sfx.unlock(); if (mode === 'ready') return onRobot(e) ? tapRobot() : begin(); touch = { id: e.pointerId, x: e.clientX, y: e.clientY }; try { hit.setPointerCapture(e.pointerId); } catch (err) {} }
  function move(e) {
    if (!touch || touch.id !== e.pointerId) return;
    const dx = e.clientX - touch.x, dy = e.clientY - touch.y;
    if (Math.hypot(dx, dy) < 26) return;
    act(Math.abs(dx) > Math.abs(dy) ? (dx < 0 ? 'left' : 'right') : dy < 0 ? 'jump' : 'slide');
    touch = { id: e.pointerId, x: e.clientX, y: e.clientY, used: true, blocked: true };
    touch = null;  // one move per swipe
  }
  function up(e) {
    if (!touch || touch.id !== e.pointerId) return;
    touch = null;
    const r = el.getBoundingClientRect(), x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;  // a plain tap works too
    act(x < 0.3 ? 'left' : x > 0.7 ? 'right' : y > 0.75 ? 'slide' : 'jump');
  }
  const KEYS = { ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'jump', ArrowDown: 'slide', ' ': 'jump' };
  function key(e) { const a = KEYS[e.key]; if (!a) return; e.preventDefault(); if (mode === 'ready') begin(); else if (!e.repeat) act(a); }
  hit.addEventListener('pointerdown', down); hit.addEventListener('pointermove', move); hit.addEventListener('pointerup', up);
  const cancel = () => { touch = null; };
  hit.addEventListener('pointercancel', cancel);
  startEl.querySelector('button').addEventListener('click', begin);
  window.addEventListener('keydown', key);

  // ---------- loop ----------
  let raf = 0, last = 0;
  function frame(now) {
    if (stopped) return;
    raf = requestAnimationFrame(frame);
    const raw = (now - last) / 1000; last = now;
    if (document.hidden || raw <= 0) return;
    if (mode === 'paused') { if (stale) { stale = false; draw(); } return; }
    update(Math.min(0.05, raw)); stale = false;
    draw();
    watchSpeed(raw);
  }
  const ro = new ResizeObserver(resize);

  (async () => {
    const texLoader = new THREE.TextureLoader().setPath(ASSETS), aniso = Math.min(8, renderer.capabilities.getMaxAnisotropy());
    const load = async (file, srgb) => {
      const t = track(await texLoader.loadAsync(file));
      t.wrapS = t.wrapT = THREE.RepeatWrapping; t.anisotropy = aniso;
      if (srgb) t.colorSpace = THREE.SRGBColorSpace;
      return t;
    };
    world = await createWorld(scene, renderer, track, () => new HDRLoader().setPath(ASSETS).loadAsync('sky.hdr'), load);
    if (stopped) return release();
    props = createProps(scene, track, world.photo, await load('wolf.png'));
    robot = createRobot(track);
    scene.add(robot.root);
    applyTier(); ro.observe(el);
    update(0.001);
    // Prepare every material now, for the same target it is drawn to, so nothing stutters mid-run.
    const samples = props.samples();
    samples.position.z = -20; scene.add(samples);
    renderer.setRenderTarget(composer ? composer.renderTarget1 : null);
    await renderer.compileAsync(scene, camera);
    renderer.setRenderTarget(null);
    if (stopped) return release();
    draw(); scene.remove(samples); draw();
    loadEl.remove();
    setMode('ready');
    opts.onReady && opts.onReady();
    if (holdAtReady) { resumeTo = 'ready'; mode = 'paused'; }
    last = performance.now();
    raf = requestAnimationFrame(frame);
  })().catch((err) => {
    console.error('Cyno Run could not start', err);
    loadEl.textContent = 'The 3D game could not start on this screen.';
    opts.onError && opts.onError(err);
  });

  function release() {
    composer?.passes.forEach((p) => p.dispose()); composer?.dispose();
    owned.forEach((x) => x.dispose && x.dispose()); owned.clear();
    renderer.dispose(); renderer.forceContextLoss();   // browsers allow only a few at once
  }

  return {
    pause() {
      if (mode === 'load') { holdAtReady = true; return; }
      if (!['ready', 'count', 'run', 'crashed'].includes(mode)) return;
      resumeTo = mode; mode = 'paused'; touch = null;
      if (resumeTo === 'run' || resumeTo === 'count') { countEl.hidden = false; countEl.textContent = 'Paused'; }
    },
    resume() {
      holdAtReady = false;
      if (mode !== 'paused' || !resumeTo) return;
      const to = resumeTo; resumeTo = null; last = performance.now();
      if (to === 'run' || to === 'count') countDown(1.95); else setMode(to);   // a short count, to find your place again
    },
    stop() {
      if (!stopped) {
        stopped = true; cancelAnimationFrame(raf); ro.disconnect(); window.removeEventListener('keydown', key); sfx.close();
        if (mode !== 'load') release();
      }
      clearTimeout(findTimer);
      return result();
    },
    state: () => ({ mode, tier: TIERS[tier].name, speed: s.speed, lives: s.lives, ...result() }),
    debug: { sim, renderer, scene, camera, sun, begin, get bloom() { return bloom; }, get composer() { return composer; }, draw, update, get pace() { return tier; }, setTier(n) { tier = n; meter.done = true; applyTier(); } },
  };
}
