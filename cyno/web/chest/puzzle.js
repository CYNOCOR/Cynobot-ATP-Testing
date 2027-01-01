/* Picture Puzzle: a real jigsaw. Each piece is cut from the picture with its own tabs, lies loose
   beside the board, and is dragged into place; near enough and it clicks in.
   CynoPuzzle.start(box, { img, cols, rows, hint, sound, onDone, onMove }) -> { stop } */
(function () {
  const rnd = (a, b) => a + Math.random() * (b - a);

  // One side of a piece, from (0,0) to (len,0). tab: 1 sticks out (up), -1 is a hole, 0 is the straight edge.
  function side(p, x, y, dx, dy, len, tab) {
    const at = (along, out) => [x + dx * along * len + dy * out * len * tab, y + dy * along * len - dx * out * len * tab];
    if (!tab) { p.lineTo(...at(1, 0)); return; }
    p.lineTo(...at(0.36, 0));
    p.bezierCurveTo(...at(0.45, 0.01), ...at(0.43, 0.07), ...at(0.4, 0.11));
    p.bezierCurveTo(...at(0.34, 0.2), ...at(0.42, 0.26), ...at(0.5, 0.26));
    p.bezierCurveTo(...at(0.58, 0.26), ...at(0.66, 0.2), ...at(0.6, 0.11));
    p.bezierCurveTo(...at(0.57, 0.07), ...at(0.55, 0.01), ...at(0.64, 0));
    p.lineTo(...at(1, 0));
  }

  function start(box, { img, cols, rows, hint, sound, onDone, onMove }) {
    box.innerHTML = '<div class="jig"><div class="jig-board"></div></div>';
    const area = box.firstChild, board = area.firstChild;
    const W = area.clientWidth, H = area.clientHeight, tall = H > W * 0.95, ratio = cols / rows;
    // Board first, as big as it can be while the loose pieces still have room beside it.
    let bw = tall ? W : Math.min(W * 0.6, H * ratio), bh = bw / ratio;
    if (tall && bh > H * 0.56) { bh = H * 0.56; bw = bh * ratio; }
    const cell = bw / cols, pad = cell * 0.3, size = cell + pad * 2;
    const bx = tall ? (W - bw) / 2 : 0, by = tall ? 0 : (H - bh) / 2;
    Object.assign(board.style, { left: `${bx}px`, top: `${by}px`, width: `${bw}px`, height: `${bh}px` });
    // The part of the picture that has the board's shape.
    let sw = img.naturalWidth, sh = sw / ratio;
    if (sh > img.naturalHeight) { sh = img.naturalHeight; sw = sh * ratio; }
    const sx = (img.naturalWidth - sw) / 2, sy = (img.naturalHeight - sh) / 2, scale = sw / bw;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const ghost = document.createElement('canvas');
    ghost.width = bw; ghost.height = bh; ghost.className = 'jig-ghost'; ghost.style.opacity = hint;
    ghost.getContext('2d').drawImage(img, sx, sy, sw, sh, 0, 0, bw, bh);
    board.append(ghost);

    const right = [], down = [];   // which way each shared edge points
    for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) { right.push(Math.random() < 0.5 ? 1 : -1); down.push(Math.random() < 0.5 ? 1 : -1); }
    const pieces = [];
    for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
      const i = r * cols + c, cv = document.createElement('canvas');
      cv.width = cv.height = Math.ceil(size * dpr); cv.className = 'jig-piece';
      cv.style.width = cv.style.height = `${size}px`;
      const g = cv.getContext('2d'); g.scale(dpr, dpr); g.translate(pad, pad);
      const p = new Path2D(); p.moveTo(0, 0);
      side(p, 0, 0, 1, 0, cell, r ? -down[i - cols] : 0);
      side(p, cell, 0, 0, 1, cell, c < cols - 1 ? right[i] : 0);
      side(p, cell, cell, -1, 0, cell, r < rows - 1 ? down[i] : 0);
      side(p, 0, cell, 0, -1, cell, c ? -right[i - 1] : 0);
      p.closePath();
      g.save(); g.clip(p);
      g.drawImage(img, sx + (c * cell - pad) * scale, sy + (r * cell - pad) * scale, size * scale, size * scale, -pad, -pad, size, size);
      // Card thickness: light on the edges facing up and left, shade on the others.
      const t = Math.max(1.2, cell * 0.016);
      g.lineWidth = t * 2; g.lineJoin = 'round';
      g.save(); g.translate(t * 0.6, t * 0.6); g.strokeStyle = 'rgba(255,255,255,0.38)'; g.stroke(p); g.restore();
      g.save(); g.translate(-t * 0.6, -t * 0.6); g.strokeStyle = 'rgba(0,0,0,0.4)'; g.stroke(p); g.restore();
      g.restore();
      pieces.push({ cv, x: 0, y: 0, tilt: rnd(-14, 14), hx: bx + c * cell - pad, hy: by + r * cell - pad, home: false });
    }
    // Spread the pieces over the free part of the table in loose rows.
    const tray = tall ? { x: 0, y: bh + 14, w: W, h: H - bh - 14 } : { x: bw + 20, y: 0, w: W - bw - 20, h: H };
    const n = pieces.length, across = Math.max(1, Math.min(n, Math.round(Math.sqrt(n * tray.w / tray.h)))), lines = Math.ceil(n / across);
    const order = pieces.slice().sort(() => Math.random() - 0.5);
    const put = (p, tilt) => { p.cv.style.transform = `translate(${p.x}px, ${p.y}px) rotate(${tilt}deg)`; };
    const keep = (v, lo, hi) => Math.max(lo, Math.min(Math.max(lo, hi), v));
    order.forEach((p, k) => {
      const gx = tray.w / across, gy = tray.h / lines;
      p.x = keep(tray.x + (k % across + 0.5) * gx - size / 2 + rnd(-0.1, 0.1) * gx, tray.x - pad, tray.x + tray.w - size + pad);
      p.y = keep(tray.y + (Math.floor(k / across) + 0.5) * gy - size / 2 + rnd(-0.1, 0.1) * gy, tray.y - pad, tray.y + tray.h - size + pad);
      p.cv.style.transitionDelay = `${k * 18}ms`;
      p.cv.style.transform = `translate(${p.hx}px, ${p.hy}px)`;
      area.append(p.cv);
    });
    // The finished picture shows for a moment, then breaks apart.
    const dealt = setTimeout(() => { order.forEach((p) => put(p, p.tilt)); setTimeout(() => order.forEach((p) => { p.cv.style.transitionDelay = ''; }), 900); }, 900);

    let z = 10, left = n, held = null;
    const point = (e) => { const b = area.getBoundingClientRect(); return [(e.clientX - b.left) * (W / b.width), (e.clientY - b.top) * (H / b.height)]; };
    pieces.forEach((p) => {
      p.cv.addEventListener('pointerdown', (e) => {
        if (p.home || held) return;
        e.preventDefault(); p.cv.setPointerCapture(e.pointerId);
        const [x, y] = point(e);
        held = { p, id: e.pointerId, dx: x - p.x, dy: y - p.y };
        p.cv.style.zIndex = ++z; p.cv.classList.add('held'); put(p, 0);
        sound('pick');
      });
      p.cv.addEventListener('pointermove', (e) => {
        if (!held || held.p !== p || e.pointerId !== held.id) return;
        const [x, y] = point(e);
        p.x = keep(x - held.dx, -pad, W - size + pad); p.y = keep(y - held.dy, -pad, H - size + pad);
        put(p, 0);
        onMove();
      });
      const drop = (e) => {
        if (!held || held.p !== p || e.pointerId !== held.id) return;
        held = null; p.cv.classList.remove('held');
        if (Math.hypot(p.x - p.hx, p.y - p.hy) > cell * 0.34) return;
        p.home = true; p.x = p.hx; p.y = p.hy; p.cv.classList.add('home'); p.cv.style.zIndex = 1; put(p, 0);
        sound('snap');
        if (--left === 0) { area.classList.add('done'); onDone(); } else onMove(n - left);
      };
      p.cv.addEventListener('pointerup', drop);
      p.cv.addEventListener('pointercancel', drop);
    });
    return { stop() { clearTimeout(dealt); }, solveFor: (k) => pieces[k] };
  }
  window.CynoPuzzle = { start };
})();
