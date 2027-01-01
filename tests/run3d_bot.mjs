/* Plays Cyno Run's rules without graphics, to prove that runs are fair.

     node tests/run3d_bot.mjs [easy|normal]      40 runs per level, 90 seconds each

   The bot only reacts to what is on screen and needs 0.2 s between moves, like a quick visitor.
   When it crashes, the last 2.5 seconds are replayed with other moves. If none of them survives,
   the game made a pattern with no way through, and the test fails. */
import { createSim, LANE_X } from '../cyno/web/chest/run3d/sim.js';

export function botMove(s) {
  const ahead = (lane) => s.obstacles.filter((o) => o.lane === lane && o.z - o.half < 1).map((o) => ({ o, t: Math.max(0, -(o.z + o.half) / (s.speed + o.extra)) })).sort((a, b) => a.t - b.t);
  const cost = (lane) => {
    let c = Math.abs(lane - s.lane) * 0.12;
    for (const { o, t } of ahead(lane)) if (t < 3.2) c += (o.kind === 'train' ? 9 : 0.9) * (3.4 - t);
    return c;
  };
  const trainBeside = (lane) => ahead(lane).some(({ o, t }) => o.kind === 'train' && t < 0.42);
  const best = [0, 1, 2].sort((a, b) => cost(a) - cost(b))[0];
  if (best !== s.lane && s.onGround && s.slideT <= 0) {
    const next = s.lane + Math.sign(best - s.lane);
    const block = ahead(next).find(({ t }) => t < 0.3);
    if (!trainBeside(next) && !block) return next < s.lane ? 'left' : 'right';
  }
  const first = ahead(s.lane).find(({ o }) => o.kind !== 'train');
  if (first && Math.abs(s.x - LANE_X[s.lane]) < 1) {
    if (first.o.kind === 'barrier' && s.onGround && first.t < 0.24) return 'jump';
    if (first.o.kind === 'beam' && s.slideT <= 0.1 && first.t < (s.onGround ? 0.16 : 0.3)) return 'slide';
  }
  return null;
}

/* Is there any way past, starting from this moment? */
function escapable(level, saved) {
  let a = 12345;
  const r = () => ((a = (a * 16807) % 2147483647) / 2147483647);
  for (let n = 0; n < 1500; n++) {
    const sim = createSim({ level, seed: 1 });
    Object.assign(sim.state, structuredClone(saved), { nextWave: 1e9 });   // nothing new can arrive this soon
    let next = r() * 0.6, ok = true;
    for (let t = 0; t < 3.4 && ok; t += 1 / 60) {
      if (t >= next) { sim.input(['left', 'right', 'jump', 'slide'][Math.floor(r() * 4)]); next = t + 0.2 + r() * 0.8; }
      ok = !sim.advance(1 / 60).some((e) => e.type === 'crash');
    }
    if (ok) return true;
  }
  return false;
}

export function play(level, seed, seconds) {
  const sim = createSim({ level, seed }), s = sim.state, crashes = [];
  let wait = 0, saves = [], tick = 0;
  for (let t = 0; t < seconds; t += 1 / 60) {
    wait -= 1 / 60;
    if (tick++ % 15 === 0) { saves.push(structuredClone(s)); if (saves.length > 10) saves.shift(); }
    if (wait <= 0) { const a = botMove(s); if (a) { sim.input(a); wait = 0.2; } }
    s.shield = false;   // no free hits: every crash must count here
    const hit = sim.advance(1 / 60).find((e) => e.type === 'crash');
    if (hit) { crashes.push({ seed, t: +t.toFixed(1), kind: hit.kind, speed: +s.speed.toFixed(1), escapable: escapable(level, saves[0]) }); s.lives = 9; sim.recover(); saves = []; }
  }
  return { crashes, ...sim.result(), obstacles: s.obstacles };
}

// Two things in one lane must never overlap, or a train would be drawn through a barrier.
function overlaps(level, seed, seconds) {
  const sim = createSim({ level, seed }), s = sim.state;
  let bad = 0;
  for (let t = 0; t < seconds; t += 0.05) {
    s.safeT = 1; sim.advance(0.05);
    for (const a of s.obstacles) for (const b of s.obstacles) if (a.id < b.id && a.lane === b.lane && Math.abs(a.z - b.z) < a.half + b.half && a.z < 8 && b.z < 8) bad++;
  }
  return bad;
}

if (typeof process !== 'undefined' && process.argv[1]?.endsWith('run3d_bot.mjs')) {
  let failed = false;
  for (const level of process.argv[2] ? [process.argv[2]] : ['easy', 'normal']) {
    const runs = Array.from({ length: 40 }, (_, i) => play(level, i + 1, 90));
    const crashes = runs.flatMap((r) => r.crashes), mean = (k) => Math.round(runs.reduce((a, r) => a + r[k], 0) / runs.length);
    const bad = Array.from({ length: 12 }, (_, i) => overlaps(level, i + 1, 90)).reduce((a, b) => a + b, 0);
    const perMinute = crashes.length / (40 * 1.5);
    console.log(`${level}: ${perMinute.toFixed(2)} crashes a minute, ${mean('metres')} m, ${mean('batteries')} batteries a run, ${bad} overlapping obstacles`);
    for (const c of crashes.filter((x) => !x.escapable).slice(0, 6)) console.log('  ', JSON.stringify(c));
    const unfair = crashes.filter((c) => !c.escapable).length;
    console.log(`  crashes with no way out: ${unfair}`);
    if (unfair || bad) failed = true;
  }
  process.exit(failed ? 1 : 0);
}
