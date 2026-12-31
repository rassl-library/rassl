// Public catalogue. The whole book list is one small file, so searching happens in the visitor's browser.
export const norm = s => (s || '').normalize('NFD').toLowerCase().replace(/[\u0300-\u036f\u200b-\u200d'’`]/g, '').normalize('NFC').replace(/[^\p{L}\p{M}\p{N}]+/gu, ' ').trim();

const pairs = w => { const s = new Set(); for (let i = 0; i < w.length - 1; i++) s.add(w.slice(i, i + 2)); return s; };
const alike = (a, b) => { let n = 0; for (const x of a) if (b.has(x)) n++; return 2 * n / (a.size + b.size || 1); };

export function prepare(books) {
  for (const b of books) { b._t = norm(b.t); b._a = norm(b.a); b._all = [b._t, b._a, norm([b.s, b.p, b.pl, b.u, b.y, b.l, b.v, b.i, b.c, b.id].join(' '))].join(' '); }
  return books;
}
export function search(books, query) {
  // "978-955-..." is one number
  const q = /^[\d\sXx-]{10,20}$/.test(query.trim()) ? query.replace(/[\s-]/g, '').toLowerCase() : norm(query), words = q.split(' ').filter(Boolean);
  if (!words.length) return { hits: [...books].sort((a, b) => a._t < b._t ? -1 : a._t > b._t ? 1 : 0), close: false };
  const rank = b => b._t === q ? 0 : b._t.startsWith(q) ? 1 : words.every(w => b._t.includes(w)) ? 2 : words.every(w => b._a.includes(w)) ? 3 : 4;
  const by = (hits, key) => hits.map(b => [key(b), b]).sort((a, b) => a[0] - b[0] || (a[1]._t < b[1]._t ? -1 : 1)).map(x => x[1]);
  const hits = books.filter(b => words.every(w => b._all.includes(w)));
  if (hits.length) return { hits: by(hits, rank), close: false };
  // Nothing exact. Names have many spellings (Wickramasinghe, Wickremesinghe), so offer similar words.
  const wp = words.filter(w => w.length > 2).map(pairs), seen = new Map(), out = [];
  if (!wp.length) return { hits: [], close: false };
  for (const b of books) {
    let total = 0;
    for (const p of wp) {
      let best = 0;
      for (const w of (b._t + ' ' + b._a).split(' ')) { if (!seen.has(w)) seen.set(w, pairs(w)); best = Math.max(best, alike(p, seen.get(w))); }
      total += best > .5 ? best : 0;
    }
    if (total / wp.length > .5) out.push([total, b]);
  }
  return { hits: out.sort((a, b) => b[0] - a[0]).slice(0, 20).map(x => x[1]), close: true };
}

let base = '';
async function fromFirebase(c) {
  base = `${c.firestore || 'https://firestore.googleapis.com'}/v1/projects/${c.projectId}/databases/(default)/documents/`;
  const get = async p => { const r = await fetch(base + p); if (r.status === 404) return null; if (!r.ok) throw 0; return (await r.json()).fields; };
  for (let tries = 0; tries < 3; tries++) {
    const s = await get('catalogue/status');
    if (!s) return [[], { on_loan: {} }];   // nothing published yet
    const version = s.version.stringValue, status = JSON.parse(s.status.stringValue);
    // Keep the list between visits: it is only downloaded again when a book was added or changed
    const store = await globalThis.caches?.open('books').catch(() => null), key = `books-${version}`;
    const kept = await store?.match(key);
    if (kept) return [await kept.json(), status];
    const parts = await Promise.all([...Array(+s.parts.integerValue).keys()].map(i => get(`catalogue/books-${i}`)));
    if (parts.some(p => p?.version.stringValue !== version)) continue;   // republished while we were reading
    const bytes = parts.map(p => Uint8Array.from(atob(p.data.bytesValue), x => x.charCodeAt(0)));
    const text = await new Response(new Blob(bytes).stream().pipeThrough(new DecompressionStream('gzip'))).text();
    if (store) { for (const k of await store.keys()) await store.delete(k); await store.put(key, new Response(text)); }
    return [JSON.parse(text), status];
  }
  throw 0;
}

if (typeof document !== 'undefined') start();
async function start() {
  const $ = id => document.getElementById(id), el = (t, text, cls) => { const e = document.createElement(t); if (text) e.textContent = text; if (cls) e.className = cls; return e; };
  let books, away, shown = 50, result;
  try {
    const get = async f => { const r = await fetch(f, { cache: 'no-cache' }); if (!r.ok) throw 0; return r.json(); };
    const cloud = location.pathname.startsWith('/catalogue/') ? {} : await get('firebase-config.json');
    const [b, s] = cloud.projectId ? await fromFirebase(cloud) : await Promise.all([get('data/books.json'), get('data/status.json')]);
    books = prepare(b); away = s.on_loan;
    if (s.updated) $('updated').textContent = 'Availability last updated ' + new Date(s.updated).toLocaleString('en-GB', { dateStyle: 'long', timeStyle: 'short' }) + '.';
  } catch { $('count').textContent = 'The catalogue could not be loaded. Check your connection and reload the page.'; return; }
  const left = b => (b.n || 1) - (away[b.id] || 0), copies = n => n === 1 ? '1 book' : n.toLocaleString() + ' books';
  $('lang').append(...[...new Set(books.map(b => b.l).filter(Boolean))].sort().map(l => new Option(l, l)));

  function item(b) {
    const li = el('li'), d = el('details'), s = el('summary'), st = el('span', b.r ? 'Read in the library' : left(b) > 0 ? 'Available' : 'On loan', 'state' + (left(b) > 0 ? '' : ' out'));
    if (b.n > 1) st.append(el('small', `${left(b)} of ${b.n} copies in`));
    if (b.h) st.append(el('small', 'Shelf ' + b.h));
    s.append(el('b', b.t), el('span', [b.a, b.y].filter(Boolean).join(', ') || 'Author not recorded', 'by'), st);
    const dl = el('dl');
    for (const [k, v] of [['Subtitle', b.s], ['Publisher', [b.p, b.pl].filter(Boolean).join(', ')], ['Edition', b.e], ['Volume', b.v], ['Language', b.l], ['Subject', b.u], ['ISBN', b.i], ['Call number', b.c], ['Library number', b.id]])
      if (v) dl.append(el('dt', k), el('dd', v));
    d.append(s, dl); li.append(d);
    // Fetched only when a visitor opens the book, to stay inside the free allowance
    if (b.k && base) d.addEventListener('toggle', async () => {
      const f = await fetch(`${base}covers/${b.k}`).then(r => r.ok ? r.json() : null).catch(() => null);
      if (f) { const i = el('img', '', 'cover'); i.alt = `Cover of ${b.t}`; i.src = 'data:image/jpeg;base64,' + f.fields.jpeg.bytesValue; d.insertBefore(i, dl); }
    }, { once: true });
    return li;
  }
  function draw() {
    $('list').replaceChildren(...result.hits.slice(0, shown).map(item));
    $('more').hidden = result.hits.length <= shown;
  }
  function run() {
    const lang = $('lang').value, pool = books.filter(b => (!lang || b.l === lang) && (!$('free').checked || left(b) > 0));
    result = search(pool, $('q').value); shown = 50;
    $('count').textContent = !books.length ? 'Books are being catalogued now. Please come back soon.' : !result.hits.length ? 'No book matches. Try one word from the title, or the author’s name alone.'
      : result.close ? 'No exact match. These are the closest:' : copies(result.hits.length);
    draw();
    const u = new URL(location); $('q').value ? u.searchParams.set('q', $('q').value) : u.searchParams.delete('q'); history.replaceState(null, '', u);
  }
  // Someone who searches from far down the list should see the first result, just under the bar
  const show = () => { run(); const top = $('results').offsetTop - document.querySelector('header form').offsetHeight - 20; if (scrollY > Math.max(0, top)) scrollTo(0, Math.max(0, top)); };
  if (matchMedia('(hover: hover) and (pointer: fine)').matches) $('q').focus({ preventScroll: true });   // on phones this would open the keyboard
  let t; $('q').value = new URL(location).searchParams.get('q') || '';
  $('q').oninput = () => { clearTimeout(t); t = setTimeout(show, 120); };
  $('lang').onchange = $('free').onchange = show;
  $('form').onsubmit = e => { e.preventDefault(); clearTimeout(t); show(); if (matchMedia('(pointer: coarse)').matches) $('q').blur(); };
  $('more').onclick = () => { shown += 50; draw(); };
  run();
}
