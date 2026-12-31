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

if (typeof document !== 'undefined') start();
async function start() {
  const $ = id => document.getElementById(id), el = (t, text, cls) => { const e = document.createElement(t); if (text) e.textContent = text; if (cls) e.className = cls; return e; };
  let books, away, shown = 50, result;
  try {
    const get = async f => { const r = await fetch(f, { cache: 'no-cache' }); if (!r.ok) throw 0; return r.json(); };
    const [b, s] = await Promise.all([get('data/books.json'), get('data/status.json')]);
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
    d.append(s, dl); li.append(d); return li;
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
  let t; $('q').value = new URL(location).searchParams.get('q') || '';
  $('q').oninput = () => { clearTimeout(t); t = setTimeout(run, 120); };
  $('lang').onchange = $('free').onchange = run;
  $('form').onsubmit = e => { e.preventDefault(); run(); };
  $('more').onclick = () => { shown += 50; draw(); };
  run();
}
