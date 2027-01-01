/* Chest-screen games. Runs beside the conversation: the voice link stays up while a game
   is open, tap games work with no internet, and Word Chain is played by voice.
   Settings, riddles, the degree quiz and puzzle pictures come from /api/games
   (edited in Cyno Control > Games). Each game ends at the time limit, and a tap game
   closes after a while with no touch, so the robot is free for the next visitor. */
(function () {
  const $ = (id) => document.getElementById(id);
  const root = $('games');
  const loadedAt = Date.now();
  let cfg = null, state = {}, rev = null, lastRequest = 0;
  let current = null;       // { id, level, onTimeUp }
  let ticker = null, endsAt = 0, lastTouch = Date.now(), closeTimer = null;

  const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const shuffle = (a) => { a = a.slice(); for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };
  const game = (id) => cfg && cfg.games.find((g) => g.id === id);
  const isOpen = () => !root.classList.contains('hidden');
  // Line icons (24 x 24 grid). The classic backup screen hides them.
  const svg = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>`;
  const GAME_ICON = {
    riddles: 'M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0 M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.7 M12 16.5h.01',
    memory: 'M4 8h9v12H4z M8 8V4.5h9.5v12H13',
    puzzle: 'M4 4h7v7H4z M13 4h7v7h-7z M4 13h7v7H4z M14.5 14.5h6v6h-6z',
    degree: 'M2.5 9.5 12 5l9.5 4.5L12 14 2.5 9.5z M6.5 11.7V16c1.6 1.3 3.4 2 5.5 2s3.9-.7 5.5-2v-4.3 M21.5 9.5v5',
    wordchain: 'M4 5h16v11H10l-4 3.5V16H4z M8 9h8 M8 12h5',
    runner: 'M8 4h8a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z M10 8.5h.01 M14 8.5h.01 M12 13v2 M12 21a2.5 2.5 0 1 0 0-5a2.5 2.5 0 1 0 0 5 M2 21h4 M18 21h4 M12 4V2',
  };
  // Memory Match faces: the particle scene's topic drawings; emoji on the classic backup screen.
  const FACES = window.CynoParticles && CynoParticles.iconPaths
    ? [...new Set([...Object.values(CynoParticles.iconPaths), ...Object.values(GAME_ICON)])].map(svg)  // Set: the cap is in both lists
    : ['🤖', '💡', '🚀', '🎧', '💻', '📱', '🛰️', '🔋', '🎮', '⚙️', '🔭', '🧲'];

  async function loadConfig() {
    try { cfg = await (await fetch('/api/games')).json(); } catch (e) { cfg = null; }
    $('btnGames').classList.toggle('hidden', !(cfg && cfg.enabled));
    if (isOpen() && (!cfg || !cfg.enabled)) close();
    else if (isOpen() && !current) menu();
  }

  // ---------- shell & live UI state tracker ----------
  let activeCleanup = null;  // stops a running game loop / listeners when its screen goes away
  let lastAckTs = 0;
  function endActive() { if (activeCleanup) { const f = activeCleanup; activeCleanup = null; f(); } }
  function reportUi(ackTs) {
    if (ackTs && ackTs > lastAckTs) lastAckTs = ackTs;
    const screen = mini ? 'minimised' : !isOpen() ? 'home' : !current ? 'menu' : 'game';
    const payload = {
      screen,
      game_id: current ? current.id : null,
      minimised: Boolean(mini),
      ack_ts: lastAckTs,
    };
    fetch('/api/chest-ui', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }).catch(() => {});
  }
  function stopServerWordChainIfNeeded(nextId) {
    if (state.wordchain && state.wordchain.active && nextId !== 'wordchain') {
      fetch('/api/wordchain/stop', { method: 'POST' }).catch(() => {});
    }
  }
  function shell(title, withTimer) {
    clearMini();  // a new game screen replaces one that was moved aside
    endActive();
    setPlaying(true);
    root.innerHTML = `
      <div class="g-panel">
        <div class="g-head">
          ${current ? '<button class="g-btn" id="gBack">All games</button>' : ''}
          <h1>${esc(title)}</h1>
          ${withTimer ? '<span class="g-time" id="gTime"></span>' : ''}
          <button class="g-btn" id="gClose">Close</button>
        </div>
        <div class="g-bar" ${withTimer ? '' : 'style="visibility:hidden"'}><i id="gBar"></i></div>
        <div class="g-body" id="gBody"></div>
      </div>`;
    root.classList.remove('hidden');
    $('gClose').onclick = close;
    if ($('gBack')) $('gBack').onclick = menu;
    reportUi();
    return $('gBody');
  }

  function stopClock() { clearInterval(ticker); ticker = null; clearTimeout(closeTimer); closeTimer = null; }

  // The clock covers both limits: total play time, and (tap games and menus) time with no touch.
  let clockMode = { limited: false, voiceGame: false };
  function startClock(limited, voiceGame, leftMs) {
    stopClock();
    clockMode = { limited, voiceGame };
    const total = cfg.time_limit_secs;
    endsAt = Date.now() + (leftMs != null ? leftMs : total * 1000);
    lastTouch = Date.now();
    const tick = () => {
      const left = Math.max(0, Math.ceil((endsAt - Date.now()) / 1000));
      if (limited && $('gTime')) {
        $('gTime').textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`;
        $('gTime').classList.toggle('low', left <= 15);
        $('gBar').style.transform = `scaleX(${left / total})`;
      }
      if (limited && left <= 0) { const c = current; stopClock(); if (c && c.onTimeUp) c.onTimeUp(); else close(); return; }
      if (current && current.loading) lastTouch = Date.now();  // waiting for the game is not walking away
      if (!voiceGame && Date.now() - lastTouch > cfg.idle_secs * 1000) close();
    };
    tick();
    ticker = setInterval(tick, 500);
  }

  function close() {
    stopClock();
    clearMini();
    endActive();
    stopServerWordChainIfNeeded(null);
    setPlaying(false);
    current = null;
    root.classList.add('hidden');
    root.innerHTML = '';
    reportUi();
  }

  function react(expression) {  // the face smiles on a win, if Cynobot isn't busy talking
    if (state.expression && state.expression !== 'IDLE') return;
    const post = (e) => fetch('/api/state', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ expression: e }) }).catch(() => {});
    post(expression);
    setTimeout(() => { if (state.expression === expression) post('IDLE'); }, 2600);
  }

  // Small sounds for the tap games. Off with "Game sounds" in Cyno Control.
  let ac = null;
  function sound(name) {
    if (!cfg || cfg.sound === false) return;
    try {
      ac = ac || new (window.AudioContext || window.webkitAudioContext)();
      if (ac.state === 'suspended') ac.resume();
      const notes = { pick: [[320, 0, 0.04, 0.05]], flip: [[520, 0, 0.05, 0.05]], snap: [[190, 0, 0.05, 0.22], [760, 0.02, 0.07, 0.08]],
        right: [[659, 0, 0.12, 0.12], [988, 0.08, 0.2, 0.12]], wrong: [[220, 0, 0.16, 0.1], [165, 0.1, 0.2, 0.1]],
        win: [[523, 0, 0.16, 0.12], [659, 0.1, 0.16, 0.12], [784, 0.2, 0.16, 0.12], [1047, 0.3, 0.4, 0.14]] }[name] || [];
      notes.forEach(([f, at, len, vol]) => {
        const o = ac.createOscillator(), g = ac.createGain(), t = ac.currentTime + at;
        o.type = 'triangle'; o.frequency.value = f;
        g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(vol, t + 0.008); g.gain.exponentialRampToValueAtTime(0.0001, t + len);
        o.connect(g).connect(ac.destination); o.start(t); o.stop(t + len + 0.02);
      });
    } catch (e) {}
  }
  const ready = (urls) => Promise.race([Promise.all(urls.map((u) => { const i = new Image(); i.src = u; return i.decode().catch(() => {}); })), new Promise((r) => setTimeout(r, 4000))]);
  // A picture, or one of several standing side by side in the same file (slice: [which, how many]).
  function picStyle({ src, slice }) {
    const url = `background-image:url('${esc(encodeURI(src))}')`;
    if (!slice) return `${url};background-size:cover;background-position:center`;
    const [i, n] = slice, zoom = 1.3;
    return `${url};background-size:${n * zoom * 100}% auto;background-position:${((i + 0.5) * zoom - 0.5) / (n * zoom - 1) * 100}% 30%`;
  }

  // ---------- menu ----------
  function menu() {
    stopServerWordChainIfNeeded(null);
    current = null;
    const body = shell('Games', false);
    const first = cfg.games.filter((g) => g.id === 'runner'), tiles = [...first, ...cfg.games.filter((g) => g.id !== 'runner')];
    const bestOf = (id) => { const k = Object.keys(cfg.best || {}).find((x) => x.startsWith(`${id}:`)); return k ? `Best today: ${FORMAT[id](cfg.best[k])}` : ''; };
    body.innerHTML = `<div class="m-menu">${tiles.map((g) => `
      <button class="m-tile m-${g.id} ${g.id === 'runner' ? 'wide' : ''}" data-game="${g.id}" aria-label="${esc(g.title)}. ${esc(g.about)}">
        <span class="m-cover"><img src="play/logo-${g.id}.svg" alt="" /></span>
        <span class="m-label"><span>${esc(g.about)}</span>${bestOf(g.id) ? `<small>${esc(bestOf(g.id))}</small>` : ''}</span>
      </button>`).join('')}</div>`;
    body.querySelectorAll('[data-game]').forEach((b) => (b.onclick = () => start(b.dataset.game)));
    startClock(false, false);
    if (game('runner')) cynoRun().catch(() => {});  // ready by the time it is picked
  }

  function start(id) {
    if (!game(id)) return menu();
    stopServerWordChainIfNeeded(id);
    current = { id, level: '' };
    GAMES[id]();
  }

  function levelPick(title, question, levels, then) {
    const body = shell(title, false);
    body.innerHTML = `<img class="p-logo" src="play/logo-${current.id}.svg" alt="" /><div class="g-big">${esc(question)}</div>
      <div class="p-levels">${levels.map((l) => `<button class="p-glass p-level" data-level="${esc(l.id)}"><b>${esc(l.label)}</b>${l.note ? `<span>${esc(l.note)}</span>` : ''}</button>`).join('')}</div>`;
    body.querySelectorAll('[data-level]').forEach((b) => (b.onclick = () => { current.level = b.dataset.level; then(b.dataset.level); }));
    startClock(false, false);
  }

  // ---------- result ----------
  const FORMAT = {
    riddles: (s) => `${s} / 5`,
    memory: (s) => `${s} moves`,
    puzzle: (s) => `${s} s`,
    wordchain: (s) => `${s} ${s === 1 ? 'word' : 'words'}`,
    runner: (s) => `${s} points`,
  };

  async function finish(score, headline, note, more = '', stars = 0) {   // more: extra HTML made by the game itself
    const { id, level } = current;
    stopClock();
    let best = null, isBest = false;
    if (score != null) {
      try {
        const r = await (await fetch('/api/games/score', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ game: id, level, score }) })).json();
        best = r.best; isBest = r.is_best;
        if (cfg.best) cfg.best[`${id}:${level || 'any'}`] = best;
      } catch (e) {}
    }
    const body = shell(game(id) ? game(id).title : 'Games', false);
    body.innerHTML = `
      <div class="p-result">
      ${stars ? `<div class="p-stars" role="img" aria-label="${stars} of 3 stars">${[1, 2, 3].map((i) => `<svg viewBox="0 0 24 24" class="${i <= stars ? 'on' : ''}" aria-hidden="true"><path d="M12 2.6l2.9 6 6.6.9-4.8 4.6 1.2 6.5L12 17.5l-5.9 3.1 1.2-6.5L2.5 9.500l6.600-.9z"/></svg>`).join('')}</div>` : ''}
      <div class="g-big">${esc(headline)}</div>
      ${score != null ? `<div class="g-score">${esc(FORMAT[id](score))}</div>` : ''}
      ${isBest && score != null ? '<div class="g-badge">Best today</div>' : best != null ? `<div class="g-sub">Today's best: ${esc(FORMAT[id](best))}</div>` : ''}
      ${note ? `<div class="g-sub">${esc(note)}</div>` : ''}</div>${more}
      <div class="g-row"><button class="g-btn primary" id="gAgain">Play again</button><button class="g-btn" id="gMore">More games</button><button class="g-btn" id="gDone">Done</button></div>`;
    $('gAgain').onclick = () => start(id);
    $('gMore').onclick = menu;
    $('gDone').onclick = close;
    if (score != null) { react('HAPPY'); if (id !== 'runner') sound('win'); }
    closeTimer = setTimeout(close, more ? 35000 : 20000);  // back to receptionist mode by itself
  }

  // Cyno Run's code loads when the games menu opens, so the home screen stays light.
  const cynoRun = () => Promise.all([import('./run3d/main.js'), import('./run3d/secrets.js')]);
  const loadScript = (src) => new Promise((ok, no) => { const n = document.createElement('script'); n.src = src; n.onload = ok; n.onerror = no; document.body.appendChild(n); });

  const GAMES = {
    // ---------- Brain Riddles ----------
    riddles() {
      const levels = [{ id: 'easy', label: 'Easy', note: 'Quick ones to warm up' }, { id: 'medium', label: 'Tricky', note: 'Read them twice' }];
      if ((cfg.quiz || []).length >= 5) levels.push({ id: 'lanka', label: 'Sri Lanka and IIT', note: 'How well do you know home?' });
      levelPick('Brain Riddles', 'Choose your level', levels, (level) => {
        const pool = level === 'lanka' ? cfg.quiz : cfg.riddles.filter((r) => (r.level || 'easy') === level);
        const set = shuffle(pool.length >= 5 ? pool : cfg.riddles).slice(0, 5);
        const marks = [];
        let n = 0;
        const body = shell('Brain Riddles', true);
        const score = () => marks.filter(Boolean).length;
        const end = (headline) => finish(score(), headline, '', '', score() >= 5 ? 3 : score() >= 3 ? 2 : score() >= 1 ? 1 : 0);
        current.onTimeUp = () => end("Time's up!");
        const ask = () => {
          const r = set[n], order = shuffle(r.options.map((o, i) => i));
          let locked = false;
          body.innerHTML = `<div class="p-dots" role="img" aria-label="Question ${n + 1} of ${set.length}">${set.map((_, i) => `<i class="${i < n ? (marks[i] ? 'yes' : 'no') : i === n ? 'now' : ''}"></i>`).join('')}</div>
            <div class="p-question">${esc(r.q)}</div>
            <div class="p-answers">${order.map((i, k) => `<button class="p-glass p-answer" data-i="${i}"><i>${'ABCD'[k] || ''}</i><span>${esc(r.options[i])}</span></button>`).join('')}</div>
            <div class="p-why" id="gWhy" aria-live="polite"></div>`;
          body.querySelectorAll('.p-answer').forEach((b) => (b.onclick = () => {
            if (locked) return;
            locked = true;
            const ok = Number(b.dataset.i) === r.answer;
            marks[n] = ok;
            sound(ok ? 'right' : 'wrong');
            b.classList.add(ok ? 'right' : 'wrong');
            body.querySelector(`[data-i="${r.answer}"]`).classList.add('right');
            body.querySelectorAll('.p-answer:not(.right):not(.wrong)').forEach((x) => x.classList.add('out'));
            $('gWhy').innerHTML = `<b>${ok ? 'Correct!' : 'Not quite.'}</b> ${esc(r.why || '')}`;
            setTimeout(() => {
              if (!current || current.id !== 'riddles' || $('gBody') !== body) return;
              if (++n < set.length) ask(); else end(score() >= 4 ? 'Brilliant!' : score() >= 2 ? 'Nice work!' : 'Good try!');
            }, r.why ? 3000 : 1500);
          }));
        };
        ask();
        startClock(true, false);
      });
    },

    // ---------- Memory Match ----------
    memory() {
      const deckOf = cfg.memory && cfg.memory.length >= 8 ? cfg.memory : null;   // pictures; else the line drawings
      levelPick('Memory Match', 'Choose your level', [{ id: 'easy', label: 'Easy', note: '6 pairs' }, { id: 'medium', label: 'Tricky', note: '8 pairs' }], async (level) => {
        const pairs = level === 'easy' ? 6 : 8;
        const faces = shuffle(deckOf || FACES).slice(0, pairs), here = current;
        if (deckOf) await ready(faces.map((f) => f.src));  // the first look must show every picture
        if (current !== here) return;
        const deck = shuffle([...faces, ...faces]);
        const tall = window.innerHeight > window.innerWidth, cols = pairs === 8 ? 4 : tall ? 3 : 4, rows = deck.length / cols;
        const body = shell('Memory Match', true);
        body.innerHTML = `<div class="g-sub" id="gMoves">Look carefully…</div>
          <div class="p-deck" style="--cols:${cols};--rows:${rows}">${deck.map((x, i) => `<button class="p-card up" data-i="${i}" aria-label="Card ${i + 1}"><span><i class="back"></i><i class="front">${deckOf ? `<u style="${picStyle(x)}"></u>` : x}</i></span></button>`).join('')}</div>
          <div class="p-why" id="gFact" aria-live="polite"></div>`;
        const cards = [...body.querySelectorAll('.p-card')];
        let up = [], moves = 0, found = 0, busy = true;
        current.onTimeUp = () => finish(null, "Time's up!", `You found ${found} of ${pairs} pairs.`);
        // Everyone gets one look before the cards turn over.
        const peek = setTimeout(() => { cards.forEach((c) => c.classList.remove('up')); busy = false; if ($('gMoves')) $('gMoves').textContent = 'Now find the pairs'; }, level === 'easy' ? 2200 : 2800);
        activeCleanup = () => clearTimeout(peek);
        cards.forEach((c) => (c.onclick = () => {
          if (busy || c.classList.contains('up')) return;
          sound('flip');
          c.classList.add('up'); up.push(c);
          if (up.length < 2) return;
          moves++; $('gMoves').textContent = `${moves} ${moves === 1 ? 'move' : 'moves'}, ${found} of ${pairs} pairs`;
          const [a, b] = up; up = [];
          const face = deck[a.dataset.i];
          if (face === deck[b.dataset.i]) {
            found++;
            setTimeout(() => { a.classList.add('done'); b.classList.add('done'); sound('right'); }, 320);
            $('gMoves').textContent = `${moves} ${moves === 1 ? 'move' : 'moves'}, ${found} of ${pairs} pairs`;
            if (face.name) $('gFact').innerHTML = `<b>${esc(face.name)}</b> ${esc(face.fact || '')}`;
            if (found === pairs) setTimeout(() => { if (current && current.id === 'memory' && $('gBody') === body) finish(moves, 'All pairs found!', '', '', moves <= pairs * 1.5 ? 3 : moves <= pairs * 2.2 ? 2 : 1); }, face.fact ? 2200 : 900);
          } else {
            busy = true;
            setTimeout(() => { a.classList.remove('up'); b.classList.remove('up'); busy = false; }, 900);
          }
        }));
        startClock(true, false);
      });
    },

    // ---------- Picture Puzzle (puzzle.js) ----------
    puzzle() {
      if (!cfg.puzzle_images.length) { const b = shell('Picture Puzzle', false); b.innerHTML = '<div class="g-sub">No puzzle pictures yet. Add some in Cyno Control.</div>'; startClock(false, false); return; }
      levelPick('Picture Puzzle', 'How many pieces?', [{ id: 'easy', label: '6 pieces', note: 'Easy' }, { id: 'medium', label: '12 pieces', note: 'Medium' }, { id: 'hard', label: '24 pieces', note: 'Hard' }], (level) => {
        const [cols, rows, hint] = { easy: [3, 2, 0.28], medium: [4, 3, 0.18], hard: [6, 4, 0.1] }[level];
        const src = cfg.puzzle_images[Math.floor(Math.random() * cfg.puzzle_images.length)];
        const body = shell('Picture Puzzle', true);
        body.innerHTML = '<div class="g-sub">Loading picture…</div>';
        const img = new Image();
        img.onerror = () => { body.innerHTML = '<div class="g-sub">That picture could not be loaded.</div>'; };
        img.onload = async () => {
          try { if (!window.CynoPuzzle) await loadScript('puzzle.js?v=1'); } catch (e) { img.onerror(); return; }
          if (!current || current.id !== 'puzzle' || $('gBody') !== body) return;
          body.innerHTML = '<div class="g-sub" id="gHint">Drag each piece to its place</div><div class="p-puzzle" id="gJig"></div>';
          const began = Date.now(), total = cols * rows;
          const jig = CynoPuzzle.start($('gJig'), {
            img, cols, rows, hint, sound,
            onMove: (placed) => { lastTouch = Date.now(); if (placed) $('gHint').textContent = `${placed} of ${total} pieces in place`; },
            onDone: () => {
              const secs = Math.max(1, Math.round((Date.now() - began) / 1000));
              $('gHint').textContent = 'Picture complete!';
              setTimeout(() => { if (current && current.id === 'puzzle' && $('gBody') === body) finish(secs, 'Picture complete!', '', '', secs <= total * 3 ? 3 : secs <= total * 5 ? 2 : 1); }, 1800);
            },
          });
          activeCleanup = () => jig.stop();
          current.onTimeUp = () => finish(null, "Time's up!", 'So close. Try again with fewer pieces?');
          startClock(true, false);
        };
        img.src = src;
      });
    },

    // ---------- Find Your Degree ----------
    degree() {
      const d = cfg.degree || {};
      if (!(d.levels && d.questions && d.programmes)) return menu();
      const LIKES = { code: 'building software', ai: 'smart machines', data: 'data and patterns', business: 'leading and organising', money: 'money and markets', security: 'keeping systems safe', design: 'design' };
      levelPick('Find Your Degree', 'Where are you in your studies?', d.levels, (level) => {
        const tally = {};
        let n = 0;
        const body = shell('Find Your Degree', true);
        current.onTimeUp = close;
        const result = () => {
          stopClock();
          const scored = (d.programmes[level] || []).map((p) => ({ p, s: Object.entries(p.tags || {}).reduce((t, [k, w]) => t + w * (tally[k] || 0), 0) })).sort((a, b) => b.s - a.s);
          if (!scored.length) return menu();
          const [top, ...rest] = scored.map((x) => x.p);
          // Say why, from the visitor's own answers.
          const likes = Object.entries(tally).sort((a, b) => b[1] - a[1]).map(([k]) => LIKES[k]).filter(Boolean).slice(0, 2);
          const out = shell('Find Your Degree', false);
          out.innerHTML = `<div class="p-glass p-match"><div class="p-match-pic"></div><div class="p-match-body"><div>
              <h2>${esc(top.name)}</h2><p>${esc(top.why || '')}</p>
              ${likes.length ? `<p>Your answers lean towards ${esc(likes.join(' and '))}.</p>` : ''}
              ${rest.length ? `<h3>Also worth a look</h3><ul>${rest.slice(0, 2).map((p) => `<li>${esc(p.name)}</li>`).join('')}</ul>` : ''}</div>
              ${cfg.admissions_link ? `<div class="c-qr"><img src="/api/qr?data=${encodeURIComponent(cfg.admissions_link)}" alt="QR code" /><span>${cfg.admissions_link.startsWith('mailto:') ? 'Scan to email admissions' : 'Scan with your phone'}</span></div>` : ''}</div></div>
            <div class="g-sub">This is only a guide. Ask me about it, or talk to the admissions team.</div>
            <div class="g-row"><button class="g-btn primary" id="gAgain">Try again</button><button class="g-btn" id="gMore">More games</button><button class="g-btn" id="gDone">Done</button></div>`;
          $('gAgain').onclick = () => start('degree'); $('gMore').onclick = menu; $('gDone').onclick = close;
          react('HAPPY'); sound('win');
          closeTimer = setTimeout(close, 45000);
        };
        const ask = () => {
          const q = d.questions[n];
          body.innerHTML = `<div class="p-dots" role="img" aria-label="Question ${n + 1} of ${d.questions.length}">${d.questions.map((_, i) => `<i class="${i < n ? 'yes' : i === n ? 'now' : ''}"></i>`).join('')}</div>
            <div class="p-question">${esc(q.q)}</div>
            <div class="p-answers">${q.options.map((o, i) => `<button class="p-glass p-answer" data-i="${i}"><span>${esc(o.label)}</span></button>`).join('')}</div>`;
          let locked = false;
          body.querySelectorAll('.p-answer').forEach((b) => (b.onclick = () => {
            if (locked) return;
            locked = true; b.classList.add('chosen'); sound('flip');
            Object.entries(q.options[Number(b.dataset.i)].tags || {}).forEach(([k, w]) => (tally[k] = (tally[k] || 0) + w));
            setTimeout(() => { if (current && current.id === 'degree' && $('gBody') === body) (++n < d.questions.length ? ask() : result()); }, 320);
          }));
        };
        ask();
        startClock(true, false);
      });
    },

    // ---------- Cyno Run (run3d/) ----------
    runner() {
      levelPick('Cyno Run', 'Choose your level', [{ id: 'easy', label: 'Easy', note: '3 lives' }, { id: 'normal', label: 'Normal', note: '1 life, faster' }], async (level) => {
        const body = shell('Cyno Run', true);
        body.innerHTML = '<div class="g-run" id="gRun"></div>';
        const here = current, showing = () => current === here && $('gBody') === body;
        const tell = (r) => `${r.metres} m and ${r.batteries} ${r.batteries === 1 ? 'battery' : 'batteries'}`;
        let run = null, held = false, list = () => '';
        const over = (r, headline) => finish(r.score, headline, tell(r), r.secrets ? list(r.secrets) : '');
        activeCleanup = () => { if (run) run.stop(); };
        here.onPause = () => { held = true; if (run) run.pause(); };
        here.onResume = () => { held = false; if (run) run.resume(); };
        here.onTimeUp = () => (run ? over(run.stop(), "Time's up!") : close());
        here.loading = true;
        startClock(false, false);  // the two minutes begin with the first step, not while it loads
        const options = {
          level,
          sound: cfg.sound !== false,
          onReady: () => { here.loading = false; lastTouch = Date.now(); },
          onStart: () => { here.loading = false; if (showing()) startClock(true, false); },
          onCrash: () => faceMoment('dizzy'),  // a life lost (Easy): the head screen sees stars
          onOver: (r) => { if (showing()) over(r, 'Crashed!'); },
        };
        // Screens that can't draw the 3D game get the simple flat one instead.
        const simple = async () => {
          if (!window.CynoRunner) await loadScript('runner.js?v=5');
          if (!showing()) return;
          if (run) run.stop();
          $('gRun').className = 'g-run'; $('gRun').innerHTML = '';
          run = CynoRunner.start($('gRun'), options);
          here.loading = false;
          if (held) run.pause();
          startClock(true, false);
        };
        try {
          const [game, finds] = await cynoRun();
          if (!showing()) return;
          list = finds.secretsHtml;
          run = game.start($('gRun'), { ...options, onError: () => simple().catch(menu) });
          if (held) run.pause();
        } catch (e) {
          console.warn('3D Cyno Run is not available, using the simple one:', e);
          simple().catch(() => { if (showing()) menu(); });
        }
      });
    },

    // ---------- Word Chain (voice, driven by deterministic server engine) ----------
    wordchain() {
      const body = shell('Word Chain', true);
      current.onTimeUp = () => {
        const s = (state.wordchain && state.wordchain.score) || 0;
        fetch('/api/wordchain/stop', { method: 'POST' }).catch(() => {});
        finish(s || null, "Time's up!", s ? 'Well played!' : 'Say "Word Chain" any time to play again.');
      };
      // Start the server-side Word Chain engine immediately (so tapping the tile works with zero delay!).
      if (!(state.wordchain && state.wordchain.active)) {
        fetch('/api/wordchain/start', { method: 'POST' }).catch(() => {});
      }
      if (state.voice_status !== 'LIVE' && window.CynoChest) window.CynoChest.startVoice();
      drawChain(body);
      startClock(true, true);
    },
  };

  // Word Chain UI renders directly from authoritative server state (state.wordchain).
  let chainDrawn = '';
  function drawChain(body) {
    if (!body) return;
    const wc = state.wordchain || {}, live = state.voice_status === 'LIVE';
    if (!wc.bot_word) {
      const html = `<div class="p-question">Get ready to play Word Chain</div>
        <div class="g-sub">I say a word. You say an English word that starts with its last letter.</div>
        <div class="m-words big"><i>robo<b>t</b></i><i>tige<b>r</b></i><i>rive<b>r</b></i></div>
        <div class="p-mic"><i></i>${live ? 'Starting…' : 'Connecting voice…'}</div>`;
      if (body.dataset.drawn !== html) { body.innerHTML = html; body.dataset.drawn = html; }
      return;
    }
    const words = wc.score || 0, chain = wc.chain || [], word = String(wc.bot_word);
    const turn = !live ? 'wait' : state.expression === 'SPEAKING' || state.expression === 'GREET' ? 'bot' : state.expression === 'THINKING' ? 'check' : 'you';
    // Redraw only what changed: a new word slides in once instead of with every small update.
    if (chainDrawn !== `${chain.length}:${word}` || !body.querySelector('.p-wc')) {
      chainDrawn = `${chain.length}:${word}`;
      delete body.dataset.drawn;
      body.innerHTML = `<div class="p-wc"><div class="g-sub">My word</div>
        <div class="p-word">${[...word].map((c, i, a) => `<i class="${i === a.length - 1 ? 'last' : ''}" style="animation-delay:${i * 40}ms">${esc(c)}</i>`).join('')}</div>
        <div class="p-question">Say a word that starts with <b class="p-letter">${esc(wc.expected_letter)}</b></div>
        <div class="p-mic" id="gTurn"><i></i><span></span></div><div class="p-why" id="gSay" aria-live="polite"></div>
        <div class="p-chain">${chain.slice(-9).map((w) => `<span class="${w.by === 'me' ? 'me' : ''}">${esc(w.word)}</span>`).join('')}</div>
        <div class="g-sub"><b class="p-count">${words}</b> ${words === 1 ? 'word' : 'words'} from you. Say “hint” or “stop” any time.</div></div>`;
    }
    $('gTurn').className = `p-mic t-${turn}`;
    $('gTurn').lastElementChild.textContent = { wait: 'Connecting voice…', bot: 'My turn', check: 'Checking your word…', you: 'Your turn: I’m listening' }[turn];
    $('gSay').textContent = wc.last_feedback && wc.last_feedback !== 'Your turn!' ? wc.last_feedback : '';
  }

  // ---------- the head screen follows the game ----------
  // While a game is on screen the face looks down at it; a crash in Cyno Run makes it gasp.
  let playingSent = null;
  function setPlaying(on) {
    on = Boolean(on);
    // Cyno Run draws its own scene: the particle background rests while it is on screen.
    if (window.CynoChest && CynoChest.gameRunning) CynoChest.gameRunning(on && Boolean(current) && current.id === 'runner');
    if (on === playingSent) return;
    playingSent = on;
    fetch('/api/state', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ game_playing: on }) }).catch(() => {});
  }
  function faceMoment(name) {
    fetch('/api/state', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ face_moment: { name, id: Date.now() } }) }).catch(() => {});
  }

  // ---------- a question mid-game ----------
  // When the visitor asks Cynobot something during a game, the game steps aside (its clock
  // paused) so the answer, card and QR code show properly. A button brings it back, and it
  // returns by itself after Cynobot finishes, or when the visitor says "back to the game".
  const AUTO_RESUME_SECS = 12;
  let mini = null;            // { left, title, mode } while the game is moved aside
  let resumeAt = 0, miniTicker = null;
  let questionPending = false, requestText = null;
  const pill = document.createElement('button');
  pill.className = 'g-mini hidden';
  pill.id = 'gMini';
  document.body.appendChild(pill);
  pill.addEventListener('click', () => resume());

  function minimise() {
    if (!isOpen() || mini) return;
    if (!ticker) { close(); return; }  // the results screen: the game is over, so just make way
    mini = {
      left: clockMode.limited && ticker ? Math.max(1000, endsAt - Date.now()) : null,
      title: current && game(current.id) ? game(current.id).title : 'Games',
      mode: clockMode,
    };
    stopClock();
    if (current && current.onPause) current.onPause();
    if (current && current.id === 'wordchain') fetch('/api/wordchain/pause', { method: 'POST' }).catch(() => {});
    setPlaying(false);
    root.classList.add('hidden');  // the game stays as it was underneath; only hidden
    resumeAt = 0;
    drawPill();
    pill.classList.remove('hidden');
    miniTicker = setInterval(miniTick, 500);
    reportUi();
  }
  function resume() {
    if (!mini) return;
    const m = mini;
    clearMini();
    root.classList.remove('hidden');
    lastTouch = Date.now();
    startClock(m.mode.limited, m.mode.voiceGame, m.left);
    if (current && current.onResume) current.onResume();
    if (current && current.id === 'wordchain') fetch('/api/wordchain/resume', { method: 'POST' }).catch(() => {});
    setPlaying(true);
    reportUi();
  }
  function clearMini() {
    mini = null; resumeAt = 0;
    clearInterval(miniTicker); miniTicker = null;
    pill.classList.add('hidden');
  }
  function drawPill() {
    if (!mini) return;
    const left = mini.left != null ? Math.ceil(mini.left / 1000) : null;
    const time = left != null ? `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')} left` : '';
    const back = resumeAt ? `Back in ${Math.max(0, Math.ceil((resumeAt - Date.now()) / 1000))} s` : '';
    pill.innerHTML = `${svg('M10 6 4 12l6 6 M4 12h16')}<span><b>Back to ${esc(mini.title)}</b><small>${[time, back].filter(Boolean).join(' · ') || 'Tap to continue'}</small></span>`;
  }
  function miniTick() {
    if (!mini) return;
    const busy = state.expression === 'THINKING' || state.expression === 'SPEAKING';
    if (busy) resumeAt = 0;                                   // still answering: wait
    else if (!resumeAt) resumeAt = Date.now() + AUTO_RESUME_SECS * 1000;  // answer done: start countdown
    if (resumeAt && Date.now() >= resumeAt) { resume(); return; }
    drawPill();
  }
  // A question is pending when the visitor asks something that is not a game command or Word Chain move;
  // the game steps aside as soon as Cynobot starts answering or shows a campus card.
  function watchQuestion(prev, s) {
    const said = (s.user_text || '').trim();
    const wcActive = Boolean(current && current.id === 'wordchain' && s.wordchain && s.wordchain.active && !s.wordchain.paused);
    if (said && said !== (prev.user_text || '').trim()) {
      const sameTurnAsRequest = Boolean(requestText && said.startsWith(requestText));
      questionPending = !wcActive && !sameTurnAsRequest;
      if (mini) resumeAt = 0;  // another question while the game is aside: keep it aside
    }
    // Clear requestText once Cynobot finishes answering that game command.
    if (requestText && s.expression === 'IDLE' && prev.expression === 'SPEAKING') {
      requestText = null;
    }
    // Minimise even if SPEAKING arrived before TranscriptionFrame, OR if a campus card appeared!
    if (isOpen() && !wcActive && ((questionPending && s.voice_status === 'LIVE' && (s.expression === 'SPEAKING' || Boolean(s.card))) || (Boolean(s.card) && !prev.card))) {
      questionPending = false;
      minimise();
    }
    if (s.voice_status === 'OFFLINE') questionPending = false;
    // Never kill a paused game after single_turn; only close on idle if the visitor actually walked away.
    if (mini && s.session_end === 'idle' && s.voice_status === 'OFFLINE' && Date.now() - lastTouch > 30000) close();
  }

  // ---------- wiring ----------
  window.CynoGames = {
    onState(s) {
      const prev = state;
      state = s;
      if (s.games_rev !== rev) { rev = s.games_rev; loadConfig(); }
      const req = s.game_request;
      if (req && req.ts > lastRequest) {
        lastRequest = req.ts;
        // Ignore a request left over from before this page loaded.
        if (cfg && cfg.enabled && req.ts > loadedAt - 3000) {
          requestText = (s.user_text || '').trim() || null;
          questionPending = false;
          if (req.id === 'close') {
            close();
          } else if (req.id === 'minimise') {
            minimise();
          } else if (req.id === 'wordchain_finish') {
            if (mini) resume();
            if (current && current.id === 'wordchain') {
              const sc = req.score != null ? req.score : ((s.wordchain && s.wordchain.score) || 0);
              finish(sc || null, 'Well played!', 'Say "Word Chain" any time to play again.');
            }
          } else if (req.id === 'resume') {
            if (mini) resume();
            else if (!isOpen()) menu();
          } else if (req.id === 'menu') {
            menu();
          } else if (mini && current && current.id === req.id) {
            resume();
          } else {
            start(req.id);
          }
          reportUi(req.ts);
        }
      }
      watchQuestion(prev, s);
      if (current && current.id === 'wordchain' && $('gBody')) drawChain($('gBody'));
    },
  };
  $('btnGames').addEventListener('click', () => { if (mini) resume(); else if (cfg && cfg.enabled) menu(); });
  ['pointerdown', 'keydown'].forEach((ev) => root.addEventListener(ev, () => { lastTouch = Date.now(); }));
  loadConfig();
  setPlaying(false);  // a page reloaded mid-game: the face stops watching
  reportUi();
})();
