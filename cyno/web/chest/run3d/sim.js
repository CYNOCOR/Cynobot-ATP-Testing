/* Cyno Run rules: lanes, jumps, obstacles, scoring. No graphics and no browser calls in here,
   so tests/run3d_bot.mjs can play thousands of metres in Node.

   The robot stands still at z = 0 and the world moves towards +z. Distances are in metres. */

export const LANE_X = [-2.5, 0, 2.5];
export const LEVELS = {
  easy: { lives: 3, speed: 15, accel: 0.24, max: 32, beamAfter: 45, movingAfter: 110, gap: 1.2 },
  normal: { lives: 1, speed: 19, accel: 0.36, max: 40, beamAfter: 20, movingAfter: 50, gap: 0.98 },
};
export const GRAVITY = 36;
export const JUMP_V = 12.2;
export const SLIDE_SECS = 0.68;
export const SPAWN_Z = -150;
export const TRAIN = { halfWidth: 1.02, height: 3.0 };
export const BARRIER_TOP = 0.82;   // jump higher than this
export const BEAM_BOTTOM = 1.18;   // slide lower than this
const STAND = 1.9, SLIDING = 0.86, HALF_BODY = 0.28;
const STEP = 1 / 120;
/* Rare finds. thambili: one free hit. wolf: batteries fly to you for a while. gradcap: bonus points. */
export const SPECIALS = ['gradcap', 'thambili', 'wolf'];
export const MAGNET_SECS = 8, CAP_BONUS = 50;

// Small seeded generator, so a run can be replayed exactly.
function rng(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function createSim({ level = 'easy', seed = (Math.random() * 2 ** 32) >>> 0 } = {}) {
  const L = LEVELS[level] || LEVELS.easy;
  const random = rng(seed);
  const rand = (lo, hi) => lo + random() * (hi - lo);
  const pick = (a) => a[Math.floor(random() * a.length)];

  const s = {
    speed: L.speed, travelled: 0, batteries: 0, lives: L.lives, combo: 0, comboT: 0, time: 0,
    lane: 1, prevLane: 1, x: 0, vx: 0, y: 0, vy: 0, onGround: true,
    slideT: 0, jumpBuf: 0, slideBuf: 0, safeT: 0, stumbleT: 0,
    obstacles: [], pickups: [], nextWave: 0,
    shield: false, magnetT: 0, bonus: 0, nextSpecial: 110, specialNo: Math.floor(random() * 3),
  };
  let nextId = 1, acc = 0, events = [];
  const emit = (type, data) => events.push({ type, ...data });

  const metres = () => Math.floor(s.travelled / 2);
  const result = () => ({ score: metres() + s.batteries * 10 + s.bonus, metres: metres(), batteries: s.batteries });

  // ---------- spawning ----------
  function addObstacle(kind, lane, z, len, extra = 0) {
    s.obstacles.push({ id: nextId++, kind, lane, x: LANE_X[lane], z, half: len / 2, extra, near: false, style: Math.floor(random() * 3) });
  }
  // An oncoming train gains on everything ahead of it. It only moves if its lane stays clear all the way.
  function addTrain(lane, front, len, wantMoving) {
    let extra = 0;
    if (wantMoving) {
      const e = rand(6, 10);
      const gain = (Math.abs(front) / (s.speed + e)) * e;
      const blocked = s.obstacles.some((o) => o.lane === lane && o.z - o.half < front + gain + 14);
      // Where the robot will be when it meets the train. A parked train there could leave no lane to move to.
      const meet = Math.abs(front) / (s.speed + e), from = -s.speed * (meet - 1.1), to = -s.speed * (meet + len / (s.speed + e) + 0.5);
      const boxedIn = s.obstacles.some((o) => o.extra || (o.kind === 'train' && o.z - o.half < from && o.z + o.half > to));
      if (!blocked && !boxedIn) extra = e;
    }
    addObstacle('train', lane, front - len / 2, len, extra);
    return extra > 0;
  }
  const addBarrier = (lane, z) => addObstacle('barrier', lane, z, 0.5);
  const addBeam = (lane, z) => addObstacle('beam', lane, z, 0.5);
  function addBattery(lane, z, y = 0.95) {
    s.pickups.push({ id: nextId++, lane, x: LANE_X[lane], y, base: y, z, t: random() * 6, pull: false });
  }
  const line = (lane, z, n, step = 3, y = 0.95) => { for (let i = 0; i < n; i++) addBattery(lane, z - i * step, y); };
  function arc(lane, z) {
    const reach = s.speed * (JUMP_V / GRAVITY);  // the arc follows the jump you really make at this speed
    for (let i = -2; i <= 2; i++) addBattery(lane, z + (i / 2) * reach * 0.8, 0.95 + (1 - (i / 2) ** 2) * 1.45);
  }

  function spawnWave() {
    const m = metres();
    const beams = m >= L.beamAfter, moving = m >= L.movingAfter;
    const z = SPAWN_Z;
    const open = pick([0, 1, 2]);
    const others = [0, 1, 2].filter((l) => l !== open);
    if (random() < 0.5) others.reverse();
    // Room to land and pick the next move. It grows with speed, so reaction time stays fair.
    const hop = s.speed * 0.85;
    const roll = random();
    let span;
    if (m >= s.nextSpecial) {
      s.pickups.push({ id: nextId++, kind: SPECIALS[s.specialNo++ % 3], lane: open, x: LANE_X[open], y: 1.15, base: 1.15, z: z + 7, t: 0, pull: false });
      s.nextSpecial = m + 130 + random() * 50;
    }
    if (roll < 0.28) {
      const len = pick([16, 22]);
      const mv = addTrain(others[0], z, len, moving && random() < 0.5);
      if (random() < 0.7) addBarrier(others[1], z - 5);
      line(open, z + 2, 5);
      span = len + (mv ? 14 : 4);
    } else if (roll < 0.52) {
      const len = pick([16, 22]);
      const mv = addTrain(others[0], z, len, moving && random() < 0.35);
      addTrain(others[1], z - 3, len, false);
      if (random() < 0.5) {
        if (beams && random() < 0.5) { addBeam(open, z - len * 0.5); line(open, z - len * 0.5 + 3, 3, 3, 0.55); } else { addBarrier(open, z - len * 0.5); arc(open, z - len * 0.5); }
      } else line(open, z, 6);
      span = len + (mv ? 16 : 6);
    } else if (roll < 0.78) {
      if (beams && random() < 0.65) {
        addBeam(others[0], z);
        addBarrier(others[1], z); arc(others[1], z);
        if (random() < 0.5) addBeam(open, z - hop);
        span = hop + 2;
      } else {
        addBarrier(others[0], z); arc(others[0], z);
        addBarrier(others[1], z);
        line(open, z + 2, 4);
        span = 8;
      }
    } else {
      addBarrier(open, z); arc(open, z);
      addBarrier(others[1], z - 6);
      if (beams) { addBeam(open, z - hop); line(open, z - hop + 3, 3, 3, 0.55); span = hop + 4; } else { addTrain(others[0], z - 14, 16, false); span = 30; }
    }
    s.nextWave = span + s.speed * rand(0.8, 1.15) * L.gap;
  }

  // ---------- input ----------
  function tryJump() {
    if (!s.onGround || s.jumpBuf <= 0) return;
    s.jumpBuf = 0; s.slideT = 0; s.onGround = false; s.vy = JUMP_V;
    emit('jump');
  }
  function input(action) {
    if (action === 'left' || action === 'right') {
      const next = Math.max(0, Math.min(2, s.lane + (action === 'left' ? -1 : 1)));
      if (next === s.lane) return;
      s.prevLane = s.lane; s.lane = next;
      emit('swipe', { dir: action === 'left' ? -1 : 1 });
    } else if (action === 'jump') {
      s.jumpBuf = 0.16; tryJump();
    } else if (action === 'slide') {
      if (s.onGround) { s.slideT = SLIDE_SECS; emit('slide'); } else { s.vy = Math.min(s.vy, -24); s.slideBuf = 0.35; emit('drop'); }
    }
  }

  // ---------- one fixed step ----------
  function crash(o) {
    if (s.shield) {                       // the coconut takes the hit
      s.shield = false; s.safeT = 1.4;
      s.obstacles = s.obstacles.filter((x) => x !== o);
      emit('shielded', { kind: o.kind });
      return false;
    }
    s.lives--;
    s.slideT = s.jumpBuf = s.slideBuf = 0;
    s.combo = 0;
    emit('crash', { id: o.id, kind: o.kind, lives: s.lives });
    return true;
  }
  function step(dt) {
    s.time += dt;
    s.speed = Math.min(L.max, s.speed + L.accel * dt);
    const dz = s.speed * dt;
    s.travelled += dz;
    for (const k of ['safeT', 'stumbleT', 'jumpBuf', 'slideBuf', 'slideT', 'comboT', 'magnetT']) s[k] = Math.max(0, s[k] - dt);
    if (!s.comboT) s.combo = 0;

    const px = s.x;
    s.x += (LANE_X[s.lane] - s.x) * (1 - Math.exp(-dt * 13));
    s.vx = (s.x - px) / dt;

    if (!s.onGround) {
      s.vy -= GRAVITY * dt;
      s.y += s.vy * dt;
      if (s.y <= 0) {
        emit('land', { hard: s.vy < -18 });
        s.y = 0; s.vy = 0; s.onGround = true;
        if (s.slideBuf > 0) { s.slideBuf = 0; s.slideT = SLIDE_SECS; emit('slide'); }
      }
    }
    if (s.jumpBuf > 0) tryJump();

    s.nextWave -= dz;
    if (s.nextWave <= 0) spawnWave();

    const sliding = s.slideT > 0 && s.onGround;
    const top = s.y + (sliding ? SLIDING : STAND);
    for (let i = s.obstacles.length - 1; i >= 0; i--) {
      const o = s.obstacles[i];
      const wasFront = o.z + o.half;
      o.z += (s.speed + o.extra) * dt;
      if (o.z - o.half > 14) { s.obstacles.splice(i, 1); continue; }
      if (s.safeT > 0) continue;
      const beside = Math.abs(s.x - o.x);
      const level = o.z + o.half > -HALF_BODY && o.z - o.half < HALF_BODY;
      if (level) {
        let hit = false;
        if (o.kind === 'train') hit = beside < TRAIN.halfWidth + HALF_BODY - 0.08 && s.y < TRAIN.height;
        else if (o.kind === 'barrier') hit = beside < 1.15 && s.y < BARRIER_TOP - 0.06;
        else hit = beside < 1.15 && top > BEAM_BOTTOM;
        if (hit) {
          // Brushing the side of a train bounces you back instead of ending the run.
          if (o.kind === 'train' && wasFront > 0.6 && s.prevLane !== s.lane && !s.stumbleT) {
            s.lane = s.prevLane; s.stumbleT = 0.55;
            emit('stumble');
          } else if (crash(o)) return;
          else continue;
        }
      }
      if (!o.near && o.z > 0.5 && o.z < 2.5 && beside < 1) {
        o.near = true;
        if (o.kind !== 'train') emit('near', { kind: o.kind });
      }
    }

    for (let i = s.pickups.length - 1; i >= 0; i--) {
      const p = s.pickups[i];
      p.t += dt; p.z += dz;
      const cy = s.y + (sliding ? 0.5 : 0.95);
      const d = Math.hypot(s.x - p.x, cy - p.y, p.z);
      if (!p.pull && (d < 1.6 || (s.magnetT > 0 && !p.kind && p.z > -11))) p.pull = true;
      if (p.pull) {
        const k = 1 - Math.exp(-dt * 20);
        p.x += (s.x - p.x) * k; p.y += (cy - p.y) * k; p.z += -p.z * k;
        if (d < 0.6 && p.kind) {
          if (p.kind === 'thambili') s.shield = true;
          else if (p.kind === 'wolf') s.magnetT = MAGNET_SECS;
          else s.bonus += CAP_BONUS;
          emit('special', { kind: p.kind, x: p.x, y: p.y });
          s.pickups.splice(i, 1);
          continue;
        }
        if (d < 0.6) {
          s.batteries++; s.combo++; s.comboT = 1.4;
          emit('battery', { combo: s.combo, x: p.x, y: p.y });
          s.pickups.splice(i, 1);
          continue;
        }
      }
      if (p.z > 12) s.pickups.splice(i, 1);
    }
  }

  return {
    state: s, level: L, seed, input, metres, result,
    /* Moves the game on by dt seconds and returns what happened. It stops at a crash. */
    advance(dt) {
      acc += Math.min(dt, 0.1);
      while (acc >= STEP) {
        acc -= STEP;
        step(STEP);
        if (events.some((e) => e.type === 'crash')) { acc = 0; break; }
      }
      const out = events; events = [];
      return out;
    },
    /* After losing a life: clear the way and give a moment of safety. */
    recover() {
      s.obstacles = s.obstacles.filter((o) => o.z + o.half < -55);
      s.y = s.vy = 0; s.onGround = true; s.safeT = 1.8;
      s.prevLane = s.lane;
    },
  };
}
