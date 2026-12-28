'use strict';
/* nets-web: front end. No frameworks; all user text goes in via textContent. */

const CFG = document.documentElement.dataset;   // filled in by server.py from its settings
const BASE = CFG.base;                          // '' when served at the site root
const SITE = CFG.site;
const STATUSES = [
  ['general', 'General'], ['emergency', 'Emergency'], ['short', 'Short Time'], ['mobile', 'Mobile'],
  ['traffic', 'Traffic / Priority'], ['relay', 'Relay'], ['qrp', 'Portable / QRP'], ['announce', 'Announcement'],
];
const BADGE = { general: 'General', emergency: 'Emergency', short: 'Short Time', mobile: 'Mobile',
  traffic: 'Traffic', relay: 'Relay', qrp: 'Portable/QRP', announce: 'Announcement' };

let me = null;
let cleanups = [];
const onCleanup = (fn) => cleanups.push(fn);

/* ---------- DOM helpers ---------- */
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === 'value') el.value = v;
    else if (v === true) el.setAttribute(k, '');
    else el.setAttribute(k, v);
  }
  for (const c of kids.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : String(c));
  }
  return el;
}
const ICONS = {
  check: '<path d="M20 6 9 17l-5-5"/>',
  recheck: '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  send: '<path d="M22 2 11 13"/><path d="M22 2 15 22l-4-9-9-4 20-7z"/>',
  tower: '<circle cx="12" cy="9" r="2"/><path d="M8.5 5.5a5 5 0 0 0 0 7M15.5 5.5a5 5 0 0 1 0 7M5.6 2.6a9 9 0 0 0 0 12.8M18.4 2.6a9 9 0 0 1 0 12.8M12 11v11"/>',
  mic: '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 17v5"/>',
  edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
  trash: '<path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6"/>',
  undo: '<path d="M9 14 4 9l5-5"/><path d="M4 9h11a5 5 0 0 1 0 10h-3"/>',
  verified: '<circle cx="12" cy="12" r="10"/><path d="m8 12 3 3 5-6"/>',
  chat: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
};
function icon(name, size = 14, color = 'currentColor', label = null) {
  const t = document.createElement('template');
  t.innerHTML = `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="${color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">${ICONS[name]}</svg>`;
  const s = t.content.firstChild;
  if (label) { s.setAttribute('role', 'img'); s.setAttribute('aria-label', label); } else s.setAttribute('aria-hidden', 'true');
  return s;
}
function toast(msg, bad = false) {
  const t = h('div', { class: 'toast' + (bad ? ' bad' : ''), role: bad ? 'alert' : 'status' }, msg);
  document.getElementById('toasts').append(t);
  setTimeout(() => t.remove(), bad ? 6000 : 3500);
}
function debounce(fn, ms) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}
function store(k, v) {
  try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; }
}

/* ---------- time ---------- */
const fmtTime = (iso) => iso ? new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) : '';
const fmtDate = (iso) => iso ? new Date(iso).toLocaleDateString([], { month: 'short', day: 'numeric', year: 'numeric' }) : '';
const fmtDay = (iso) => iso ? new Date(iso).toLocaleDateString([], { month: 'short', day: 'numeric' }) : '';
function tzShort() {
  const p = new Intl.DateTimeFormat([], { timeZoneName: 'short' }).formatToParts(new Date());
  return (p.find((x) => x.type === 'timeZoneName') || {}).value || '';
}
const tzName = () => Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
function dur(ms) {
  const s = Math.max(0, Math.floor(ms / 1000));
  const hh = String(Math.floor(s / 3600)).padStart(2, '0');
  const mm = String(Math.floor((s % 3600) / 60)).padStart(2, '0');
  const ss = String(s % 60).padStart(2, '0');
  return `${hh}:${mm}:${ss}`;
}
function durShort(a, b) {
  const m = Math.round((new Date(b) - new Date(a)) / 60000);
  return `${Math.floor(m / 60)}:${String(m % 60).padStart(2, '0')}`;
}

/* ---------- API ---------- */
async function api(path, body) {
  const opt = { credentials: 'same-origin', headers: {} };
  if (body !== undefined) {
    opt.method = 'POST';
    opt.keepalive = true;   // let a note finish saving if the page is closed
    opt.headers = { 'Content-Type': 'application/json', 'X-Nets': '1' };
    opt.body = JSON.stringify(body);
  }
  let r;
  try { r = await fetch(BASE + '/api' + path, opt); } catch (e) { throw new Error('Network error — check your connection.'); }
  let data = {};
  try { data = await r.json(); } catch (e) { /* empty */ }
  if (!r.ok) throw new Error(data.error || `Error ${r.status}`);
  return data;
}
async function act(fn, btn) {
  if (btn) btn.disabled = true;
  try { return await fn(); } catch (e) { toast(e.message, true); return null; } finally { if (btn) btn.disabled = false; }
}

/* ---------- routing ---------- */
function go(path) { history.pushState({}, '', path); route(); }
document.addEventListener('click', (e) => {
  const a = e.target.closest('a[data-link]');
  if (a && !e.metaKey && !e.ctrlKey && !e.shiftKey && e.button === 0) { e.preventDefault(); go(a.getAttribute('href')); }
});
window.addEventListener('popstate', route);

async function loadMe() { me = (await api('/me').catch(() => ({ user: null }))).user; }

function header(crumbs) {
  const hdr = document.getElementById('hdr');
  hdr.replaceChildren(
    h('nav', { class: 'crumbs', 'aria-label': 'Breadcrumb' },
      icon('tower', 26, '#f5a524'),
      h('a', { class: 'brand', href: CFG.home }, SITE),
      crumbs.map(([label, href]) => [
        h('span', { class: 'sep', 'aria-hidden': 'true' }, '/'),
        href ? h('a', { class: 'c', href, 'data-link': true }, label) : h('span', { class: 'here' }, label),
      ])),
    h('div', { class: 'who' },
      me ? [
        h('span', { class: 'sub' }, 'Signed in as ', h('span', { class: 'mono', style: 'color:var(--text);font-weight:700' }, me.callsign)),
        me.is_admin ? h('a', { href: BASE + '/admin', 'data-link': true }, 'Admin') : null,
        h('a', { href: BASE + '/account', 'data-link': true }, 'Account'),
        h('button', { class: 'linkbtn', onclick: logout }, 'Sign out'),
      ] : [
        h('a', { href: BASE + '/register', 'data-link': true }, 'Register'),
        h('a', { class: 'btn', href: BASE + '/login?next=' + encodeURIComponent(location.pathname), 'data-link': true }, 'Sign in'),
      ]));
}
async function logout() {
  await act(() => api('/logout', {}));
  me = null;
  route();
}

async function route() {
  cleanups.forEach((f) => { try { f(); } catch (e) { /* ignore */ } });
  cleanups = [];
  const app = document.getElementById('app');
  const p = location.pathname.replace(/\/+$/, '') || BASE;
  await loadMe();
  let m;
  if (me && me.must_change && p !== BASE + '/account') return go(BASE + '/account');
  if (p === BASE) return viewHome(app);
  if ((m = p.startsWith(BASE + '/') && p.slice(BASE.length).match(/^\/(?:net|log)\/(\d+)$/))) return viewNet(app, +m[1]);
  if (p === BASE + '/login') return viewLogin(app);
  if (p === BASE + '/register') return viewRegister(app);
  if (p === BASE + '/account') return viewAccount(app);
  if (p === BASE + '/admin') return viewAdmin(app);
  header([['Nets', BASE + '/'], ['Not found']]);
  app.replaceChildren(h('div', { class: 'page' }, h('p', {}, 'Page not found. ', h('a', { href: BASE + '/', 'data-link': true }, 'Back to nets'))));
}

/* ---------- shared bits ---------- */
function badges(list) { return h('div', { class: 'badges' }, list.map((s) => h('span', { class: 'b b-' + s }, BADGE[s] || s))); }
function chipPicker(initial = ['general']) {
  let sel = new Set(initial);
  const wrap = h('div', { class: 'chips', role: 'group', 'aria-label': 'Check-in type' });
  const btns = STATUSES.map(([k, label]) => h('button', {
    type: 'button', class: 'chip', 'data-s': k, 'aria-pressed': String(sel.has(k)),
    onclick: () => {
      if (sel.has(k)) sel.delete(k); else sel.add(k);
      if (k === 'general' && sel.has('general')) sel = new Set(['general']);
      else if (k !== 'general') sel.delete('general');
      if (!sel.size) sel.add('general');
      sync();
    },
  }, label));
  function sync() { btns.forEach((b) => b.setAttribute('aria-pressed', String(sel.has(b.dataset.s)))); }
  wrap.append(...btns);
  return { el: wrap, get: () => [...sel], reset: (v = ['general']) => { sel = new Set(v); sync(); } };
}
function field(label, input) { return h('label', { class: 'field' }, h('span', {}, label), input); }
function qrz(call, cls = 'call') {
  return h('a', { class: cls, href: 'https://www.qrz.com/db/' + encodeURIComponent(call.split('/')[0]), target: '_blank', rel: 'noopener noreferrer', title: 'Look up on QRZ' }, call);
}
function liveStream(netId, handlers) {
  let es = null;
  let stopped = false;
  function open() {
    if (stopped) return;
    es = new EventSource(`${BASE}/api/nets/${netId}/events`);
    for (const [ev, fn] of Object.entries(handlers)) {
      if (ev === 'open') es.addEventListener('open', fn);
      else es.addEventListener(ev, (e) => fn(e.data ? JSON.parse(e.data) : {}));
    }
  }
  open();
  const onVis = () => { if (document.visibilityState === 'visible' && es && es.readyState === 2) open(); };
  document.addEventListener('visibilitychange', onVis);
  onCleanup(() => { stopped = true; if (es) es.close(); document.removeEventListener('visibilitychange', onVis); });
}

async function deleteNet(n, btn) {
  const count = n.total === 1 ? '1 check-in' : `${n.total} check-ins`;
  if (!confirm(`Delete "${n.name}" and its ${count}?${n.status === 'open' ? ' This net is live now.' : ''} This can't be undone.`)) return false;
  return act(() => api(`/nets/${n.id}/delete`, {}), btn);
}

/* ---------- home ---------- */
async function viewHome(app) {
  header([['Nets']]);
  document.title = `Nets · ${SITE}`;
  const activeBox = h('div', { class: 'cards' });
  const activeCount = h('span', { class: 'sub', style: 'font-weight:500' });
  const recentBody = h('tbody');
  const recentWrap = h('section', { class: 'card', style: 'flex:999 1 620px;min-width:0;overflow:hidden' },
    h('div', { class: 'pad', style: 'padding-bottom:12px' }, h('h2', { class: 't2' }, 'Recent nets')),
    h('div', { class: 'tbl-wrap' }, h('table', { class: 't' },
      h('thead', {}, h('tr', {}, ['Net', 'NCS', 'Date', 'Length', 'Check-ins', 'Log'].map((c) => h('th', { scope: 'col' }, c)))),
      recentBody)));
  let modes = ['FM'];
  const side = h('section', { class: 'card pad stack', style: 'flex:1 1 340px;min-width:0' });

  function renderSide() {
    if (!me) {
      side.replaceChildren(h('h2', { class: 't2' }, 'Run a net'),
        h('p', { class: 'sub', style: 'margin:0' }, 'Net control needs an account. Register with your callsign; it is checked against the FCC database.'),
        h('div', { class: 'row' }, h('a', { class: 'btn btn-amber', href: BASE + '/login', 'data-link': true }, 'Sign in'),
          h('a', { class: 'btn', href: BASE + '/register', 'data-link': true }, 'Register')));
      return;
    }
    const name = h('input', { class: 'inp', name: 'name', required: true, maxlength: 80, placeholder: 'e.g. Tuesday Night Net', autocomplete: 'off' });
    const freq = h('input', { class: 'inp mono', name: 'freq', maxlength: 24, placeholder: '146.940', inputmode: 'decimal', autocomplete: 'off' });
    const mode = h('select', { class: 'inp', name: 'mode' }, modes.map((m) => h('option', {}, m)));
    const offset = h('input', { class: 'inp mono', name: 'offset', maxlength: 24, placeholder: '−600 kHz', autocomplete: 'off' });
    const tone = h('input', { class: 'inp mono', name: 'tone', maxlength: 24, placeholder: 'PL 88.5', autocomplete: 'off' });
    const btn = h('button', { class: 'btn btn-amber lg', type: 'submit' }, 'Start net');
    side.replaceChildren(h('form', {
      class: 'stack', onsubmit: async (e) => {
        e.preventDefault();
        const r = await act(() => api('/nets', { name: name.value, freq: freq.value, mode: mode.value, offset: offset.value, tone: tone.value }), btn);
        if (r) go(`${BASE}/net/${r.id}`);
      },
    },
    h('h2', { class: 't2' }, 'Start a net'),
    h('span', { class: 'sub' }, `You'll be net control as ${me.callsign}.`),
    field('Net name', name),
    h('div', { class: 'row', style: 'flex-wrap:nowrap' }, h('div', { style: 'flex:3 1 0' }, field('Frequency (MHz)', freq)), h('div', { style: 'flex:2 1 0' }, field('Mode', mode))),
    h('div', { class: 'row', style: 'flex-wrap:nowrap' }, h('div', { style: 'flex:1 1 0' }, field('Offset (optional)', offset)), h('div', { style: 'flex:1 1 0' }, field('Tone (optional)', tone))),
    btn));
  }

  let timers = [];
  async function load() {
    let d;
    try { d = await api('/nets'); } catch (e) { toast(e.message, true); return; }
    modes = d.modes || modes;
    activeCount.textContent = `(${d.active.length})`;
    timers = [];
    activeBox.replaceChildren(...(d.active.length ? d.active.map((n) => {
      const el = h('span', { class: 'sub mono' }, dur(Date.now() - new Date(n.started)));
      timers.push([el, n.started]);
      return h('article', { class: 'card netcard' },
        h('div', { class: 'row', style: 'justify-content:space-between' }, h('span', { class: 'live' }, 'LIVE'), el),
        h('h3', {}, n.name),
        h('div', { class: 'row', style: 'align-items:baseline' }, h('span', { class: 'freq', style: 'font-size:17px' }, n.freq ? `${n.freq} MHz` : '—'),
          h('span', { style: 'color:var(--text2)' }, [n.mode, n.tone].filter(Boolean).join(' · '))),
        h('div', { class: 'meta' }, h('span', {}, 'NCS ', h('b', { class: 'mono' }, n.ncs)), h('span', {}, h('b', {}, n.total), ' check-ins'),
          h('span', {}, h('b', { style: 'color:var(--amber-t)' }, n.waiting), ' waiting'), h('span', {}, h('b', {}, n.watching), ' watching')),
        h('a', { class: 'btn btn-amber', href: `${BASE}/net/${n.id}`, 'data-link': true }, me && me.callsign === n.ncs ? 'Open as net control' : 'Open net'),
        me && me.is_admin ? h('button', { class: 'btn btn-danger', onclick: async (ev) => { if (await deleteNet(n, ev.currentTarget)) load(); } }, icon('trash', 14), 'Delete net') : null);
    }) : [h('p', { class: 'empty' }, 'No nets on the air right now.')]));
    recentBody.replaceChildren(...(d.recent.length ? d.recent.map((n) => h('tr', {},
      h('th', { scope: 'row', style: 'font-weight:600' }, h('a', { href: `${BASE}/log/${n.id}`, 'data-link': true, style: 'color:var(--text);text-decoration:none' }, n.name)),
      h('td', { class: 'mono' }, n.ncs),
      h('td', {}, `${fmtDay(n.started)}, ${fmtTime(n.started)}`),
      h('td', { class: 'mono' }, durShort(n.started, n.closed)),
      h('td', { class: 'mono' }, n.total),
      h('td', {}, h('div', { class: 'row', style: 'gap:12px;font-size:13px' },
        h('a', { href: `${BASE}/log/${n.id}`, 'data-link': true }, 'View'),
        h('a', { href: `${BASE}/api/nets/${n.id}/export.csv?tz=${encodeURIComponent(tzName())}` }, 'CSV'),
        me && me.is_admin ? h('button', { class: 'linkbtn danger', 'aria-label': `Delete ${n.name}`, onclick: async (ev) => { if (await deleteNet(n, ev.currentTarget)) load(); } }, 'Delete') : null)))) :
      [h('tr', {}, h('td', { colspan: '6', class: 'empty' }, 'No closed nets yet.'))]));
  }
  renderSide();
  app.replaceChildren(h('div', { class: 'page narrow stack', style: 'gap:24px' },
    h('div', { class: 'stack', style: 'gap:4px' }, h('h1', { style: 'font-size:28px' }, 'Nets'),
      h('p', { style: 'margin:0;color:var(--muted)' }, `Live net logging. Open a net to follow the roster and chat. Times are shown in your time zone (${tzShort()}).`)),
    h('section', { class: 'stack', 'aria-label': 'On the air now' }, h('h2', { style: 'font-size:16px' }, 'On the air now ', activeCount), activeBox),
    h('div', { class: 'layout', style: 'align-items:flex-start' }, recentWrap, side)));
  await load();
  const tick = setInterval(() => timers.forEach(([el, s]) => { el.textContent = dur(Date.now() - new Date(s)); }), 1000);
  onCleanup(() => clearInterval(tick));
  liveStream(0, { changed: debounce(load, 400) });
  const poll = setInterval(load, 60000);
  onCleanup(() => clearInterval(poll));
}

/* ---------- net (live or log) ---------- */
function reqTokens(netId) {
  try { return JSON.parse(store('nets_req_' + netId) || '[]'); } catch (e) { return []; }
}
async function viewNet(app, id) {
  let st;
  const toks = reqTokens(id);
  try { st = await api(`/nets/${id}?req=${toks.join(',')}`); } catch (e) {
    header([['Nets', BASE + '/'], ['Not found']]);
    app.replaceChildren(h('div', { class: 'page' }, h('p', {}, e.message, ' ', h('a', { href: BASE + '/', 'data-link': true }, 'Back to nets'))));
    return;
  }
  if (st.net.status !== 'open') {
    if (!location.pathname.includes('/log/')) history.replaceState({}, '', `${BASE}/log/${id}`);
    return viewLog(app, st);
  }
  if (location.pathname.includes('/log/')) history.replaceState({}, '', `${BASE}/net/${id}`);
  return viewLive(app, id, st);
}

function viewLog(app, st) {
  const n = st.net;
  header([['Nets', BASE + '/'], [n.name + ' (log)']]);
  document.title = `${n.name} log · ${SITE}`;
  const entries = [...st.entries].sort((a, b) => new Date(a.added) - new Date(b.added));
  const admin = me && me.is_admin;
  const removeEntry = (e) => async (ev) => {
    if (!confirm(`Remove ${e.callsign} from this log? This can't be undone.`)) return;
    if (await act(() => api(`/nets/${n.id}/entries/${e.id}`, { action: 'remove' }), ev.currentTarget)) route();
  };
  app.replaceChildren(h('div', { class: 'page narrow stack' },
    h('section', { class: 'card pad netinfo' },
      h('div', { class: 'stack', style: 'gap:6px' },
        h('div', { class: 'row' }, h('span', { class: 'closedpill' }, 'CLOSED'), h('h1', {}, n.name)),
        h('div', { class: 'row', style: 'align-items:baseline;gap:14px' },
          n.freq ? h('span', { class: 'freq' }, `${n.freq} MHz`) : null,
          h('span', { style: 'color:var(--text2)' }, [n.mode, n.offset, n.tone].filter(Boolean).join(' · ')),
          h('span', { class: 'sub' }, 'Net control: ', h('span', { class: 'mono', style: 'color:var(--text);font-weight:700' }, n.ncs))),
        h('span', { class: 'sub' }, `${fmtDate(n.started)} · ${fmtTime(n.started)} – ${fmtTime(n.closed)} ${tzShort()} · ${durShort(n.started, n.closed)} long`)),
      h('div', { class: 'stats' },
        h('div', { class: 'stat' }, h('b', {}, st.counts.total), h('span', { class: 'sub' }, 'Check-ins')),
        h('div', { class: 'row noprint' },
          h('button', { class: 'btn', onclick: () => window.print() }, 'Print / Save as PDF'),
          h('a', { class: 'btn', href: `${BASE}/api/nets/${n.id}/export.csv?tz=${encodeURIComponent(tzName())}` }, 'Download CSV'),
          admin ? h('button', { class: 'btn btn-danger', onclick: async (ev) => { if (await deleteNet({ ...n, total: st.counts.total }, ev.currentTarget)) { toast('Net deleted.'); go(BASE + '/'); } } }, icon('trash', 14), 'Delete net') : null))),
    h('section', { class: 'card', style: 'overflow:hidden' }, h('div', { class: 'tbl-wrap' }, h('table', { class: 't' },
      h('thead', {}, h('tr', {}, ['#', 'Callsign', 'Name', 'Location', 'Check-in type', 'Checked in', 'Turn done', 'Re-checks', 'Notes'].map((c) => h('th', { scope: 'col' }, c)),
        admin ? h('th', { scope: 'col', class: 'noprint' }, 'Remove') : null)),
      h('tbody', {}, entries.length ? entries.map((e, i) => h('tr', {},
        h('td', { class: 'mono sub' }, i + 1),
        h('th', { scope: 'row' }, qrz(e.callsign)),
        h('td', {}, e.name),
        h('td', {}, e.location, e.grid ? h('span', { class: 'sub' }, ' · ' + e.grid) : null),
        h('td', {}, badges(e.statuses)),
        h('td', { class: 'mono' }, fmtTime(e.added)),
        h('td', { class: 'mono' }, fmtTime(e.done) || '—'),
        h('td', { class: 'mono' }, e.rechecks || ''),
        h('td', { class: 'note' }, e.note),
        admin ? h('td', { class: 'noprint' }, h('button', { class: 'btn btn-icon btn-danger', 'aria-label': `Remove ${e.callsign}`, title: 'Remove from this log', onclick: removeEntry(e) }, icon('trash', 14))) : null)) : h('tr', {}, h('td', { colspan: admin ? '10' : '9', class: 'empty' }, 'No stations checked in.'))))))));
}

function viewLive(app, id, st) {
  const n0 = st.net;
  header([['Nets', BASE + '/'], [n0.name]]);
  document.title = `${n0.name} · ${SITE}`;
  let ncs = st.is_ncs;

  /* --- info card --- */
  const elName = h('h1', {});
  const elFreq = h('span', { class: 'freq' });
  const elMode = h('span', { style: 'color:var(--text2)' });
  const elNcs = h('span', { class: 'mono', style: 'color:var(--text);font-weight:700' });
  const elTotal = h('b', {}); const elWait = h('b', { style: 'color:var(--amber-t)' }); const elDone = h('b', { style: 'color:var(--green)' });
  const elTimer = h('b', {});
  const elSince = h('span', { class: 'sub' });
  const ncsBtns = h('div', { class: 'row' },
    h('a', { class: 'btn', href: `${BASE}/api/nets/${id}/export.csv?tz=${encodeURIComponent(tzName())}` }, 'Export CSV'),
    h('button', {
      class: 'btn btn-danger', onclick: async (e) => {
        const btn = e.currentTarget;
        if (!confirm('Close this net? The roster is saved to the log and the chat is cleared.')) return;
        await saveNotes();
        await act(() => api(`/nets/${id}/close`, {}), btn);
      },
    }, 'Close net'));
  const infoCard = h('section', { class: 'card pad netinfo' },
    h('div', { class: 'stack', style: 'gap:8px' },
      h('div', { class: 'row' }, h('span', { class: 'live' }, 'LIVE'), elName),
      h('div', { class: 'row', style: 'align-items:baseline;gap:14px' }, elFreq, elMode,
        h('span', { class: 'sub' }, 'Net control: ', elNcs))),
    h('div', { class: 'stats' },
      h('div', { class: 'stat' }, elTotal, h('span', { class: 'sub' }, 'Check-ins')),
      h('div', { class: 'stat' }, elWait, h('span', { class: 'sub' }, 'Waiting')),
      h('div', { class: 'stat' }, elDone, h('span', { class: 'sub' }, 'Done')),
      h('div', { class: 'stat' }, elTimer, elSince),
      ncsBtns));

  /* --- requests (NCS) --- */
  const reqList = h('div', { class: 'stack', style: 'gap:8px' });
  const reqCount = h('span', { style: 'color:var(--amber-t)' });
  const reqCard = h('section', { class: 'card pad stack', style: 'gap:10px' },
    h('div', { class: 'row', style: 'align-items:baseline' }, h('h2', { class: 't2' }, 'Check-in requests ', reqCount),
      h('span', { class: 'sub' }, 'Sent by listeners from this page. Accept to add them to the roster.')), reqList);

  /* --- add station (NCS) --- */
  const aCall = h('input', { class: 'inp call', maxlength: 16, autocomplete: 'off', autocapitalize: 'characters', spellcheck: 'false', placeholder: 'Callsign', 'aria-describedby': 'lookup-line' });
  const aName = h('input', { class: 'inp', maxlength: 80, autocomplete: 'off', placeholder: 'Auto-filled from FCC' });
  const aLoc = h('input', { class: 'inp', maxlength: 80, autocomplete: 'off', placeholder: 'City, ST' });
  const aNote = h('input', { class: 'inp', maxlength: 200, autocomplete: 'off', placeholder: 'e.g. has traffic for Canyon' });
  const aLookup = h('span', { id: 'lookup-line', class: 'sub', style: 'min-height:18px' });
  const aChips = chipPicker();
  const aBtn = h('button', { class: 'btn btn-amber lg', type: 'submit' }, 'Add to roster');
  let aExtra = {};
  let lookSeq = 0;
  const doLookup = debounce(async () => {
    const c = aCall.value.trim().toUpperCase();
    const seq = ++lookSeq;
    aExtra = {};
    if (c.length < 3) { aLookup.textContent = ''; return; }
    aLookup.textContent = 'Looking up…';
    let r;
    try { r = await api('/lookup/' + encodeURIComponent(c)); } catch (e) { if (seq === lookSeq) aLookup.textContent = ''; return; }
    if (seq !== lookSeq) return;
    if (r.valid) {
      aName.value = r.name; aLoc.value = r.location; aExtra = { grid: r.grid, opclass: r.opclass };
      aLookup.replaceChildren(icon('check', 13, '#6fdc95'), ` FCC: ${r.name} · ${r.location}${r.grid ? ' · ' + r.grid : ''}${r.opclass ? ' · ' + r.opclass : ''}`);
    } else if (r.valid === false) {
      aName.value = ''; aLoc.value = '';
      aLookup.textContent = 'Not in the FCC database (non-US or new call?) — type name and location if you want them.';
    } else aLookup.textContent = 'FCC lookup unavailable — type name and location by hand.';
  }, 450);
  aCall.addEventListener('input', () => { aName.value = ''; aLoc.value = ''; doLookup(); });
  const addForm = h('section', { class: 'card pad' }, h('form', {
    class: 'stack', onsubmit: async (e) => {
      e.preventDefault();
      if (!aCall.value.trim()) { aCall.focus(); return; }
      const r = await act(() => api(`/nets/${id}/entries`, {
        callsign: aCall.value, name: aName.value, location: aLoc.value, note: aNote.value, statuses: aChips.get(), ...aExtra,
      }), aBtn);
      if (r) {
        aCall.value = ''; aName.value = ''; aLoc.value = ''; aNote.value = ''; aLookup.textContent = ''; aExtra = {};
        aChips.reset(); aCall.focus();
      }
    },
  },
  h('h2', { class: 't2' }, 'Add station'),
  h('div', { class: 'row', style: 'align-items:flex-end' },
    h('div', { style: 'flex:0 1 150px' }, field('Callsign', aCall)),
    h('div', { style: 'flex:1 1 180px' }, field('Name', aName)),
    h('div', { style: 'flex:1 1 160px' }, field('Location', aLoc)),
    h('div', { style: 'flex:2 1 220px' }, field('Note (optional)', aNote))),
  aLookup,
  h('div', { class: 'stack', style: 'gap:6px' }, h('span', { class: 'sub' }, 'Check-in type (pick one or more)'),
    h('div', { class: 'row', style: 'align-items:flex-start;justify-content:space-between' }, aChips.el, aBtn))));

  /* --- request form (listeners) --- */
  const rCall = h('input', { class: 'inp call', maxlength: 16, autocomplete: 'off', autocapitalize: 'characters', spellcheck: 'false', value: store('nets_call') || '' });
  const rNote = h('input', { class: 'inp', maxlength: 200, autocomplete: 'off', placeholder: 'e.g. mobile, can’t stay long' });
  const rChips = chipPicker();
  const rBtn = h('button', { class: 'btn btn-amber lg', type: 'submit' }, 'Send request');
  const rStatus = h('div', { class: 'stack', style: 'gap:6px' });
  const reqForm = h('section', { class: 'card pad' }, h('form', {
    class: 'stack', onsubmit: async (e) => {
      e.preventDefault();
      const call = rCall.value.trim().toUpperCase();
      if (!call) { rCall.focus(); return; }
      const r = await act(() => api(`/nets/${id}/requests`, { callsign: call, note: rNote.value, statuses: rChips.get() }), rBtn);
      if (r) {
        store('nets_call', call);
        const t = reqTokens(id); t.push(r.token); store('nets_req_' + id, JSON.stringify(t.slice(-10)));
        rNote.value = ''; rChips.reset();
        toast('Request sent — waiting for net control.');
        refresh();
      }
    },
  },
  h('div', { class: 'row', style: 'align-items:baseline' }, h('h2', { class: 't2' }, 'Request a check-in'),
    h('span', { class: 'sub' }, 'Net control sees your request and adds you to the roster. You still check in on the air.')),
  h('div', { class: 'row', style: 'align-items:flex-end' },
    h('div', { style: 'flex:0 1 160px' }, field('Your callsign', rCall)),
    h('div', { style: 'flex:1 1 240px' }, field('Note to net control (optional)', rNote))),
  h('div', { class: 'stack', style: 'gap:6px' }, h('span', { class: 'sub' }, 'Check-in type'),
    h('div', { class: 'row', style: 'align-items:flex-start;justify-content:space-between' }, rChips.el, rBtn)),
  rStatus));

  /* --- roster --- */
  const theadRow = h('tr');
  const tbody = h('tbody');
  const rosterCard = h('section', { class: 'card', style: 'overflow:hidden' },
    h('div', { class: 'pad cardhead', style: 'padding-bottom:12px' }, h('h2', { class: 't2' }, 'Roster'),
      h('span', { class: 'sub' }, 'Emergency first, then Short Time, then check-in order. Done stations drop to the bottom; Re-check puts them back in line.')),
    h('div', { class: 'tbl-wrap' }, h('table', { class: 't roster' }, h('thead', {}, theadRow), tbody)));

  /* --- chat --- */
  const msgs = h('div', { class: 'chat-msgs', role: 'log', 'aria-live': 'polite', 'aria-label': 'Chat messages' });
  const watching = h('span', {});
  const mutedBar = h('div', { class: 'muted-bar hidden' });
  const cCall = h('input', { class: 'inp call', maxlength: 16, autocomplete: 'off', autocapitalize: 'characters', spellcheck: 'false', value: store('nets_call') || '', style: 'min-height:36px;width:130px' });
  const cText = h('input', { class: 'inp', maxlength: 500, autocomplete: 'off', placeholder: 'Type a message…' });
  const cBtn = h('button', { class: 'btn btn-amber', type: 'submit', 'aria-label': 'Send message', style: 'min-height:40px' }, icon('send', 16));
  const fabDot = h('span', { class: 'dot hidden' });
  let unread = 0;
  const chat = h('aside', { class: 'card chat', 'aria-label': 'Net chat' },
    h('div', { class: 'chat-head' },
      h('div', { class: 'stack', style: 'gap:2px' }, h('h2', { class: 't2' }, 'Net chat'), h('span', { class: 'sub' }, 'Live · not saved · ', watching, ' watching')),
      h('button', { class: 'btn btn-icon chat-close', 'aria-label': 'Close chat', onclick: () => toggleChat(false) }, icon('x', 16))),
    mutedBar, msgs,
    h('form', {
      class: 'chat-form', onsubmit: async (e) => {
        e.preventDefault();
        const text = cText.value.trim();
        if (!text) return;
        const body = { text };
        if (!me) {
          body.callsign = cCall.value.trim().toUpperCase();
          if (!body.callsign) { cCall.focus(); toast('Enter your callsign to chat.', true); return; }
          store('nets_call', body.callsign);
        }
        const r = await act(() => api(`/nets/${id}/chat`, body), cBtn);
        if (r) { cText.value = ''; cText.focus(); }
      },
    },
    me ? h('span', { class: 'sub' }, 'Chatting as ', h('span', { class: 'mono', style: 'color:#f5b041;font-weight:700' }, me.callsign))
      : h('label', { class: 'row', style: 'gap:8px' }, h('span', { class: 'sub' }, 'Your callsign'), cCall),
    h('div', { class: 'row', style: 'flex-wrap:nowrap;gap:8px' }, h('label', { style: 'flex:1 1 auto;display:flex' }, h('span', { class: 'sr' }, 'Message'), cText), cBtn),
    me ? null : h('span', { class: 'sub' }, 'Guests chat with a typed callsign. Signed-in operators get a verified mark.')));
  const fab = h('button', { class: 'btn btn-amber chat-fab', onclick: () => toggleChat(true) }, icon('chat', 18), 'Chat', fabDot);
  function toggleChat(open) {
    chat.classList.toggle('open', open);
    if (open) { unread = 0; fabDot.classList.add('hidden'); msgs.scrollTop = msgs.scrollHeight; cText.focus(); } else fab.focus();
  }
  const isPhone = () => window.matchMedia('(max-width:900px)').matches;

  function msgEl(m) {
    const mine = me ? m.callsign === me.callsign : m.callsign === (store('nets_call') || '');
    return h('div', { class: 'msg' + (m.ncs ? ' ncs' : '') + (mine ? ' mine' : ''), 'data-id': m.id },
      h('div', { class: 'mh' },
        h('span', { class: 'mc' }, m.callsign),
        m.ncs ? h('span', { class: 'b b-ncs' }, 'NCS') : null,
        m.verified ? icon('verified', 13, '#6fdc95', 'Verified account') : null,
        h('span', { class: 'sub mono' }, fmtTime(m.ts)),
        ncs ? h('span', { class: 'mod' },
          h('button', { class: 'mini', onclick: () => act(() => api(`/nets/${id}/chat/${m.id}/delete`, {})) }, 'Delete'),
          m.ncs ? null : h('button', {
            class: 'mini', onclick: () => {
              if (confirm(`Mute ${m.callsign} for this net? Their messages are removed and they can't chat or request check-in.`)) {
                act(() => api(`/nets/${id}/mute`, { callsign: m.callsign, mute: true }));
              }
            },
          }, 'Mute')) : null),
      h('p', {}, m.text));
  }
  function addMsg(m, count = true) {
    const near = msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight < 80;
    msgs.querySelector('.empty')?.remove();
    msgs.append(msgEl(m));
    while (msgs.children.length > 200) msgs.firstChild.remove();
    if (near || (me && m.callsign === me.callsign)) msgs.scrollTop = msgs.scrollHeight;
    if (count && isPhone() && !chat.classList.contains('open')) { unread++; fabDot.textContent = unread; fabDot.classList.remove('hidden'); }
  }
  function renderChat(list) {
    msgs.replaceChildren();
    if (!list || !list.length) msgs.append(h('p', { class: 'empty sub' }, 'No messages yet. Chat is live and is not saved.'));
    (list || []).forEach((m) => addMsg(m, false));
    msgs.scrollTop = msgs.scrollHeight;
  }

  /* --- roster notes ---
     Each station keeps one <tr> and one note box for as long as it is on the roster, so a live
     update never replaces the box net control is typing in. */
  const rows = new Map();   // entry id -> { tr, cell, box, saved, ... }
  function noteRow(e) {
    let r = rows.get(e.id);
    if (r && r.editable === ncs) return r;
    r = { tr: h('tr'), cell: h('td', { class: 'c-note' }), editable: ncs, saved: e.note, timer: 0, busy: null };
    rows.set(e.id, r);
    r.tr.append(r.cell);
    if (!ncs) return r;
    r.box = h('textarea', { class: 'inp notebox', rows: '1', maxlength: '500', placeholder: 'Add a note', 'aria-label': `Notes for ${e.callsign}`, value: e.note });
    r.state = h('span', { class: 'notestate', role: 'status' });
    r.dirty = () => r.box.value.trim() !== r.saved;
    r.save = () => {
      clearTimeout(r.timer);
      if (r.busy) return r.busy;
      if (!r.dirty()) return Promise.resolve();
      r.busy = (async () => {
        let ok = true;
        while (ok && r.dirty()) {   // typed more while saving? save again
          const v = r.box.value.trim();
          r.state.textContent = 'Saving…';
          ok = await act(() => api(`/nets/${id}/entries/${e.id}`, { action: 'note', note: v }));
          if (ok) r.saved = v;
        }
        r.state.textContent = ok ? 'Saved' : 'Not saved';
        r.state.classList.toggle('err', !ok);
        r.busy = null;
      })();
      return r.busy;
    };
    r.box.addEventListener('input', () => { r.state.textContent = ''; clearTimeout(r.timer); r.timer = setTimeout(r.save, 800); });
    r.box.addEventListener('blur', () => r.save());
    r.box.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' && !ev.isComposing) { ev.preventDefault(); r.box.blur(); } });
    r.cell.append(r.box, r.state);
    return r;
  }
  const saveNotes = () => Promise.all([...rows.values()].map((r) => r.save && r.save()));
  const onHide = () => { if (document.visibilityState === 'hidden') saveNotes(); };
  document.addEventListener('visibilitychange', onHide);
  onCleanup(() => { document.removeEventListener('visibilitychange', onHide); saveNotes(); });

  function forget(k, r) { clearTimeout(r.timer); r.save = () => Promise.resolve(); rows.delete(k); }

  function renderRoster(entries, talking) {
    const ids = new Set(entries.map((e) => e.id));
    for (const [k, r] of rows) if (!ids.has(k)) forget(k, r);
    const trs = entries.map((e, i) => entryRow(e, i, talking));
    const held = trs.findIndex((tr) => tr.contains(document.activeElement) && document.activeElement.matches('.notebox'));
    if (held < 0) {
      tbody.replaceChildren(...(trs.length ? trs
        : [h('tr', {}, h('td', { colspan: ncs ? '8' : '7', class: 'empty' }, ncs ? 'No stations yet. Add the first one above.' : 'No stations checked in yet.'))]));
      return;
    }
    // Someone is typing in this row: leave it in place and move the others around it.
    const keep = new Set(trs);
    [...tbody.children].forEach((tr) => { if (!keep.has(tr)) tr.remove(); });
    trs[held].before(...trs.slice(0, held));
    trs[held].after(...trs.slice(held + 1));
  }

  /* --- render state --- */
  function entryRow(e, i, talking) {
    const r = noteRow(e);
    const active = e.state !== 'done';
    const isTalk = talking === e.id;
    const cls = [isTalk ? 'talking' : '', active && e.statuses.includes('emergency') ? 'em' : '', !active ? 'done' : ''].join(' ').trim();
    let turn;
    if (isTalk) turn = h('span', { class: 'b b-talk' }, icon('mic', 12), 'Now talking');
    else if (e.state === 'done') turn = h('span', { class: 'b b-done' }, icon('check', 12), 'Done ' + fmtTime(e.done));
    else if (e.state === 'recheck') turn = h('span', { class: 'b b-recheck' }, icon('recheck', 12), 'Re-check' + (e.rechecks > 1 ? ` (${e.rechecks})` : ''));
    else turn = h('span', { class: 'b b-wait' }, 'Waiting');
    const doAct = (action, extra = {}) => (ev) => act(() => api(`/nets/${id}/entries/${e.id}`, { action, ...extra }), ev.currentTarget);
    const acts = !ncs ? null : h('td', { class: 'c-acts' }, h('div', { class: 'acts' },
      active ? [
        h('button', { class: 'btn talk', 'aria-pressed': String(isTalk), title: 'Mark as the station talking now', onclick: doAct(isTalk ? 'untalk' : 'talking') }, icon('mic', 14), isTalk ? 'Talking' : 'Talk'),
        h('button', { class: 'btn btn-done', onclick: doAct('done') }, icon('check', 14), 'Checked in'),
      ] : [
        h('button', { class: 'btn btn-re', onclick: doAct('recheck') }, icon('recheck', 14), 'Re-check'),
        h('button', { class: 'btn btn-icon', 'aria-label': `Undo checked in for ${e.callsign}`, title: 'Undo (marked done by mistake)', onclick: doAct('undo') }, icon('undo', 14)),
      ],
      h('button', { class: 'btn btn-icon', 'aria-label': `Edit ${e.callsign}`, title: 'Edit', onclick: () => editEntry(e) }, icon('edit', 14)),
      h('button', {
        class: 'btn btn-icon btn-danger', 'aria-label': `Remove ${e.callsign}`, title: 'Remove from roster',
        onclick: (ev) => { if (confirm(`Remove ${e.callsign} from the roster?`)) doAct('remove')(ev); },
      }, icon('trash', 14))));
    if (!ncs) r.cell.replaceChildren(h('span', { class: 'note' }, e.note));
    else if (!r.dirty() && !r.busy && e.note !== r.saved) { r.saved = e.note; r.box.value = e.note; }
    r.tr.className = cls;
    while (r.tr.firstChild !== r.cell) r.tr.firstChild.remove();
    r.cell.before(...[
      h('td', { class: 'mono sub c-num' }, i + 1),
      h('th', { scope: 'row' }, qrz(e.callsign)),
      h('td', { class: 'c-name' }, h('div', { class: 'stack', style: 'gap:1px' },
        h('span', {}, e.name || h('span', { class: 'sub' }, '—')),
        e.location || e.grid ? h('span', { class: 'sub' }, [e.location, e.grid].filter(Boolean).join(' · ')) : null)),
      h('td', { class: 'c-type' }, badges(e.statuses)),
      h('td', { class: 'mono sub c-in' }, h('span', { class: 'lbl' }, 'In'), fmtTime(e.added)),
      h('td', { class: 'c-turn' }, turn),
      acts].filter(Boolean));
    return r.tr;
  }

  function editEntry(e) {
    const name = h('input', { class: 'inp', maxlength: 80, value: e.name });
    const loc = h('input', { class: 'inp', maxlength: 80, value: e.location });
    const chips = chipPicker(e.statuses);
    const save = h('button', { class: 'btn btn-amber', type: 'submit' }, 'Save');
    const dlg = h('dialog', { 'aria-label': `Edit ${e.callsign}` }, h('form', {
      onsubmit: async (ev) => {
        ev.preventDefault();
        const r = await act(() => api(`/nets/${id}/entries/${e.id}`, { action: 'edit', name: name.value, location: loc.value, statuses: chips.get() }), save);
        if (r) dlg.close();
      },
    },
    h('h2', { class: 't2' }, 'Edit ', h('span', { class: 'mono' }, e.callsign)),
    field('Name', name), field('Location', loc),
    h('div', { class: 'stack', style: 'gap:6px' }, h('span', { class: 'sub' }, 'Check-in type'), chips.el),
    h('div', { class: 'row', style: 'justify-content:flex-end' }, h('button', { class: 'btn', type: 'button', onclick: () => dlg.close() }, 'Cancel'), save)));
    dlg.addEventListener('close', () => dlg.remove());
    document.body.append(dlg);
    dlg.showModal();
  }

  let started = n0.started;
  function render(s) {
    st = s;
    ncs = s.is_ncs;
    const n = s.net;
    elName.textContent = n.name;
    elFreq.textContent = n.freq ? `${n.freq} MHz` : '';
    elMode.textContent = [n.mode, n.offset, n.tone].filter(Boolean).join(' · ');
    elNcs.textContent = n.ncs + (me && me.callsign === n.ncs ? ' (you)' : '');
    elTotal.textContent = s.counts.total; elWait.textContent = s.counts.waiting; elDone.textContent = s.counts.done;
    started = n.started;
    elSince.textContent = `Since ${fmtTime(n.started)} ${tzShort()}`;
    watching.textContent = s.watching;
    ncsBtns.classList.toggle('hidden', !ncs);
    reqCard.classList.toggle('hidden', !ncs);
    addForm.classList.toggle('hidden', !ncs);
    reqForm.classList.toggle('hidden', ncs);

    if (ncs) {
      const reqs = s.requests || [];
      reqCount.textContent = `(${reqs.length})`;
      reqList.replaceChildren(...(reqs.length ? reqs.map((r) => h('div', { class: 'req' },
        h('span', { class: 'call' }, r.callsign),
        h('span', { style: 'color:var(--text2)' }, [r.name, r.location].filter(Boolean).join(' · ') || 'Not in FCC database'),
        badges(r.statuses),
        h('span', { class: 'sub note' }, r.note ? `“${r.note}”` : ''),
        h('span', { class: 'sub mono' }, fmtTime(r.created)),
        h('button', { class: 'btn btn-amber', onclick: (ev) => act(() => api(`/nets/${id}/requests/${r.id}`, { action: 'accept' }), ev.currentTarget) }, 'Add to roster'),
        h('button', { class: 'btn btn-icon', 'aria-label': `Dismiss request from ${r.callsign}`, onclick: (ev) => act(() => api(`/nets/${id}/requests/${r.id}`, { action: 'dismiss' }), ev.currentTarget) }, icon('x', 14))))
        : [h('span', { class: 'empty sub' }, 'No requests right now.')]));
      const muted = s.muted || [];
      mutedBar.classList.toggle('hidden', !muted.length);
      mutedBar.replaceChildren('Muted:', ...muted.map((c) => h('span', { class: 'row', style: 'gap:4px' }, h('span', { class: 'mono' }, c),
        h('button', { class: 'mini', onclick: () => act(() => api(`/nets/${id}/mute`, { callsign: c, mute: false })) }, 'Unmute'))));
    } else {
      mutedBar.classList.add('hidden');
      const mine = s.my_requests || [];
      const label = { pending: 'waiting for net control', accepted: 'added to the roster', dismissed: 'not added by net control' };
      rStatus.replaceChildren(...mine.map((r) => h('div', { class: r.state === 'accepted' ? 'ok' : r.state === 'dismissed' ? 'err' : 'sub' },
        r.state === 'accepted' ? icon('check', 13) : null, ` ${r.callsign} — ${label[r.state] || r.state}`)));
    }

    theadRow.replaceChildren(...['#', 'Callsign', 'Name / location', 'Check-in type', 'In', 'Turn', ncs ? 'Actions' : null, 'Notes']
      .filter(Boolean).map((c) => h('th', { scope: 'col' }, c)));
    renderRoster(s.entries, n.talking);
  }

  let refreshing = false; let again = false;
  async function refresh() {
    if (refreshing) { again = true; return; }
    refreshing = true;
    try {
      const s = await api(`/nets/${id}?req=${reqTokens(id).join(',')}`);
      if (s.net.status !== 'open') { toast('Net control closed the net.'); route(); return; }
      render(s);
      if (reloadChat) { renderChat(s.chat); reloadChat = false; }
    } catch (e) { /* stream will retry */ } finally {
      refreshing = false;
      if (again) { again = false; refresh(); }
    }
  }
  let reloadChat = false;

  app.replaceChildren(h('div', { class: 'page' }, h('div', { class: 'layout' },
    h('main', { class: 'col' }, infoCard, reqCard, addForm, reqForm, rosterCard), chat)), fab);
  render(st);
  renderChat(st.chat);

  const tick = setInterval(() => { elTimer.textContent = dur(Date.now() - new Date(started)); }, 1000);
  elTimer.textContent = dur(Date.now() - new Date(started));
  onCleanup(() => clearInterval(tick));
  const dRefresh = debounce(refresh, 120);
  let firstOpen = true;
  liveStream(id, {
    open: () => { if (!firstOpen) { reloadChat = true; refresh(); } firstOpen = false; },
    changed: dRefresh,
    chat: (m) => { st.chat = [...(st.chat || []), m]; addMsg(m); },
    chatdel: (d) => { msgs.querySelector(`.msg[data-id="${d.id}"]`)?.remove(); st.chat = (st.chat || []).filter((m) => m.id !== d.id); },
    chatreload: () => { reloadChat = true; st.chat = []; refresh(); },
    watch: (d) => { watching.textContent = d.n; },
    closed: () => { toast('Net control closed the net.'); route(); },
    deleted: () => { rows.forEach((r, k) => forget(k, r)); toast('An admin deleted this net.'); go(BASE + '/'); },
  });
  const onKey = (e) => { if (e.key === 'Escape' && chat.classList.contains('open')) toggleChat(false); };
  document.addEventListener('keydown', onKey);
  onCleanup(() => document.removeEventListener('keydown', onKey));
  if (ncs) aCall.focus();
}

/* ---------- auth pages ---------- */
function authPage(app, title, crumbs, ...content) {
  header([['Nets', BASE + '/'], [crumbs]]);
  document.title = `${title} · ${SITE}`;
  app.replaceChildren(h('div', { class: 'authwrap' }, h('section', { class: 'card pad stack' }, ...content)));
}
function viewLogin(app) {
  const call = h('input', { class: 'inp call', required: true, maxlength: 16, autocomplete: 'username', autocapitalize: 'characters', spellcheck: 'false' });
  const pw = h('input', { class: 'inp', type: 'password', required: true, autocomplete: 'current-password' });
  const err = h('p', { class: 'err', role: 'alert', style: 'margin:0' });
  const btn = h('button', { class: 'btn btn-amber lg', type: 'submit' }, 'Sign in');
  authPage(app, 'Sign in', 'Sign in', h('h1', {}, 'Sign in'), h('form', {
    class: 'stack', onsubmit: async (e) => {
      e.preventDefault(); err.textContent = ''; btn.disabled = true;
      try {
        const r = await api('/login', { callsign: call.value, password: pw.value });
        const next = new URLSearchParams(location.search).get('next');
        go(r.must_change ? BASE + '/account' : (next && next.startsWith(BASE + '/') && !next.startsWith('//') && !/login|register/.test(next) ? next : BASE + '/'));
      } catch (ex) { err.textContent = ex.message; } finally { btn.disabled = false; }
    },
  }, field('Callsign', call), field('Password', pw), err, btn),
  h('p', { class: 'sub', style: 'margin:0' }, 'No account? ', h('a', { href: BASE + '/register', 'data-link': true }, 'Register with your callsign'), '. Forgot your password? Ask the site admin to reset it.'));
  call.focus();
}
function viewRegister(app) {
  const call = h('input', { class: 'inp call', required: true, maxlength: 10, autocomplete: 'username', autocapitalize: 'characters', spellcheck: 'false' });
  const pw = h('input', { class: 'inp', type: 'password', required: true, minlength: 8, autocomplete: 'new-password' });
  const pw2 = h('input', { class: 'inp', type: 'password', required: true, minlength: 8, autocomplete: 'new-password' });
  const look = h('span', { class: 'sub', style: 'min-height:18px' });
  const err = h('p', { class: 'err', role: 'alert', style: 'margin:0' });
  const btn = h('button', { class: 'btn btn-amber lg', type: 'submit' }, 'Create account');
  let seq = 0;
  call.addEventListener('input', debounce(async () => {
    const c = call.value.trim().toUpperCase(); const s = ++seq;
    if (c.length < 3) { look.textContent = ''; return; }
    try {
      const r = await api('/lookup/' + encodeURIComponent(c));
      if (s !== seq) return;
      look.className = r.valid ? 'ok' : 'sub';
      look.textContent = r.valid ? `FCC: ${r.name} · ${r.location} · ${r.opclass}` : r.valid === false ? 'Not found in the FCC database.' : '';
    } catch (e) { look.textContent = ''; }
  }, 450));
  authPage(app, 'Register', 'Register', h('h1', {}, 'Register'),
    h('p', { class: 'sub', style: 'margin:0' }, 'For operators who run nets. Your callsign must be an active US license in the FCC database. Listeners don’t need an account.'),
    h('form', {
      class: 'stack', onsubmit: async (e) => {
        e.preventDefault(); err.textContent = '';
        if (pw.value !== pw2.value) { err.textContent = 'Passwords don’t match.'; return; }
        btn.disabled = true;
        try { await api('/register', { callsign: call.value, password: pw.value }); toast('Account created. 73!'); go(BASE + '/'); } catch (ex) { err.textContent = ex.message; } finally { btn.disabled = false; }
      },
    }, field('Callsign', call), look, field('Password (8+ characters)', pw), field('Confirm password', pw2), err, btn),
    h('p', { class: 'sub', style: 'margin:0' }, 'Non-US operator? Ask the site admin to add your account. Already registered? ', h('a', { href: BASE + '/login', 'data-link': true }, 'Sign in'), '.'));
  call.focus();
}
function viewAccount(app) {
  if (!me) return go(BASE + '/login?next=' + encodeURIComponent(BASE + '/account'));
  const old = h('input', { class: 'inp', type: 'password', required: true, autocomplete: 'current-password' });
  const pw = h('input', { class: 'inp', type: 'password', required: true, minlength: 8, autocomplete: 'new-password' });
  const pw2 = h('input', { class: 'inp', type: 'password', required: true, minlength: 8, autocomplete: 'new-password' });
  const err = h('p', { class: 'err', role: 'alert', style: 'margin:0' });
  const btn = h('button', { class: 'btn btn-amber lg', type: 'submit' }, 'Change password');
  authPage(app, 'Account', 'Account', h('h1', {}, h('span', { class: 'mono' }, me.callsign)), me.name ? h('p', { class: 'sub', style: 'margin:0' }, me.name) : null,
    me.must_change ? h('p', { class: 'tempbox', style: 'font-family:inherit;font-size:14px;margin:0' }, 'You signed in with a temporary password. Choose a new one to continue.') : null,
    h('form', {
      class: 'stack', onsubmit: async (e) => {
        e.preventDefault(); err.textContent = '';
        if (pw.value !== pw2.value) { err.textContent = 'New passwords don’t match.'; return; }
        btn.disabled = true;
        try { await api('/account/password', { old: old.value, new: pw.value }); toast('Password changed.'); go(BASE + '/'); } catch (ex) { err.textContent = ex.message; } finally { btn.disabled = false; }
      },
    }, field(me.must_change ? 'Temporary password' : 'Current password', old), field('New password (8+ characters)', pw), field('Confirm new password', pw2), err, btn));
}

/* ---------- admin ---------- */
async function viewAdmin(app) {
  if (!me) return go(BASE + '/login?next=' + encodeURIComponent(BASE + '/admin'));
  header([['Nets', BASE + '/'], ['Admin']]);
  document.title = `Admin · ${SITE}`;
  if (!me.is_admin) { app.replaceChildren(h('div', { class: 'page' }, h('p', {}, 'Admins only.'))); return; }
  const tbody = h('tbody');
  const out = h('div', {});
  async function load() {
    let d;
    try { d = await api('/admin/users'); } catch (e) { toast(e.message, true); return; }
    tbody.replaceChildren(...d.users.map((u) => {
      const doA = (action, msg) => async (ev) => {
        if (msg && !confirm(msg)) return;
        const r = await act(() => api(`/admin/users/${u.id}`, { action }), ev.currentTarget);
        if (r && r.temp_password) showTemp(u.callsign, r.temp_password);
        load();
      };
      const self = u.callsign === me.callsign;
      return h('tr', {},
        h('th', { scope: 'row' }, h('span', { class: 'call' }, u.callsign)),
        h('td', {}, u.name),
        h('td', {}, u.is_admin ? h('span', { class: 'b b-ncs', style: 'font-size:11px;padding:1px 8px' }, 'Admin') : 'Net control'),
        h('td', {}, u.disabled ? h('span', { class: 'err' }, 'Disabled') : u.must_change ? h('span', { class: 'sub' }, 'Temp password') : h('span', { class: 'ok' }, 'Active')),
        h('td', { class: 'mono' }, u.nets),
        h('td', {}, fmtDate(u.created)),
        h('td', {}, h('div', { class: 'acts' },
          h('button', { class: 'btn', onclick: doA('reset', `Reset ${u.callsign}'s password? They'll get a temporary one from you.`) }, 'Reset password'),
          self ? null : u.disabled ? h('button', { class: 'btn', onclick: doA('enable') }, 'Enable')
            : h('button', { class: 'btn btn-danger', onclick: doA('disable', `Disable ${u.callsign}? They are signed out and can't sign in.`) }, 'Disable'),
          self ? null : u.is_admin ? h('button', { class: 'btn', onclick: doA('unadmin') }, 'Remove admin') : h('button', { class: 'btn', onclick: doA('admin', `Make ${u.callsign} an admin? They will be able to delete nets and manage accounts.`) }, 'Make admin'))));
    }));
  }
  function showTemp(call, pw) {
    out.replaceChildren(h('section', { class: 'card pad stack' }, h('h2', { class: 't2' }, `Temporary password for ${call}`),
      h('div', { class: 'tempbox' }, pw),
      h('span', { class: 'sub' }, 'Give this to the operator. They must choose a new password when they sign in. It is not shown again.')));
    out.scrollIntoView({ behavior: 'smooth' });
  }
  const aCall = h('input', { class: 'inp call', required: true, maxlength: 10, autocomplete: 'off' });
  const aName = h('input', { class: 'inp', maxlength: 80, autocomplete: 'off' });
  const aBtn = h('button', { class: 'btn btn-amber', type: 'submit' }, 'Add account');
  app.replaceChildren(h('div', { class: 'page narrow stack' },
    h('h1', { style: 'font-size:24px' }, 'Accounts'),
    h('p', { class: 'sub', style: 'margin:0' }, h('b', {}, 'Net control'), ' can start nets and manage the roster of their own nets. ',
      h('b', {}, 'Admin'), ' can also manage any net, delete nets, remove stations from past logs, and manage accounts.'),
    out,
    h('section', { class: 'card', style: 'overflow:hidden' }, h('div', { class: 'tbl-wrap' }, h('table', { class: 't' },
      h('thead', {}, h('tr', {}, ['Callsign', 'Name', 'Role', 'Status', 'Nets run', 'Joined', 'Actions'].map((c) => h('th', { scope: 'col' }, c)))), tbody))),
    h('section', { class: 'card pad' }, h('form', {
      class: 'stack', onsubmit: async (e) => {
        e.preventDefault();
        const r = await act(() => api('/admin/users', { callsign: aCall.value, name: aName.value }), aBtn);
        if (r) { showTemp(aCall.value.toUpperCase(), r.temp_password); aCall.value = ''; aName.value = ''; load(); }
      },
    }, h('h2', { class: 't2' }, 'Add an account by hand'),
    h('span', { class: 'sub' }, 'For non-US or new callsigns the FCC check can’t find. You’ll get a temporary password to pass on.'),
    h('div', { class: 'row', style: 'align-items:flex-end' }, h('div', { style: 'flex:0 1 160px' }, field('Callsign', aCall)), h('div', { style: 'flex:1 1 220px' }, field('Name', aName)), aBtn)))));
  load();
}

route();
