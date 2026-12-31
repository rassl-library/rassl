import { $, $$, api, attempt, cameras, closeCamera, html, openCamera, show, toast, values, plural } from './ui.js';
import { Detector, W, H } from './detector.js';

const store = (k, v) => v === undefined ? localStorage.getItem('scan.' + k) : localStorage.setItem('scan.' + k, v);
const HINT = {
  learning: ['Clear the table', 'Learning what the empty table looks like'],
  place: ['Place a book', 'Front cover up'],
  hold: ['Hold still', 'Taking the photo'],
  turn: ['Turn the book over', 'Back cover up'],
  title: ['Open at the title page', 'Lay it flat and take your hands away'],
  next: ['Saved. Next book', 'Take this one away'],
  paused: ['Paused', 'Press Start when you are ready'],
};

let audio;
function beep(...notes) {
  if (store('sound') === '0') return;
  audio ??= new AudioContext();
  notes.forEach((f, i) => {
    const o = audio.createOscillator(), g = audio.createGain(), t = audio.currentTime + i * .13;
    o.frequency.value = f; o.connect(g).connect(audio.destination);
    g.gain.setValueAtTime(.18, t); g.gain.exponentialRampToValueAtTime(.001, t + .12);
    o.start(t); o.stop(t + .13);
  });
}

// Photos wait here until the server confirms them, so a hiccup never loses a book.
const queue = [];
let sending = false;
async function send() {
  if (sending) return;
  sending = true;
  while (queue.length) {
    try {
      const f = new FormData();
      for (const [k, b] of Object.entries(queue[0].photos)) f.append(k, b, k + '.jpg');
      f.append('shelf', queue[0].shelf);
      const r = await api('scan', f);
      queue.shift();
      last = r;
    } catch (e) {
      toast(`${plural(queue.length, 'book')} waiting to be saved. ${e.message}`, true);
      await new Promise(r => setTimeout(r, 3000));
    }
  }
  sending = false;
}
addEventListener('beforeunload', e => { if (queue.length) e.preventDefault(); });
let last = null;

export default async function scanPage(root) {
  const sides = () => store('title') === '1' ? ['front', 'back', 'extra'] : ['front', 'back'];
  let det = new Detector(sides()), photos = {}, live = false, busy = false, hint = '', addTo = null, gone = false;
  const video = document.createElement('video');
  video.muted = true; video.playsInline = true;
  const small = Object.assign(document.createElement('canvas'), { width: W, height: H });
  const sctx = small.getContext('2d', { willReadFrequently: true });

  show(root, html`
  <section class="scan">
    <div class="stage">
      <div class="view"><div class="shots" id="shots"></div></div>
      <div class="cue" id="cue" aria-live="polite"><strong></strong><span></span></div>
    </div>
    <aside>
      <div class="bar"><button class="main" id="go">Start camera</button><button id="table">Reset empty table</button></div>
      <label>Shelf for the books being scanned<input id="shelf" value="${store('shelf') || ''}" placeholder="For example, A-12"></label>
      <div class="keys">
        <button data-key=" "><kbd>Space</kbd> Take the photo now</button>
        <button data-key="s"><kbd>S</kbd> Save without a back cover</button>
        <button data-key="r"><kbd>R</kbd> Start this book again</button>
        <button data-key="t"><kbd>T</kbd> Add the title page to the last book</button>
      </div>
      <details><summary>Camera options</summary>
        <label>Camera<select id="cam"></select></label>
        <label>Turn the picture<select id="rot"><option value="0">No</option><option value="90">Quarter right</option><option value="180">Upside down</option><option value="270">Quarter left</option></select></label>
        <label class="check"><input type="checkbox" id="title"> Always photograph the title page too. Best for old books without a barcode</label>
        <label class="check"><input type="checkbox" id="sound"> Beep after each photo</label>
      </details>
      <form id="isbn" class="inline"><label>Add by ISBN instead<input name="isbn" inputmode="numeric" autocomplete="off" placeholder="Type it or use a barcode scanner"></label><button>Add</button></form>
      <div id="recent"></div>
    </aside>
  </section>`);
  $('.view', root).prepend(video);
  const cue = k => {
    if (addTo) k = 'title'; else if (k === 'turn' && det.sides[det.step] === 'extra') k = 'title';
    if (!live) k = 'paused';
    if (k === hint) return;
    hint = k;
    $('#cue strong', root).textContent = HINT[k][0];
    $('#cue span', root).textContent = HINT[k][1];
    $('#cue', root).dataset.k = k;
  };
  cue('paused');

  const rot = () => +(store('rot') || 0);
  function frame() {   // small grey picture for the detector
    sctx.drawImage(video, 0, 0, W, H);
    const d = sctx.getImageData(0, 0, W, H).data, g = new Uint8Array(W * H);
    for (let i = 0; i < g.length; i++) g[i] = (d[i * 4] * 77 + d[i * 4 + 1] * 150 + d[i * 4 + 2] * 29) >> 8;
    return g;
  }
  function grab(box) {   // full-size picture, trimmed to the book, turned upright
    const vw = video.videoWidth, vh = video.videoHeight, r = rot();
    const [x0, y0, x1, y1] = [box[0] * vw, box[1] * vh, box[2] * vw, box[3] * vh].map(Math.round);
    const w = x1 - x0, h = y1 - y0, c = document.createElement('canvas');
    [c.width, c.height] = r % 180 ? [h, w] : [w, h];
    const x = c.getContext('2d', { willReadFrequently: true });
    x.translate(c.width / 2, c.height / 2); x.rotate(r * Math.PI / 180);
    x.drawImage(video, x0, y0, w, h, -w / 2, -h / 2, w, h);
    return c;
  }
  function sharpness(c) {
    const s = Object.assign(document.createElement('canvas'), { width: 400, height: 400 }), x = s.getContext('2d', { willReadFrequently: true });
    x.drawImage(c, c.width / 4, c.height / 4, c.width / 2, c.height / 2, 0, 0, 400, 400);
    const d = x.getImageData(0, 0, 400, 400).data;
    let n = 0;
    for (let i = 4; i < d.length; i += 4) n += (d[i + 1] - d[i - 3]) ** 2;
    return n;
  }

  async function take(side) {
    if (busy || !live) return;
    busy = true;
    try {
      const g = frame(), box = det.box(g);
      let best = null, top = -1;
      for (let i = 0; i < 3; i++) {   // cameras hunt for focus: keep the sharpest of three
        const c = grab(box), s = sharpness(c);
        if (s > top) { top = s; best = c; }
        await new Promise(r => setTimeout(r, 90));
      }
      const blob = await new Promise(r => best.toBlob(r, 'image/jpeg', .92));
      if (addTo) {
        const f = new FormData(); f.append('photo', blob, 'p.jpg');
        await api(`books/${addTo.id}/photo/extra`, f);
        toast(`Title page added to ${addTo.accession}`);
        addTo = null; det.reset(); det.last = g; det.away = false; beep(880, 1175);
        return;
      }
      photos[side] = blob;
      det.taken(g);
      shots();
      $('.view', root).animate([{ filter: 'brightness(2)' }, { filter: 'none' }], 220);
      if (det.step === 0) finish(); else beep(880);
    } catch (e) { toast(e.message, true); addTo = null; } finally { busy = false; }
  }
  function finish() {
    queue.push({ photos, shelf: $('#shelf', root).value.trim() });
    photos = {}; beep(880, 1175); send(); setTimeout(shots, 900);
  }
  function shots() {
    const el = $('#shots', root);
    $$('img', el).forEach(i => URL.revokeObjectURL(i.src));
    show(el, html`${Object.values(photos).map(b => html`<img alt="" src="${URL.createObjectURL(b)}">`)}`);
  }

  const act = {
    ' ': () => take(det.sides[det.step]),
    s: () => { if (!photos.front) return toast('Photograph the front cover first.', true); det.step = 0; finish(); shots(); },
    r: () => { photos = {}; addTo = null; det.reset(); shots(); toast('Start this book again'); },
    t: () => {
      if (!last) return toast('Scan a book first.', true);
      if (Object.keys(photos).length) return toast('Finish the present book first.', true);
      addTo = last; det.reset(); det.last = frame(); det.away = false; toast(`Show the title page of ${last.accession}`);
    },
  };
  const keys = e => {
    if (e.target.closest('input,select,textarea,dialog,summary') || e.ctrlKey || e.metaKey || e.altKey) return;
    const f = act[e.key.toLowerCase()];
    if (f && live) { e.preventDefault(); f(); }
  };
  addEventListener('keydown', keys);
  $$('[data-key]', root).forEach(b => b.onclick = () => { b.blur(); if (live) act[b.dataset.key](); else toast('Start the camera first.', true); });

  async function start() {
    closeCamera(video);
    await openCamera(video, store('cam'), true);
    if (gone) return closeCamera(video);
    live = true; det = new Detector(sides()); photos = {}; shots();
    $('#go', root).textContent = 'Pause';
    video.style.transform = `rotate(${rot()}deg)` + (rot() % 180 ? ' scale(.5625)' : '');
    const list = await cameras(), now = video.srcObject.getVideoTracks()[0].getSettings().deviceId;
    show($('#cam', root), html`${list.map((c, i) => html`<option value="${c.deviceId}" ${c.deviceId === now ? 'selected' : ''}>${c.label || 'Camera ' + (i + 1)}</option>`)}`);
  }
  $('#go', root).onclick = attempt(async e => {
    e.target.blur();
    if (!live) return start();
    live = false; closeCamera(video); $('#go', root).textContent = 'Start camera'; cue('paused');
  });
  $('#table', root).onclick = e => { e.target.blur(); det.clearTable(); photos = {}; shots(); toast('Leave the table empty for a second'); };
  $('#shelf', root).onchange = e => store('shelf', e.target.value.trim());
  $('#cam', root).onchange = attempt(async e => { store('cam', e.target.value); await start(); });
  $('#rot', root).value = String(rot());
  $('#rot', root).onchange = attempt(async e => { store('rot', e.target.value); if (live) await start(); });
  $('#title', root).checked = store('title') === '1';
  $('#title', root).onchange = e => { store('title', e.target.checked ? '1' : '0'); det.sides = sides(); det.reset(); photos = {}; shots(); };
  $('#sound', root).checked = store('sound') !== '0';
  $('#sound', root).onchange = e => store('sound', e.target.checked ? '1' : '0');
  $('#isbn', root).onsubmit = attempt(async e => {
    const f = e.target, r = await api('books', { ...values(f), shelf: $('#shelf', root).value });
    toast(`Added as ${r.accession}. Looking up its details`); f.reset(); f.isbn.focus(); recent();
  });

  const loop = setInterval(() => {
    if (!live || busy || video.readyState < 2) return;
    const r = det.feed(frame(), performance.now());
    if (r.take) take(r.take); else cue(r.hint);
  }, 100);

  async function recent() {
    const p = await api('progress').catch(() => null);
    if (!p || gone) return;
    const c = p.counts;
    show($('#recent', root), html`
      <h2>${plural(c.total, 'book')} in the catalogue</h2>
      <p class="quiet">${c.reading ? `${c.reading} being read. ` : ''}${c.online ? `${c.online} waiting for an online check. ` : ''}${c.review ? html`<a href="#review">${plural(c.review, 'book needs', 'books need')} review</a>` : 'Nothing to review.'}</p>
      <ul class="recent">${p.recent.map(b => html`<li>${b.images.front ? html`<img alt="" src="/api/image/covers/${b.images.front}">` : ''}
        <div><b>${b.title || (b.stage === 'processing' ? 'Reading the cover' : 'No title found')}</b><small>${b.accession}${b.author ? ', ' + b.author : ''}</small></div>
        <span class="tag ${b.stage}">${{ processing: 'Reading', review: 'Review', done: 'Done' }[b.stage]}</span></li>`)}</ul>`);
  }
  recent();
  const poll = setInterval(recent, 2500);
  return () => { gone = true; live = false; clearInterval(loop); clearInterval(poll); removeEventListener('keydown', keys); closeCamera(video); };
}
