// Small helpers shared by every page of the staff app.
class Safe { constructor(s) { this.s = s; } toString() { return this.s; } }
const esc = v => v instanceof Safe ? v.s : Array.isArray(v) ? v.map(esc).join('')
  : v === null || v === undefined || v === false ? '' : String(v).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
// Everything put into an html`` template is escaped unless it came from html`` itself.
export const html = (s, ...v) => new Safe(s.reduce((o, p, i) => o + esc(v[i - 1]) + p));
export const $ = (s, r = document) => r.querySelector(s);
export const $$ = (s, r = document) => [...r.querySelectorAll(s)];
export const show = (el, h) => { el.innerHTML = String(h); return el; };

export async function api(path, data, method) {
  const form = data instanceof FormData;
  let r;
  try {
    r = await fetch('/api/' + path, {
      method: method || (data === undefined ? 'GET' : 'POST'),
      headers: { 'X-Library': '1', ...(data === undefined || form ? {} : { 'Content-Type': 'application/json' }) },
      body: data === undefined ? undefined : form ? data : JSON.stringify(data),
    });
  } catch { throw new Error('The library system is not running. Start it again from the desktop.'); }
  const j = await r.json().catch(() => ({}));
  if (r.status === 401 && path !== 'login') { location.reload(); }
  if (!r.ok) throw new Error(j.error || `Something went wrong (${r.status}).`);
  return j;
}

let hide;
export function toast(msg, bad = false) {
  const t = $('#toast');
  t.textContent = msg; t.className = bad ? 'on bad' : 'on';
  clearTimeout(hide); hide = setTimeout(() => t.className = '', bad ? 7000 : 3500);
}
export const attempt = f => async e => {
  e?.preventDefault?.();
  try { await f(e); } catch (x) { toast(x.message, true); }
};
export const values = form => Object.fromEntries([...new FormData(form)].map(([k, v]) => [k, v]));
export const day = s => s ? new Date(s.length > 10 ? s : s + 'T00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }) : '';
export const debounce = (f, ms = 180) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => f(...a), ms); }; };
export const plural = (n, one, many = one + 's') => `${Number(n).toLocaleString()} ${n === 1 ? one : many}`;

export function modal(content) {
  const d = $('#modal');
  show(d, content);
  if (!d.open) d.showModal();
  return d;
}

export async function printSheet(content, page) {
  const p = show($('#print'), html`<style>@page{${page}}</style>${content}`);
  await Promise.all($$('img', p).map(i => i.decode().catch(() => {})));
  await document.fonts.ready;
  window.print();
}

// ---- cameras
export async function openCamera(video, id, big) {
  if (!navigator.mediaDevices) throw new Error('This browser gives no camera access. Open the page at http://localhost.');
  const size = big ? { width: { ideal: 3840 }, height: { ideal: 2160 } } : { width: { ideal: 1280 } };
  const get = v => navigator.mediaDevices.getUserMedia({ audio: false, video: v });
  let s;
  try {
    s = await get({ ...size, ...(id ? { deviceId: { exact: id } } : {}) }).catch(e => {
      if (id && e.name === 'OverconstrainedError') return get(size);
      throw e;
    });
  } catch (e) {
    throw new Error({
      NotAllowedError: 'Camera access is blocked. Allow the camera using the icon in the address bar.',
      NotFoundError: 'No camera was found. Plug it in and try again.',
      NotReadableError: 'Another program is using the camera. Close it and try again.',
    }[e.name] || `The camera could not start (${e.name}).`);
  }
  video.srcObject = s;
  await video.play();
  return s;
}
export async function cameras() { return (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'videoinput'); }
export const closeCamera = video => { video?.srcObject?.getTracks().forEach(t => t.stop()); if (video) video.srcObject = null; };
