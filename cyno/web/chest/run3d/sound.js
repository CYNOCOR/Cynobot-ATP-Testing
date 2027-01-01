/* Sound effects made on the spot with Web Audio, so there are no audio files to load. */
export function createSound(enabled) {
  let ctx = null, hiss = null;
  const ready = () => {
    if (!enabled) return null;
    try {
      ctx = ctx || new AudioContext();
      if (ctx.state === 'suspended') ctx.resume();
      return ctx;
    } catch (e) { return null; }
  };
  const envelope = (c, t, dur, vol) => {
    const g = c.createGain();
    g.gain.setValueAtTime(0.0001, t);
    g.gain.linearRampToValueAtTime(vol, t + Math.min(0.012, dur * 0.25));
    g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    g.connect(c.destination);
    return g;
  };
  function tone(type, from, to, dur, vol, delay = 0) {
    const c = ready(); if (!c) return;
    const t = c.currentTime + delay, o = c.createOscillator();
    o.type = type; o.frequency.setValueAtTime(from, t); o.frequency.exponentialRampToValueAtTime(to, t + dur);
    o.connect(envelope(c, t, dur, vol)); o.start(t); o.stop(t + dur + 0.02);
  }
  function noise(freq, dur, vol, q = 0.8) {   // wind, gravel and impact
    const c = ready(); if (!c) return;
    if (!hiss) { hiss = c.createBuffer(1, c.sampleRate, c.sampleRate); const d = hiss.getChannelData(0); for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1; }
    const t = c.currentTime, n = c.createBufferSource(), f = c.createBiquadFilter();
    n.buffer = hiss; f.type = 'bandpass'; f.Q.value = q; f.frequency.setValueAtTime(freq, t); f.frequency.exponentialRampToValueAtTime(freq * 0.5, t + dur);
    n.connect(f); f.connect(envelope(c, t, dur, vol)); n.start(t, Math.random() * 0.4, dur + 0.02);
  }
  const SCALE = [523.25, 587.33, 659.25, 783.99, 880, 1046.5, 1174.66, 1318.51];
  return {
    unlock() { ready(); },
    swipe() { noise(1500, 0.14, 0.07); },
    jump() { noise(900, 0.16, 0.08); tone('sine', 260, 520, 0.14, 0.045); },
    land() { noise(260, 0.13, 0.20, 0.6); },
    slide() { noise(2100, 0.42, 0.07, 0.5); },
    battery(n) { const f = SCALE[n % SCALE.length]; tone('triangle', f, f * 1.02, 0.18, 0.07); tone('sine', f * 2, f * 2.02, 0.22, 0.03, 0.03); },
    near() { noise(700, 0.22, 0.08); },
    bump() { noise(300, 0.16, 0.22); tone('sine', 150, 70, 0.16, 0.10); },
    crash() { noise(420, 0.5, 0.34, 0.4); tone('sine', 130, 38, 0.42, 0.20); tone('triangle', 900, 300, 0.12, 0.04); },
    ayubowan() { [[523, 0], [659, 0.14], [784, 0.28], [1047, 0.44]].forEach(([f, d]) => { tone('sine', f, f, 0.5, 0.055, d); tone('sine', f * 2.76, f * 2.76, 0.22, 0.012, d); }); },   // small temple bells
    secret() { [784, 988, 1175, 1568].forEach((f, i) => tone('triangle', f, f, 0.24, 0.05, i * 0.075)); },
    howl() { tone('sine', 290, 610, 0.5, 0.10); tone('triangle', 292, 612, 0.5, 0.03); tone('sine', 610, 640, 0.95, 0.10, 0.46); tone('sine', 640, 330, 0.75, 0.08, 1.36); },
    shielded() { noise(1900, 0.22, 0.16); tone('sine', 420, 180, 0.24, 0.10); },
    tick() { tone('sine', 620, 620, 0.09, 0.06); },
    go() { tone('sine', 930, 940, 0.24, 0.07); },
    close() { try { if (ctx) ctx.close(); } catch (e) {} ctx = null; },
  };
}
