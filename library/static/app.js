import { $, $$, api, attempt, closeCamera, day, debounce, html, modal, openCamera, plural, printSheet, show, toast, values } from './ui.js';
import scanPage from './scan.js';

const page = $('#page');
const LABEL = {
  title: 'Title', subtitle: 'Subtitle', author: 'Author', publisher: 'Publisher', place: 'Place published', year: 'Year', edition: 'Edition',
  volume: 'Volume', language: 'Language', isbn: 'ISBN', subject: 'Subject', call_number: 'Call number', shelf: 'Shelf', notes: 'Notes (staff only)',
};
const cover = n => `/api/image/covers/${n}`;

// ---------------------------------------------------------------- book form, used by Review and Books
let names = null;
async function lists() {
  names ??= await api('names');
  return html`${Object.entries(names).map(([k, v]) => html`<datalist id="d-${k}">${v.map(x => html`<option value="${x}">`)}</datalist>`)}`;
}
const field = (b, k) => k === 'notes'
  ? html`<label class="wide">${LABEL[k]}<textarea name="${k}" rows="2">${b[k]}</textarea></label>`
  : html`<label class="${['title', 'subtitle', 'author'].includes(k) ? 'wide' : ''}">${LABEL[k]}<input name="${k}" value="${b[k]}" autocomplete="off" ${names[k] ? html`list="d-${k}"` : ''}></label>`;
const fields = b => html`<div class="grid">${Object.keys(LABEL).map(k => field(b, k))}
  <label>Accession number<input name="accession" value="${b.accession}" placeholder="Next free number"></label>
  <label class="check"><input type="checkbox" name="reference_only" ${b.reference_only ? 'checked' : ''}> Read in the library only</label></div>`;
const bookValues = f => ({ ...values(f), reference_only: f.reference_only.checked });
const blank = Object.fromEntries(Object.keys(LABEL).map(k => [k, '']));

function suggestions(b) {
  if (!b.suggestions.length) return html`<p class="quiet">${{
    pending: 'Waiting to be checked online.', missing: 'Not found in the online catalogues. Check the details against the photos.', none: 'Not checked online.', found: '',
  }[b.online]}${b.ai === 'pending' ? ' An AI check will follow if a key is set in Admin.' : ''}</p>`;
  return html`${b.suggestions.map((s, i) => html`<div class="suggest"><header><b>${s.source}</b>${s.score !== undefined ? html`<span>${Math.round(s.score * 100)}% match</span>` : ''}
    <button type="button" data-all="${i}">Use all</button></header>${s.note ? html`<p class="warn">${s.note}</p>` : ''}
    ${Object.keys(LABEL).filter(k => s[k]).map(k => html`<button type="button" class="pick" data-s="${i}" data-k="${k}"><small>${LABEL[k]}</small>${s[k]}</button>`)}</div>`)}`;
}
function wireSuggestions(root, b) {
  const f = $('form', root), mark = () => $$('.pick', root).forEach(p => p.classList.toggle('same', f[p.dataset.k].value.trim() === b.suggestions[p.dataset.s][p.dataset.k]));
  $$('.pick', root).forEach(p => p.onclick = () => { f[p.dataset.k].value = b.suggestions[p.dataset.s][p.dataset.k]; mark(); });
  $$('[data-all]', root).forEach(a => a.onclick = () => { for (const k of Object.keys(LABEL)) if (b.suggestions[a.dataset.all][k]) f[k].value = b.suggestions[a.dataset.all][k]; mark(); });
  f.addEventListener('input', mark); mark();
}
const photos = b => html`<div class="photos">${['front', 'back', 'extra'].filter(k => b.images[k]).map(k => html`<a href="${cover(b.images[k])}" target="_blank"><img src="${cover(b.images[k])}" alt="${{ front: 'Front cover', back: 'Back cover', extra: 'Title page' }[k]}"></a>`)}</div>`;
const dupes = b => b.duplicates.length ? html`<p class="warn">Already in the catalogue: ${b.duplicates.map(d => d.accession).join(', ')}. Confirm if this is another copy, or delete it if it was scanned twice.</p>` : '';

// ---------------------------------------------------------------- Review
async function reviewPage() {
  const skipped = new Set();
  async function next() {
    const r = await api('books?show=review&sort=old&size=200');
    const b0 = r.books.find(b => !skipped.has(b.id)) || (skipped.clear(), r.books[0]);
    badge();
    if (!b0) return show(page, html`<div class="empty"><h1>Nothing to review</h1><p>Scanned books appear here when the details need a second look.</p><a class="btn" href="#scan">Scan books</a></div>`);
    const b = await api('books/' + b0.id), l = await lists();
    show(page, html`<section class="review"><div>${photos(b)}<details><summary>All text read from the photos</summary><pre>${b.ocr_text}</pre></details></div>
      <form><h1>${b.accession} <small>${plural(r.total, 'book')} to review</small></h1>${dupes(b)}${fields(b)}
        <div class="bar"><button class="main">Confirm and next</button><button type="button" id="skip">Skip</button><button type="button" id="again">Check online again</button><button type="button" id="google">Search Google</button><button type="button" class="bad" id="del">Delete</button></div>
        <p class="quiet">Ctrl and Enter also confirms.</p></form>
      <aside><h2>Suggestions</h2>${suggestions(b)}</aside>${l}</section>`);
    wireSuggestions(page, b);
    const f = $('form', page);
    f.onsubmit = attempt(async () => { await api('books/' + b.id, { ...bookValues(f), done: true }); toast(`Confirmed ${b.accession}`); names = null; await next(); scrollTo(0, 0); });
    f.onkeydown = e => { if (e.key === 'Enter' && e.ctrlKey) f.requestSubmit(); else if (e.key === 'Enter' && e.target.matches('input')) e.preventDefault(); };
    $('#skip').onclick = attempt(async () => { skipped.add(b.id); await next(); });
    $('#again').onclick = attempt(async () => { await api('books/' + b.id, bookValues(f)); await api(`books/${b.id}/recheck`, {}); skipped.add(b.id); toast('Will be checked again shortly'); await next(); });
    $('#del').onclick = attempt(async () => { if (!confirm(`Delete ${b.accession}? It can be restored from Books, Deleted.`)) return; await api('books/' + b.id, { status: 'deleted' }); await next(); });
    $('#google').onclick = () => {   // the same search a person would type, using whatever is in the form now
      const isbn = f.isbn.value.trim(), words = [f.title.value, f.author.value].map(x => x.trim()).filter(Boolean).join(' ');
      if (!words && !isbn) return toast('Type a title or ISBN first');
      open(`https://www.google.com/search?q=${encodeURIComponent(words ? `${words} ${{ Sinhala: 'පොත', Tamil: 'நூல்' }[f.language.value] || 'book'}` : isbn)}`, '_blank', 'noopener');
    };
    f.title.focus();
  }
  await next();
}

// ---------------------------------------------------------------- Books
const where = b => b.stage !== 'done' ? html`<span class="tag review">Not reviewed</span>` : b.status !== 'active' ? html`<span class="tag late">${b.status[0].toUpperCase() + b.status.slice(1)}</span>`
  : b.due ? html`<span class="tag loan">On loan until ${day(b.due)}</span>` : b.reference_only ? html`<span class="tag">Library use only</span>` : html`<span class="tag done">Available</span>`;

async function booksPage() {
  let n = 0;
  show(page, html`<section><div class="head"><h1>Books</h1><button id="new">Add a book by hand</button></div>
    <form class="filters" id="f"><input type="search" name="q" placeholder="Title, author, ISBN, shelf or accession number" aria-label="Search books" autocomplete="off">
      <select name="show" aria-label="Show"><option value="">All books</option><option value="loan">On loan</option><option value="review">Not reviewed</option><option value="lost">Lost</option><option value="withdrawn">Withdrawn</option><option value="deleted">Deleted</option></select>
      <select name="language" aria-label="Language"><option value="">Any language</option></select>
      <select name="sort" aria-label="Order"><option value="">Newest first</option><option value="title">By title</option><option value="author">By author</option><option value="shelf">By shelf</option></select></form>
    <div id="list"></div></section>`);
  const f = $('#f');
  async function load() {
    const mine = f.q.value, r = await api(`books?${new URLSearchParams({ ...values(f), page: n })}`);
    if (mine !== f.q.value) return;
    if (f.language.length === 1) f.language.append(...r.languages.map(l => new Option(l, l)));
    show($('#list'), html`<p class="quiet">${plural(r.total, 'book')}</p>
      ${r.total ? html`<div class="scroll"><table><thead><tr><th></th><th>Title</th><th>Author</th><th>Year</th><th>Shelf</th><th>Number</th><th>Status</th></tr></thead><tbody>
      ${r.books.map(b => html`<tr data-id="${b.id}"><td>${b.images.front ? html`<img loading="lazy" alt="" src="${cover(b.images.front)}">` : ''}</td><td><button class="link">${b.title || 'No title yet'}</button></td><td>${b.author}</td><td>${b.year}</td><td>${b.shelf}</td><td>${b.accession}</td><td>${where(b)}</td></tr>`)}</tbody></table></div>` : ''}
      <div class="bar">${n ? html`<button id="prev">Previous</button>` : ''}${(n + 1) * 50 < r.total ? html`<button id="more">Next 50</button>` : ''}</div>`);
    if ($('#prev')) $('#prev').onclick = () => { n--; load(); };
    if ($('#more')) $('#more').onclick = () => { n++; load(); scrollTo(0, 0); };
    $$('tr[data-id]').forEach(t => t.onclick = attempt(() => editBook(t.dataset.id, load)));
  }
  const go = debounce(attempt(() => { n = 0; return load(); }));
  f.oninput = go; f.onsubmit = e => { e.preventDefault(); go(); };
  $('#new').onclick = attempt(() => editBook(null, load));
  await load();
  f.q.focus();
}

async function editBook(id, done) {
  const b = id ? await api('books/' + id) : { ...blank, accession: '', images: {}, loans: [], status: 'active' };
  const l = await lists();
  const d = modal(html`<form><div class="head"><h1>${id ? b.accession : 'Add a book'}</h1><button type="button" class="close">Close</button></div>
    ${id ? photos(b) : ''}${fields(b)}
    ${id ? html`<label>Status<select name="status">${[['active', 'In the library'], ['lost', 'Lost'], ['withdrawn', 'Withdrawn'], ['deleted', 'Deleted']].map(([v, t]) => html`<option value="${v}" ${v === b.status ? 'selected' : ''}>${t}</option>`)}</select></label>` : ''}
    <div class="bar"><button class="main">${id ? 'Save changes' : 'Add book'}</button>${id ? html`<button type="button" id="label">Print spine label</button>` : ''}</div>
    ${b.loans.length ? html`<h2>Loans</h2><ul class="plain">${b.loans.map(x => html`<li>${x.name} (${x.member_no}), ${day(x.issued_at)} to ${x.returned_at ? day(x.returned_at) : 'now'}</li>`)}</ul>` : ''}</form>${l}`);
  const f = $('form', d);
  $('.close', d).onclick = () => d.close();
  if (id) $('#label', d).onclick = () => labels([b]);
  f.onsubmit = attempt(async () => {
    const r = await api(id ? 'books/' + id : 'books', { ...bookValues(f), ...(id && b.stage === 'review' ? { done: true } : {}) });
    toast(id ? 'Changes saved' : `Added as ${r.accession}`); names = null; d.close(); done?.(); badge();
  });
}
const labels = books => printSheet(html`<div class="labels">${books.map(b => html`<div><small>RAS Sri Lanka Library</small><img src="/api/barcode/${encodeURIComponent(b.accession)}.svg" alt=""><b>${b.accession}</b><span>${b.call_number || b.shelf}</span></div>`)}</div>`, 'size:A4;margin:10mm');

// ---------------------------------------------------------------- Members
async function membersPage() {
  let types = [];
  show(page, html`<section><div class="head"><h1>Members</h1><button class="main" id="new">Register a member</button></div>
    <div class="filters"><input type="search" id="q" placeholder="Name, member number, phone or NIC" aria-label="Search members" autocomplete="off"></div><div id="list"></div></section>`);
  const q = $('#q');
  async function load() {
    const mine = q.value, r = await api('members?q=' + encodeURIComponent(q.value));
    if (mine !== q.value) return;
    types = r.types;
    const today = new Date().toLocaleDateString('en-CA');
    show($('#list'), r.members.length ? html`<div class="scroll"><table><thead><tr><th></th><th>Name</th><th>Number</th><th>Type</th><th>Phone</th><th>Expires</th><th>Books out</th></tr></thead><tbody>${r.members.map(m => html`<tr data-id="${m.id}">
      <td>${m.photo ? html`<img alt="" src="/api/image/members/${m.photo}">` : ''}</td><td><button class="link">${m.name}</button>${m.status !== 'active' ? html` <span class="tag late">${m.status}</span>` : ''}</td><td>${m.member_no}</td><td>${m.type}</td><td>${m.phone}</td>
      <td>${m.expires ? html`<span class="${m.expires < today ? 'tag late' : ''}">${day(m.expires)}</span>` : 'Never'}</td><td>${m.loans || ''}</td></tr>`)}</tbody></table></div>`
      : html`<p class="quiet">${r.total ? 'No member matches that search.' : 'No members yet. Register the first one.'}</p>`);
    $$('tr[data-id]').forEach(t => t.onclick = attempt(() => editMember(t.dataset.id)));
  }
  async function editMember(id) {
    const today = new Date(), iso = x => x.toLocaleDateString('en-CA');
    const m = id ? await api('members/' + id) : { name: '', type: types[0], nic: '', address: '', phone: '', email: '', joined: iso(today), expires: iso(new Date(today.getFullYear() + 1, today.getMonth(), today.getDate())), status: 'active', notes: '', loans: [] };
    let shot = null;
    const t = (k, l, type = 'text') => html`<label>${l}<input name="${k}" type="${type}" value="${m[k]}" autocomplete="off"></label>`;
    const d = modal(html`<form><div class="head"><h1>${id ? m.member_no : 'Register a member'}</h1><button type="button" class="close">Close</button></div>
      <div class="person"><div class="face"><div id="face">${m.photo ? html`<img alt="Member photo" src="/api/image/members/${m.photo}">` : html`<p>No photo</p>`}</div>
        <button type="button" id="cam">Use camera</button><label class="btn">Choose a file<input type="file" accept="image/*" id="file" hidden></label></div>
      <div class="grid"><label class="wide">Full name<input name="name" required value="${m.name}" autocomplete="off"></label>
        <label>Membership type<select name="type">${[...new Set([...types, m.type])].filter(Boolean).map(x => html`<option ${x === m.type ? 'selected' : ''}>${x}</option>`)}</select></label>
        <label>Member number<input name="member_no" value="${m.member_no || ''}" placeholder="Next free number"></label>
        ${t('nic', 'NIC or passport')}${t('phone', 'Phone', 'tel')}${t('email', 'Email', 'email')}${t('joined', 'Joined', 'date')}${t('expires', 'Expires (empty for life members)', 'date')}
        <label>Status<select name="status">${[['active', 'Active'], ['suspended', 'Suspended'], ['left', 'Left']].map(([v, l]) => html`<option value="${v}" ${v === m.status ? 'selected' : ''}>${l}</option>`)}</select></label>
        <label class="wide">Address<textarea name="address" rows="2">${m.address}</textarea></label><label class="wide">Notes<textarea name="notes" rows="2">${m.notes}</textarea></label></div></div>
      <div class="bar"><button class="main" value="save">${id ? 'Save changes' : 'Register'}</button><button value="card">${id ? 'Save and print card' : 'Register and print card'}</button></div>
      ${m.card_issued ? html`<p class="quiet">Card last printed ${day(m.card_issued)}.</p>` : ''}
      ${m.loans.length ? html`<h2>Loans</h2><ul class="plain">${m.loans.map(x => html`<li>${x.title} (${x.accession}), ${x.returned_at ? 'returned ' + day(x.returned_at) : 'due ' + day(x.due)}</li>`)}</ul>` : ''}</form>`);
    const f = $('form', d), face = $('#face', d);
    let video = null;
    const setShot = b => { shot = b; show(face, html`<img alt="Member photo" src="${URL.createObjectURL(b)}">`); };
    d.onclose = () => closeCamera(video);
    $('.close', d).onclick = () => d.close();
    $('#file', d).onchange = e => e.target.files[0] && setShot(e.target.files[0]);
    $('#cam', d).onclick = attempt(async e => {
      const btn = e.currentTarget;
      if (!video) {
        const v = document.createElement('video'); v.muted = true;
        face.replaceChildren(v); await openCamera(v, localStorage.getItem('member.cam')); video = v; btn.textContent = 'Take photo';
        if (!d.open) closeCamera(v);
        return;
      }
      const c = document.createElement('canvas'), vh = video.videoHeight, w = Math.min(video.videoWidth, vh * 4 / 5); c.width = w; c.height = vh;
      c.getContext('2d').drawImage(video, (video.videoWidth - w) / 2, 0, w, vh, 0, 0, w, vh);
      closeCamera(video); video = null; btn.textContent = 'Take again';
      setShot(await new Promise(r => c.toBlob(r, 'image/jpeg', .92)));
    });
    f.onsubmit = attempt(async e => {
      const print = e.submitter?.value === 'card', data = new FormData(f);
      if (shot) data.append('photo', shot, 'p.jpg');
      const r = await api(id ? 'members/' + id : 'members', data);
      d.close(); toast(id ? 'Changes saved' : 'Member registered'); load();
      if (print) await printCard(r.id);
    });
  }
  const go = debounce(attempt(load));
  q.oninput = go;
  $('#new').onclick = attempt(() => editMember(null));
  await load();
}

async function printCard(id) {
  const [m, a] = await Promise.all([api('members/' + id), api('admin')]);
  await printSheet(html`<div class="card"><header><img src="/catalogue/logo-white.png" alt="">Royal Asiatic Society<br>of Sri Lanka</header>
      <div class="who">${m.photo ? html`<img class="pic" src="/api/image/members/${m.photo}" alt="">` : html`<div class="pic"></div>`}<div><b>${m.name}</b><span>${m.type} member</span><span>${m.expires ? 'Valid until ' + day(m.expires) : 'Life membership'}</span></div></div>
      <footer><img src="/api/barcode/${encodeURIComponent(m.member_no)}.svg" alt=""><span>${m.member_no}</span></footer></div>
    <div class="card back"><img src="/catalogue/logo-navy.png" alt=""><b>Library membership card</b><p>${a.settings.card_back}</p><i></i><small>Signature</small></div>`, 'size:85.6mm 54mm;margin:0');
  await api(`members/${id}/card`, {});
}

// ---------------------------------------------------------------- Loans
async function loansPage() {
  show(page, html`<section><h1>Loans</h1><div class="desk">
    <form id="issue"><h2>Issue a book</h2><label>Member number<input name="member" required autocomplete="off" placeholder="Scan the member card"></label><label>Accession number<input name="book" required autocomplete="off" placeholder="Scan the book label"></label><button class="main">Issue</button></form>
    <form id="back"><h2>Return a book</h2><label>Accession number<input name="book" required autocomplete="off" placeholder="Scan the book label"></label><div class="bar"><button class="main" value="return">Return</button><button value="renew">Renew</button></div></form></div>
    <div class="head"><h2>Books out now</h2><label class="check"><input type="checkbox" id="late"> Overdue only</label></div><div id="list"></div></section>`);
  async function load() {
    const r = await api('loans' + ($('#late').checked ? '?late=1' : ''));
    show($('#list'), r.loans.length ? html`<div class="scroll"><table><thead><tr><th>Book</th><th>Number</th><th>Member</th><th>Phone</th><th>Issued</th><th>Due</th></tr></thead><tbody>${r.loans.map(l => html`<tr><td>${l.title}</td><td>${l.accession}</td><td>${l.name} (${l.member_no})</td><td>${l.phone}</td><td>${day(l.issued_at)}</td><td><span class="${l.due < r.today ? 'tag late' : ''}">${day(l.due)}</span></td></tr>`)}</tbody></table></div>` : html`<p class="quiet">${$('#late').checked ? 'Nothing is overdue.' : 'No books are out.'}</p>`);
  }
  $('#late').onchange = attempt(load);
  $('#issue').onsubmit = attempt(async e => {
    const f = e.target;
    try { const r = await api('issue', values(f)); toast(`“${r.title}” issued to ${r.name}, due ${day(r.due)}`); } finally { f.book.value = ''; f.book.focus(); }
    load();
  });
  // A barcode scanner presses Enter after the number: move on instead of submitting half a form
  $('#issue').member.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); $('#issue').book.focus(); } };
  $('#back').onsubmit = attempt(async e => {
    const f = e.target, renew = e.submitter?.value === 'renew', r = await api(renew ? 'renew' : 'return', values(f));
    toast(renew ? `“${r.title}” is now due ${day(r.due)}` : `“${r.title}” returned by ${r.name}${r.days_late ? `, ${plural(r.days_late, 'day')} late` : ''}`);
    f.reset(); f.book.focus(); load();
  });
  await load();
  $('#issue').member.focus();
}

// ---------------------------------------------------------------- Admin
async function adminPage() {
  const a = await api('admin'), s = a.settings, c = a.counts;
  const t = (k, l, note) => html`<label>${l}<input name="${k}" value="${s[k]}" autocomplete="off">${note ? html`<small>${note}</small>` : ''}</label>`;
  const key = (k, l, note) => html`<label>${l}<input name="${k}" type="password" autocomplete="new-password" placeholder="${a.keys[k] ? 'Saved. Type to replace it' : 'Not set'}"><small>${note}${a.keys[k] ? html` <button type="button" class="link" data-forget="${k}">Remove this key</button>` : ''}</small></label>`;
  const on = (k, l) => html`<label class="check"><input type="checkbox" name="${k}" ${s[k] === '1' ? 'checked' : ''}> ${l}</label>`;
  const problems = Object.values(a.problems).filter(Boolean);
  show(page, html`<section class="admin"><h1>Admin</h1>
    <p>${plural(c.books, 'book')}, ${c.review || 0} to review, ${c.lost || 0} lost. ${plural(c.members, 'member')}. ${plural(c.loans, 'book')} on loan, ${c.late || 0} overdue. Cover photos use ${a.covers_mb} MB.</p>
    ${problems.map(p => html`<p class="warn">${p}</p>`)}
    ${a.tesseract.length < 2 ? html`<p class="warn">Sinhala and Tamil covers cannot be read on this computer yet. Install Tesseract, then run setup again. The README explains how.</p>` : ''}
    <div class="cols"><div>
      <h2>Public catalogue</h2><p class="quiet">${a.published_at ? 'Last published ' + new Date(a.published_at).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' }) : 'Not published yet'}. Only reviewed books appear. Members and loans are never sent.</p>
      ${a.firebase.set_up && !a.firebase.connected ? html`<p class="warn">Connect the website first. Sign in once as ${a.firebase.account}.</p>` : a.firebase.connected ? html`<p class="quiet">Connected as ${a.firebase.account}. <button class="link" id="unlink">Disconnect</button></p>` : ''}
      <div class="bar">${a.firebase.set_up && !a.firebase.connected ? html`<a class="btn" href="/static/connect.html">Sign in with Google</a>` : html`<button class="main" id="publish">Publish now</button>`}<a class="btn" href="/catalogue/" target="_blank">Preview</a></div>
      <h2>Backup</h2><p class="quiet">${a.last_backup ? 'Last daily backup ' + day(a.last_backup) : 'No backup yet'}. Kept in ${a.folder}</p>
      <div class="bar"><a class="btn" href="/api/backup.zip">Download backup</a><a class="btn" href="/api/backup.zip?covers=1">With cover photos</a><label class="btn bad">Restore a backup<input type="file" id="restore" accept=".zip" hidden></label></div>
      <h2>Spreadsheets</h2><div class="bar"><a class="btn" href="/api/export/books.csv">Books</a><a class="btn" href="/api/export/members.csv">Members</a><a class="btn" href="/api/export/loans.csv">Loans</a><label class="btn">Import books<input type="file" id="import" accept=".csv,text/csv" hidden></label></div>
      <p class="quiet">To import, save the sheet as CSV UTF-8 with column names in the first row: title, author, year, publisher, isbn, shelf, accession.</p><div id="imported"></div>
      <h2>Book labels</h2><form id="labels" class="inline"><label>From<input name="from" placeholder="RAS-00001" required></label><label>To<input name="to" placeholder="RAS-00024" required></label><button>Print labels</button></form>
      <h2>Password</h2><form id="pw" class="inline"><label>Present<input type="password" name="old" autocomplete="current-password" required></label><label>New<input type="password" name="new" minlength="8" autocomplete="new-password" required></label><button>Change</button></form>
      <div class="bar"><button id="out">Sign out</button></div>
      <h2>Recent activity</h2><ul class="plain log">${a.log.map(l => html`<li><time>${l.at.replace('T', ' ').slice(0, 16)}</time> ${l.action}${l.detail ? ': ' + l.detail : ''}</li>`)}</ul></div>
    <form id="set"><h2>Settings</h2>
      <h3>Loans and members</h3>${t('loan_days', 'Loan period in days')}${t('max_loans', 'Books per member')}${t('member_types', 'Membership types, separated by commas')}${t('card_back', 'Text on the back of the card')}${t('accession_prefix', 'Accession number starts with')}${t('member_prefix', 'Member number starts with')}
      <h3>Checking scanned books</h3>${on('online_check', 'Check details against the National Union Catalogue, Open Library and Google Books')}${on('auto_accept', 'File a book without review when its barcode and cover both match the online record')}
      <label>Cover photos after review<select name="keep_covers">${[['thumb', 'Keep small copies'], ['full', 'Keep full size'], ['none', 'Delete them']].map(([v, l]) => html`<option value="${v}" ${v === s.keep_covers ? 'selected' : ''}>${l}</option>`)}</select></label>
      ${key('google_books_key', 'Google Books key', 'Free. Without one, Google often refuses because its shared daily limit is used up.')}
      ${key('gemini_key', 'Gemini key', `Free, optional. Used only for books the catalogues could not confirm. ${a.ai_waiting} waiting. Do not turn on billing.`)}${t('ai_model', 'Gemini model')}
      <h3>Publishing and backup</h3>${on('auto_publish', a.firebase.set_up ? 'Publish changes within a minute' : 'Publish changes every 30 minutes')}${a.firebase.set_up ? on('publish_covers', 'Show front covers on the website') : html`${key('github_token', 'GitHub token', 'Fine-grained, for this repository only, with Contents: Read and write.')}${t('github_repo', 'Repository')}${t('github_branch', 'Branch')}${t('github_path', 'Folder')}`}${t('backup_folder', 'Second backup folder', 'A USB drive or a synced folder, for example E:\\Library backup')}
      <button class="main">Save settings</button></form></div></section>`);
  $('#set').onsubmit = attempt(async e => {
    const f = e.target, v = values(f);
    for (const x of $$('input[type=checkbox]', f)) v[x.name] = x.checked ? '1' : '0';
    for (const k of Object.keys(a.keys)) if (!v[k]) delete v[k];
    await api('settings', v); toast('Settings saved'); adminPage();
  });
  $$('[data-forget]').forEach(b => b.onclick = attempt(async () => { await api('settings', { [b.dataset.forget]: '' }); toast('Key removed'); adminPage(); }));
  if ($('#unlink')) $('#unlink').onclick = attempt(async () => { await api('firebase/off', {}); toast('Disconnected'); adminPage(); });
  if ($('#publish')) $('#publish').onclick = attempt(async e => {
    const b = e.target; b.disabled = true; b.textContent = 'Publishing';
    try { const r = await api('publish', {}); toast(`Published ${plural(r.books, 'title')}. The website is up to date.`); await adminPage(); } finally { b.disabled = false; b.textContent = 'Publish now'; }
  });
  $('#restore').onchange = attempt(async e => {
    const file = e.target.files[0]; e.target.value = '';
    if (!file || !confirm('Replace ALL books, members and loans with this backup? The present state is saved first.')) return;
    const f = new FormData(); f.append('file', file); await api('restore', f); toast('Backup restored'); names = null; adminPage();
  });
  $('#import').onchange = attempt(async e => {
    const f = new FormData(); f.append('file', e.target.files[0]); e.target.value = '';
    const r = await api('import', f); names = null; toast(`${plural(r.added, 'book')} imported`);
    show($('#imported'), r.skipped_count ? html`<p class="warn">${plural(r.skipped_count, 'row')} left out.</p><ul class="plain">${r.skipped.map(x => html`<li>${x}</li>`)}</ul>` : '');
  });
  $('#labels').onsubmit = attempt(async e => {
    const { from, to } = values(e.target), out = [];
    const all = []; for (let p = 0; ; p++) { const r = await api(`books?size=200&sort=old&page=${p}`); all.push(...r.books); if (all.length >= r.total || !r.books.length) break; }
    const cmp = (x, y) => x.localeCompare(y, 'en', { numeric: true, sensitivity: 'base' });
    out.push(...all.filter(b => cmp(b.accession, from.trim()) >= 0 && cmp(b.accession, to.trim()) <= 0).sort((x, y) => cmp(x.accession, y.accession)));
    if (!out.length) throw new Error('No books have numbers in that range.');
    await labels(out);
  });
  $('#pw').onsubmit = attempt(async e => { await api('password', values(e.target)); e.target.reset(); toast('Password changed'); });
  $('#out').onclick = attempt(async () => { await api('logout', {}); location.reload(); });
}

// ---------------------------------------------------------------- start
const PAGES = { scan: () => scanPage(page), review: reviewPage, books: booksPage, members: membersPage, loans: loansPage, admin: adminPage };
let leave = null, turn = 0;
async function badge() { const n = (await api('progress')).counts.review; $('#badge').textContent = n || ''; }
async function route() {
  const k = location.hash.slice(1) in PAGES ? location.hash.slice(1) : 'scan', mine = ++turn;
  leave?.(); leave = null; $('#modal').close();
  $$('nav a').forEach(a => a.getAttribute('href') === '#' + k ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
  try { const l = await PAGES[k](); if (mine !== turn) l?.(); else leave = l || null; } catch (e) { toast(e.message, true); }
  badge().catch(() => {});
}
async function begin() {
  const s = await api('session');
  if (s.staff) { $('#top').hidden = false; addEventListener('hashchange', route); return route(); }
  show(page, html`<form class="login"><img src="/catalogue/logo-navy.png" alt=""><h1>${s.first_run ? 'Set a staff password' : 'Library desk'}</h1><p>${s.first_run ? 'Everyone who works at the desk uses this one password. Write it down somewhere safe.' : 'Royal Asiatic Society of Sri Lanka'}</p>
    <label>Password<input type="password" name="password" required autofocus autocomplete="${s.first_run ? 'new-password' : 'current-password'}"></label><button class="main">${s.first_run ? 'Set password' : 'Sign in'}</button></form>`);
  $('form').onsubmit = attempt(async e => { await api('login', values(e.target)); location.reload(); });
}
begin().catch(e => toast(e.message, true));
