/* Info cards on the chest screen. Each fact arrives with a "view" (cyno/cards.py) that says what
   to draw: a place with a Google map, people, a list, rows of details or a floor sign.
   Everything is plain text until it is put on the page, so a fact can never inject markup. */
(function () {
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
  const media = (name) => '/media/' + name.split('/').map(encodeURIComponent).join('/');
  const ICON = (window.CynoParticles && CynoParticles.iconPaths) || {};

  function picture(cls, name, alt) {
    const img = el('img', cls); img.alt = alt || ''; img.decoding = 'async';
    img.onerror = () => { const box = img.closest('.c-photo, .c-face'); (box || img).remove(); };
    img.src = media(name);
    return img;
  }
  // One picture out of several standing side by side in the same file: [file, which, how many].
  function slice([name, i, n], cls) {
    const box = el('div', cls);
    box.style.backgroundImage = `url("${media(name)}")`;
    const zoom = 1.09;  // a little closer, past the edges between the pictures
    box.style.backgroundSize = `${n * zoom * 100}% auto`;
    box.style.backgroundPosition = `${((i + 0.5) * zoom - 0.5) / (n * zoom - 1) * 100}% 12%`;
    return box;
  }
  function qrBlock(qr) {
    const box = el('div', 'c-qr');
    const img = el('img'); img.alt = 'QR code'; img.src = '/api/qr?data=' + encodeURIComponent(qr.data);
    box.append(img, el('span', '', qr.label || 'Scan with your phone'));
    return box;
  }

  /* A live Google map. Its links must not open anything: on the robot there is no way back from
     another page. So it may run scripts, but not open windows or leave this page. */
  function googleMap(place) {
    const f = el('iframe', 'c-map');
    f.title = `Map of ${place.name}`;
    f.setAttribute('sandbox', 'allow-scripts allow-same-origin');
    f.referrerPolicy = 'no-referrer-when-downgrade';
    f.src = `https://maps.google.com/maps?q=${encodeURIComponent(place.find)}&z=17&hl=en&output=embed`;
    f.onload = () => setTimeout(() => f.classList.add('on'), 900);  // its streets are drawn a moment after it loads
    return f;
  }
  function places(list, online) {
    const box = el('div', 'c-places'), mapBox = el('div', 'c-mapbox'), tabs = el('div', 'c-tabs'), foot = el('div', 'c-place');
    let now = 0;
    const show = (i) => {
      const p = list[now = i];
      [...tabs.children].forEach((t, k) => t.setAttribute('aria-pressed', String(k === i)));
      mapBox.replaceChildren();
      // Under the map, so it is there while the map loads and when the internet drops.
      if (p.offline) mapBox.append(picture('c-mapimg', p.offline, `Map of ${p.name}`));
      else mapBox.append(el('p', 'c-nomap', online ? 'Loading the map…' : 'The map needs the internet. Scan the code for directions.'));
      if (online) mapBox.append(googleMap(p));
      const words = el('div', 'c-where');
      words.append(el('h3', '', p.name), el('p', '', p.address));
      if (p.phone) words.append(el('p', 'c-phone', p.phone));
      foot.replaceChildren(...(p.photo ? [slice(p.photo, 'c-thumb')] : []), words, qrBlock(p.qr));
    };
    list.forEach((p, i) => { const t = el('button', '', p.tab); t.type = 'button'; t.onclick = () => { show(i); fit(box.closest('.card')); }; tabs.append(t); });
    box.append(mapBox, ...(list.length > 1 ? [tabs] : []), foot);
    box.online = (on) => { if (on !== online) { online = on; show(now); } };
    show(0);
    return box;
  }

  /* A floor plan with the way drawn on it: from where Cynobot stands to the room. */
  const SVG = 'http://www.w3.org/2000/svg';
  function floorPlan({ image, way }, name) {
    const box = el('div', 'c-plan'), sheet = el('div', 'c-sheet'), img = el('img');
    img.alt = `Floor plan showing the way to ${name}`;
    img.onerror = () => box.remove();
    img.onload = () => {
      const w = img.naturalWidth, h = img.naturalHeight, size = Math.max(w, h) / 100;
      const pts = (way || []).map(([x, y]) => [x * w, y * h]);
      if (!pts.length) return;
      const s = document.createElementNS(SVG, 'svg'), [ex, ey] = pts[pts.length - 1];
      s.setAttribute('viewBox', `0 0 ${w} ${h}`); s.setAttribute('aria-hidden', 'true');
      const line = pts.map((p) => p.map((v) => v.toFixed(1)).join(',')).join(' ');
      s.innerHTML = (pts.length > 1 ? `<polyline class="under" points="${line}" stroke-width="${size * 2.6}"/><polyline class="way" points="${line}" stroke-width="${size * 1.5}" pathLength="100"/>
          <circle class="here" cx="${pts[0][0]}" cy="${pts[0][1]}" r="${size * 2}" stroke-width="${size * 0.8}"/>` : '')
        + `<g transform="translate(${ex} ${ey}) scale(${size * 0.42})"><path class="pin" d="M0 0s-9-8.500-9-15.500a9 9 0 0 1 18 0C9-8.500 0 0 0 0z"/><circle cx="0" cy="-15.500" r="3.400" fill="#fff"/></g>`;
      sheet.append(s);
    };
    img.src = media(image);
    sheet.append(img); box.append(sheet);
    if ((way || []).length > 1) box.append(el('p', 'c-key', 'The circle is where you are now'));
    return box;
  }

  function draw(card, data, { close, online, open }) {
    const v = data.view || { text: data.body };
    card.replaceChildren(el('div', 'c-glass'));
    card.style.removeProperty('--k');
    const head = el('header', 'c-head');
    if (ICON[data.icon]) head.insertAdjacentHTML('beforeend', `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${ICON[data.icon]}"/></svg>`);
    head.append(el('h2', '', data.title));
    card.append(head);
    closable(card, close);

    if (v.places) { card.append(places(v.places, online)); return; }
    if (v.plan) card.append(floorPlan(v.plan, data.title));
    if (v.image) {
      const box = el('div', `c-photo ${v.fit || ''}`);
      box.append(picture('', v.image));
      card.append(box);
    }
    const body = el('div', 'c-body'), main = el('div', 'c-main');
    if (v.ended && Date.now() > new Date(`${v.ended}T23:59:59`).getTime()) {
      const day = new Date(`${v.ended}T12:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' });
      main.append(el('p', 'c-ended', `This event ended on ${day}.`));
    }
    if (v.sign) {
      const s = el('div', 'c-sign'), words = el('div');
      words.append(el('p', 'c-floor', v.sign.where));
      if (v.sign.building) words.append(el('p', 'c-building', v.sign.building));
      if (v.sign.floor) s.append(el('b', '', v.sign.floor));
      s.append(words);
      main.append(s);
    }
    if (v.steps) {
      const ol = el('ol', 'c-steps');
      v.steps.forEach((t) => ol.append(el('li', '', t)));
      main.append(ol);
    }
    if (v.events) {
      const ul = el('ul', 'c-events');
      v.events.forEach((e) => {
        const li = el('li');
        li.append(el('b', '', e.title), el('span', '', e.place ? `${e.when}, ${e.place}` : e.when));
        if (e.on) li.append(el('i', '', 'On now'));
        ul.append(li);
      });
      main.append(ul);
    }
    if (v.rooms) {
      const box = el('div', 'c-rooms');
      v.rooms.forEach((r) => {
        const b = el('button'); b.type = 'button';
        b.append(el('b', '', r.name)); if (r.where) b.append(el('span', '', r.where));
        b.onclick = () => open && open(r.id);
        box.append(b);
      });
      main.append(box);
    }
    if (v.text) main.append(el('p', 'c-text', v.text));
    if (v.rows) {
      const dl = el('dl', v.big ? 'c-rows big' : 'c-rows');
      v.rows.forEach(([k, val]) => { const row = el('div'); row.append(el('dt', '', k), el('dd', '', val)); dl.append(row); });
      main.append(dl);
    }
    (v.lists || []).forEach((l) => {
      if (l.title) main.append(el('h3', 'c-listname', l.title));
      const ul = el('ul', l.items.length > 3 ? 'c-list two' : 'c-list');
      l.items.forEach((t) => ul.append(el('li', '', t)));
      main.append(ul);
    });
    if (v.people) {
      const faces = v.people.some((p) => p.photo), ul = el('ul', faces ? 'c-people faces' : 'c-people');
      v.people.forEach((p) => {
        const li = el('li');
        if (p.photo) li.append(slice(p.photo, 'c-face'));
        const words = el('div'); words.append(el('b', '', p.name), el('span', '', p.role));
        li.append(words); ul.append(li);
      });
      main.append(ul);
    }
    body.append(main);
    if (v.qr) body.append(qrBlock(v.qr));
    card.append(body);
  }

  function closable(card, close) {
    const old = card.querySelector('.c-close');
    if (old) old.remove();
    if (!close) return;
    const b = el('button', 'c-close'); b.type = 'button'; b.setAttribute('aria-label', 'Close');
    b.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg>';
    b.onclick = close;
    card.querySelector('.c-head').append(b);
  }

  /* Cynobot's words below can leave little room. Shrink the type until everything fits; never cut it off. */
  function fit(card) {
    if (!card || !card.firstChild) return;
    shrink(card);
    lens(card);
  }
  function shrink(card) {
    for (let k = 1; k >= 0.5; k -= 0.05) {
      card.style.setProperty('--k', k.toFixed(2));
      const body = card.querySelector('.c-body');
      if (card.scrollHeight <= card.clientHeight + 1 && (!body || body.scrollHeight <= body.clientHeight + 1)) return;
    }
  }

  /* The bent rim. Red and green say how far to shift the scene behind each point: nothing in the
     middle, more and more toward the edge. It has to match the card's size, so it is redrawn with it. */
  let lensOn = false, lensSize = '';
  function useLens(on) { lensOn = on; lensSize = ''; const c = document.querySelector('.card'); if (c) lens(c); }
  function lens(card) {
    card.classList.toggle('lens', lensOn);
    const w = card.offsetWidth, h = card.offsetHeight;
    if (!lensOn || !w || lensSize === `${w}x${h}`) return;
    lensSize = `${w}x${h}`;
    const q = 4, W = Math.ceil(w / q), H = Math.ceil(h / q), R = parseFloat(getComputedStyle(card).borderTopLeftRadius) / q, RIM = R * 1.15;
    const cv = el('canvas'); cv.width = W; cv.height = H;
    const g = cv.getContext('2d'), d = g.createImageData(W, H);
    for (let y = 0, o = 0; y < H; y++) for (let x = 0; x < W; x++, o += 4) {
      // Distance to the rounded edge, and the direction pointing out through it.
      const px = x - W / 2, py = y - H / 2, ax = Math.abs(px) - (W / 2 - R), ay = Math.abs(py) - (H / 2 - R);
      const cx = Math.max(ax, 0), cy = Math.max(ay, 0), len = Math.hypot(cx, cy);
      const inside = R - (len || Math.max(ax, ay) + 0);
      let nx = 0, ny = 0;
      if (len) { nx = cx / len; ny = cy / len; } else if (ax > ay) nx = 1; else ny = 1;
      const t = Math.max(0, 1 - Math.max(0, inside) / RIM), bend = t * t * 127;
      d.data[o] = 128 - Math.sign(px) * nx * bend; d.data[o + 1] = 128 - Math.sign(py) * ny * bend; d.data[o + 2] = 128; d.data[o + 3] = 255;
    }
    g.putImageData(d, 0, 0);
    let f = document.getElementById('glass-lens');
    if (!f) {
      const s = document.createElementNS(SVG, 'svg');
      s.setAttribute('style', 'position:absolute;width:0;height:0'); s.setAttribute('aria-hidden', 'true');
      s.innerHTML = '<filter id="glass-lens" x="0" y="0" width="1" height="1" color-interpolation-filters="sRGB"><feImage result="map" x="0" y="0" preserveAspectRatio="none"/><feDisplacementMap in="SourceGraphic" in2="map" scale="110" xChannelSelector="R" yChannelSelector="G"/></filter>';
      document.body.append(s); f = s.firstChild;
    }
    const im = f.querySelector('feImage');
    im.setAttribute('width', w); im.setAttribute('height', h); im.setAttribute('href', cv.toDataURL());
  }

  // The internet came back or went away while a map is up.
  function online(card, on) { const p = card.querySelector('.c-places'); if (p) p.online(on); }

  // Fetch every card's pictures and codes quietly once, so a card is complete the moment it opens.
  async function preload() {
    try {
      const urls = new Set();
      const all = await (await fetch('/api/cards')).json();
      all.forEach(({ view: v }) => {
        if (v.image) urls.add(media(v.image));
        [v, ...(v.places || [])].forEach((x) => x.qr && urls.add('/api/qr?data=' + encodeURIComponent(x.qr.data)));
        [...(v.people || []), ...(v.places || [])].forEach((x) => { if (x.photo) urls.add(media(x.photo[0])); if (x.offline) urls.add(media(x.offline)); });
      });
      // Open a map once out of sight: Google's map code is then already here when a visitor asks.
      const spot = all.flatMap(({ view: v }) => v.places || [])[0];
      if (spot && navigator.onLine !== false) { const m = googleMap(spot); m.className = 'c-warm'; document.body.append(m); setTimeout(() => m.remove(), 20000); }
      for (const u of urls) await new Promise((next) => { const i = new Image(); i.onload = i.onerror = next; i.src = u; kept.push(i); });
    } catch (e) {}
  }
  const kept = [];

  window.CynoCards = { draw, fit, closable, online, preload, useLens };
})();
