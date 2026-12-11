/* Cyno Run 3D — Solar Cyber-City Endless Runner (Three.js + automatic 2D fallback).

   A portrait- & mobile-optimized, touch-only 3-lane 3D endless runner built for Cynobot's
   chest touchscreen:
     - Swipe Left/Right (or tap left/right thirds) to switch lanes
     - Swipe Up (or tap center/upper) to jump over amber barriers
     - Swipe Down (or tap bottom) to cyber-roll under hover-drone gates, or fast-drop mid-air
     - Dodge parked & oncoming futuristic commuter trains and grab glowing green batteries!

   API (drop-in compatible with games.js):
     const run = CynoRunner.start(element, { level: 'easy', sound: true, onCrash, onOver });
     run.pause(); run.resume(); const result = run.stop();   // { score, metres, batteries }

   Runs 100% offline using local vendor/three.min.js + procedural 3D meshes & textures.
   Automatically falls back to a lightweight 2D canvas if WebGL is unavailable. */
(function () {
  const LANE_X = [-2.45, 0, 2.45];
  const LEVELS = {
    easy: { lives: 3, speed: 21, accel: 0.34, max: 42, droneAfter: 45, movingAfter: 85, gapScale: 1.18 },
    normal: { lives: 1, speed: 27, accel: 0.50, max: 52, droneAfter: 20, movingAfter: 40, gapScale: 0.94 },
  };
  const GRAVITY = 42;
  const JUMP_V = 14.4;
  const ROLL_SECS = 0.62;
  const CHUNK_LEN = 20;
  const NUM_CHUNKS = 8;

  const rand = (lo, hi) => lo + Math.random() * (hi - lo);
  const pick = (arr) => arr[Math.floor(Math.random() * arr.length)];
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

  // ---------- Synthesized Web Audio SFX (zero external audio files) ----------
  function createSound(enabled) {
    let ctx = null;
    const ensure = () => {
      if (!enabled) return null;
      try {
        ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
        if (ctx.state === 'suspended') ctx.resume();
        return ctx;
      } catch (e) { return null; }
    };
    const tone = (type, f1, f2, dur, vol, delay = 0) => {
      const c = ensure();
      if (!c) return;
      try {
        const t = c.currentTime + delay;
        const o = c.createOscillator(), g = c.createGain();
        o.type = type;
        o.frequency.setValueAtTime(Math.max(20, f1), t);
        o.frequency.exponentialRampToValueAtTime(Math.max(20, f2), t + dur);
        g.gain.setValueAtTime(0.0001, t);
        g.gain.linearRampToValueAtTime(vol, t + Math.min(0.014, dur * 0.25));
        g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
        o.connect(g); g.connect(c.destination);
        o.start(t); o.stop(t + dur + 0.02);
      } catch (e) {}
    };
    const SCALE = [523.25, 587.33, 659.25, 783.99, 880.0, 1046.5, 1174.66, 1318.51];
    return {
      unlock() { ensure(); },
      swipe() { tone('sine', 240, 440, 0.075, 0.035); },
      jump() { tone('triangle', 340, 820, 0.13, 0.06); tone('sine', 520, 1040, 0.09, 0.03, 0.02); },
      duck() { tone('triangle', 360, 145, 0.11, 0.05); },
      slam() { tone('sawtooth', 190, 58, 0.14, 0.065); },
      battery(combo) {
        const f = SCALE[Math.min(SCALE.length - 1, combo % SCALE.length)];
        tone('triangle', f, f * 1.48, 0.12, 0.07);
        tone('sine', f * 1.5, f * 2.0, 0.10, 0.035, 0.03);
      },
      nearmiss() { tone('sine', 760, 420, 0.11, 0.04); },
      stumble() { tone('sawtooth', 260, 110, 0.16, 0.06); },
      crash() {
        tone('sawtooth', 220, 42, 0.40, 0.085);
        tone('square', 130, 38, 0.30, 0.05, 0.04);
      },
      tick() { tone('triangle', 560, 560, 0.08, 0.045); },
      go() { tone('triangle', 660, 990, 0.16, 0.065); },
      close() { try { if (ctx) ctx.close(); } catch (e) {} ctx = null; },
    };
  }

  // ---------- Theme reader (syncs live with Red / Blue chest theme) ----------
  function readTheme() {
    const st = getComputedStyle(document.body);
    const v = (n, d) => (st.getPropertyValue(n) || '').trim() || d;
    return {
      accent: v('--cy-accent', '#ff2a3c'),
      rgb: v('--cy-accent-rgb', '255, 42, 60'),
      shine: v('--cy-p3', '255, 189, 194'),
      text: v('--cy-text', '#fcecef'),
      textRgb: v('--cy-text-rgb', '252, 236, 239'),
      panel: v('--cy-panel-rgb', '28, 8, 11'),
      font: v('--cy-font', 'system-ui, sans-serif'),
      isBlue: document.body.classList.contains('theme-blue'),
    };
  }

  // ---------- Procedural Canvas Textures ----------
  function makeTextures(THREE) {
    const list = [];
    const make = (w, h, fn, srgb = true, repeatX = 1, repeatY = 1) => {
      const c = document.createElement('canvas');
      c.width = w; c.height = h;
      fn(c.getContext('2d'), w, h);
      const tex = new THREE.CanvasTexture(c);
      if (srgb) tex.encoding = THREE.sRGBEncoding;
      if (repeatX !== 1 || repeatY !== 1) {
        tex.wrapS = THREE.RepeatWrapping;
        tex.wrapT = THREE.RepeatWrapping;
        tex.repeat.set(repeatX, repeatY);
      }
      tex.anisotropy = 4;
      list.push(tex);
      return tex;
    };

    // 1. Photorealistic elevated concrete viaduct deck + PBR bump & roughness maps
    const track = make(512, 512, (g, w, h) => {
      const base = g.createLinearGradient(0, 0, w, 0);
      base.addColorStop(0, '#9d9890'); base.addColorStop(0.12, '#c5bfb5');
      base.addColorStop(0.5, '#cec8be'); base.addColorStop(0.88, '#c5bfb5'); base.addColorStop(1, '#9d9890');
      g.fillStyle = base; g.fillRect(0, 0, w, h);
      // weathered concrete grain & tire/weathering streaks
      for (let i = 0; i < 1400; i++) {
        const shade = i % 3 === 0 ? 'rgba(255,248,236,0.08)' : i % 3 === 1 ? 'rgba(52,48,42,0.08)' : 'rgba(95,86,74,0.06)';
        g.fillStyle = shade;
        g.fillRect(Math.random() * w, Math.random() * h, rand(2, 5), rand(4, 14));
      }
      // 3 crushed-stone ballast rail beds with realistic concrete sleepers & steel clips
      const centers = [0.22, 0.5, 0.78];
      centers.forEach((cx) => {
        const bx = cx * w;
        const bed = g.createLinearGradient(bx - 60, 0, bx + 60, 0);
        bed.addColorStop(0, 'rgba(65,62,58,0.45)'); bed.addColorStop(0.12, '#8b867e');
        bed.addColorStop(0.5, '#7c7770'); bed.addColorStop(0.88, '#8b867e'); bed.addColorStop(1, 'rgba(65,62,58,0.45)');
        g.fillStyle = bed; g.fillRect(bx - 60, 0, 120, h);
        // crushed gravel pebbles
        for (let k = 0; k < 550; k++) {
          g.fillStyle = k % 2 ? 'rgba(215,210,200,0.22)' : 'rgba(35,33,30,0.28)';
          g.fillRect(bx - 56 + Math.random() * 112, Math.random() * h, rand(2, 4), rand(2, 4));
        }
        // subtle oil/brake-dust sheen down rail center
        g.fillStyle = 'rgba(36, 30, 26, 0.16)';
        g.fillRect(bx - 18, 0, 36, h);
        // concrete sleepers / ties with shadow & bolted rail plates
        for (let y = 0; y < h; y += 32) {
          g.fillStyle = 'rgba(20, 18, 16, 0.42)';
          g.fillRect(bx - 50, y + 14, 100, 5);
          g.fillStyle = '#6f6c68';
          g.fillRect(bx - 48, y + 5, 96, 11);
          g.fillStyle = '#9b968f';
          g.fillRect(bx - 47, y + 5, 94, 3);
          // steel rail tie plates
          g.fillStyle = '#3b414a';
          g.fillRect(bx - 34, y + 4, 12, 13);
          g.fillRect(bx + 22, y + 4, 12, 13);
        }
      });
      // concrete expansion joints
      for (let y = 0; y < h; y += 128) {
        g.fillStyle = 'rgba(38, 35, 32, 0.38)'; g.fillRect(0, y, w, 3);
        g.fillStyle = 'rgba(255, 246, 232, 0.18)'; g.fillRect(0, y + 3, w, 2);
      }
      // weathered safety edge lines
      g.fillStyle = 'rgba(245, 200, 92, 0.72)';
      g.fillRect(14, 0, 7, h); g.fillRect(w - 21, 0, 7, h);
    }, true, 1, 2);

    const trackBump = make(256, 256, (g, w, h) => {
      g.fillStyle = '#808080'; g.fillRect(0, 0, w, h);
      for (let i = 0; i < 1800; i++) {
        const v = 90 + Math.floor(Math.random() * 80);
        g.fillStyle = `rgb(${v},${v},${v})`;
        g.fillRect(Math.random() * w, Math.random() * h, 2, 2);
      }
      [0.22, 0.5, 0.78].forEach((cx) => {
        const bx = cx * w;
        for (let y = 0; y < h; y += 16) {
          g.fillStyle = '#d8d8d8'; g.fillRect(bx - 24, y + 3, 48, 5);
          g.fillStyle = '#383838'; g.fillRect(bx - 24, y + 8, 48, 2);
        }
      });
      for (let y = 0; y < h; y += 64) { g.fillStyle = '#202020'; g.fillRect(0, y, w, 2); }
    }, false, 1, 2);

    const trackRough = make(256, 256, (g, w, h) => {
      g.fillStyle = '#b4b4b4'; g.fillRect(0, 0, w, h); // concrete ~0.70 roughness
      // damp sunset specular streaks on concrete walkways
      g.fillStyle = '#6e6e6e';
      g.fillRect(18, 0, 14, h); g.fillRect(w - 32, 0, 14, h);
      [0.22, 0.5, 0.78].forEach((cx) => {
        g.fillStyle = '#e8e8e8'; // crushed gravel is matte (~0.91)
        g.fillRect(cx * w - 28, 0, 56, h);
      });
    }, false, 1, 2);

    // 2. Crisp weathered reflective amber & charcoal diagonal hazard stripes
    const hazard = make(256, 128, (g, w, h) => {
      g.fillStyle = '#f5b324'; g.fillRect(0, 0, w, h);
      g.fillStyle = '#1e232c';
      for (let x = -h; x < w + h; x += 48) {
        g.beginPath();
        g.moveTo(x, 0); g.lineTo(x + 24, 0); g.lineTo(x + 24 - h, h); g.lineTo(x - h, h);
        g.closePath(); g.fill();
      }
      // subtle micro-scratches & top metallic bevel
      for (let i = 0; i < 120; i++) {
        g.fillStyle = 'rgba(255,255,255,0.08)';
        g.fillRect(Math.random() * w, Math.random() * h, rand(4, 18), 1);
      }
      const hi = g.createLinearGradient(0, 0, 0, h);
      hi.addColorStop(0, 'rgba(255,255,255,0.28)'); hi.addColorStop(0.15, 'rgba(255,255,255,0)');
      hi.addColorStop(0.85, 'rgba(0,0,0,0)'); hi.addColorStop(1, 'rgba(0,0,0,0.34)');
      g.fillStyle = hi; g.fillRect(0, 0, w, h);
    });

    // 3. Realistic brushed-metal futuristic commuter train side panels + doors & sky-reflecting windows
    const makeTrainSide = (bodyHex, lowerHex, stripeHex) => make(512, 192, (g, w, h) => {
      const body = g.createLinearGradient(0, 0, 0, h);
      body.addColorStop(0, bodyHex); body.addColorStop(0.62, bodyHex); body.addColorStop(1, lowerHex);
      g.fillStyle = body; g.fillRect(0, 0, w, h);
      // subtle horizontal brushed-aluminum sheen
      for (let y = 0; y < h; y += 3) {
        g.fillStyle = y % 6 === 0 ? 'rgba(255,255,255,0.04)' : 'rgba(0,0,0,0.03)';
        g.fillRect(0, y, w, 1);
      }
      // crisp accent livery stripe + thin white pinstripe
      g.fillStyle = stripeHex; g.fillRect(0, h * 0.65, w, h * 0.11);
      g.fillStyle = 'rgba(255,255,255,0.65)'; g.fillRect(0, h * 0.63, w, 3);
      // passenger sliding doors + vertical panel seams
      for (let dx of [132, 356]) {
        g.strokeStyle = 'rgba(15, 22, 30, 0.55)'; g.lineWidth = 3;
        g.strokeRect(dx, 20, 56, h - 28);
        g.beginPath(); g.moveTo(dx + 28, 20); g.lineTo(dx + 28, h - 8); g.stroke();
      }
      // tinted recessed cabin windows with sunset sky reflection
      for (let x = 22; x < w - 26; x += 68) {
        g.fillStyle = '#0c1520';
        g.beginPath(); g.roundRect(x - 2, 28, 54, 72, 11); g.fill();
        const win = g.createLinearGradient(x, 30, x, 98);
        win.addColorStop(0, '#4bc5dc'); win.addColorStop(0.45, '#1d364d');
        win.addColorStop(0.55, '#f2b880'); win.addColorStop(1, '#101a26');
        g.fillStyle = win;
        g.beginPath(); g.roundRect(x, 30, 50, 68, 9); g.fill();
        // diagonal glass highlight
        g.fillStyle = 'rgba(255,255,255,0.22)';
        g.beginPath(); g.moveTo(x + 6, 30); g.lineTo(x + 26, 30); g.lineTo(x + 12, 98); g.lineTo(x, 98); g.closePath(); g.fill();
      }
    });
    const trainTeal = makeTrainSide('#1795a0', '#0f5c66', '#ffd166');
    const trainOrange = makeTrainSide('#e57024', '#9e4314', '#66ecff');
    const trainPearl = makeTrainSide('#dde5ee', '#98a6b5', '#ff3b4e');

    // Train front LED destination board
    const trainLed = make(256, 64, (g, w, h) => {
      g.fillStyle = '#0a0e14'; g.fillRect(0, 0, w, h);
      g.strokeStyle = '#334455'; g.lineWidth = 4; g.strokeRect(2, 2, w - 4, h - 4);
      g.font = '700 32px monospace'; g.textAlign = 'center'; g.textBaseline = 'middle';
      g.fillStyle = '#ffbe42'; g.shadowColor = '#ff9922'; g.shadowBlur = 10;
      g.fillText('CYNO EXPRESS', w / 2, h / 2 + 2);
    });

    // 4. Realistic architectural glass & concrete skyscraper facades + PBR roughness & bump
    const makeFacade = (wallHex, winGlow, accentHex) => make(256, 512, (g, w, h) => {
      g.fillStyle = wallHex; g.fillRect(0, 0, w, h);
      const grd = g.createLinearGradient(0, 0, 0, h);
      grd.addColorStop(0, 'rgba(255,224,184,0.20)'); grd.addColorStop(1, 'rgba(14,22,34,0.32)');
      g.fillStyle = grd; g.fillRect(0, 0, w, h);
      // vertical architectural mullions & corner accent
      g.fillStyle = 'rgba(20, 26, 34, 0.25)';
      for (let x = 10; x < w; x += 36) g.fillRect(x, 0, 3, h);
      g.fillStyle = accentHex; g.fillRect(w - 12, 0, 6, h);
      // recessed glass window bays with sunset reflections & warm lit rooms
      for (let y = 16; y < h - 18; y += 32) {
        g.fillStyle = 'rgba(0,0,0,0.16)'; g.fillRect(0, y - 5, w, 3);
        for (let x = 16; x < w - 24; x += 36) {
          const lit = ((x * 13 + y * 7) % 11) < 4;
          if (lit) {
            const room = g.createLinearGradient(x, y, x, y + 20);
            room.addColorStop(0, '#fff4d2'); room.addColorStop(0.5, winGlow); room.addColorStop(1, '#c48342');
            g.fillStyle = room;
          } else {
            const refl = g.createLinearGradient(x, y, x, y + 20);
            refl.addColorStop(0, '#3a6f8a'); refl.addColorStop(0.6, '#1f364a'); refl.addColorStop(1, '#5c4d49');
            g.fillStyle = refl;
          }
          g.fillRect(x, y, 24, 20);
          g.strokeStyle = 'rgba(15, 22, 30, 0.55)'; g.lineWidth = 1.5; g.strokeRect(x, y, 24, 20);
        }
      }
    });
    const bldgA = makeFacade('#5a6778', '#ffd27a', '#52e3ee');
    const bldgB = makeFacade('#7c675e', '#ffe09c', '#ff9d5c');
    const bldgC = makeFacade('#456173', '#9ef0ff', '#62f2ff');

    // Glass windows = ultra-smooth (roughness ~0.10), concrete mullions = matte (~0.84)
    const bldgRough = make(256, 512, (g, w, h) => {
      g.fillStyle = '#d6d6d6'; g.fillRect(0, 0, w, h);
      g.fillStyle = '#1a1a1a';
      for (let y = 16; y < h - 18; y += 32) {
        for (let x = 16; x < w - 24; x += 36) g.fillRect(x, y, 24, 20);
      }
    }, false);
    const bldgBump = make(256, 512, (g, w, h) => {
      g.fillStyle = '#dcdcdc'; g.fillRect(0, 0, w, h);
      g.fillStyle = '#505050';
      for (let y = 16; y < h - 18; y += 32) {
        for (let x = 16; x < w - 24; x += 36) g.fillRect(x, y, 24, 20);
      }
    }, false);

    // Brushed titanium micro-bump (Cynobot chassis) & ribbed tire tread bump
    const metalBump = make(128, 128, (g, w, h) => {
      g.fillStyle = '#808080'; g.fillRect(0, 0, w, h);
      for (let y = 0; y < h; y++) {
        const v = 116 + Math.floor(Math.random() * 26);
        g.fillStyle = `rgb(${v},${v},${v})`; g.fillRect(0, y, w, 1);
      }
    }, false, 2, 2);
    const tireBump = make(128, 128, (g, w, h) => {
      g.fillStyle = '#505050'; g.fillRect(0, 0, w, h);
      g.fillStyle = '#d0d0d0';
      for (let y = 0; y < h; y += 12) g.fillRect(0, y, w, 5);
    }, false, 3, 6);

    // Volumetric headlight cone gradient
    const beamGrad = make(128, 128, (g, w, h) => {
      const grd = g.createLinearGradient(0, 0, 0, h);
      grd.addColorStop(0, 'rgba(255, 245, 205, 0.52)');
      grd.addColorStop(0.55, 'rgba(255, 232, 175, 0.16)');
      grd.addColorStop(1, 'rgba(255, 225, 160, 0)');
      g.fillStyle = grd; g.fillRect(0, 0, w, h);
    }, false);

    // 5. Holographic neon billboards ("CYNO" & "IIT")
    const makeSign = (label, col) => make(256, 128, (g, w, h) => {
      g.clearRect(0, 0, w, h);
      g.fillStyle = 'rgba(14, 34, 52, 0.64)';
      g.beginPath(); g.roundRect(8, 12, w - 16, h - 24, 18); g.fill();
      g.strokeStyle = col; g.lineWidth = 6;
      g.shadowColor = col; g.shadowBlur = 18;
      g.stroke();
      g.font = '800 66px system-ui, -apple-system, sans-serif';
      g.textAlign = 'center'; g.textBaseline = 'middle';
      g.fillStyle = '#ffffff';
      g.fillText(label, w / 2, h / 2 + 2);
    });
    const signCyno = makeSign('CYNO', '#6ef3ff');
    const signIit = makeSign('IIT', '#ffd166');

    // 6. Emerald glowing battery wrap with crisp lightning bolt
    const battery = make(128, 128, (g, w, h) => {
      const grd = g.createLinearGradient(0, 0, 0, h);
      grd.addColorStop(0, '#58ff8c');
      grd.addColorStop(0.5, '#19d65d');
      grd.addColorStop(1, '#0b9444');
      g.fillStyle = grd; g.fillRect(0, 0, w, h);
      for (const cx of [32, 96]) {
        g.fillStyle = '#f6ff9e';
        g.beginPath();
        g.moveTo(cx + 4, 24); g.lineTo(cx - 12, 66); g.lineTo(cx + 1, 66);
        g.lineTo(cx - 5, 104); g.lineTo(cx + 14, 56); g.lineTo(cx + 1, 56);
        g.closePath(); g.fill();
      }
    });

    // 7. Soft radial contact shadow
    const shadow = make(128, 128, (g, w, h) => {
      const grd = g.createRadialGradient(w / 2, h / 2, 4, w / 2, h / 2, w / 2);
      grd.addColorStop(0, 'rgba(16, 20, 28, 0.56)');
      grd.addColorStop(0.55, 'rgba(16, 20, 28, 0.20)');
      grd.addColorStop(1, 'rgba(16, 20, 28, 0)');
      g.fillStyle = grd; g.fillRect(0, 0, w, h);
    }, false);

    // 8. Soft additive glow halo
    const glow = make(128, 128, (g, w, h) => {
      const grd = g.createRadialGradient(w / 2, h / 2, 2, w / 2, h / 2, w / 2);
      grd.addColorStop(0, 'rgba(255, 255, 255, 1)');
      grd.addColorStop(0.32, 'rgba(255, 255, 255, 0.55)');
      grd.addColorStop(1, 'rgba(255, 255, 255, 0)');
      g.fillStyle = grd; g.fillRect(0, 0, w, h);
    }, false);

    return {
      track, trackBump, trackRough, hazard, trainTeal, trainOrange, trainPearl, trainLed,
      bldgA, bldgB, bldgC, bldgRough, bldgBump, metalBump, tireBump, beamGrad,
      signCyno, signIit, battery, shadow, glow,
      dispose() { list.forEach((t) => t.dispose()); },
    };
  }

  // ---------- High-Res Procedural PMREM Sunset Reflection Map (realistic sky & metal reflections) ----------
  function makeEnvMap(THREE, renderer) {
    try {
      const c = document.createElement('canvas');
      c.width = 512; c.height = 256;
      const g = c.getContext('2d');
      const grd = g.createLinearGradient(0, 0, 0, 256);
      grd.addColorStop(0.0, '#0a3a58');
      grd.addColorStop(0.24, '#1b89aa');
      grd.addColorStop(0.42, '#62dde6');
      grd.addColorStop(0.50, '#ffca84');
      grd.addColorStop(0.56, '#e89d65');
      grd.addColorStop(0.68, '#665b53');
      grd.addColorStop(1.0, '#272c35');
      g.fillStyle = grd; g.fillRect(0, 0, 512, 256);
      // bright solar bloom in reflection map
      const s = g.createRadialGradient(210, 120, 2, 210, 120, 68);
      s.addColorStop(0, '#ffffff'); s.addColorStop(0.22, '#fff0c2');
      s.addColorStop(0.55, 'rgba(255,195,120,0.45)'); s.addColorStop(1, 'rgba(255,180,100,0)');
      g.fillStyle = s; g.fillRect(120, 40, 180, 160);
      // soft sunlit cloud bands in reflections
      g.fillStyle = 'rgba(255, 240, 215, 0.25)';
      g.fillRect(0, 96, 512, 10);
      g.fillRect(40, 82, 220, 6);
      const eq = new THREE.CanvasTexture(c);
      eq.mapping = THREE.EquirectangularReflectionMapping;
      eq.encoding = THREE.sRGBEncoding;
      const pmrem = new THREE.PMREMGenerator(renderer);
      const rt = pmrem.fromEquirectangular(eq);
      eq.dispose(); pmrem.dispose();
      return rt;
    } catch (e) { return null; }
  }

  // ============================================================================
  // 3D THREE.JS SOLAR CYBER-CITY ENGINE
  // ============================================================================
  function start3D(el, opts) {
    const THREE = window.THREE;
    const L = LEVELS[opts.level] || LEVELS.easy;
    const sfx = createSound(opts.sound !== false);

    // ---- renderer (PBR + real-time soft PCF shadows) ----
    const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance', alpha: false, stencil: false });
    renderer.outputEncoding = THREE.sRGBEncoding;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.06;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    const canvas = renderer.domElement;
    canvas.className = 'run-canvas';
    canvas.setAttribute('aria-label', 'Cyno Run 3D. Swipe or tap to steer, jump and duck.');
    el.appendChild(canvas);

    // ---- HUD DOM (glassmorphic arcade overlay) ----
    const flashEl = document.createElement('div');
    flashEl.className = 'run-flash';
    el.appendChild(flashEl);

    const hudEl = document.createElement('div');
    hudEl.className = 'run-hud';
    const lifeIcons = L.lives > 1
      ? `<span class="run-sep"></span><span class="run-lives" id="runLives">${Array(L.lives).fill('<i class="run-life"></i>').join('')}</span>`
      : '';
    hudEl.innerHTML = `
      <div class="run-top">
        <div class="run-pill">
          <span class="run-stat dist">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="18" r="2.5"/><circle cx="18" cy="6" r="2.5"/><path d="M8.5 18H13a3 3 0 0 0 0-6h-2a3 3 0 0 1 0-6h4.5"/></svg>
            <span data-dist>0 m</span>
          </span>
          <span class="run-sep"></span>
          <span class="run-stat pts">
            <svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 2.5 14.9 8.4l6.5.9-4.7 4.6 1.1 6.5L12 17.3 6.2 20.4l1.1-6.5-4.7-4.6 6.5-.9z"/></svg>
            <span data-score>0</span><small>PTS</small>
          </span>
        </div>
        <div class="run-pill">
          <span class="run-stat bat" data-bat-wrap>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="6" y="4" width="12" height="17" rx="2.5" fill="rgba(141,255,155,0.22)"/><path d="M10 2h4"/><path d="m13 8.5-3 4.5h3l-1 4.5 3-4.5h-3z" fill="currentColor" stroke="none"/></svg>
            <span data-bat>0</span>
          </span>
          ${lifeIcons}
        </div>
      </div>
      <div class="run-center" data-center></div>`;
    el.appendChild(hudEl);

    const fxEl = document.createElement('div');
    fxEl.className = 'run-fx';
    el.appendChild(fxEl);

    const distEl = hudEl.querySelector('[data-dist]');
    const scoreEl = hudEl.querySelector('[data-score]');
    const batEl = hudEl.querySelector('[data-bat]');
    const batWrapEl = hudEl.querySelector('[data-bat-wrap]');
    const centerEl = hudEl.querySelector('[data-center]');
    const lifeNodes = [...hudEl.querySelectorAll('.run-life')];

    // ---- Scene, Lights, Sky & Curved World ----
    const scene = new THREE.Scene();
    scene.fog = new THREE.Fog('#e9b990', 46, 148);
    const envRT = makeEnvMap(THREE, renderer);
    if (envRT) scene.environment = envRT.texture;

    const camera = new THREE.PerspectiveCamera(60, 1, 0.2, 260);
    const tex = makeTextures(THREE);

    // Shared curved-world uniform (Subway Surfers-style gentle horizon bend)
    const curveUniform = { value: new THREE.Vector2(0, -0.00095) };
    const disposables = [];
    const trackGeo = (g) => { disposables.push(g); return g; };
    const trackMat = (m, curved = true) => {
      disposables.push(m);
      if (curved) {
        m.customProgramCacheKey = () => 'cyno-curved-v1';
        m.onBeforeCompile = (shader) => {
          shader.uniforms.uWorldCurve = curveUniform;
          shader.vertexShader = shader.vertexShader
            .replace('#include <common>', '#include <common>\nuniform vec2 uWorldCurve;')
            .replace(
              '#include <project_vertex>',
              `vec4 mvPosition = vec4( transformed, 1.0 );
              #ifdef USE_INSTANCING
                mvPosition = instanceMatrix * mvPosition;
              #endif
              mvPosition = modelViewMatrix * mvPosition;
              float cDz = max(0.0, -mvPosition.z - 5.0);
              float cD2 = cDz * cDz;
              mvPosition.x += uWorldCurve.x * cD2;
              mvPosition.y += uWorldCurve.y * cD2;
              gl_Position = projectionMatrix * mvPosition;`
            );
        };
      }
      return m;
    };

    // Lights: realistic golden-hour sun with tight-frustum soft PCF shadows + sky/ground hemisphere + rim
    const hemi = new THREE.HemisphereLight('#7debf6', '#c58b60', 0.92);
    scene.add(hemi);
    const sunLight = new THREE.DirectionalLight('#ffdfb4', 1.48);
    sunLight.position.set(-16, 22, -20);
    sunLight.castShadow = true;
    sunLight.shadow.mapSize.set(1024, 1024);
    sunLight.shadow.camera.near = 4;
    sunLight.shadow.camera.far = 78;
    sunLight.shadow.camera.left = -13;
    sunLight.shadow.camera.right = 13;
    sunLight.shadow.camera.top = 34;
    sunLight.shadow.camera.bottom = -12;
    sunLight.shadow.bias = -0.0005;
    sunLight.shadow.normalBias = 0.04;
    scene.add(sunLight);
    const rimLight = new THREE.DirectionalLight('#5ee4ff', 0.52);
    rimLight.position.set(16, 9, 14);
    scene.add(rimLight);

    // Sky dome shader: Rayleigh/Mie sunset scattering + multi-octave FBM golden clouds + distant haze ridge
    const skyGeo = trackGeo(new THREE.SphereGeometry(205, 32, 20));
    const skyMat = trackMat(new THREE.ShaderMaterial({
      side: THREE.BackSide,
      depthWrite: false,
      fog: false,
      uniforms: { uTime: { value: 0 } },
      vertexShader: `
        varying vec3 vDir;
        void main() {
          vDir = normalize(position);
          gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
        }`,
      fragmentShader: `
        varying vec3 vDir;
        uniform float uTime;
        float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123); }
        float noise(vec2 p) {
          vec2 i = floor(p), f = fract(p);
          f = f * f * (3.0 - 2.0 * f);
          return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x),
                     mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x), f.y);
        }
        float fbm(vec2 p) {
          float v = 0.0, a = 0.5;
          for (int i = 0; i < 4; i++) { v += a * noise(p); p *= 2.05; a *= 0.5; }
          return v;
        }
        void main() {
          vec3 d = normalize(vDir);
          float h = clamp(d.y * 1.12 + 0.06, 0.0, 1.0);
          vec3 horiz = vec3(0.95, 0.72, 0.52);
          vec3 warm = vec3(0.96, 0.79, 0.64);
          vec3 cyan = vec3(0.18, 0.72, 0.82);
          vec3 zenith = vec3(0.06, 0.30, 0.48);
          vec3 col = mix(horiz, warm, smoothstep(0.0, 0.18, h));
          col = mix(col, cyan, smoothstep(0.15, 0.54, h));
          col = mix(col, zenith, smoothstep(0.50, 1.0, h));
          // Mie solar scattering & bright sun disc
          vec3 sunDir = normalize(vec3(-0.24, 0.15, -1.0));
          float sd = max(0.0, dot(d, sunDir));
          col += vec3(1.0, 0.78, 0.48) * pow(sd, 5.0) * 0.32;
          col += vec3(1.0, 0.88, 0.64) * pow(sd, 24.0) * 0.55;
          col += vec3(1.0, 0.98, 0.90) * smoothstep(0.9972, 0.9993, sd) * 1.15;
          // Volumetric FBM golden-hour cloud layer
          if (d.y > 0.02) {
            vec2 uv = d.xz / (d.y + 0.22) * 1.35 + vec2(uTime * 0.012, -uTime * 0.008);
            float cl = fbm(uv);
            float clMask = smoothstep(0.46, 0.78, cl) * smoothstep(0.03, 0.22, d.y) * (1.0 - smoothstep(0.55, 0.92, d.y));
            vec3 cloudDark = mix(vec3(0.45, 0.52, 0.62), vec3(0.92, 0.70, 0.56), pow(sd, 2.0));
            vec3 cloudLit = mix(vec3(1.0, 0.92, 0.84), vec3(1.0, 0.84, 0.58), pow(sd, 3.0));
            float rim = smoothstep(0.46, 0.64, cl) * (1.0 - smoothstep(0.66, 0.85, cl));
            col = mix(col, mix(cloudDark, cloudLit, 0.55 + rim * 0.45), clMask * 0.72);
          }
          // Subtle misty distant horizon ridge
          float ridge = 0.025 + 0.022 * sin(d.x * 9.0 + 1.2) * cos(d.x * 4.3);
          float rMask = 1.0 - smoothstep(ridge - 0.012, ridge + 0.018, d.y);
          col = mix(col, vec3(0.84, 0.66, 0.54), rMask * 0.45);
          gl_FragColor = vec4(col, 1.0);
        }`,
    }), false);
    const skyMesh = new THREE.Mesh(skyGeo, skyMat);
    skyMesh.frustumCulled = false;
    scene.add(skyMesh);

    // ---- Shared PBR Materials (live theme-synced!) ----
    let theme = readTheme();
    const themeColor = new THREE.Color(theme.accent);
    const accentGlowMat = trackMat(new THREE.MeshBasicMaterial({ color: themeColor }), false);
    const wheelGlowMat = trackMat(new THREE.MeshStandardMaterial({ color: themeColor, emissive: themeColor, emissiveIntensity: 1.55, roughness: 0.18, metalness: 0.25 }), false);
    const coreCyanMat = trackMat(new THREE.MeshStandardMaterial({ color: '#6ff6ff', emissive: '#3eeeff', emissiveIntensity: 1.45, roughness: 0.18 }), false);
    const darkMetalMat = trackMat(new THREE.MeshStandardMaterial({ color: '#2b3440', roughness: 0.24, metalness: 0.78, bumpMap: tex.metalBump, bumpScale: 0.018, envMapIntensity: 1.55 }), false);
    const chromeMat = trackMat(new THREE.MeshStandardMaterial({ color: '#ced8e2', roughness: 0.16, metalness: 0.92, envMapIntensity: 1.6 }), false);
    const visorMat = trackMat(new THREE.MeshStandardMaterial({ color: '#0d131c', roughness: 0.06, metalness: 0.92, envMapIntensity: 1.8 }), false);
    const tireMat = trackMat(new THREE.MeshStandardMaterial({ color: '#1b1f26', roughness: 0.78, metalness: 0.08, bumpMap: tex.tireBump, bumpScale: 0.035 }), false);
    const railMetalMat = trackMat(new THREE.MeshStandardMaterial({ color: '#c4d0dc', roughness: 0.20, metalness: 0.88, envMapIntensity: 1.55 }));
    const concreteMat = trackMat(new THREE.MeshStandardMaterial({ color: '#b8b1a7', roughness: 0.84, metalness: 0.04, bumpMap: tex.trackBump, bumpScale: 0.025 }));
    const gantryMat = trackMat(new THREE.MeshStandardMaterial({ color: '#394756', roughness: 0.40, metalness: 0.65, envMapIntensity: 1.25 }));
    const gantryLightMat = trackMat(new THREE.MeshBasicMaterial({ color: '#78f7ff' }));
    const lampWarmMat = trackMat(new THREE.MeshBasicMaterial({ color: '#ffe5a8' }));
    const deckMat = trackMat(new THREE.MeshStandardMaterial({ map: tex.track, bumpMap: tex.trackBump, bumpScale: 0.06, roughnessMap: tex.trackRough, roughness: 0.92, metalness: 0.08, envMapIntensity: 0.95 }));
    const shadowMat = trackMat(new THREE.MeshBasicMaterial({ map: tex.shadow, transparent: true, depthWrite: false, opacity: 0.52 }));
    const shadowFlatMat = trackMat(new THREE.MeshBasicMaterial({ map: tex.shadow, transparent: true, depthWrite: false, opacity: 0.50 }), false);

    function syncTheme() {
      theme = readTheme();
      themeColor.set(theme.accent);
      accentGlowMat.color.copy(themeColor);
      wheelGlowMat.color.copy(themeColor);
      wheelGlowMat.emissive.copy(themeColor);
    }
    const themeWatch = new MutationObserver(syncTheme);
    themeWatch.observe(document.body, { attributes: true, attributeFilter: ['class'] });

    // ---- Build Articulated 3D Cynobot Hero ----
    const robotRoot = new THREE.Group();
    const leanGroup = new THREE.Group();
    robotRoot.add(leanGroup);
    scene.add(robotRoot);

    // Grounded contact shadow under Cynobot
    const robotShadow = new THREE.Mesh(trackGeo(new THREE.PlaneGeometry(1.85, 1.85)), shadowFlatMat);
    robotShadow.rotation.x = -Math.PI / 2;
    robotShadow.position.y = 0.03;
    scene.add(robotShadow);

    // Jump thruster glow ring under wheel
    const thrustRing = new THREE.Mesh(
      trackGeo(new THREE.RingGeometry(0.24, 0.56, 20)),
      trackMat(new THREE.MeshBasicMaterial({ color: '#70f8ff', transparent: true, opacity: 0, side: THREE.DoubleSide, blending: THREE.AdditiveBlending, depthWrite: false }), false)
    );
    thrustRing.rotation.x = -Math.PI / 2;
    thrustRing.position.y = 0.12;
    robotRoot.add(thrustRing);

    // Mono-wheel assembly (ribbed rubber tire + brushed chrome spokes + theme neon rim)
    const wheelPivot = new THREE.Group();
    wheelPivot.position.y = 0.44;
    leanGroup.add(wheelPivot);
    const tireMesh = new THREE.Mesh(trackGeo(new THREE.TorusGeometry(0.36, 0.125, 14, 28)), tireMat);
    tireMesh.rotation.y = Math.PI / 2;
    wheelPivot.add(tireMesh);
    const hubMesh = new THREE.Mesh(trackGeo(new THREE.CylinderGeometry(0.21, 0.21, 0.27, 18)), chromeMat);
    hubMesh.rotation.z = Math.PI / 2;
    wheelPivot.add(hubMesh);
    // 3 metallic hub spokes so wheel rotation reads realistically
    for (let k = 0; k < 3; k++) {
      const spoke = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(0.28, 0.045, 0.50)), darkMetalMat);
      spoke.rotation.x = (k / 3) * Math.PI;
      wheelPivot.add(spoke);
    }
    for (const side of [-1, 1]) {
      const rim = new THREE.Mesh(trackGeo(new THREE.TorusGeometry(0.27, 0.032, 8, 24)), wheelGlowMat);
      rim.rotation.y = Math.PI / 2;
      rim.position.x = side * 0.125;
      wheelPivot.add(rim);
    }
    // Dual chrome suspension fork struts connecting wheel to pelvis
    for (const side of [-1, 1]) {
      const fork = new THREE.Mesh(trackGeo(new THREE.CylinderGeometry(0.036, 0.044, 0.46, 10)), chromeMat);
      fork.position.set(side * 0.145, 0.64, 0);
      fork.rotation.z = side * 0.24;
      leanGroup.add(fork);
    }
    const pelvis = new THREE.Mesh(trackGeo(new THREE.CylinderGeometry(0.14, 0.12, 0.18, 14)), darkMetalMat);
    pelvis.position.y = 0.78;
    leanGroup.add(pelvis);

    // Torso + back core reactor
    const torsoGroup = new THREE.Group();
    torsoGroup.position.y = 1.06;
    leanGroup.add(torsoGroup);
    const torsoMesh = new THREE.Mesh(trackGeo(new THREE.CylinderGeometry(0.28, 0.20, 0.52, 16)), darkMetalMat);
    torsoGroup.add(torsoMesh);
    const chestCollar = new THREE.Mesh(trackGeo(new THREE.TorusGeometry(0.26, 0.032, 8, 20)), wheelGlowMat);
    chestCollar.rotation.x = Math.PI / 2;
    chestCollar.position.y = 0.21;
    torsoGroup.add(chestCollar);
    // Glowing cyan reactor ring on Cynobot's back (+Z faces chase camera)
    const backCoreOuter = new THREE.Mesh(trackGeo(new THREE.TorusGeometry(0.115, 0.024, 8, 18)), coreCyanMat);
    backCoreOuter.position.set(0, 0.03, 0.255);
    torsoGroup.add(backCoreOuter);
    const backCoreInner = new THREE.Mesh(trackGeo(new THREE.CircleGeometry(0.072, 14)), coreCyanMat);
    backCoreInner.position.set(0, 0.03, 0.26);
    torsoGroup.add(backCoreInner);

    // Articulated arms
    const makeArm = (side) => {
      const shoulder = new THREE.Group();
      shoulder.position.set(side * 0.34, 0.15, 0);
      const ball = new THREE.Mesh(trackGeo(new THREE.SphereGeometry(0.085, 10, 10)), darkMetalMat);
      shoulder.add(ball);
      const upper = new THREE.Mesh(trackGeo(new THREE.CylinderGeometry(0.068, 0.058, 0.34, 10)), darkMetalMat);
      upper.position.set(side * 0.08, -0.14, 0);
      upper.rotation.z = side * 0.45;
      shoulder.add(upper);
      const cuff = new THREE.Mesh(trackGeo(new THREE.TorusGeometry(0.066, 0.018, 8, 14)), wheelGlowMat);
      cuff.position.set(side * 0.16, -0.27, 0);
      cuff.rotation.x = Math.PI / 2;
      shoulder.add(cuff);
      const hand = new THREE.Mesh(trackGeo(new THREE.SphereGeometry(0.078, 10, 10)), darkMetalMat);
      hand.position.set(side * 0.18, -0.33, -0.04);
      shoulder.add(hand);
      torsoGroup.add(shoulder);
      return shoulder;
    };
    const leftArm = makeArm(-1);
    const rightArm = makeArm(1);

    // Head + visor + front ring eyes (seen on Start orbit!) + ear rings + spring antenna
    const headGroup = new THREE.Group();
    headGroup.position.y = 0.56;
    torsoGroup.add(headGroup);
    const headShell = new THREE.Mesh(trackGeo(new THREE.SphereGeometry(0.39, 20, 16)), darkMetalMat);
    headShell.scale.set(1.12, 0.94, 1.0);
    headGroup.add(headShell);
    // Crown theme stripe
    const crown = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(0.16, 0.06, 0.52)), wheelGlowMat);
    crown.position.set(0, 0.34, 0.02);
    headGroup.add(crown);
    // Side ear rings (theme color)
    for (const side of [-1, 1]) {
      const ear = new THREE.Mesh(trackGeo(new THREE.TorusGeometry(0.14, 0.028, 8, 18)), wheelGlowMat);
      ear.rotation.y = Math.PI / 2;
      ear.position.set(side * 0.43, 0, 0);
      headGroup.add(ear);
      const earCap = new THREE.Mesh(trackGeo(new THREE.CircleGeometry(0.11, 14)), visorMat);
      earCap.rotation.y = side > 0 ? Math.PI / 2 : -Math.PI / 2;
      earCap.position.set(side * 0.425, 0, 0);
      headGroup.add(earCap);
    }
    // Front dark visor + iconic Cynobot glowing ring eyes (-Z front)
    const frontVisor = new THREE.Mesh(trackGeo(new THREE.SphereGeometry(0.37, 16, 12, 0, Math.PI * 2, 0.35, 1.3)), visorMat);
    frontVisor.scale.set(1.06, 0.9, 1.02);
    frontVisor.position.z = -0.05;
    headGroup.add(frontVisor);
    for (const side of [-1, 1]) {
      const eyeRing = new THREE.Mesh(trackGeo(new THREE.TorusGeometry(0.082, 0.022, 8, 18)), wheelGlowMat);
      eyeRing.position.set(side * 0.145, 0.01, -0.375);
      eyeRing.rotation.y = side * -0.22;
      headGroup.add(eyeRing);
    }
    // Spring antenna
    const antPivot = new THREE.Group();
    antPivot.position.set(0, 0.36, 0);
    headGroup.add(antPivot);
    const antStem = new THREE.Mesh(trackGeo(new THREE.CylinderGeometry(0.016, 0.022, 0.24, 8)), railMetalMat);
    antStem.position.y = 0.12;
    antPivot.add(antStem);
    const antBulb = new THREE.Mesh(trackGeo(new THREE.SphereGeometry(0.055, 10, 10)), coreCyanMat);
    antBulb.position.y = 0.25;
    antPivot.add(antBulb);

    // Dizzy stars orbiting Cynobot on crash
    const dizzyGroup = new THREE.Group();
    dizzyGroup.position.y = 0.52;
    dizzyGroup.visible = false;
    headGroup.add(dizzyGroup);
    const starGeo = trackGeo(new THREE.OctahedronGeometry(0.09, 0));
    const starMat = trackMat(new THREE.MeshBasicMaterial({ color: '#ffd84d' }), false);
    for (let i = 0; i < 3; i++) {
      const st = new THREE.Mesh(starGeo, starMat);
      const ang = (i / 3) * Math.PI * 2;
      st.position.set(Math.cos(ang) * 0.56, 0, Math.sin(ang) * 0.56);
      dizzyGroup.add(st);
    }
    leanGroup.traverse((o) => { if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; } });

    // ---- Pooled Viaduct Track & Gantries + Stylized Cityscape ----
    const trackChunks = [];
    const deckGeo = trackGeo(new THREE.BoxGeometry(9.4, 0.5, CHUNK_LEN));
    const railGeo = trackGeo(new THREE.BoxGeometry(0.11, 0.12, CHUNK_LEN));
    const wallGeo = trackGeo(new THREE.BoxGeometry(0.55, 0.95, CHUNK_LEN));
    const topRailGeo = trackGeo(new THREE.CylinderGeometry(0.055, 0.055, CHUNK_LEN, 6));
    topRailGeo.rotateX(Math.PI / 2);
    const pillarGeo = trackGeo(new THREE.BoxGeometry(0.42, 6.2, 0.46));
    const beamGeo = trackGeo(new THREE.BoxGeometry(10.0, 0.48, 0.48));
    const beamGlowGeo = trackGeo(new THREE.BoxGeometry(7.2, 0.12, 0.52));
    const sideGlowGeo = trackGeo(new THREE.BoxGeometry(0.1, 0.1, CHUNK_LEN * 0.6));
    const wireGeo = trackGeo(new THREE.BoxGeometry(0.035, 0.035, CHUNK_LEN));
    const wireMat = trackMat(new THREE.MeshBasicMaterial({ color: '#2b3642' }));

    const bldgMats = [
      trackMat(new THREE.MeshStandardMaterial({ map: tex.bldgA, roughnessMap: tex.bldgRough, bumpMap: tex.bldgBump, bumpScale: 0.08, roughness: 0.95, metalness: 0.22, envMapIntensity: 1.45 })),
      trackMat(new THREE.MeshStandardMaterial({ map: tex.bldgB, roughnessMap: tex.bldgRough, bumpMap: tex.bldgBump, bumpScale: 0.08, roughness: 0.95, metalness: 0.18, envMapIntensity: 1.35 })),
      trackMat(new THREE.MeshStandardMaterial({ map: tex.bldgC, roughnessMap: tex.bldgRough, bumpMap: tex.bldgBump, bumpScale: 0.08, roughness: 0.95, metalness: 0.28, envMapIntensity: 1.55 })),
    ];
    const roofMat = trackMat(new THREE.MeshStandardMaterial({ color: '#455260', roughness: 0.58, metalness: 0.35 }));
    const spireMat = trackMat(new THREE.MeshStandardMaterial({ color: '#8a99a8', roughness: 0.35, metalness: 0.72 }));
    const beaconRedMat = trackMat(new THREE.MeshBasicMaterial({ color: '#ff4242' }));
    const monoBeamMat = trackMat(new THREE.MeshStandardMaterial({ color: '#a5aea8', roughness: 0.72, metalness: 0.14 }));
    const signCynoMat = trackMat(new THREE.MeshBasicMaterial({ map: tex.signCyno, transparent: true, side: THREE.DoubleSide }));
    const signIitMat = trackMat(new THREE.MeshBasicMaterial({ map: tex.signIit, transparent: true, side: THREE.DoubleSide }));
    const bldgGeo = trackGeo(new THREE.BoxGeometry(1, 1, 1));
    const spireGeo = trackGeo(new THREE.CylinderGeometry(0.05, 0.16, 4.8, 6));
    const beaconGeo = trackGeo(new THREE.SphereGeometry(0.18, 8, 8));
    const conduitGeo = trackGeo(new THREE.CylinderGeometry(0.08, 0.08, CHUNK_LEN, 6));
    conduitGeo.rotateX(Math.PI / 2);
    const lampPostGeo = trackGeo(new THREE.BoxGeometry(0.16, 0.45, 0.16));
    const lampBulbGeo = trackGeo(new THREE.SphereGeometry(0.10, 8, 8));
    const gussetGeo = trackGeo(new THREE.BoxGeometry(0.28, 1.3, 0.34));
    const signGeo = trackGeo(new THREE.PlaneGeometry(4.4, 2.2));

    function buildChunk(idx) {
      const g = new THREE.Group();
      const deck = new THREE.Mesh(deckGeo, deckMat);
      deck.position.y = -0.25;
      deck.receiveShadow = true;
      g.add(deck);

      // 6 steel I-beam rails (2 per lane)
      for (const lx of LANE_X) {
        for (const off of [-0.52, 0.52]) {
          const r = new THREE.Mesh(railGeo, railMetalMat);
          r.position.set(lx + off, 0.06, 0);
          r.receiveShadow = true;
          g.add(r);
        }
      }
      // Side viaduct parapets, steel guardrails, power conduits & warm trackside bollard lamps
      for (const side of [-1, 1]) {
        const wall = new THREE.Mesh(wallGeo, concreteMat);
        wall.position.set(side * 4.78, 0.42, 0);
        wall.receiveShadow = true;
        g.add(wall);
        const topRail = new THREE.Mesh(topRailGeo, railMetalMat);
        topRail.position.set(side * 4.78, 1.15, 0);
        g.add(topRail);
        const conduit = new THREE.Mesh(conduitGeo, gantryMat);
        conduit.position.set(side * 4.44, 0.28, 0);
        g.add(conduit);
        const strip = new THREE.Mesh(sideGlowGeo, gantryLightMat);
        strip.position.set(side * 4.48, 0.62, 0);
        g.add(strip);
        for (const lz of [-5, 5]) {
          const post = new THREE.Mesh(lampPostGeo, gantryMat);
          post.position.set(side * 4.78, 1.02, lz);
          g.add(post);
          const bulb = new THREE.Mesh(lampBulbGeo, lampWarmMat);
          bulb.position.set(side * 4.66, 1.16, lz);
          g.add(bulb);
        }
      }

      // Overhead futuristic portal gantry with diagonal corner gussets & catenary insulators
      const gantry = new THREE.Group();
      gantry.position.z = -CHUNK_LEN * 0.25;
      for (const side of [-1, 1]) {
        const p = new THREE.Mesh(pillarGeo, gantryMat);
        p.position.set(side * 4.9, 3.1, 0);
        p.castShadow = true;
        gantry.add(p);
        const pGlow = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(0.11, 2.6, 0.50)), gantryLightMat);
        pGlow.position.set(side * 4.68, 3.6, 0);
        gantry.add(pGlow);
        const gusset = new THREE.Mesh(gussetGeo, gantryMat);
        gusset.position.set(side * 4.45, 5.55, 0);
        gusset.rotation.z = side * 0.72;
        gantry.add(gusset);
      }
      const beam = new THREE.Mesh(beamGeo, gantryMat);
      beam.position.y = 6.15;
      beam.castShadow = true;
      gantry.add(beam);
      const bGlow = new THREE.Mesh(beamGlowGeo, gantryLightMat);
      bGlow.position.y = 5.92;
      gantry.add(bGlow);
      g.add(gantry);

      // Overhead power wires
      for (const wx of [-2.45, 0, 2.45]) {
        const w = new THREE.Mesh(wireGeo, wireMat);
        w.position.set(wx, 5.75, 0);
        g.add(w);
      }

      // Realistic sunlit glass & concrete skyscrapers with penthouses & aviation spires
      for (const side of [-1, 1]) {
        for (let b = 0; b < 2; b++) {
          const bw = rand(5.2, 8.8);
          const bh = rand(11, 27);
          const bd = rand(7.0, 9.2);
          const bMesh = new THREE.Mesh(bldgGeo, bldgMats[(idx + b + (side > 0 ? 1 : 0)) % bldgMats.length]);
          bMesh.scale.set(bw, bh, bd);
          bMesh.position.set(side * (9.2 + bw * 0.5 + rand(0.2, 3.2)), bh * 0.5 - 5.5, (b - 0.5) * 10);
          g.add(bMesh);
          // architectural rooftop penthouse
          const cap = new THREE.Mesh(bldgGeo, roofMat);
          cap.scale.set(bw * 0.68, 1.5, bd * 0.68);
          cap.position.set(bMesh.position.x, bMesh.position.y + bh * 0.5 + 0.75, bMesh.position.z);
          g.add(cap);
          if (bh > 19) {
            const sp = new THREE.Mesh(spireGeo, spireMat);
            sp.position.set(bMesh.position.x, cap.position.y + 3.0, bMesh.position.z);
            g.add(sp);
            const bc = new THREE.Mesh(beaconGeo, beaconRedMat);
            bc.position.set(bMesh.position.x, sp.position.y + 2.45, bMesh.position.z);
            g.add(bc);
          }
        }
        // Distant background tower silhouette for deep skyline
        const dw = rand(7, 11), dh = rand(24, 42);
        const farB = new THREE.Mesh(bldgGeo, bldgMats[(idx + 2) % bldgMats.length]);
        farB.scale.set(dw, dh, 8);
        farB.position.set(side * (22 + rand(2, 10)), dh * 0.5 - 8, rand(-6, 6));
        g.add(farB);
      }

      // Elevated side sky-monorail guideway on right side (adds depth like Sample A)
      const monoBeam = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(1.1, 0.75, CHUNK_LEN)), monoBeamMat);
      monoBeam.position.set(8.8, 5.8, 0);
      g.add(monoBeam);
      const monoPier = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(0.75, 11, 0.9)), concreteMat);
      monoPier.position.set(8.8, 0.1, 0);
      g.add(monoPier);

      // Holographic "CYNO" & "IIT" signs every 2nd chunk
      if (idx % 2 === 0) {
        const signL = new THREE.Mesh(signGeo, signCynoMat);
        signL.position.set(-7.6, 5.8, 2);
        signL.rotation.y = 0.25;
        g.add(signL);
      } else {
        const signR = new THREE.Mesh(signGeo, signIitMat);
        signR.position.set(7.6, 7.2, -2);
        signR.rotation.y = -0.25;
        g.add(signR);
      }

      g.traverse((o) => { o.frustumCulled = false; });
      g.position.z = 10 - idx * CHUNK_LEN;
      scene.add(g);
      return g;
    }

    for (let i = 0; i < NUM_CHUNKS; i++) trackChunks.push(buildChunk(i));

    // Background animated sky-monorail train cruising overhead on the right guideway
    const skyTrain = new THREE.Group();
    const skyBody = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(1.5, 1.4, 18)), trackMat(new THREE.MeshStandardMaterial({ map: tex.trainPearl, roughness: 0.35, metalness: 0.3 })));
    skyBody.position.y = 0.95;
    skyTrain.add(skyBody);
    skyTrain.position.set(8.8, 6.2, -90);
    skyTrain.traverse((o) => { o.frustumCulled = false; });
    scene.add(skyTrain);

    // ---- Obstacle & Battery Builders (Realistic PBR + Cast Shadows) ----
    const trainMats = [
      { body: trackMat(new THREE.MeshStandardMaterial({ map: tex.trainTeal, roughness: 0.22, metalness: 0.36, envMapIntensity: 1.5 })), nose: trackMat(new THREE.MeshStandardMaterial({ color: '#1795a0', roughness: 0.18, metalness: 0.42, envMapIntensity: 1.6 })), trim: trackMat(new THREE.MeshBasicMaterial({ color: '#ffd166' })) },
      { body: trackMat(new THREE.MeshStandardMaterial({ map: tex.trainOrange, roughness: 0.22, metalness: 0.36, envMapIntensity: 1.5 })), nose: trackMat(new THREE.MeshStandardMaterial({ color: '#e57024', roughness: 0.18, metalness: 0.42, envMapIntensity: 1.6 })), trim: trackMat(new THREE.MeshBasicMaterial({ color: '#6ff6ff' })) },
      { body: trackMat(new THREE.MeshStandardMaterial({ map: tex.trainPearl, roughness: 0.20, metalness: 0.38, envMapIntensity: 1.55 })), nose: trackMat(new THREE.MeshStandardMaterial({ color: '#dde5ee', roughness: 0.16, metalness: 0.42, envMapIntensity: 1.6 })), trim: trackMat(new THREE.MeshBasicMaterial({ color: '#ff4d5e' })) },
    ];
    const trainGlassMat = trackMat(new THREE.MeshStandardMaterial({ color: '#0d1926', roughness: 0.06, metalness: 0.92, envMapIntensity: 1.85 }));
    const trainLedMat = trackMat(new THREE.MeshBasicMaterial({ map: tex.trainLed }));
    const trainBeamMat = trackMat(new THREE.MeshBasicMaterial({ map: tex.beamGrad, transparent: true, opacity: 0.65, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide }));
    const headlightMat = trackMat(new THREE.MeshBasicMaterial({ color: '#fffde8' }));
    const headHaloMat = trackMat(new THREE.MeshBasicMaterial({ map: tex.glow, color: '#ffeaa8', transparent: true, opacity: 0.9, blending: THREE.AdditiveBlending, depthWrite: false }));
    const hazardMat = trackMat(new THREE.MeshStandardMaterial({ map: tex.hazard, roughness: 0.34, metalness: 0.18, envMapIntensity: 1.15 }));
    const barrierLegMat = trackMat(new THREE.MeshStandardMaterial({ color: '#394654', roughness: 0.42, metalness: 0.68, envMapIntensity: 1.25 }));
    const droneOrangeMat = trackMat(new THREE.MeshStandardMaterial({ color: '#ec6e20', roughness: 0.22, metalness: 0.52, envMapIntensity: 1.45 }));
    const droneGlowMat = trackMat(new THREE.MeshBasicMaterial({ color: '#ffae42' }));
    const rotorMat = trackMat(new THREE.MeshBasicMaterial({ color: '#e6faff', transparent: true, opacity: 0.46, side: THREE.DoubleSide }));
    const batBodyMat = trackMat(new THREE.MeshStandardMaterial({ map: tex.battery, emissive: '#14a84b', emissiveIntensity: 0.72, roughness: 0.18, metalness: 0.22, envMapIntensity: 1.3 }));
    const batCapMat = trackMat(new THREE.MeshStandardMaterial({ color: '#dce6ef', roughness: 0.16, metalness: 0.92, envMapIntensity: 1.6 }));
    const batHaloMat = trackMat(new THREE.MeshBasicMaterial({ map: tex.glow, color: '#5eff8f', transparent: true, opacity: 0.52, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide }));

    const haloDiscGeo = trackGeo(new THREE.CircleGeometry(0.48, 14));
    const headBeamGeo = trackGeo(new THREE.PlaneGeometry(1.75, 5.2));
    headBeamGeo.rotateX(-Math.PI / 2);
    const batCylGeo = trackGeo(new THREE.CylinderGeometry(0.24, 0.24, 0.64, 16));
    const batCapGeo = trackGeo(new THREE.CylinderGeometry(0.25, 0.25, 0.08, 16));
    const batTipGeo = trackGeo(new THREE.CylinderGeometry(0.11, 0.11, 0.09, 12));
    const batHaloGeo = trackGeo(new THREE.PlaneGeometry(1.15, 1.15));
    const batShadGeo = trackGeo(new THREE.PlaneGeometry(0.85, 0.85));

    function makeTrainMesh(len, styleIdx) {
      const m = trainMats[styleIdx % trainMats.length];
      const g = new THREE.Group();
      const body = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(2.04, 2.34, len)), [m.body, m.body, m.nose, darkMetalMat, m.nose, m.nose]);
      body.position.y = 1.44;
      body.castShadow = true;
      body.receiveShadow = true;
      g.add(body);
      // Aerodynamic sloped roof fairing + HVAC pods
      const roof = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(1.64, 0.26, len - 0.8)), roofMat);
      roof.position.y = 2.72;
      roof.castShadow = true;
      g.add(roof);
      for (let rz = -len * 0.3; rz <= len * 0.3; rz += 5.5) {
        const hvac = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(1.1, 0.20, 2.1)), gantryMat);
        hvac.position.set(0, 2.92, rz);
        g.add(hvac);
      }
      // Undercarriage bogies & rubber front coupler bumper
      const under = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(1.72, 0.36, len - 0.7)), visorMat);
      under.position.y = 0.22;
      g.add(under);
      const bumper = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(1.94, 0.26, 0.36)), visorMat);
      bumper.position.set(0, 0.42, len * 0.5 + 0.16);
      g.add(bumper);
      // Sculpted aerodynamic sloped nose cowl (+Z front)
      const noseSlope = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(1.92, 0.72, 0.46)), m.nose);
      noseSlope.position.set(0, 0.88, len * 0.5 + 0.16);
      noseSlope.rotation.x = 0.22;
      noseSlope.castShadow = true;
      g.add(noseSlope);
      // Curved reflective cab windshield + glowing CYNO EXPRESS LED headsign
      const ws = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(1.72, 0.96, 0.16)), trainGlassMat);
      ws.position.set(0, 1.84, len * 0.5 + 0.08);
      ws.rotation.x = -0.22;
      g.add(ws);
      const led = new THREE.Mesh(trackGeo(new THREE.PlaneGeometry(1.26, 0.24)), trainLedMat);
      led.position.set(0, 2.42, len * 0.5 + 0.06);
      g.add(led);
      const frontTrim = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(1.90, 0.13, 0.16)), m.trim);
      frontTrim.position.set(0, 1.24, len * 0.5 + 0.26);
      g.add(frontTrim);
      // Headlights + volumetric headlight beam wash sweeping onto the rails ahead
      for (const side of [-1, 1]) {
        const hl = new THREE.Mesh(trackGeo(new THREE.CircleGeometry(0.15, 14)), headlightMat);
        hl.position.set(side * 0.62, 0.88, len * 0.5 + 0.40);
        g.add(hl);
        const halo = new THREE.Mesh(haloDiscGeo, headHaloMat);
        halo.position.set(side * 0.62, 0.88, len * 0.5 + 0.42);
        g.add(halo);
      }
      const beamWash = new THREE.Mesh(headBeamGeo, trainBeamMat);
      beamWash.position.set(0, 0.05, len * 0.5 + 2.85);
      g.add(beamWash);
      // Grounded contact shadow
      const sh = new THREE.Mesh(trackGeo(new THREE.PlaneGeometry(2.6, len + 1.4)), shadowMat);
      sh.rotation.x = -Math.PI / 2;
      sh.position.y = 0.025;
      g.add(sh);
      g.traverse((o) => { o.frustumCulled = false; });
      return g;
    }

    function makeBarrierMesh() {
      const g = new THREE.Group();
      const board = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(2.14, 0.56, 0.20)), hazardMat);
      board.position.y = 0.84;
      board.castShadow = true;
      board.receiveShadow = true;
      g.add(board);
      const lowerRail = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(1.94, 0.10, 0.12)), barrierLegMat);
      lowerRail.position.y = 0.34;
      g.add(lowerRail);
      const topBar = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(2.12, 0.07, 0.24)), barrierLegMat);
      topBar.position.y = 1.15;
      g.add(topBar);
      for (const side of [-1, 1]) {
        const leg = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(0.16, 0.96, 0.48)), barrierLegMat);
        leg.position.set(side * 0.84, 0.48, 0);
        leg.castShadow = true;
        g.add(leg);
        const foot = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(0.28, 0.10, 0.72)), barrierLegMat);
        foot.position.set(side * 0.84, 0.05, 0);
        g.add(foot);
        // Amber corner LED warning beacons
        const beacon = new THREE.Mesh(trackGeo(new THREE.CylinderGeometry(0.08, 0.09, 0.16, 10)), droneGlowMat);
        beacon.position.set(side * 0.88, 1.26, 0);
        g.add(beacon);
        const bHalo = new THREE.Mesh(haloDiscGeo, headHaloMat);
        bHalo.scale.setScalar(0.55);
        bHalo.position.set(side * 0.88, 1.28, 0.12);
        g.add(bHalo);
      }
      const sh = new THREE.Mesh(trackGeo(new THREE.PlaneGeometry(2.4, 1.15)), shadowMat);
      sh.rotation.x = -Math.PI / 2;
      sh.position.y = 0.025;
      g.add(sh);
      g.traverse((o) => { o.frustumCulled = false; });
      return g;
    }

    function makeDroneMesh() {
      const g = new THREE.Group();
      const body = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(0.96, 0.46, 0.64)), droneOrangeMat);
      body.position.y = 2.26;
      body.castShadow = true;
      g.add(body);
      const topCap = new THREE.Mesh(trackGeo(new THREE.CylinderGeometry(0.32, 0.44, 0.14, 12)), barrierLegMat);
      topCap.position.y = 2.54;
      g.add(topCap);
      // Recessed glossy camera gimbal + glowing iris
      const gimbal = new THREE.Mesh(trackGeo(new THREE.CylinderGeometry(0.20, 0.20, 0.14, 14)), trainGlassMat);
      gimbal.rotation.x = Math.PI / 2;
      gimbal.position.set(0, 2.24, 0.30);
      g.add(gimbal);
      const eye = new THREE.Mesh(trackGeo(new THREE.CircleGeometry(0.12, 14)), droneGlowMat);
      eye.position.set(0, 2.24, 0.38);
      g.add(eye);
      const rotors = [];
      for (const sx of [-1, 1]) {
        const arm = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(0.72, 0.08, 0.11)), barrierLegMat);
        arm.position.set(sx * 0.72, 2.38, 0);
        arm.castShadow = true;
        g.add(arm);
        const pod = new THREE.Mesh(trackGeo(new THREE.CylinderGeometry(0.08, 0.09, 0.16, 10)), barrierLegMat);
        pod.position.set(sx * 1.02, 2.40, 0);
        g.add(pod);
        const rot = new THREE.Mesh(trackGeo(new THREE.CircleGeometry(0.38, 16)), rotorMat);
        rot.rotation.x = -Math.PI / 2;
        rot.position.set(sx * 1.02, 2.50, 0);
        g.add(rot);
        rotors.push(rot);
        // Glowing amber curved holographic security arcs (clear bottom gap for ducking!)
        const arc = new THREE.Mesh(trackGeo(new THREE.TorusGeometry(0.86, 0.06, 8, 18, Math.PI * 0.56)), droneGlowMat);
        arc.position.set(0, 1.72, 0);
        arc.rotation.z = sx < 0 ? Math.PI * 0.72 : -Math.PI * 0.28;
        g.add(arc);
      }
      // Subtle horizontal top bar so silhouette reads immediately as "duck under"
      const bar = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(2.05, 0.14, 0.14)), hazardMat);
      bar.position.y = 1.48;
      bar.castShadow = true;
      g.add(bar);
      const sh = new THREE.Mesh(trackGeo(new THREE.PlaneGeometry(2.2, 1.2)), shadowMat);
      sh.rotation.x = -Math.PI / 2;
      sh.position.y = 0.025;
      g.add(sh);
      g.traverse((o) => { o.frustumCulled = false; });
      return { mesh: g, rotors };
    }

    function makeBatteryMesh() {
      const g = new THREE.Group();
      const spin = new THREE.Group();
      const cyl = new THREE.Mesh(batCylGeo, batBodyMat);
      spin.add(cyl);
      const capTop = new THREE.Mesh(batCapGeo, batCapMat); capTop.position.y = 0.34; spin.add(capTop);
      const capBot = new THREE.Mesh(batCapGeo, batCapMat); capBot.position.y = -0.34; spin.add(capBot);
      const tip = new THREE.Mesh(batTipGeo, batCapMat); tip.position.y = 0.41; spin.add(tip);
      spin.rotation.z = 0.22;
      g.add(spin);
      const halo = new THREE.Mesh(batHaloGeo, batHaloMat);
      g.add(halo);
      const sh = new THREE.Mesh(batShadGeo, shadowMat);
      sh.rotation.x = -Math.PI / 2;
      sh.position.y = 0.03;
      g.add(sh);
      g.traverse((o) => { o.frustumCulled = false; });
      return { mesh: g, spin, shadow: sh };
    }

    // ---- Pooled 3D Spark Particle System (zero per-frame allocations) ----
    const MAX_PARTS = 90;
    const partGeo = trackGeo(new THREE.BoxGeometry(0.11, 0.11, 0.11));
    const parts = [];
    for (let i = 0; i < MAX_PARTS; i++) {
      const mat = trackMat(new THREE.MeshBasicMaterial({ color: '#ffaa44', transparent: true, opacity: 1 }), false);
      const mesh = new THREE.Mesh(partGeo, mat);
      mesh.visible = false;
      scene.add(mesh);
      parts.push({ mesh, mat, active: false, x: 0, y: 0, z: 0, vx: 0, vy: 0, vz: 0, life: 0, maxLife: 1, sz: 1 });
    }
    let partCursor = 0;
    function spawnSpark(x, y, z, vx, vy, vz, life, colorHex, sz = 1) {
      const p = parts[partCursor];
      partCursor = (partCursor + 1) % MAX_PARTS;
      p.active = true; p.x = x; p.y = y; p.z = z;
      p.vx = vx; p.vy = vy; p.vz = vz;
      p.life = life; p.maxLife = life; p.sz = sz;
      p.mat.color.set(colorHex);
      p.mat.opacity = 1;
      p.mesh.visible = true;
      p.mesh.position.set(x, y, z);
      p.mesh.scale.setScalar(sz);
    }
    function sparkBurst(x, y, z, n, colorHex, spread = 4.5, up = 4.2, sz = 1.2) {
      for (let i = 0; i < n; i++) {
        const ang = Math.random() * Math.PI * 2;
        const spd = rand(0.4, 1.0) * spread;
        spawnSpark(x, y, z, Math.cos(ang) * spd, rand(0.3, 1.0) * up, Math.sin(ang) * spd + rand(0, 3), rand(0.28, 0.62), colorHex, sz * rand(0.7, 1.3));
      }
    }

    // ---- Floating HUD Popups (world-projected to screen) ----
    const projVec = new THREE.Vector3();
    function floatPopup(text, worldX, worldY, worldZ, cls = '') {
      projVec.set(worldX, worldY, worldZ).project(camera);
      const sx = (projVec.x * 0.5 + 0.5) * 100;
      const sy = (-projVec.y * 0.5 + 0.5) * 100;
      const node = document.createElement('div');
      node.className = 'run-pop' + (cls ? ' ' + cls : '');
      node.textContent = text;
      node.style.left = `${clamp(sx, 14, 86)}%`;
      node.style.top = `${clamp(sy, 18, 78)}%`;
      fxEl.appendChild(node);
      setTimeout(() => node.remove(), 750);
    }
    function flashDamage() {
      flashEl.classList.add('on');
      setTimeout(() => flashEl.classList.remove('on'), 180);
    }
    function touchRipple(clientX, clientY) {
      const r = el.getBoundingClientRect();
      const node = document.createElement('div');
      node.className = 'run-ripple';
      node.style.left = `${clientX - r.left}px`;
      node.style.top = `${clientY - r.top}px`;
      fxEl.appendChild(node);
      setTimeout(() => node.remove(), 400);
    }

    // ---- Game State ----
    const robot = {
      lane: 1, prevLane: 1, x: 0, vx: 0,
      y: 0, vy: 0, onGround: true,
      duckT: 0, jumpBuf: 0, duckBuf: 0,
      squashY: 1, bank: 0, wheelAngle: 0,
      hurt: 0, stumbleT: 0,
    };
    let mode = 'ready'; // ready | count | run | paused | crashed | over
    let speed = L.speed, travelled = 0, batteries = 0, lives = L.lives, combo = 0, comboTimer = 0;
    let countdown = 0, lastCountShown = -1, crashT = 0, clock = 0, camBlend = 0;
    let shake = 0, landDip = 0, wheelSparkAcc = 0;
    let nextWaveDist = 18;
    const obstacles = [];
    const pickups = [];

    const metres = () => Math.floor(travelled / 2.2);
    const score = () => metres() + batteries * 10;
    const result = () => ({ score: score(), metres: metres(), batteries });

    // ---- HUD Sync ----
    let lastDistTxt = '', lastScoreTxt = '', lastBatTxt = '';
    function syncHud() {
      const m = `${metres()} m`, sc = score().toLocaleString(), b = String(batteries);
      if (m !== lastDistTxt) { distEl.textContent = m; lastDistTxt = m; }
      if (sc !== lastScoreTxt) { scoreEl.textContent = sc; lastScoreTxt = sc; }
      if (b !== lastBatTxt) {
        batEl.textContent = b; lastBatTxt = b;
        batWrapEl.classList.remove('bump'); void batWrapEl.offsetWidth; batWrapEl.classList.add('bump');
      }
      lifeNodes.forEach((n, i) => n.classList.toggle('lost', i >= lives));
    }

    function showReadyOverlay() {
      centerEl.classList.remove('hidden');
      centerEl.innerHTML = `
        <div class="run-ready-card">
          <div class="run-cta">Tap to Run</div>
          <div class="run-hints">
            <span class="run-hint"><b>← →</b> Swipe or tap sides</span>
            <span class="run-hint"><b>↑</b> Jump</span>
            <span class="run-hint"><b>↓</b> Roll / fast drop</span>
          </div>
        </div>`;
    }
    function showCountOverlay(label, isSub = false) {
      centerEl.classList.remove('hidden');
      centerEl.innerHTML = isSub
        ? `<div class="run-count-sub">${label}</div>`
        : `<div class="run-count-num">${label}</div>`;
    }
    function hideOverlay() {
      centerEl.classList.add('hidden');
      centerEl.innerHTML = '';
    }
    showReadyOverlay();
    syncHud();

    // ---- Fair Pattern-Based Wave Spawner ----
    function addTrain(lane, zCenter, len, moving = false) {
      const mesh = makeTrainMesh(len, Math.floor(Math.random() * 3));
      mesh.position.set(LANE_X[lane], 0, zCenter);
      scene.add(mesh);
      obstacles.push({
        kind: 'train', lane, x: LANE_X[lane], z: zCenter, halfLen: len * 0.5,
        extraSpeed: moving ? rand(10, 16) : 0, mesh, nearMissed: false,
      });
    }
    function addBarrier(lane, z) {
      const mesh = makeBarrierMesh();
      mesh.position.set(LANE_X[lane], 0, z);
      scene.add(mesh);
      obstacles.push({ kind: 'barrier', lane, x: LANE_X[lane], z, halfLen: 0.4, extraSpeed: 0, mesh, nearMissed: false });
    }
    function addDrone(lane, z) {
      const d = makeDroneMesh();
      d.mesh.position.set(LANE_X[lane], 0, z);
      scene.add(d.mesh);
      obstacles.push({ kind: 'drone', lane, x: LANE_X[lane], z, halfLen: 0.45, extraSpeed: 0, mesh: d.mesh, rotors: d.rotors, nearMissed: false });
    }
    function addBattery(lane, z, y = 0.85) {
      const b = makeBatteryMesh();
      b.mesh.position.set(LANE_X[lane], y, z);
      b.shadow.position.y = 0.03 - y;
      scene.add(b.mesh);
      pickups.push({ lane, x: LANE_X[lane], y, baseY: y, z, t: Math.random() * 6, got: false, pull: false, ...b });
    }
    function addBatteryLine(lane, zStart, count, step = 3.4, y = 0.85) {
      for (let i = 0; i < count; i++) addBattery(lane, zStart - i * step, y);
    }
    function addBatteryJumpArc(lane, zCenter) {
      for (let i = -2; i <= 2; i++) {
        const frac = (i + 2) / 4;
        addBattery(lane, zCenter + i * 2.1, 0.8 + Math.sin(frac * Math.PI) * 1.75);
      }
    }

    function spawnWave() {
      const m = metres();
      const canDrone = m >= L.droneAfter;
      const canMove = m >= L.movingAfter;
      const baseZ = -132;
      const lanes = [0, 1, 2];
      const openLane = pick(lanes);
      const otherLanes = lanes.filter((l) => l !== openLane);
      const roll = Math.random();
      let waveSpan = 16;

      if (roll < 0.28) {
        // Pattern 1: One train + barrier in another lane + guiding battery line in open lane
        const tLen = pick([14, 20]);
        const moving = canMove && Math.random() < 0.45;
        addTrain(otherLanes[0], baseZ - tLen * 0.5, tLen, moving);
        if (Math.random() < 0.7) addBarrier(otherLanes[1], baseZ - 4);
        addBatteryLine(openLane, baseZ + 2, 5, 3.4, 0.85);
        waveSpan = tLen + (moving ? 14 : 6);
      } else if (roll < 0.54) {
        // Pattern 2: Train canyon (2 side trains or 2 trains leaving 1 clean lane with optional barrier/drone)
        const tLen = pick([14, 18]);
        const moving = canMove && Math.random() < 0.35;
        addTrain(otherLanes[0], baseZ - tLen * 0.5, tLen, moving);
        addTrain(otherLanes[1], baseZ - tLen * 0.5 - 3, tLen, false);
        if (Math.random() < 0.55) {
          if (canDrone && Math.random() < 0.5) {
            addDrone(openLane, baseZ - tLen * 0.45);
            addBatteryLine(openLane, baseZ - 2, 4, 3.2, 0.62);
          } else {
            addBarrier(openLane, baseZ - tLen * 0.45);
            addBatteryJumpArc(openLane, baseZ - tLen * 0.45);
          }
        } else {
          addBatteryLine(openLane, baseZ, 5, 3.3, 0.85);
        }
        waveSpan = tLen + (moving ? 16 : 8);
      } else if (roll < 0.78) {
        // Pattern 3: Barrier & Drone rhythm across all 3 lanes (every lane is playable!)
        const useDrone = canDrone && Math.random() < 0.65;
        if (useDrone) {
          addDrone(otherLanes[0], baseZ);
          addBarrier(otherLanes[1], baseZ);
          addBatteryJumpArc(otherLanes[1], baseZ);
          if (Math.random() < 0.5) addDrone(openLane, baseZ - 13);
        } else {
          addBarrier(otherLanes[0], baseZ);
          addBarrier(otherLanes[1], baseZ);
          addBatteryJumpArc(otherLanes[0], baseZ);
          addBatteryLine(openLane, baseZ + 2, 4, 3.3, 0.85);
        }
        waveSpan = 16;
      } else {
        // Pattern 4: High-low slalom (barrier then drone or train ahead)
        addBarrier(openLane, baseZ);
        addBatteryJumpArc(openLane, baseZ);
        if (canDrone) {
          addDrone(openLane, baseZ - 15);
          addBatteryLine(openLane, baseZ - 11, 3, 3.0, 0.62);
        } else {
          addTrain(otherLanes[0], baseZ - 14, 14, false);
        }
        addBarrier(otherLanes[1], baseZ - 6);
        waveSpan = 24;
      }

      const reactGap = speed * rand(0.68, 1.05) * L.gapScale;
      nextWaveDist = waveSpan + reactGap;
    }

    // ---- Actions & Touch-Only Controls ----
    function moveLane(dir) {
      if (mode !== 'run') return;
      const next = clamp(robot.lane + dir, 0, 2);
      if (next === robot.lane) return;
      robot.prevLane = robot.lane;
      robot.lane = next;
      robot.squashY = 0.9;
      sfx.swipe();
    }
    function requestJump() {
      if (mode !== 'run') return;
      robot.jumpBuf = 0.16;
      tryJump();
    }
    function tryJump() {
      if (!robot.onGround || robot.jumpBuf <= 0) return;
      robot.jumpBuf = 0;
      robot.duckT = 0;
      robot.onGround = false;
      robot.vy = JUMP_V;
      robot.squashY = 1.24;
      sfx.jump();
      sparkBurst(robot.x, 0.25, 0.15, 10, '#70f8ff', 3.4, 2.2, 1.0);
    }
    function requestDuck() {
      if (mode !== 'run') return;
      if (!robot.onGround) {
        // Fast-drop slam straight down into a roll!
        robot.vy = Math.min(robot.vy, -28);
        robot.duckBuf = 0.35;
        sfx.slam();
      } else {
        robot.duckT = ROLL_SECS;
        robot.squashY = 0.72;
        sfx.duck();
        sparkBurst(robot.x, 0.18, 0.2, 6, '#ffbb55', 2.6, 1.8, 0.9);
      }
    }

    let pointer = null;
    function onPointerDown(e) {
      sfx.unlock();
      if (mode === 'ready') {
        touchRipple(e.clientX, e.clientY);
        mode = 'count';
        countdown = 1.95;
        lastCountShown = -1;
        sfx.tick();
        return;
      }
      if (mode !== 'run') return;
      pointer = { id: e.pointerId, x: e.clientX, y: e.clientY, handled: false };
      touchRipple(e.clientX, e.clientY);
      try { canvas.setPointerCapture(e.pointerId); } catch (err) {}
    }
    function onPointerMove(e) {
      if (!pointer || pointer.id !== e.pointerId || pointer.handled || mode !== 'run') return;
      const dx = e.clientX - pointer.x;
      const dy = e.clientY - pointer.y;
      if (Math.hypot(dx, dy) < 24) return;
      pointer.handled = true;
      if (Math.abs(dx) > Math.abs(dy)) moveLane(dx < 0 ? -1 : 1);
      else if (dy < 0) requestJump();
      else requestDuck();
    }
    function onPointerUp(e) {
      if (!pointer || pointer.id !== e.pointerId) return;
      const wasTap = !pointer.handled;
      pointer = null;
      if (!wasTap || mode !== 'run') return;
      // Subtle tap-to-steer fallback for casual touchscreen visitors
      const r = el.getBoundingClientRect();
      const xf = (e.clientX - r.left) / Math.max(1, r.width);
      const yf = (e.clientY - r.top) / Math.max(1, r.height);
      if (xf < 0.32) moveLane(-1);
      else if (xf > 0.68) moveLane(1);
      else if (yf > 0.72) requestDuck();
      else requestJump();
    }
    function onPointerCancel(e) {
      if (pointer && pointer.id === e.pointerId) pointer = null;
    }
    canvas.addEventListener('pointerdown', onPointerDown);
    canvas.addEventListener('pointermove', onPointerMove);
    canvas.addEventListener('pointerup', onPointerUp);
    canvas.addEventListener('pointercancel', onPointerCancel);

    // ---- Crash & Side-Graze Handling ----
    function clearNearbyObstacles() {
      for (let i = obstacles.length - 1; i >= 0; i--) {
        if (obstacles[i].z > -38) {
          scene.remove(obstacles[i].mesh);
          obstacles.splice(i, 1);
        }
      }
    }
    function triggerCrash(hitObs) {
      lives--;
      mode = 'crashed';
      crashT = lives > 0 ? 0.95 : 1.15;
      shake = 0.75;
      robot.duckT = 0;
      robot.jumpBuf = 0;
      robot.duckBuf = 0;
      dizzyGroup.visible = true;
      sfx.crash();
      flashDamage();
      sparkBurst(robot.x, robot.y + 1.0, 0.2, 26, '#ffae42', 6.5, 6.5, 1.35);
      sparkBurst(robot.x, robot.y + 0.9, 0.2, 12, theme.accent, 5.2, 5.0, 1.15);
      if (hitObs) {
        const idx = obstacles.indexOf(hitObs);
        if (idx >= 0) { scene.remove(hitObs.mesh); obstacles.splice(idx, 1); }
      }
      syncHud();
      if (lives > 0 && opts.onCrash) opts.onCrash(lives);
    }

    // ---- Portrait & Mobile Responsive Resize + Adaptive FPS Watchdog ----
    let aspect = 1.6, baseDpr = Math.min(1.6, window.devicePixelRatio || 1), activeDpr = baseDpr;
    let slowAccum = 0;
    function resize() {
      const r = el.getBoundingClientRect();
      const w = Math.max(1, r.width), h = Math.max(1, r.height);
      aspect = w / h;
      renderer.setPixelRatio(activeDpr);
      renderer.setSize(w, h, false);
      camera.aspect = aspect;
      camera.updateProjectionMatrix();
    }
    const ro = new ResizeObserver(resize);
    ro.observe(el);
    resize();

    // ---- Update Loop ----
    function stepParticles(dt, worldDz) {
      for (let i = 0; i < MAX_PARTS; i++) {
        const p = parts[i];
        if (!p.active) continue;
        p.life -= dt;
        if (p.life <= 0) { p.active = false; p.mesh.visible = false; continue; }
        p.x += p.vx * dt;
        p.y += p.vy * dt;
        p.z += p.vz * dt + worldDz * 0.45;
        p.vy -= 14 * dt;
        if (p.y < 0.05) { p.y = 0.05; p.vy *= -0.35; }
        const f = p.life / p.maxLife;
        p.mesh.position.set(p.x, p.y, p.z);
        p.mesh.scale.setScalar(p.sz * f);
        p.mat.opacity = f;
      }
    }

    function update(dt) {
      clock += dt;
      skyMat.uniforms.uTime.value = clock;
      shake = Math.max(0, shake - dt * 2.4);
      landDip *= Math.pow(0.001, dt);
      comboTimer = Math.max(0, comboTimer - dt);
      if (comboTimer <= 0) combo = 0;

      // Sky monorail cruises gently overhead
      skyTrain.position.z += 24 * dt;
      if (skyTrain.position.z > 28) skyTrain.position.z = -140;

      if (mode === 'ready') {
        robot.wheelAngle -= 9 * dt;
        camBlend = 0;
        curveUniform.value.set(0.00075, -0.00095);
        animateRobot(dt, false);
        stepParticles(dt, 0);
        updateCamera(dt);
        return;
      }

      if (mode === 'count') {
        countdown -= dt;
        camBlend = Math.min(1, camBlend + dt * 1.9);
        robot.wheelAngle -= 14 * dt;
        const shown = Math.max(1, Math.ceil(countdown));
        if (shown !== lastCountShown && countdown > 0) {
          lastCountShown = shown;
          showCountOverlay(String(shown));
          sfx.tick();
        }
        if (countdown <= 0) {
          mode = 'run';
          camBlend = 1;
          hideOverlay();
          sfx.go();
        }
        animateRobot(dt, false);
        stepParticles(dt, 0);
        updateCamera(dt);
        return;
      }

      if (mode === 'paused') {
        updateCamera(dt);
        return;
      }

      if (mode === 'crashed') {
        crashT -= dt;
        dizzyGroup.rotation.y += dt * 7;
        leanGroup.rotation.z = Math.sin(clock * 28) * 0.24;
        stepParticles(dt, 0);
        updateCamera(dt);
        if (crashT <= 0) {
          dizzyGroup.visible = false;
          if (lives > 0) {
            clearNearbyObstacles();
            robot.hurt = 2.0;
            mode = 'count';
            countdown = 1.6;
            lastCountShown = -1;
            sfx.tick();
          } else {
            mode = 'over';
            if (opts.onOver) opts.onOver(result());
          }
        }
        return;
      }

      if (mode !== 'run') return;

      // ---- Active Running Physics ----
      camBlend = Math.min(1, camBlend + dt * 3.5);
      speed = Math.min(L.max, speed + L.accel * dt);
      const dz = speed * dt;
      travelled += dz;
      robot.wheelAngle -= dz / 0.44;
      robot.hurt = Math.max(0, robot.hurt - dt);
      robot.stumbleT = Math.max(0, robot.stumbleT - dt);
      robot.jumpBuf = Math.max(0, robot.jumpBuf - dt);
      robot.duckBuf = Math.max(0, robot.duckBuf - dt);
      robot.duckT = Math.max(0, robot.duckT - dt);

      // Gentle dynamic Subway Surfers-style horizon curve
      curveUniform.value.set(Math.sin(travelled * 0.0085) * 0.00135, -0.00095);

      // Scroll pooled viaduct chunks seamlessly
      for (const ch of trackChunks) {
        ch.position.z += dz;
        if (ch.position.z > 24) ch.position.z -= NUM_CHUNKS * CHUNK_LEN;
      }

      // Snappy spring-eased lane switching
      const targetX = LANE_X[robot.lane];
      const dxLane = targetX - robot.x;
      const prevX = robot.x;
      robot.x += dxLane * Math.min(1, dt * 16.5);
      robot.vx = (robot.x - prevX) / Math.max(0.001, dt);

      // Jump & landing physics
      if (!robot.onGround) {
        robot.vy -= GRAVITY * dt;
        robot.y += robot.vy * dt;
        if (robot.y <= 0) {
          robot.y = 0;
          const hardSlam = robot.vy < -20;
          robot.vy = 0;
          robot.onGround = true;
          robot.squashY = hardSlam ? 0.68 : 0.78;
          landDip = hardSlam ? 0.32 : 0.16;
          sparkBurst(robot.x, 0.12, 0.15, hardSlam ? 10 : 5, '#ffd485', 2.8, 1.8, 0.9);
          if (robot.duckBuf > 0) {
            robot.duckBuf = 0;
            robot.duckT = ROLL_SECS;
            sfx.duck();
          } else if (robot.jumpBuf > 0) {
            tryJump();
          }
        }
      } else if (robot.jumpBuf > 0) {
        tryJump();
      }

      // Continuous mono-wheel spark trail (iconic look from Sample A!)
      if (robot.onGround) {
        wheelSparkAcc += dt * (robot.duckT > 0 ? 48 : 26);
        while (wheelSparkAcc >= 1) {
          wheelSparkAcc -= 1;
          const col = Math.random() < 0.35 ? theme.accent : '#ffbb44';
          spawnSpark(
            robot.x + rand(-0.14, 0.14), 0.12, 0.35,
            rand(-1.1, 1.1), rand(0.9, 2.8), rand(4.5, 8.5),
            rand(0.18, 0.36), col, rand(0.65, 1.15)
          );
        }
      }

      // Spawn waves
      nextWaveDist -= dz;
      if (nextWaveDist <= 0) spawnWave();

      // Update obstacles & check collisions
      const ducking = robot.duckT > 0 && robot.onGround;
      const headY = robot.y + (ducking ? 0.90 : 1.92);

      for (let i = obstacles.length - 1; i >= 0; i--) {
        const o = obstacles[i];
        const prevFrontZ = o.z + o.halfLen;
        o.z += (speed + o.extraSpeed) * dt;
        o.mesh.position.z = o.z;
        if (o.kind === 'drone') {
          o.mesh.position.y = Math.sin(clock * 5.5 + i) * 0.08;
          o.rotors.forEach((r) => { r.rotation.z += dt * 32; });
        }
        if (o.z - o.halfLen > 14) {
          scene.remove(o.mesh);
          obstacles.splice(i, 1);
          continue;
        }
        if (robot.hurt > 0) continue;

        const zFront = o.z + o.halfLen;
        const zBack = o.z - o.halfLen;
        const zHit = zFront > -0.42 && zBack < 0.45;
        const xDist = Math.abs(robot.x - o.x);

        if (zHit) {
          if (o.kind === 'train') {
            if (xDist < 1.24 && robot.y < 2.55) {
              // Forgiving side-graze bounce-back if swiping sideways into a train flank
              if (prevFrontZ > 0.65 && robot.prevLane !== robot.lane && robot.stumbleT <= 0) {
                robot.lane = robot.prevLane;
                robot.stumbleT = 0.55;
                shake = 0.28;
                sfx.stumble();
                sparkBurst(robot.x, 1.0, 0, 10, '#ffae42', 4.0, 3.0, 1.0);
                floatPopup('BUMP!', robot.x, 2.2, 0, 'bump');
              } else {
                triggerCrash(o);
                break;
              }
            }
          } else if (o.kind === 'barrier') {
            if (xDist < 1.12 && robot.y < 0.86) {
              triggerCrash(o);
              break;
            }
          } else if (o.kind === 'drone') {
            if (xDist < 1.12 && headY > 1.14 && robot.y < 2.65) {
              triggerCrash(o);
              break;
            }
          }
        }

        // Near-miss juice when zipping closely past an obstacle cleanly
        if (!o.nearMissed && o.z > 0.55 && o.z < 2.5) {
          const closeSide = xDist >= 1.15 && xDist < 2.65 && Math.abs(o.lane - robot.lane) === 1;
          const closeJump = o.kind === 'barrier' && xDist < 1.0 && robot.y >= 0.86;
          const closeDuck = o.kind === 'drone' && xDist < 1.0 && ducking;
          if (closeSide || closeJump || closeDuck) {
            o.nearMissed = true;
            if (closeJump || closeDuck) {
              sfx.nearmiss();
              floatPopup('CLOSE!', robot.x, robot.y + 2.15, 0, 'close');
            }
          }
        }
      }

      // Update & collect batteries
      for (let i = pickups.length - 1; i >= 0; i--) {
        const p = pickups[i];
        p.t += dt;
        p.z += dz;
        const bob = Math.sin(p.t * 4.5) * 0.14;
        if (!p.pull) {
          p.y = p.baseY + bob;
          const d3 = Math.hypot(robot.x - p.x, (robot.y + 0.95) - p.y, p.z);
          if (d3 < 1.75) p.pull = true;
        }
        if (p.pull) {
          p.x += (robot.x - p.x) * Math.min(1, dt * 22);
          p.y += ((robot.y + 0.95) - p.y) * Math.min(1, dt * 22);
          p.z += (0 - p.z) * Math.min(1, dt * 22);
        }
        p.mesh.position.set(p.x, p.y, p.z);
        p.spin.rotation.y += dt * 3.8;
        p.shadow.position.y = 0.03 - p.y;

        if (p.pull && Math.hypot(robot.x - p.x, (robot.y + 0.95) - p.y, p.z) < 0.85) {
          p.got = true;
          batteries++;
          combo++;
          comboTimer = 1.4;
          sfx.battery(combo - 1);
          sparkBurst(p.x, p.y, 0, 9, '#6cff8e', 3.4, 3.6, 0.95);
          floatPopup('+10', p.x, p.y + 0.6, 0);
        }

        if (p.got || p.z > 12) {
          scene.remove(p.mesh);
          pickups.splice(i, 1);
        }
      }

      animateRobot(dt, true);
      stepParticles(dt, dz);
      updateCamera(dt);
      syncHud();
    }

    function animateRobot(dt, running) {
      const ducking = robot.duckT > 0 && robot.onGround;
      robot.squashY += (1 - robot.squashY) * Math.min(1, dt * 13);
      const targetBank = running ? clamp(-robot.vx * 0.045, -0.44, 0.44) : 0;
      robot.bank += (targetBank - robot.bank) * Math.min(1, dt * 15);

      robotRoot.position.set(robot.x, robot.y, 0);
      wheelPivot.rotation.x = robot.wheelAngle;

      // Invulnerability blink after losing a life
      robotRoot.visible = !(robot.hurt > 0 && Math.floor(robot.hurt * 14) % 2 === 0);

      // Squash-and-stretch + duck tuck
      const sy = (ducking ? 0.56 : 1) * robot.squashY;
      const sxz = 1 / Math.sqrt(Math.max(0.5, sy));
      leanGroup.scale.set(sxz, sy, sxz);
      leanGroup.rotation.z = robot.bank;
      leanGroup.rotation.y = robot.bank * 0.35;
      leanGroup.rotation.x = ducking ? -0.34 : !robot.onGround ? clamp(-robot.vy * 0.018, -0.25, 0.25) : -0.10;

      // Dynamic arm swing / air balance
      const stride = running && robot.onGround ? Math.sin(clock * 13) * 0.32 : 0;
      leftArm.rotation.x = ducking ? -0.9 : !robot.onGround ? -0.65 : stride;
      rightArm.rotation.x = ducking ? -0.9 : !robot.onGround ? -0.65 : -stride;
      leftArm.rotation.z = !robot.onGround ? -0.55 : -0.18 - Math.max(0, -robot.bank) * 0.6;
      rightArm.rotation.z = !robot.onGround ? 0.55 : 0.18 + Math.max(0, robot.bank) * 0.6;

      // Springy antenna lag
      antPivot.rotation.z = -robot.bank * 0.9 + Math.sin(clock * 8) * 0.06;
      antPivot.rotation.x = running ? 0.22 + Math.sin(clock * 14) * 0.06 : Math.sin(clock * 4) * 0.05;

      // Grounded shadow scales down softly as Cynobot jumps higher
      const shScale = clamp(1 - robot.y * 0.22, 0.38, 1.0);
      robotShadow.position.set(robot.x, 0.03, 0);
      robotShadow.scale.setScalar(shScale);
      shadowFlatMat.opacity = 0.72 * shScale;

      // Jump thruster ring fade
      if (!robot.onGround && robot.vy > 0) {
        thrustRing.material.opacity = clamp(robot.vy / JUMP_V, 0, 0.85);
        thrustRing.scale.setScalar(1.0 + (1 - robot.vy / JUMP_V) * 0.6);
      } else {
        thrustRing.material.opacity = Math.max(0, thrustRing.material.opacity - dt * 5);
      }
    }

    function updateCamera(dt) {
      // Portrait & mobile adaptation: widen vertical FOV & pull camera back smoothly when aspect < 1
      const portraitAmt = clamp(1.05 - aspect, 0, 0.65);
      const speedFrac = clamp((speed - L.speed) / Math.max(1, L.max - L.speed), 0, 1);
      const targetFov = 58 + portraitAmt * 38 + (mode === 'run' ? speedFrac * 9 : 0);
      if (Math.abs(camera.fov - targetFov) > 0.05) {
        camera.fov += (targetFov - camera.fov) * Math.min(1, dt * 6);
        camera.updateProjectionMatrix();
      }

      // Ready attract camera (cinematic front-3/4 orbit showing Cynobot's glowing ring eyes)
      const orbAng = Math.sin(clock * 0.55) * 0.52;
      const orbR = 4.6 + portraitAmt * 2.2;
      const readyX = Math.sin(orbAng) * orbR;
      const readyY = 2.05 + portraitAmt * 0.45;
      const readyZ = -Math.cos(orbAng) * orbR;

      // Active chase camera
      const chaseX = robot.x * 0.56;
      const chaseY = 3.75 + portraitAmt * 1.35 + robot.y * 0.34 - landDip;
      const chaseZ = 6.7 + portraitAmt * 3.4;

      const t = camBlend * camBlend * (3 - 2 * camBlend); // smoothstep
      const sx = shake > 0 ? (Math.random() - 0.5) * shake * 0.6 : 0;
      const sy = shake > 0 ? (Math.random() - 0.5) * shake * 0.45 : 0;

      camera.position.set(
        readyX + (chaseX - readyX) * t + sx,
        readyY + (chaseY - readyY) * t + sy,
        readyZ + (chaseZ - readyZ) * t
      );
      const lookX = (robot.x * 0.34) * t;
      const lookY = 1.15 + (0.35 + robot.y * 0.22) * t;
      const lookZ = -14 * t;
      camera.lookAt(lookX, lookY, lookZ);
      camera.rotation.z += -robot.bank * 0.08 * t;
    }

    // ---- Main RAF Loop + Auto-FPS DPR Watchdog ----
    let raf = 0, last = performance.now(), stopped = false;
    function frame(now) {
      if (stopped) return;
      const rawDt = (now - last) / 1000;
      const dt = Math.min(0.05, Math.max(0.001, rawDt));
      last = now;
      if (!document.hidden) {
        if (rawDt > 0.032) {
          slowAccum += rawDt;
          if (slowAccum > 1.8) {
            slowAccum = 0;
            if (activeDpr > 1.0) { activeDpr = 1.0; resize(); }
            else if (renderer.shadowMap.enabled) { renderer.shadowMap.enabled = false; renderer.shadowMap.autoUpdate = false; }
          }
        } else {
          slowAccum = Math.max(0, slowAccum - rawDt * 0.5);
        }
        update(dt);
        renderer.render(scene, camera);
      }
      raf = requestAnimationFrame(frame);
    }
    raf = requestAnimationFrame((t) => { last = t; frame(t); });

    const onContextLost = (e) => { e.preventDefault(); };
    canvas.addEventListener('webglcontextlost', onContextLost);

    return {
      pause() {
        if (mode === 'run' || mode === 'count') {
          mode = 'paused';
          pointer = null;
          showCountOverlay('Paused', true);
        }
      },
      resume() {
        if (mode === 'paused') {
          mode = 'count';
          countdown = 2.4;
          lastCountShown = -1;
          last = performance.now();
          sfx.tick();
        }
      },
      stop() {
        if (!stopped) {
          stopped = true;
          cancelAnimationFrame(raf);
          ro.disconnect();
          themeWatch.disconnect();
          canvas.removeEventListener('pointerdown', onPointerDown);
          canvas.removeEventListener('pointermove', onPointerMove);
          canvas.removeEventListener('pointerup', onPointerUp);
          canvas.removeEventListener('pointercancel', onPointerCancel);
          canvas.removeEventListener('webglcontextlost', onContextLost);
          sfx.close();
          disposables.forEach((d) => { try { d.dispose(); } catch (e) {} });
          tex.dispose();
          if (envRT) try { envRT.dispose(); } catch (e) {}
          try { renderer.dispose(); } catch (e) {}
        }
        return result();
      },
      state: () => ({ mode, lives, speed: Math.round(speed), ...result() }),
    };
  }

  // ============================================================================
  // LIGHTWEIGHT 2D FALLBACK (used automatically if WebGL is disabled / unavailable)
  // ============================================================================
  function start2DFallback(el, opts) {
    const H = 400, GROUND = 318, ROBOT_X = 110, STAND_H = 74, DUCK_H = 42;
    const G2 = 2500, JV2 = 840;
    const L = opts.level === 'normal'
      ? { lives: 1, speed: 320, accel: 8, max: 680, droneAfter: 80 }
      : { lives: 3, speed: 250, accel: 5, max: 520, droneAfter: 160 };
    const sfx = createSound(opts.sound !== false);
    const canvas = document.createElement('canvas');
    canvas.className = 'run-canvas';
    el.appendChild(canvas);
    const ctx = canvas.getContext('2d');
    let W = 700, scale = 1, dpr = 1;
    function resize() {
      const r = el.getBoundingClientRect();
      dpr = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.max(1, Math.round(r.width * dpr));
      canvas.height = Math.max(1, Math.round(r.height * dpr));
      scale = canvas.height / H;
      W = canvas.width / scale;
    }
    const ro = new ResizeObserver(resize); ro.observe(el); resize();

    const robot = { y: GROUND, vy: 0, onGround: true, duckT: 0, hurt: 0 };
    let mode = 'ready', speed = L.speed, travelled = 0, batteries = 0, lives = L.lives;
    let obstacles = [], pickups = [], nextGap = 480, countdown = 0, crashT = 0, raf = 0, last = performance.now(), stopped = false;
    const metres = () => Math.floor(travelled / 40);
    const score = () => metres() + batteries * 10;
    const result = () => ({ score: score(), metres: metres(), batteries });

    let downY = null;
    canvas.addEventListener('pointerdown', (e) => {
      sfx.unlock();
      if (mode === 'ready') { mode = 'count'; countdown = 2; sfx.go(); return; }
      if (mode !== 'run') return;
      downY = e.clientY;
      const r = canvas.getBoundingClientRect();
      if ((e.clientY - r.top) / r.height > 0.72) { robot.duckT = 0.65; sfx.duck(); }
      else if (robot.onGround) { robot.vy = -JV2; robot.onGround = false; sfx.jump(); }
    });
    canvas.addEventListener('pointermove', (e) => {
      if (downY != null && e.clientY - downY > 36 && mode === 'run') {
        robot.duckT = 0.65; if (!robot.onGround) robot.vy = Math.max(robot.vy, 650); downY = null; sfx.duck();
      }
    });
    canvas.addEventListener('pointerup', () => { downY = null; });

    function frame(now) {
      if (stopped) return;
      const dt = Math.min(0.05, (now - last) / 1000); last = now;
      if (!document.hidden) {
        if (mode === 'count') { countdown -= dt; if (countdown <= 0) { mode = 'run'; sfx.go(); } }
        else if (mode === 'crashed') {
          crashT -= dt;
          if (crashT <= 0) {
            if (lives > 0) { mode = 'count'; countdown = 1.6; robot.hurt = 2; }
            else { mode = 'over'; if (opts.onOver) opts.onOver(result()); }
          }
        } else if (mode === 'run') {
          speed = Math.min(L.max, speed + L.accel * dt);
          const dx = speed * dt; travelled += dx;
          robot.hurt = Math.max(0, robot.hurt - dt);
          robot.duckT = Math.max(0, robot.duckT - dt);
          if (!robot.onGround) {
            robot.vy += G2 * dt; robot.y += robot.vy * dt;
            if (robot.y >= GROUND) { robot.y = GROUND; robot.vy = 0; robot.onGround = true; }
          }
          nextGap -= dx;
          if (nextGap <= 0) {
            const drone = metres() > L.droneAfter && Math.random() < 0.3;
            obstacles.push(drone
              ? { kind: 'drone', x: W + 40, w: 60, h: 26, y: GROUND - DUCK_H - 34 }
              : { kind: 'barrier', x: W + 40, w: 40, h: 46, y: GROUND - 46 });
            if (Math.random() < 0.6) pickups.push({ x: W + 220, y: GROUND - (Math.random() < 0.5 ? 130 : 34) });
            nextGap = speed * rand(1.1, 1.8);
          }
          obstacles.forEach((o) => (o.x -= dx));
          pickups.forEach((p) => (p.x -= dx));
          obstacles = obstacles.filter((o) => o.x + o.w > -60);
          pickups = pickups.filter((p) => p.x > -60 && !p.got);
          const rh = robot.duckT > 0 ? DUCK_H : STAND_H;
          const bx = { l: ROBOT_X - 20, r: ROBOT_X + 20, t: robot.y - rh + 8, b: robot.y - 4 };
          pickups.forEach((p) => { if (Math.abs(p.x - ROBOT_X) < 34 && p.y > bx.t - 12 && p.y < bx.b + 12) { p.got = true; batteries++; sfx.battery(batteries); } });
          if (robot.hurt <= 0) {
            for (const o of obstacles) {
              if (bx.r > o.x + 5 && bx.l < o.x + o.w - 5 && bx.b > o.y + 5 && bx.t < o.y + o.h - 5) {
                lives--; mode = 'crashed'; crashT = 0.9; sfx.crash();
                obstacles = obstacles.filter((x) => x !== o);
                if (lives > 0 && opts.onCrash) opts.onCrash(lives);
                break;
              }
            }
          }
        }
        // Draw warm sunset 2D fallback
        ctx.setTransform(scale, 0, 0, scale, 0, 0);
        const sky = ctx.createLinearGradient(0, 0, 0, H);
        sky.addColorStop(0, '#187c9a'); sky.addColorStop(0.65, '#f2b880'); sky.addColorStop(1, '#c8b8a4');
        ctx.fillStyle = sky; ctx.fillRect(0, 0, W, H);
        ctx.fillStyle = '#8b8783'; ctx.fillRect(0, GROUND, W, H - GROUND);
        pickups.forEach((p) => { ctx.fillStyle = '#58ff8c'; ctx.fillRect(p.x - 9, p.y - 14, 18, 28); });
        obstacles.forEach((o) => { ctx.fillStyle = o.kind === 'drone' ? '#f47b2a' : '#ffbe2e'; ctx.fillRect(o.x, o.y, o.w, o.h); });
        if (!(robot.hurt > 0 && Math.floor(robot.hurt * 10) % 2 === 0)) {
          const rh = robot.duckT > 0 ? DUCK_H : STAND_H;
          ctx.fillStyle = '#252c36'; ctx.fillRect(ROBOT_X - 20, robot.y - rh, 40, rh);
        }
        ctx.fillStyle = '#fff'; ctx.font = '600 20px system-ui, sans-serif';
        ctx.fillText(`${metres()} m · ${score()} PTS · ${batteries} bat`, 18, 32);
        if (mode === 'ready') { ctx.textAlign = 'center'; ctx.font = '700 32px system-ui'; ctx.fillText('Tap to Run', W / 2, H * 0.42); ctx.textAlign = 'left'; }
      }
      raf = requestAnimationFrame(frame);
    }
    raf = requestAnimationFrame((t) => { last = t; frame(t); });
    return {
      pause() { if (mode === 'run' || mode === 'count') mode = 'paused'; },
      resume() { if (mode === 'paused') { mode = 'count'; countdown = 2; last = performance.now(); } },
      stop() { if (!stopped) { stopped = true; cancelAnimationFrame(raf); ro.disconnect(); sfx.close(); } return result(); },
      state: () => ({ mode, lives, speed: Math.round(speed), ...result() }),
    };
  }

  function start(el, opts = {}) {
    if (window.THREE) {
      try { return start3D(el, opts); }
      catch (err) { console.warn('Cyno Run 3D unavailable, using 2D fallback:', err); el.innerHTML = ''; }
    }
    return start2DFallback(el, opts);
  }

  window.CynoRunner = { start };
})();
