/* Seakuda Production - front end (plain JavaScript, no internet needed) */
'use strict';

// ------------------------------------------------------------------ state & helpers
const S = {
  meta: null, summary: null, worker: localStorage.getItem('seakuda.worker') || '',
  unitId: null, unit: null, drawerTab: 'steps', editing: new Set(),
  list: { status: '', q: '', sort: 'updated' }, seqProduct: null, logQ: { product: '', q: '', date: '' },
};
const $ = (s, el = document) => el.querySelector(s);
const view = () => $('#view');
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const stCls = s => 'st-' + String(s || '').replace(/\s/g, '');
const pill = s => `<span class="pill ${stCls(s)}">${esc(s)}</span>`;
const initials = n => (n || '?').split(/\s+/).map(x => x[0]).slice(0, 2).join('').toUpperCase();
const hue = n => { let h = 0; for (const c of n || '') h = (h * 31 + c.charCodeAt(0)) % 360; return h; };
const avatar = n => `<span class="avatar" style="background:hsl(${hue(n)} 55% 48%)">${esc(initials(n))}</span>`;
const fmtT = t => { if (!t) return ''; const [d, tm] = t.split(' '); return d === today() ? `Today ${tm.slice(0, 5)}` : `${d} ${tm.slice(0, 5)}`; };
const today = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
const num = v => (v === null || v === undefined || v === '') ? null : Number(v);
const fmtN = v => v === null ? '' : (Math.round(v * 1000) / 1000).toString();

const STATUSES = ['New', 'In Progress', 'Failed', 'On Hold', 'Completed', 'Shipped', 'Scrapped'];
const ST_COLOR = { 'New': '#94a3b8', 'In Progress': '#2563eb', 'Failed': '#dc2626', 'On Hold': '#d97706', 'Completed': '#059669', 'Shipped': '#0d9488', 'Scrapped': '#cbd5e1' };
const PROD = {
  BATTERY: { color: '#10b981', icon: '<svg class="ic" viewBox="0 0 24 24"><rect x="3" y="7" width="16" height="10" rx="2"/><path d="M21 11v2M7 10v4M11 10v4"/></svg>' },
  UPS: { color: '#6366f1', icon: '<svg class="ic" viewBox="0 0 24 24"><path d="M13 2 4 14h7l-1 8 9-12h-7z"/></svg>' },
  LCD: { color: '#0ea5e9', icon: '<svg class="ic" viewBox="0 0 24 24"><rect x="2" y="4" width="20" height="13" rx="2"/><path d="M8 21h8M12 17v4"/></svg>' },
  CRADLE: { color: '#f59e0b', icon: '<svg class="ic" viewBox="0 0 24 24"><path d="M4 15h16l-2 5H6zM8 15V6a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v9M11 8h2"/></svg>' },
};
const prod = code => PROD[code] || { color: '#64748b', icon: PROD.UPS.icon };
const prodName = code => (S.meta?.products.find(p => p.code === code) || {}).name || code;
const KIND = {
  check: { label: 'Checkbox', desc: 'Tick when done' },
  number: { label: 'Measurement', desc: 'Number with limits' },
  passfail: { label: 'Pass / Fail', desc: 'Operator judges' },
  text: { label: 'Text', desc: 'e.g. S/N, version' },
};
const IC = {
  dash: '<svg class="ic" viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/></svg>',
  seq: '<svg class="ic" viewBox="0 0 24 24"><path d="M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01"/></svg>',
  log: '<svg class="ic" viewBox="0 0 24 24"><path d="M12 8v4l3 2"/><circle cx="12" cy="12" r="9"/></svg>',
  set: '<svg class="ic" viewBox="0 0 24 24"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8"/></svg>',
  plus: '<svg class="ic" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>',
  search: '<svg class="ic" viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>',
  up: '<svg class="ic" viewBox="0 0 24 24"><path d="m18 15-6-6-6 6"/></svg>',
  down: '<svg class="ic" viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg>',
  edit: '<svg class="ic" viewBox="0 0 24 24"><path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/></svg>',
  more: '<svg class="ic" viewBox="0 0 24 24"><circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="19" cy="12" r="1.3"/></svg>',
  home: '<svg class="ic" viewBox="0 0 24 24"><path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z"/></svg>',
  logout: '<svg class="ic" viewBox="0 0 24 24"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/></svg>',
  x: '<svg class="ic" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>',
  xl: '<svg class="ic" viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13l4 5M12 13l-4 5"/></svg>',
  undo: '<svg class="ic" viewBox="0 0 24 24"><path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-15-6.7L3 13"/></svg>',
  check: '<svg class="ic" viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></svg>',
  box: '<svg class="ic" viewBox="0 0 24 24"><path d="M21 8 12 3 3 8v8l9 5 9-5zM3 8l9 5 9-5M12 13v8"/></svg>',
  alert: '<svg class="ic" viewBox="0 0 24 24"><path d="M12 9v4M12 17h.01"/><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/></svg>',
  cam: '<svg class="ic" viewBox="0 0 24 24"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>',
  trend: '<svg class="ic" viewBox="0 0 24 24"><path d="m22 7-8.5 8.5-5-5L2 17"/><path d="M16 7h6v6"/></svg>',
};

async function api(path, opts = {}) {
  const o = { method: opts.method || 'GET', headers: { 'Content-Type': 'application/json' } };
  if (opts.body) o.body = JSON.stringify({ worker: S.worker, ...opts.body });
  let res;
  try { res = await fetch(path, o); } catch (e) { toast('Cannot reach the Seakuda program. Is its window still running?', 'err'); throw e; }
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && data.login) { location.href = '/login'; throw new Error('login'); }
  if (!res.ok) { toast(data.error || 'Something went wrong', 'err'); throw new Error(data.error); }
  return data;
}
function toast(msg, kind = 'ok') {
  const el = document.createElement('div');
  el.className = 'toast ' + kind; el.textContent = msg;
  $('#toasts').appendChild(el);
  setTimeout(() => el.remove(), kind === 'err' ? 5000 : 2600);
}
function requireWorker() {
  if (S.worker) return true;
  toast('Please choose your name first', 'err'); pickWorker(); return false;
}

// ------------------------------------------------------------------ modal helper
function modal({ title, sub = '', body = '', foot = '', wide = false, onOpen }) {
  const w = $('#modalWrap');
  w.innerHTML = `<div class="modal ${wide ? 'wide' : ''}"><div class="modal-h"><h2>${title}</h2>${sub ? `<p>${sub}</p>` : ''}</div>
    <div class="modal-b">${body}</div>${foot ? `<div class="modal-f">${foot}</div>` : ''}</div>`;
  w.classList.add('open');
  onOpen && onOpen($('.modal', w));
  return $('.modal', w);
}
function closeModal() { $('#modalWrap').classList.remove('open'); $('#modalWrap').innerHTML = ''; }
$('#modalWrap').addEventListener('mousedown', e => { if (e.target.id === 'modalWrap') closeModal(); });

function ask({ title, message = '', input = null, okText = 'Confirm', danger = false, required = false }) {
  return new Promise(resolve => {
    const m = modal({
      title, sub: message,
      body: input !== null ? `<label class="f">${esc(input.label || '')}</label><input class="inp" id="askIn" value="${esc(input.value || '')}" placeholder="${esc(input.placeholder || '')}">` : '',
      foot: `<button class="btn" id="askNo">Cancel</button><button class="btn ${danger ? 'bad' : 'pri'}" id="askOk">${okText}</button>`,
    });
    const inp = $('#askIn', m);
    const done = v => { closeModal(); resolve(v); };
    $('#askNo', m).onclick = () => done(null);
    $('#askOk', m).onclick = () => {
      const v = inp ? inp.value.trim() : true;
      if (required && !v) { inp.focus(); inp.style.borderColor = 'var(--red)'; return; }
      done(v);
    };
    if (inp) { inp.focus(); inp.onkeydown = e => { if (e.key === 'Enter') $('#askOk', m).click(); }; }
    else $('#askOk', m).focus();
  });
}

// ------------------------------------------------------------------ shell: nav, worker, clock, excel status
function renderNav() {
  const r = location.hash.slice(2) || 'dashboard';
  const cnt = c => { const p = S.summary?.products.find(x => x.code === c); return p ? p.total : ''; };
  const a = (href, icon, label, extra = '') => `<a class="nav-a ${r === href ? 'on' : ''}" href="#/${href}">${icon}<span>${label}</span>${extra}</a>`;
  $('#nav').innerHTML =
    a('dashboard', IC.dash, 'Summary') +
    `<div class="nav-h">Products</div>` +
    (S.meta?.products || []).map(p => a('product/' + p.code, `<i class="dot" style="background:${prod(p.code).color}"></i>`, esc(p.name), `<em class="cnt">${cnt(p.code)}</em>`)).join('') +
    `<div class="nav-h">Setup</div>` +
    a('sequences', IC.seq, 'Process & Tests') + a('log', IC.log, 'Activity Log') + a('settings', IC.set, 'Workers & Excel');
  renderTabbar(r.split('/')[0]);
}
// Phone bottom tab bar: Summary · Products · [Scan] · Activity · More
function renderTabbar(page) {
  const first = (S.meta?.products || [])[0];
  const prodHref = '#/product/' + (S.lastProduct || (first ? first.code : 'BATTERY'));
  const t = (on, href, icon, label) => `<a class="tb ${on ? 'on' : ''}" href="${href}">${icon}<span>${label}</span></a>`;
  $('#tabbar').innerHTML =
    t(page === 'dashboard', '#/dashboard', IC.home, 'Summary') +
    t(page === 'product', prodHref, IC.box, 'Products') +
    `<button class="tb-scan" data-act="camScan" aria-label="Scan QR code"><span class="fab">${IC.cam}</span></button>` +
    t(page === 'log', '#/log', IC.log, 'Activity') +
    `<button class="tb ${page === 'sequences' || page === 'settings' ? 'on' : ''}" data-act="moreMenu">${IC.more}<span>More</span></button>`;
}
function moreMenu() {
  const st = S.summary?.excel || S.meta?.excel || {};
  const row = (act, icon, label, sub = '', href = '') => href
    ? `<a class="mm-row" href="${href}" onclick="closeModal()"><i class="mi">${icon}</i><span><b>${label}</b>${sub ? `<small>${sub}</small>` : ''}</span></a>`
    : `<button class="mm-row" data-act="${act}"><i class="mi">${icon}</i><span><b>${label}</b>${sub ? `<small>${sub}</small>` : ''}</span></button>`;
  modal({
    title: 'More',
    body: `<div class="mm">
      <div class="mm-user">${S.worker ? avatar(S.worker) : '<span class="avatar" style="background:var(--amber)">?</span>'}<span><b>${esc(S.worker || 'No name chosen')}</b><small>Working on this device</small></span><button class="btn sm" data-act="pickWorker">Change</button></div>
      <div class="mm-mode"><span><b>Scan with</b><small>${scanMode() === 'photo' ? 'Phone camera app: take a photo of the QR code' : 'Live camera: reads the QR code automatically'}</small></span>
        <div class="seg"><button class="${scanMode() === 'photo' ? 'on' : ''}" data-act="setScanMode" data-m="photo">Photo</button><button class="${scanMode() === 'live' ? 'on' : ''}" data-act="setScanMode" data-m="live">Live</button></div></div>
      ${row('', IC.seq, 'Process & Tests', 'Add and order process steps', '#/sequences')}
      ${row('', IC.set, 'Workers & Excel', 'Workers, Excel file, company password', '#/settings')}
      ${row('', IC.xl, 'Download Excel', st.ok ? 'Up to date · ' + esc((st.last_export || '').slice(11, 16)) : esc(st.message || ''), '/download/excel')}
      ${row('logout', IC.logout, 'Log out this device')}
    </div>`,
  });
}
function renderWorker() {
  const b = $('#workerBtn');
  b.classList.toggle('empty', !S.worker);
  b.innerHTML = S.worker ? `${avatar(S.worker)}<span>${esc(S.worker)}</span>` : `<span class="avatar" style="background:var(--amber)">?</span><span>Choose your name</span>`;
}
function renderExcel(st) {
  if (!st) return;
  const el = $('#excelStatus');
  el.className = 'excel-status ' + (st.ok === true ? 'ok' : st.ok === false ? 'bad' : '');
  el.innerHTML = `<i class="led"></i><div><b>Excel record</b>${esc(st.ok ? 'Up to date · ' + (st.last_export || '').slice(11, 16) : st.message)}</div>`;
}
function tick() {
  const d = new Date();
  $('#clock').innerHTML = `<b>${d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</b>${d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })}`;
}
function pickWorker() {
  const ws = (S.meta?.workers || []).filter(w => w.active);
  modal({
    title: 'Who is working?', sub: 'Your name is saved with every record you make on this PC.',
    body: (ws.length ? `<div class="workers">${ws.map(w => `<button class="wk ${w.name === S.worker ? 'on' : ''}" data-act="setWorker" data-name="${esc(w.name)}">${avatar(w.name)}${esc(w.name)}</button>`).join('')}</div>`
      : `<div class="empty" style="padding:10px">No workers yet - add your name below.</div>`) +
      `<div class="row" style="margin-top:16px"><input class="inp" id="newWorker" placeholder="New worker name"><button class="btn" data-act="addWorkerQuick">${IC.plus}Add</button></div>`,
    foot: S.worker ? `<button class="btn" onclick="closeModal()">Close</button>` : '',
    onOpen: m => { const i = $('#newWorker', m); if (!isTouch() || !S.meta.workers.length) setTimeout(() => i.focus(), 50); i.onkeydown = e => { if (e.key === 'Enter') document.querySelector('[data-act=addWorkerQuick]').click(); }; },
  });
}
async function loadMeta() {
  S.meta = await api('/api/meta');
  renderExcel(S.meta.excel);
  if (S.worker && !S.meta.workers.some(w => w.name === S.worker && w.active)) { S.worker = ''; localStorage.removeItem('seakuda.worker'); }
  renderWorker();
}

// ------------------------------------------------------------------ router
async function route() {
  const [page, arg] = (location.hash.slice(2) || 'dashboard').split('/');
  if (!S.summary && page !== 'dashboard') S.summary = await api('/api/summary');
  renderNav();
  if (page === 'product') return showProduct(arg);
  if (page === 'sequences') return showSequences(arg);
  if (page === 'log') return showLog();
  if (page === 'settings') return showSettings();
  return showDashboard();
}
window.addEventListener('hashchange', () => { if (!S.keepDrawer) { $('#drawerWrap').classList.remove('open'); S.unitId = null; } S.keepDrawer = false; S.list = { status: '', q: '', sort: 'updated', ...(S.pendingList || {}) }; S.pendingList = null; route(); });
function goList(code, extra) {
  if (location.hash === '#/product/' + code) { Object.assign(S.list, extra); route(); }
  else { S.pendingList = extra; location.hash = '#/product/' + code; }
}

// ------------------------------------------------------------------ dashboard
async function showDashboard() {
  S.summary = await api('/api/summary');
  renderNav(); renderExcel(S.summary.excel);
  const P = S.summary.products;
  const sum = f => P.reduce((a, p) => a + f(p), 0);
  const c = (p, s) => p.counts[s] || 0;
  const wip = sum(p => c(p, 'New') + c(p, 'In Progress'));
  const kpi = (lab, n, sub, icon, col, bg) => `<div class="card kpi"><div class="kic" style="background:${bg};color:${col}">${icon}</div><div class="lab">${lab}</div><div class="num">${n}</div><div class="sub">${sub}</div></div>`;
  view().innerHTML = `
    <div class="page-h"><div><h1>Production Summary</h1><p>Live status of all Seakuda products · ${new Date().toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long' })}</p></div>
      <div class="sp"></div><a class="btn" href="/download/excel">${IC.xl}Download Excel</a><button class="btn pri" data-act="newUnits">${IC.plus}New units</button></div>
    <div class="kpis">
      ${kpi('Total units', sum(p => p.total), 'All products, all time', IC.box, '#2563eb', '#e8efff')}
      ${kpi('Work in progress', wip, 'New + in progress', IC.seq, '#7c3aed', '#efe8fe')}
      ${kpi('Completed today', sum(p => p.completed_today), `${sum(p => p.created_today)} new units started today`, IC.check, '#059669', '#e3f6ee')}
      ${kpi('Failed / on hold', sum(p => c(p, 'Failed') + c(p, 'On Hold')), 'Needs attention', IC.alert, '#dc2626', '#fde8e8')}
      ${kpi('Ready to ship', sum(p => c(p, 'Completed')), `${sum(p => c(p, 'Shipped'))} shipped in total`, IC.trend, '#0d9488', '#dcf3f1')}
    </div>
    <div class="dash-cols">
      <div class="prod-grid">${P.map(prodCard).join('')}</div>
      <div class="card feed-card"><div class="card-h"><h3>Recent activity</h3><span class="sp grow"></span><a class="btn sm ghost" href="#/log">View all</a></div>
        <div class="card-b feed">${S.summary.recent.length ? S.summary.recent.map(feedItem).join('') : '<div class="empty">No activity yet</div>'}</div></div>
    </div>`;
}
function prodCard(p) {
  const pc = prod(p.code);
  const segs = STATUSES.filter(s => p.counts[s]).map(s => `<i style="width:${100 * p.counts[s] / p.total}%;background:${ST_COLOR[s]}" title="${s}: ${p.counts[s]}"></i>`).join('');
  const maxW = Math.max(1, ...p.steps.map(s => s.waiting));
  return `<div class="card prod">
    <div class="prod-top"><div class="prod-ic" style="background:${pc.color}">${pc.icon}</div>
      <div><h3>${esc(p.name)}</h3><div class="small muted">${p.steps.length} process steps</div></div>
      <div class="tot"><b>${p.total}</b><span class="small muted">units</span></div></div>
    <div class="bar" style="margin-top:14px;height:10px">${segs || ''}</div>
    <div class="legend">${STATUSES.filter(s => p.counts[s]).map(s => `<span data-act="goStatus" data-p="${p.code}" data-s="${s}"><i style="background:${ST_COLOR[s]}"></i>${s} <b>${p.counts[s]}</b></span>`).join('') || '<span class="faint">No units yet</span>'}</div>
    <div class="mini-stats">
      <div><b>${p.created_today}</b><span>Started today</span></div>
      <div><b>${p.completed_today}</b><span>Completed today</span></div>
      <div><b>${p.first_pass_yield === null ? '–' : p.first_pass_yield + '%'}</b><span>First-pass yield</span></div>
    </div>
    <div class="pipe-h"><span>Process pipeline</span><span class="grow"></span><span>waiting</span></div>
    <div class="pipe">${p.steps.map((s, i) => `<div class="pipe-row" data-act="goStep" data-p="${p.code}" data-step="${s.id}" title="Click to see units waiting here">
        <span class="n">${i + 1}</span><span class="nm">${esc(s.name)}${s.fails ? `<span class="f">${s.fails} fail</span>` : ''}</span>
        <div class="bar"><i style="width:${100 * s.waiting / maxW}%;background:${pc.color}"></i></div>
        <span class="w ${s.waiting ? '' : 'zero'}">${s.waiting}</span></div>`).join('') || `<div class="small muted" style="padding:6px">No steps yet. <a href="#/sequences/${p.code}">Add them in Process &amp; Tests</a></div>`}</div>
    <div class="row" style="margin-top:14px"><a class="btn sm" href="#/product/${p.code}">Open ${esc(p.name)}</a><button class="btn sm ghost" data-act="newUnits" data-p="${p.code}">${IC.plus}Add units</button></div>
  </div>`;
}
function feedItem(l) {
  return `<div class="feed-i">${avatar(l.worker)}<div class="grow"><div><b>${esc(l.worker)}</b> · ${esc(l.action)}${l.serial ? ` · <a data-act="openSerial" data-serial="${esc(l.serial)}">${esc(l.serial)}</a>` : ''}</div>
    <div class="muted small">${esc(l.detail)}</div><div class="t">${fmtT(l.ts)}${l.product ? ' · ' + esc(prodName(l.product)) : ''}</div></div></div>`;
}

// ------------------------------------------------------------------ product list
function prodSwitch(code) {
  return `<div class="prod-switch">${(S.meta?.products || []).map(p => {
    const n = (S.summary?.products.find(x => x.code === p.code) || {}).total;
    return `<a class="${p.code === code ? 'on' : ''}" href="#/product/${p.code}"><i style="background:${prod(p.code).color}"></i>${esc(p.name)}${n !== undefined ? `<em>${n}</em>` : ''}</a>`;
  }).join('')}</div>`;
}
async function showProduct(code) {
  const pc = prod(code);
  S.lastProduct = code;
  if (!S.summary) S.summary = await api('/api/summary');
  const ps = S.summary.products.find(p => p.code === code) || { counts: {}, total: 0, steps: [] };
  const stepName = S.list.step ? (ps.steps.find(s => String(s.id) === String(S.list.step)) || {}).name : '';
  view().innerHTML = `
    ${prodSwitch(code)}
    <div class="page-h"><div class="prod-ic" style="background:${pc.color};width:48px;height:48px;border-radius:13px;display:grid;place-items:center">${pc.icon}</div>
      <div><h1>${esc(prodName(code))}</h1><p>${ps.total} units · ${ps.steps.length} process steps · click a unit to update its progress</p></div>
      <div class="sp"></div>
      <a class="btn" href="#/sequences/${code}">${IC.seq}Edit process</a>
      <button class="btn pri lg" data-act="newUnits" data-p="${code}">${IC.plus}New ${esc(prodName(code))}</button></div>
    <div class="card">
      <div class="toolbar">
        <div class="chips">${['', ...STATUSES].map(s => `<button class="chip ${S.list.status === s ? 'on' : ''}" data-act="filterStatus" data-s="${s}">${s || 'All'} <span class="c">${s ? (ps.counts[s] || 0) : ps.total}</span></button>`).join('')}</div>
        <span class="grow"></span>
        ${stepName ? `<button class="chip on" data-act="clearStep">Waiting at: ${esc(stepName)} ✕</button>` : ''}
        <div class="search">${IC.search}<input class="inp" id="listQ" placeholder="Search serial or remark…" value="${esc(S.list.q)}"></div>
        <select class="inp" id="listSort">
          <option value="updated">Recently updated</option><option value="created">Newest first</option><option value="serial">Serial A–Z</option></select>
      </div>
      <div class="tbl-wrap" id="unitTable"><div class="empty">Loading…</div></div>
    </div>`;
  $('#listSort').value = S.list.sort;
  $('#listSort').onchange = e => { S.list.sort = e.target.value; loadUnits(code); };
  let tm; $('#listQ').oninput = e => { clearTimeout(tm); tm = setTimeout(() => { S.list.q = e.target.value; loadUnits(code); }, 250); };
  loadUnits(code);
}
async function loadUnits(code) {
  const qs = new URLSearchParams({ product: code, status: S.list.status, q: S.list.q, sort: S.list.sort, step: S.list.step || '' });
  const units = await api('/api/units?' + qs);
  const el = $('#unitTable'); if (!el) return;
  if (!units.length) {
    el.innerHTML = `<div class="empty"><div class="big">📦</div><b>No units here yet</b><p>Scan a serial number or press “New ${esc(prodName(code))}” to start.</p></div>`;
    return;
  }
  el.innerHTML = `<table class="t"><thead><tr><th>Serial No.</th><th>Status</th><th>Progress</th><th>Next step / Failed at</th><th>Last update</th></tr></thead><tbody>
    ${units.map(u => {
      const pct = u.total_count ? 100 * u.done_count / u.total_count : 0;
      const col = u.status === 'Failed' ? 'var(--red)' : u.status === 'Completed' || u.status === 'Shipped' ? 'var(--green)' : prod(code).color;
      return `<tr data-act="openUnit" data-id="${u.id}"><td class="ser">${esc(u.serial)}</td>
        <td class="c-st">${pill(u.status)}</td><td class="c-prog"><div class="prog"><div class="bar"><i style="width:${pct}%;background:${col}"></i></div><span>${u.done_count}/${u.total_count}</span></div></td>
        <td class="c-next">${u.fail_step ? `<span class="fail-at">${IC.x}Failed at: ${esc(u.fail_step)}</span>` : u.next_step ? esc(u.next_step) : '<span class="faint">—</span>'}</td>
        <td class="small c-upd"><div>${esc(u.updated_by || u.created_by)}</div><div class="faint">${fmtT(u.updated_at || u.created_at)}</div></td></tr>`;
    }).join('')}</tbody></table>`;
}

// ------------------------------------------------------------------ new units
function newUnits(code, presetSerial) {
  if (!requireWorker()) return;
  let product = code || (location.hash.match(/product\/(\w+)/) || [])[1] || S.meta.products[0].code;
  const serials = presetSerial ? [presetSerial] : [];
  let mode = 'scan';
  const m = modal({
    title: 'Register new units', sub: 'Scan each serial number (the scanner presses Enter for you), paste a list, or generate a range.', wide: true,
    body: `<label class="f">Product</label>
      <div class="prodpick" id="npProd">${S.meta.products.map(p => `<button data-code="${p.code}"><span class="prod-ic" style="background:${prod(p.code).color};display:grid;place-items:center">${prod(p.code).icon}</span>${esc(p.name)}</button>`).join('')}</div>
      <div class="row" style="margin:18px 0 8px"><label class="f" style="margin:0">Serial numbers</label><span class="grow"></span>
        <div class="seg" id="npMode"><button data-m="scan" class="on">Scan / type</button><button data-m="paste">Paste list</button><button data-m="range">Range</button></div></div>
      <div id="npIn"></div>
      <div class="serial-chips" id="npChips"></div>
      <div class="fgrid" style="margin-top:16px">
        <div class="full"><label class="f">Remark (optional)</label><input class="inp" id="npRemark"></div>
      </div>`,
    foot: `<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" id="npSave">Create units</button>`,
  });
  const drawChips = () => {
    $('#npChips', m).innerHTML = serials.map((s, i) => `<span class="schip">${esc(s)}<button data-i="${i}" title="Remove">×</button></span>`).join('');
    $('#npSave', m).textContent = serials.length > 1 ? `Create ${serials.length} units` : 'Create unit';
  };
  const addSerial = s => { s = s.trim(); if (s && !serials.some(x => x.toLowerCase() === s.toLowerCase())) serials.push(s); };
  const drawProd = () => $('#npProd', m).querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.code === product));
  const drawIn = () => {
    $('#npMode', m).querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.m === mode));
    const box = $('#npIn', m);
    if (mode === 'scan') {
      box.innerHTML = `<div class="row"><input class="inp mono" id="npScan" placeholder="Scan serial number…" autocomplete="off"><button class="btn" id="npAdd">Add</button><button class="btn cam-only" id="npCam" title="Scan with the camera">${IC.cam}Camera</button></div>`;
      const i = $('#npScan', m);
      const go = () => { addSerial(i.value); i.value = ''; drawChips(); i.focus(); };
      i.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); go(); } };
      $('#npAdd', m).onclick = go; if (!isTouch()) i.focus();
      $('#npCam', m).onclick = () => cameraScan({ title: 'Scan serial numbers', continuous: true, onCode: t => { addSerial(t); drawChips(); } });
    } else if (mode === 'paste') {
      box.innerHTML = `<textarea class="inp mono" id="npPaste" rows="5" placeholder="One serial number per line (you can paste from Excel)"></textarea><button class="btn sm" id="npPasteAdd" style="margin-top:8px">Add these</button>`;
      $('#npPasteAdd', m).onclick = () => { $('#npPaste', m).value.split(/[\r\n,\t]+/).forEach(addSerial); $('#npPaste', m).value = ''; drawChips(); };
    } else {
      box.innerHTML = `<div class="fgrid" style="grid-template-columns:2fr 1fr 1fr 1fr">
        <div><label class="f">Prefix</label><input class="inp mono" id="rgP" placeholder="BT2412-"></div>
        <div><label class="f">Start no.</label><input class="inp" id="rgS" type="number" value="1"></div>
        <div><label class="f">Quantity</label><input class="inp" id="rgQ" type="number" value="10"></div>
        <div><label class="f">Digits</label><input class="inp" id="rgD" type="number" value="4"></div></div>
        <div class="row" style="margin-top:8px"><span class="small muted" id="rgPrev"></span><span class="grow"></span><button class="btn sm" id="rgAdd">Add range</button></div>`;
      const vals = () => ({ p: $('#rgP', m).value.trim(), s: +$('#rgS', m).value, q: Math.min(500, +$('#rgQ', m).value), d: +$('#rgD', m).value });
      const prev = () => { const v = vals(); const f = n => v.p + String(n).padStart(v.d, '0'); $('#rgPrev', m).textContent = v.q > 0 ? `${f(v.s)} … ${f(v.s + v.q - 1)}` : ''; };
      box.querySelectorAll('input').forEach(i => i.oninput = prev); prev();
      $('#rgAdd', m).onclick = () => { const v = vals(); for (let n = v.s; n < v.s + v.q; n++) addSerial(v.p + String(n).padStart(v.d, '0')); drawChips(); };
    }
  };
  $('#npProd', m).onclick = e => { const b = e.target.closest('button'); if (b) { product = b.dataset.code; drawProd(); } };
  $('#npMode', m).onclick = e => { const b = e.target.closest('button'); if (b) { mode = b.dataset.m; drawIn(); } };
  $('#npChips', m).onclick = e => { const b = e.target.closest('button'); if (b) { serials.splice(+b.dataset.i, 1); drawChips(); } };
  $('#npSave', m).onclick = async () => {
    const pending = $('#npScan', m); if (pending && pending.value.trim()) { addSerial(pending.value); pending.value = ''; }
    if (!serials.length) return toast('Add at least one serial number', 'err');
    const r = await api('/api/units', { method: 'POST', body: { product, serials, remark: $('#npRemark', m).value } });
    closeModal(); toast(`${serials.length} ${prodName(product)} unit${serials.length > 1 ? 's' : ''} created`);
    S.summary = null;
    if (location.hash !== '#/product/' + product) { S.keepDrawer = r.ids.length === 1; location.hash = '#/product/' + product; } else route();
    if (r.ids.length === 1) openUnit(r.ids[0]);
  };
  drawProd(); drawIn(); drawChips();
}

// ------------------------------------------------------------------ unit drawer
async function openUnit(id) {
  S.unitId = id; S.editing.clear(); S.drawerTab = 'steps';
  const d = await api('/api/units/' + id);
  S.unit = d; renderDrawer();
  $('#drawerWrap').classList.add('open');
}
function closeDrawer() {
  $('#drawerWrap').classList.remove('open'); S.unitId = null;
  S.summary = null; route();
  if (!isTouch()) setTimeout(() => $('#scanInput').focus(), 50);
}
function renderDrawer() {
  const { unit: u, steps, history } = S.unit;
  const pc = prod(u.product);
  const pct = u.total_count ? u.done_count / u.total_count : 0;
  const col = u.status === 'Failed' ? '#dc2626' : pct === 1 ? '#059669' : pc.color;
  const C = 2 * Math.PI * 24;
  const locked = u.state === 'scrapped' || u.state === 'shipped';
  const banner = {
    'Failed': ['red', IC.alert, `FAILED at: <b>${esc(u.fail_step || '')}</b>. Fix the problem and press “Retest” on that step.`],
    'On Hold': ['amber', IC.alert, 'This unit is ON HOLD. Press “Resume” to continue work.'],
    'Scrapped': ['gray', IC.x, 'This unit is SCRAPPED. Records are locked.'],
    'Shipped': ['teal', IC.box, `Shipped ${fmtT(u.shipped_at)}${u.ship_ref ? ' · Ref: ' + esc(u.ship_ref) : ''}. Records are locked.`],
    'Completed': ['green', IC.check, `All steps done and passed · completed ${fmtT(u.completed_at)}. Ready to ship.`],
  }[u.status];
  $('#drawer').innerHTML = `
    <div class="dr-head">
      <div class="dr-top">
        <div class="ring"><svg viewBox="0 0 58 58"><circle cx="29" cy="29" r="24" fill="none" stroke="#eef1f6" stroke-width="6"/><circle cx="29" cy="29" r="24" fill="none" stroke="${col}" stroke-width="6" stroke-linecap="round" stroke-dasharray="${C * pct} ${C}"/></svg><b>${Math.round(pct * 100)}%</b></div>
        <div class="grow"><div class="row"><span class="small" style="color:${pc.color};font-weight:700;text-transform:uppercase;letter-spacing:.08em">${esc(prodName(u.product))}</span>${pill(u.status)}</div>
          <h2>${esc(u.serial)}</h2></div>
        <button class="btn icon ghost" data-act="closeDrawer" title="Close (Esc)">${IC.x}</button>
      </div>
      <div class="dr-meta"><span>Steps <b>${u.done_count}/${u.total_count}</b></span><span>Created <b>${fmtT(u.created_at)}</b> by <b>${esc(u.created_by)}</b></span>
        ${u.remark ? `<span>Remark <b>${esc(u.remark)}</b></span>` : ''}</div>
      <div class="dr-actions">
        <button class="btn sm" data-act="editUnit">${IC.edit}Edit details</button>
        ${u.state === 'active' ? `<button class="btn sm" data-act="setState" data-state="hold">Put on hold</button>` : ''}
        ${u.state !== 'active' ? `<button class="btn sm" data-act="setState" data-state="active">${u.state === 'hold' ? 'Resume' : 'Reactivate'}</button>` : ''}
        ${u.status === 'Completed' ? `<button class="btn sm ok" data-act="setState" data-state="shipped">${IC.box}Mark shipped</button>` : ''}
        ${u.state !== 'scrapped' && u.state !== 'shipped' ? `<button class="btn sm ghost" style="color:var(--red)" data-act="setState" data-state="scrapped">Scrap</button>` : ''}
      </div>
      <div class="tabs"><button class="tab ${S.drawerTab === 'steps' ? 'on' : ''}" data-act="drTab" data-t="steps">Process checklist</button>
        <button class="tab ${S.drawerTab === 'hist' ? 'on' : ''}" data-act="drTab" data-t="hist">History (${history.length})</button></div>
    </div>
    <div class="dr-body">
      ${banner ? `<div class="banner ${banner[0]}">${banner[1]}<span>${banner[2]}</span></div>` : ''}
      ${S.drawerTab === 'steps'
        ? `<div class="steps">${steps.map((s, i) => stepCard(s, i, u, locked)).join('')}</div>`
        : `<div class="card"><div class="card-b hist">${history.map(h => `<div class="hist-i"><div class="t">${esc(h.ts)}<br><b style="color:var(--ink)">${esc(h.worker)}</b></div><div><b>${esc(h.action)}</b><div class="muted">${esc(h.detail)}</div></div></div>`).join('') || '<div class="empty">No history</div>'}</div></div>`}
    </div>`;
  bindStepForms();
  const nx = $('.step.next .step-form input[name=value]') || $('.step.next .step-form button');
  if (nx && S.drawerTab === 'steps') setTimeout(() => nx.focus(), 260);
}
function limitText(s) {
  const lo = num(s.min), hi = num(s.max), u = s.unit ? ' ' + esc(s.unit) : '';
  if (lo !== null && hi !== null) return `Limit ${fmtN(lo)} – ${fmtN(hi)}${u}`;
  if (lo !== null) return `Limit ≥ ${fmtN(lo)}${u}`;
  if (hi !== null) return `Limit ≤ ${fmtN(hi)}${u}`;
  return '';
}
function stepCard(s, i, u, locked) {
  const editing = S.editing.has(s.step_id);
  const isNext = u.next_step_id === s.step_id && !locked && !u.fail_step;
  const cls = ['step', !s.applies ? 'na' : '', s.done && s.result === 'FAIL' ? 'fail' : s.done ? 'done' : '', isNext ? 'next' : ''].join(' ');
  const lim = limitText(s);
  let out = `<div class="${cls}" data-step="${s.step_id}"><div class="num">${s.done ? (s.result === 'FAIL' ? '✕' : s.result === 'N/A' ? '–' : '✓') : i + 1}</div><div>
    <div class="step-name">${esc(s.name)}<span class="kind">${KIND[s.kind].label}</span>${!s.applies ? '<span class="kind">not required</span>' : ''}${isNext ? '<span class="kind" style="color:var(--blue);border-color:#bcd0ff">next</span>' : ''}</div>
    ${s.instructions ? `<div class="step-ins">${esc(s.instructions)}</div>` : ''}${lim ? `<div class="step-lim">${lim}</div>` : ''}`;
  if (s.done && !editing) {
    const shown = s.result === 'N/A' || (s.kind === 'check' && s.result === 'FAIL') ? '' : s.kind === 'check' ? '<span style="color:var(--green)">Done</span>' : s.kind === 'passfail' ? '' : `${esc(s.value)}${s.unit ? ' <span class="muted" style="font-weight:500">' + esc(s.unit) + '</span>' : ''}`;
    out += `<div class="step-done">${shown ? `<span class="val">${shown}</span>` : ''}${s.result ? `<span class="res ${s.result === 'N/A' ? 'NA' : s.result}">${s.result}</span>` : ''}
      ${s.attempts > 1 ? `<span class="att">Attempt ${s.attempts}</span>` : ''}
      <span class="by">by <b>${esc(s.done_by)}</b> · ${fmtT(s.done_at)}${s.remark ? ' · “' + esc(s.remark) + '”' : ''}</span><span class="sp"></span>
      ${locked ? '' : `<button class="btn sm ${s.result === 'FAIL' ? 'pri' : ''}" data-act="retest" data-id="${s.step_id}">${s.result === 'FAIL' ? 'Retest' : 'Redo'}</button>
      <button class="btn sm ghost" data-act="undoStep" data-id="${s.step_id}" title="Un-tick this step">${IC.undo}</button>`}</div>`;
  } else if (!locked && s.applies) {
    if (editing && s.done) {
      const cur = s.result === 'N/A' || (s.kind === 'check' && s.result === 'FAIL') ? '' : s.kind === 'check' ? 'Done' : s.kind === 'passfail' ? '' : `${esc(s.value)}${s.unit ? ' ' + esc(s.unit) : ''}`;
      out += `<div class="prev"><span class="prev-h">Current record</span>${cur ? `<b>${cur}</b>` : ''}${s.result ? `<span class="res ${s.result === 'N/A' ? 'NA' : s.result}">${s.result}</span>` : ''}
        <span class="by">by <b>${esc(s.done_by)}</b> · ${fmtT(s.done_at)}</span>
        ${s.remark ? `<div class="prev-rmk">Remark: “${esc(s.remark)}”</div>` : '<div class="prev-rmk faint">No remark</div>'}</div>`;
    }
    out += `<form class="step-form" data-id="${s.step_id}" data-kind="${s.kind}" autocomplete="off">`;
    if (s.kind === 'check') out += `<button class="btn ok" type="submit">${IC.check}Mark as done</button>`;
    if (s.kind === 'passfail') out += `<div class="pf"><button class="btn pass" type="submit" data-v="PASS">${IC.check}PASS</button><button class="btn fail" type="submit" data-v="FAIL">${IC.x}FAIL</button></div>`;
    if (s.kind === 'number') out += `<div class="numwrap"><input class="inp mono" name="value" type="number" step="any" inputmode="decimal" placeholder="Measured value" data-min="${s.min ?? ''}" data-max="${s.max ?? ''}" value="${editing && s.value ? esc(s.value) : ''}">${s.unit ? `<span class="u">${esc(s.unit)}</span>` : ''}<span class="hint"></span></div><button class="btn pri" type="submit">Save</button>`;
    if (s.kind === 'text') out += `<input class="inp mono" name="value" placeholder="Enter / scan value" value="${editing && s.value ? esc(s.value) : ''}"><button class="btn cam-only" type="button" data-act="camFill" title="Scan with the camera">${IC.cam}</button><button class="btn pri" type="submit">Save</button>`;
    if (s.kind !== 'passfail') out += `<button class="btn fail" type="button" data-act="failStep" data-id="${s.step_id}" title="Record this step as FAILED">${IC.x}Fail</button>`;
    out += `<button class="btn" type="button" data-act="skipStep" data-id="${s.step_id}" title="This unit does not need this step - save a remark instead">${IC.edit}Remark</button>`;
    if (editing) out += `<button class="btn ghost" type="button" data-act="cancelEdit" data-id="${s.step_id}">Cancel</button>`;
    out += `</form>`;
  }
  return out + '</div></div>';
}
function bindStepForms() {
  document.querySelectorAll('.step-form').forEach(f => {
    const v = f.querySelector('input[name=value][type=number]');
    if (v) v.oninput = () => {
      const h = f.querySelector('.hint'), x = parseFloat(v.value), lo = num(v.dataset.min), hi = num(v.dataset.max);
      if (isNaN(x) || (lo === null && hi === null)) { h.textContent = ''; h.className = 'hint'; return; }
      const ok = (lo === null || x >= lo) && (hi === null || x <= hi);
      h.textContent = ok ? 'PASS' : 'FAIL'; h.className = 'hint ' + (ok ? 'PASS' : 'FAIL');
    };
    f.onsubmit = async e => {
      e.preventDefault();
      if (!requireWorker()) return;
      const value = e.submitter?.dataset.v || f.querySelector('[name=value]')?.value || '';
      const remark = '';
      const sid = +f.dataset.id;
      const d = await api(`/api/units/${S.unitId}/steps/${sid}`, { method: 'POST', body: { value, remark, done: true } });
      S.editing.delete(sid); S.unit = d; renderDrawer();
      const st = d.steps.find(x => x.step_id === sid);
      toast(st.result === 'FAIL' ? `${st.name}: FAIL recorded` : `${st.name} saved`, st.result === 'FAIL' ? 'err' : 'ok');
      if (d.unit.status === 'Completed') toast(`🎉 ${d.unit.serial} completed all steps!`);
    };
  });
}
async function editUnit() {
  if (!requireWorker()) return;
  const u = S.unit.unit;
  const m = modal({
    title: 'Edit unit details', sub: 'Changes are recorded in the history.',
    body: `<div class="fgrid"><div class="full"><label class="f">Serial number</label><input class="inp mono" id="euSerial" value="${esc(u.serial)}"></div>
      <div class="full"><label class="f">Remark</label><input class="inp" id="euRemark" value="${esc(u.remark)}"></div></div>`,
    foot: `<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" id="euSave">Save changes</button>`,
  });
  $('#euSave', m).onclick = async () => {
    await api('/api/units/' + u.id, { method: 'PATCH', body: { serial: $('#euSerial', m).value, remark: $('#euRemark', m).value } });
    closeModal(); toast('Unit updated'); openUnit(u.id);
  };
}
async function setState(state) {
  if (!requireWorker()) return;
  const u = S.unit.unit;
  const body = { state };
  if (state === 'scrapped') {
    const r = await ask({ title: `Scrap ${u.serial}?`, message: 'The unit will be locked. You can reactivate it later if needed.', input: { label: 'Reason', placeholder: 'e.g. cell damaged' }, okText: 'Scrap unit', danger: true, required: true });
    if (!r) return; body.reason = r;
  } else if (state === 'hold') {
    const r = await ask({ title: `Put ${u.serial} on hold?`, input: { label: 'Reason', placeholder: 'e.g. waiting for parts' }, okText: 'Put on hold', required: true });
    if (!r) return; body.reason = r;
  } else if (state === 'shipped') {
    const r = await ask({ title: `Ship ${u.serial}`, message: 'Records will be locked after shipping.', input: { label: 'Delivery order / invoice / customer', placeholder: 'e.g. DO-24-0123' }, okText: 'Mark shipped' });
    if (r === null) return; body.ship_ref = r || '';
  }
  await api('/api/units/' + u.id, { method: 'PATCH', body });
  toast('Status updated'); openUnit(u.id);
}

// ------------------------------------------------------------------ camera scanner (phones / tablets)
// Live camera needs HTTPS (or this PC). Without it we fall back to "take a photo", which works everywhere.
// Codes are read by the browser itself when it can (Android Chrome), otherwise by the Seakuda program.
const CAM = { stream: null, timer: null, on: false };
const isTouch = () => matchMedia('(pointer:coarse)').matches || innerWidth < 900;
const liveCamOK = () => !!(window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia);

async function decodeBlob(blob, timeoutMs = 45000) {
  const fd = new FormData(); fd.append('image', blob, 'scan.jpg');
  const ctl = new AbortController(); const timer = setTimeout(() => ctl.abort(), timeoutMs);
  let r;
  try { r = await fetch('/api/decode', { method: 'POST', body: fd, signal: ctl.signal }); }
  catch (e) { throw new Error(e.name === 'AbortError' ? 'Sending the photo took too long. Check the phone\'s internet and try again.' : 'Cannot reach Seakuda. Check the phone\'s internet.'); }
  finally { clearTimeout(timer); }
  const d = await r.json().catch(() => ({}));
  if (r.status === 401 && d.login) { location.href = '/login'; throw new Error('login'); }
  if (!r.ok) throw new Error(d.error || `Reader error (${r.status})`);
  return d.text || null;
}
function scanReport(stage, detail = '') { // tells the laptop how a photo scan went (for fixing problems)
  try { fetch('/api/scan/report', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ stage, detail: String(detail) }) }).catch(() => { }); } catch (e) { }
}
const withTimeout = (p, ms, fallback) => Promise.race([p, new Promise(r => setTimeout(() => r(fallback), ms))]);
// A status card that stays on screen until the photo scan has finished
function scanStatus(text, kind = 'busy') {
  let el = $('#scanStatus');
  if (!text) { if (el) el.remove(); return; }
  if (!el) { el = document.createElement('div'); el.id = 'scanStatus'; document.body.appendChild(el); }
  el.className = 'scan-status ' + kind;
  el.innerHTML = (kind === 'busy' ? '<i class="spin"></i>' : '') + `<span>${esc(text)}</span>` + (kind === 'busy' ? '' : '<button onclick="scanStatus()">OK</button>');
}
function beep() {
  try { navigator.vibrate && navigator.vibrate(90); } catch (e) { }
  try {
    const a = beep.ctx || (beep.ctx = new (window.AudioContext || window.webkitAudioContext)());
    const o = a.createOscillator(), gn = a.createGain();
    o.frequency.value = 1750; gn.gain.value = 0.08; o.connect(gn); gn.connect(a.destination);
    o.start(); o.stop(a.currentTime + 0.09);
  } catch (e) { }
}
// ---- QR reading on the phone itself (jsQR): nothing has to be uploaded, so slow internet doesn't matter
// Reads a canvas: the whole picture first, then the middle at full detail (small labels).
function readQRLocal(canvas) {
  if (!window.jsQR) return null;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  const W = canvas.width, H = canvas.height;
  const tryArea = (x, y, w, h) => {
    const img = ctx.getImageData(x, y, w, h);
    const r = window.jsQR(img.data, w, h, { inversionAttempts: 'dontInvert' });
    return r && r.data ? r.data.trim() : null;
  };
  return tryArea(0, 0, W, H) || tryArea(Math.round(W * .2), Math.round(H * .2), Math.round(W * .6), Math.round(H * .6));
}
function drawToCanvas(src, w, h, maxSide) {
  const sc = Math.min(1, maxSide / Math.max(w, h));
  const c = document.createElement('canvas'); c.width = Math.round(w * sc); c.height = Math.round(h * sc);
  c.getContext('2d', { willReadFrequently: true }).drawImage(src, 0, 0, c.width, c.height);
  return c;
}
// Opens the phone's own camera app (proper autofocus); the QR code is read from the photo.
// Returns { text } if read on the phone, else { blob } small enough to send over a slow connection.
async function preparePhoto(file) {
  const bmp = await createImageBitmap(file);
  try {
    for (const side of [1600, 1000]) {
      const t = readQRLocal(drawToCanvas(bmp, bmp.width, bmp.height, side));
      if (t) return { text: t };
    }
    const c = drawToCanvas(bmp, bmp.width, bmp.height, 1200); // ~150 KB
    return { blob: await new Promise((res, rej) => c.toBlob(b => b ? res(b) : rej(new Error('toBlob failed')), 'image/jpeg', 0.8)) };
  } finally { if (bmp.close) bmp.close(); }
}
function photoScan(onCode) {
  const inp = document.createElement('input');
  inp.type = 'file'; inp.accept = 'image/*'; inp.setAttribute('capture', 'environment');
  inp.style.cssText = 'position:fixed;left:-999px;opacity:0';
  document.body.appendChild(inp); // iPhone needs it on the page
  inp.onchange = async () => {
    const f = inp.files[0]; inp.remove(); if (!f) return;
    scanReport('photo', `${f.type || '?'} ${Math.round(f.size / 1024)} KB`);
    scanStatus('Reading QR code…');
    let blob = f, text = null;
    try {
      const p = await withTimeout(preparePhoto(f), 12000, null);
      if (!p) scanReport('prepare', 'timed out, sending original');
      else if (p.text) { text = p.text; scanReport('found-on-phone', text); }
      else blob = p.blob;
    } catch (e) { scanReport('prepare', 'failed: ' + e.message + ', sending original'); }
    try {
      if (!text) { scanReport('upload', `${Math.round(blob.size / 1024)} KB, phone reader ${window.jsQR ? 'found nothing' : 'missing'}`); text = await decodeBlob(blob); }
      if (text) { scanStatus(); beep(); scanReport('found', text); onCode(text); }
      else { scanReport('nocode', `${Math.round(blob.size / 1024)} KB sent`); scanStatus('No QR code found in the photo. Take it again a little closer, with the QR code sharp and in the middle.', 'err'); }
    } catch (e) { scanReport('error', e.message); if (e.message !== 'login') scanStatus(e.message, 'err'); }
  };
  inp.click();
}
const scanMode = () => localStorage.getItem('seakuda.scanMode') || 'photo';
function stopCamera() {
  CAM.on = false; clearTimeout(CAM.timer);
  if (CAM.stream) CAM.stream.getTracks().forEach(t => t.stop());
  CAM.stream = null;
  const w = $('#camWrap'); if (w) w.remove();
}
// continuous = keep the camera open and report every new code (used to register many units in a row)
async function cameraScan({ title = 'Scan QR code', continuous = false, onCode }) {
  if (scanMode() === 'photo') return photoScan(onCode); // must stay before any await (phones need the tap)
  if (!liveCamOK()) {
    if (!S.camTipShown) { S.camTipShown = true; toast('Live camera needs the https:// address. Taking a photo instead.', 'info'); }
    return photoScan(onCode);
  }
  stopCamera();
  const w = document.createElement('div');
  w.id = 'camWrap'; w.className = 'cam-wrap';
  w.innerHTML = `<div class="cam-top"><b>${esc(title)}</b><span class="grow"></span><button class="cam-x" id="camClose" title="Close">✕</button></div>
    <div class="cam-view"><video id="camVid" playsinline muted autoplay></video><div class="cam-frame"><i></i></div></div>
    <div class="cam-bottom">
      <div class="cam-msg" id="camMsg">Starting camera…</div>
      ${continuous ? '<div class="cam-got" id="camGot"></div>' : ''}
      <div class="cam-btns"><button class="btn" id="camTorch" hidden>💡 Light</button><button class="btn" id="camPhoto">Take photo</button>
      ${continuous ? '<button class="btn pri" id="camDone">Done</button>' : ''}</div>
    </div>`;
  document.body.appendChild(w);
  const vid = $('#camVid', w), msg = $('#camMsg', w);
  $('#camClose', w).onclick = stopCamera;
  if (continuous) $('#camDone', w).onclick = stopCamera;
  $('#camPhoto', w).onclick = () => { stopCamera(); photoScan(onCode); };
  try {
    CAM.stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: { ideal: 'environment' }, width: { ideal: 1920 }, height: { ideal: 1080 } } });
  } catch (e) {
    stopCamera();
    toast(e.name === 'NotAllowedError' ? 'Camera permission was blocked. Allow the camera for this site in the browser settings.' : 'Cannot open the camera. Taking a photo instead.', 'err');
    if (e.name !== 'NotAllowedError') photoScan(onCode);
    return;
  }
  if (!document.body.contains(w)) { CAM.stream.getTracks().forEach(t => t.stop()); return; }
  vid.srcObject = CAM.stream; CAM.on = true;
  msg.textContent = 'Point the camera at the QR code';
  const track = CAM.stream.getVideoTracks()[0];
  try { // keep refocusing so small labels close to the lens stay sharp
    const cp = track.getCapabilities ? track.getCapabilities() : {};
    if ((cp.focusMode || []).includes('continuous')) await track.applyConstraints({ advanced: [{ focusMode: 'continuous' }] });
  } catch (e) { }
  if (track.getCapabilities && track.getCapabilities().torch) {
    let lit = false; const tb = $('#camTorch', w); tb.hidden = false;
    tb.onclick = () => { lit = !lit; track.applyConstraints({ advanced: [{ torch: lit }] }).catch(() => { }); tb.classList.toggle('pri', lit); };
  }
  let detector = null;
  try {
    if ('BarcodeDetector' in window) {
      // QR codes only: the labels also have a shorter 1D barcode that must be ignored
      const fm = await BarcodeDetector.getSupportedFormats();
      if (fm.includes('qr_code')) detector = new BarcodeDetector({ formats: ['qr_code'] });
    }
  } catch (e) { detector = null; }
  const canvas = document.createElement('canvas');
  const seen = new Set(); let last = '', lastAt = 0;
  const hit = text => {
    text = text.trim(); if (!text) return;
    if (text === last && Date.now() - lastAt < 2500) return;
    last = text; lastAt = Date.now();
    if (continuous && seen.has(text.toLowerCase())) { msg.textContent = `Already added: ${text}`; return; }
    beep();
    if (!continuous) { stopCamera(); onCode(text); return; }
    seen.add(text.toLowerCase()); onCode(text);
    msg.innerHTML = `<span class="cam-ok">✓ ${esc(text)}</span> — scan the next one`;
    $('#camGot', w).insertAdjacentHTML('afterbegin', `<span class="schip">${esc(text)}</span>`);
  };
  let n = 0, errs = 0;
  const serverRead = async () => {
    // Use the full camera picture, scaled to at most 1280 px on the long side
    const sc = Math.min(1, 1280 / Math.max(vid.videoWidth, vid.videoHeight));
    canvas.width = Math.round(vid.videoWidth * sc); canvas.height = Math.round(vid.videoHeight * sc);
    canvas.getContext('2d').drawImage(vid, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise(r => canvas.toBlob(r, 'image/jpeg', 0.75));
    return blob ? decodeBlob(blob, 15000) : null;
  };
  const loop = async () => {
    if (!CAM.on) return;
    if (vid.readyState >= 2 && vid.videoWidth) {
      n++;
      try {
        let text = null;
        if (detector) {
          try { const r = await detector.detect(vid); text = r.length ? r[0].rawValue : null; }
          catch (e) { detector = null; }
        }
        // read on the phone itself (no upload) when the jsQR reader is available
        if (!text && window.jsQR) text = readQRLocal(drawToCanvas(vid, vid.videoWidth, vid.videoHeight, 1280));
        // otherwise the Seakuda program reads it (slower: the picture has to be sent)
        if (!text && !window.jsQR && CAM.on && (!detector || n % 3 === 0)) text = await serverRead();
        errs = 0;
        if (text && CAM.on) hit(text);
      } catch (e) {
        if (++errs >= 3 && CAM.on) msg.textContent = 'Reader problem: ' + (e.message || 'no connection') + ' — still trying…';
      }
    }
    if (CAM.on) CAM.timer = setTimeout(loop, (detector || window.jsQR) ? 100 : 150);
  };
  // Start the loop straight away (it waits for the video itself). Waiting for a "video ready"
  // event could miss it on real phones, so scanning never started.
  vid.play().catch(() => { });
  loop();
}

// ------------------------------------------------------------------ scanner / global search
async function scan(serial) {
  serial = serial.trim(); if (!serial) return;
  const u = await api('/api/lookup?serial=' + encodeURIComponent(serial));
  $('#scanInput').value = '';
  if (u) {
    if (location.hash !== '#/product/' + u.product) { S.keepDrawer = true; location.hash = '#/product/' + u.product; }
    openUnit(u.id);
  } else {
    const ok = await ask({ title: 'Serial number not found', message: `“${esc(serial)}” is not registered yet. Register it as a new unit?`, okText: 'Register new unit' });
    if (ok) newUnits(null, serial);
  }
}
$('#scanInput').addEventListener('keydown', e => { if (e.key === 'Enter') scan(e.target.value); });

// ------------------------------------------------------------------ sequences
async function showSequences(code) {
  code = code || S.seqProduct || S.meta.products[0].code; S.seqProduct = code;
  const steps = await api('/api/steps?product=' + code);
  const pc = prod(code);
  view().innerHTML = `
    <div class="page-h"><div><h1>Process & Test Sequences</h1><p>The steps every unit must go through. Changes apply to units still in production; completed units keep their own record.</p></div></div>
    <div class="chips" style="margin-bottom:16px">${S.meta.products.map(p => `<a class="chip ${p.code === code ? 'on' : ''}" href="#/sequences/${p.code}" style="text-decoration:none"><i class="dot" style="width:9px;height:9px;border-radius:3px;background:${prod(p.code).color}"></i>${esc(p.name)}</a>`).join('')}</div>
    <div class="card">
      <div class="card-h" style="padding-bottom:14px;border-bottom:1px solid var(--line)"><div class="prod-ic" style="background:${pc.color};width:36px;height:36px;border-radius:10px">${pc.icon}</div>
        <h3>${esc(prodName(code))} sequence</h3><span class="muted small">${steps.filter(s => s.active).length} active steps</span><span class="grow"></span>
        <button class="btn pri" data-act="stepForm">${IC.plus}Add step / test</button></div>
      <div class="seq-list">${steps.map((s, i) => `<div class="seq ${s.active ? '' : 'off'}">
          <div class="num">${i + 1}</div>
          <div><div class="nm">${esc(s.name)} <span class="kind">${KIND[s.kind].label}</span>${s.active ? '' : ' <span class="kind">disabled</span>'}</div>
            <div class="meta">${limitText(s) ? `<span style="color:var(--violet);font-weight:600">${limitText(s)}</span>` : (s.kind === 'number' && s.unit ? `<span>Unit: ${esc(s.unit)}</span>` : '')}
              ${s.instructions ? `<span>${esc(s.instructions)}</span>` : ''}<span class="faint">added by ${esc(s.created_by)}</span></div></div>
          <div class="acts">
            <button class="btn sm icon ghost" data-act="moveStep" data-id="${s.id}" data-d="-1" ${i === 0 ? 'disabled' : ''} title="Move up">${IC.up}</button>
            <button class="btn sm icon ghost" data-act="moveStep" data-id="${s.id}" data-d="1" ${i === steps.length - 1 ? 'disabled' : ''} title="Move down">${IC.down}</button>
            <button class="btn sm" data-act="stepForm" data-id="${s.id}">${IC.edit}Edit</button>
            <button class="btn sm ghost" data-act="toggleStep" data-id="${s.id}" data-on="${s.active ? 0 : 1}">${s.active ? 'Disable' : 'Enable'}</button>
          </div></div>`).join('') || '<div class="empty">No steps yet - add the first one.</div>'}</div>
    </div>`;
  S.seqSteps = steps;
}
function stepForm(id) {
  if (!requireWorker()) return;
  const s = (S.seqSteps || []).find(x => x.id === +id) || { name: '', kind: 'check', unit: '', min: null, max: null, instructions: '' };
  let kind = s.kind;
  const m = modal({
    title: id ? 'Edit step' : `Add step to ${prodName(S.seqProduct)}`, wide: true,
    sub: id ? 'Existing records are kept. New limits apply to the next test.' : 'New steps go to the end; use the arrows to move them.',
    body: `<label class="f">Step / test name</label><input class="inp" id="sfName" value="${esc(s.name)}" placeholder="e.g. Discharge capacity test">
      <label class="f" style="margin-top:14px">Type of record</label>
      <div class="kinds" id="sfKind">${Object.entries(KIND).map(([k, v]) => `<button data-k="${k}"><b>${v.label}</b><span>${v.desc}</span></button>`).join('')}</div>
      <div id="sfNum" class="fgrid" style="grid-template-columns:1fr 1fr 1fr;margin-top:14px">
        <div><label class="f">Unit</label><input class="inp" id="sfUnit" value="${esc(s.unit)}" placeholder="V, A, Ah, ms…"></div>
        <div><label class="f">Min limit (optional)</label><input class="inp" id="sfMin" type="number" step="any" value="${s.min ?? ''}"></div>
        <div><label class="f">Max limit (optional)</label><input class="inp" id="sfMax" type="number" step="any" value="${s.max ?? ''}"></div>
        <div class="full small muted">With limits, the result is judged PASS/FAIL automatically. Leave empty to just record the value.</div></div>
      <label class="f" style="margin-top:14px">Instructions for the worker (optional)</label><textarea class="inp" id="sfIns" rows="2">${esc(s.instructions)}</textarea>`,
    foot: `<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" id="sfSave">${id ? 'Save changes' : 'Add step'}</button>`,
  });
  const draw = () => { $('#sfKind', m).querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.k === kind)); $('#sfNum', m).style.display = kind === 'number' ? '' : 'none'; };
  $('#sfKind', m).onclick = e => { const b = e.target.closest('button'); if (b) { kind = b.dataset.k; draw(); } };
  draw(); $('#sfName', m).focus();
  $('#sfSave', m).onclick = async () => {
    const body = { product: S.seqProduct, name: $('#sfName', m).value, kind, unit: $('#sfUnit', m).value, min: $('#sfMin', m).value, max: $('#sfMax', m).value, instructions: $('#sfIns', m).value };
    if (id) await api('/api/steps/' + id, { method: 'PATCH', body }); else await api('/api/steps', { method: 'POST', body });
    closeModal(); toast(id ? 'Step updated' : 'Step added'); S.summary = null; showSequences(S.seqProduct);
  };
}
async function moveStep(id, d) {
  if (!requireWorker()) return;
  const ids = S.seqSteps.map(s => s.id), i = ids.indexOf(+id), j = i + d;
  [ids[i], ids[j]] = [ids[j], ids[i]];
  await api('/api/steps/reorder', { method: 'POST', body: { product: S.seqProduct, ids } });
  S.summary = null; showSequences(S.seqProduct);
}

// ------------------------------------------------------------------ log
async function showLog() {
  const q = S.logQ;
  view().innerHTML = `
    <div class="page-h"><div><h1>Activity Log</h1><p>Every action is recorded with worker name and time. This also goes into the Excel file.</p></div></div>
    <div class="card"><div class="toolbar">
      <select class="inp" id="lgP" style="width:160px"><option value="">All products</option>${S.meta.products.map(p => `<option value="${p.code}">${esc(p.name)}</option>`).join('')}</select>
      <input class="inp" id="lgD" type="date" style="width:170px" value="${q.date}">
      <div class="search">${IC.search}<input class="inp" id="lgQ" placeholder="Serial, action, detail…" value="${esc(q.q)}"></div>
      <span class="grow"></span><button class="btn sm ghost" id="lgClear">Clear filters</button></div>
      <div class="tbl-wrap" id="logTable"></div></div>`;
  $('#lgP').value = q.product;
  const load = async () => {
    const rowsL = await api('/api/log?' + new URLSearchParams(q));
    $('#logTable').innerHTML = rowsL.length ? `<table class="t"><thead><tr><th>Time</th><th>Worker</th><th>Product</th><th>Serial</th><th>Action</th><th>Detail</th></tr></thead><tbody>
      ${rowsL.map(l => `<tr ${l.serial ? `data-act="openSerial" data-serial="${esc(l.serial)}"` : ''}><td class="small" style="white-space:nowrap">${esc(l.ts)}</td><td><div class="row">${avatar(l.worker).replace('class="avatar"', 'class="avatar" style="width:26px;height:26px;font-size:10px;background:hsl(' + hue(l.worker) + ' 55% 48%)"')}${esc(l.worker)}</div></td>
        <td>${esc(prodName(l.product))}</td><td class="ser">${esc(l.serial)}</td><td><b>${esc(l.action)}</b></td><td class="muted">${esc(l.detail)}</td></tr>`).join('')}</tbody></table>` : '<div class="empty">No matching activity</div>';
  };
  $('#lgP').onchange = e => { q.product = e.target.value; load(); };
  $('#lgD').onchange = e => { q.date = e.target.value; load(); };
  let tm; $('#lgQ').oninput = e => { clearTimeout(tm); tm = setTimeout(() => { q.q = e.target.value; load(); }, 250); };
  $('#lgClear').onclick = () => { S.logQ = { product: '', q: '', date: '' }; showLog(); };
  load();
}

// ------------------------------------------------------------------ settings
async function showSettings() {
  await loadMeta();
  const st = S.meta.excel;
  view().innerHTML = `
    <div class="page-h"><div><h1>Workers & Excel</h1><p>Manage who can record work, and the Excel record file.</p></div></div>
    <div class="dash-cols" style="grid-template-columns:1fr 1fr">
      <div class="card"><div class="card-h"><h3>Workers</h3></div><div class="card-b">
        <div class="row" style="margin-bottom:14px"><input class="inp" id="swName" placeholder="New worker name"><button class="btn pri" data-act="addWorker">${IC.plus}Add</button></div>
        ${S.meta.workers.map(w => `<div class="row" style="padding:9px 0;border-bottom:1px solid var(--line2);${w.active ? '' : 'opacity:.5'}">${avatar(w.name)}<b class="grow">${esc(w.name)}</b>
          <button class="btn sm ghost" data-act="toggleWorker" data-id="${w.id}" data-on="${w.active ? 0 : 1}">${w.active ? 'Deactivate' : 'Activate'}</button></div>`).join('') || '<div class="muted">No workers yet.</div>'}
      </div></div>
      <div class="card"><div class="card-h"><h3>Excel record file</h3></div><div class="card-b">
        <div class="banner ${st.ok ? 'green' : st.ok === false ? 'amber' : 'gray'}">${st.ok ? IC.check : IC.alert}<span>${esc(st.message)}${st.last_export ? ' · last update ' + esc(st.last_export) : ''}</span></div>
        <label class="f">File location</label><div class="mono small" style="background:var(--bg);padding:10px 12px;border-radius:10px;word-break:break-all">${esc(S.meta.excel_path)}</div>
        <p class="small muted">The Excel file is rewritten automatically a moment after every change. It contains a Summary sheet, one sheet per product (one row per unit, one column per step), a Test Details sheet for pivot tables, the process sequences and the full activity log.<br><br><b>Tip:</b> If someone has the file open in Excel it cannot be updated - the app keeps retrying and catches up as soon as it is closed. To view it while working, use “Download copy”.</p>
        <div class="row"><button class="btn pri" data-act="exportNow">${IC.xl}Update Excel now</button><a class="btn" href="/download/excel">Download copy</a></div>
      </div></div>
      <div class="card"><div class="card-h"><h3>Company password</h3></div><div class="card-b">
        <p class="small muted" style="margin-top:0">Everyone needs this password once on each phone / PC. Changing it logs out every other device, so they must enter the new one.</p>
        <div class="fgrid">
          <div class="full"><label class="f">Current password</label><input class="inp" type="password" id="pwCur" autocomplete="current-password"></div>
          <div><label class="f">New password</label><input class="inp" type="password" id="pwNew" autocomplete="new-password"></div>
          <div><label class="f">New password again</label><input class="inp" type="password" id="pwNew2" autocomplete="new-password"></div>
        </div>
        <div class="row" style="margin-top:14px"><button class="btn pri" data-act="changePw">Change password</button><span class="grow"></span><button class="btn" data-act="logout">Log out this device</button></div>
      </div></div>
    </div>`;
  $('#swName').onkeydown = e => { if (e.key === 'Enter') $('[data-act=addWorker]').click(); };
}

// ------------------------------------------------------------------ click actions
const ACT = {
  camScan: () => cameraScan({ onCode: t => scan(t) }),
  camFill: el => { const inp = el.parentElement.querySelector('input[name=value]'); cameraScan({ onCode: t => { inp.value = t; inp.focus(); } }); },
  pickWorker, closeDrawer, editUnit, moreMenu,
  setScanMode: el => { localStorage.setItem('seakuda.scanMode', el.dataset.m); toast(el.dataset.m === 'photo' ? 'Scan opens the phone camera: take a photo' : 'Scan uses the live camera'); moreMenu(); },
  refresh: el => { el.classList.add('spin'); location.reload(); },
  setWorker: el => { S.worker = el.dataset.name; localStorage.setItem('seakuda.worker', S.worker); renderWorker(); closeModal(); toast(`Hello, ${S.worker}!`); },
  addWorkerQuick: async () => {
    const n = $('#newWorker').value.trim(); if (!n) return;
    await api('/api/workers', { method: 'POST', body: { name: n, worker: n } });
    await loadMeta(); S.worker = n; localStorage.setItem('seakuda.worker', n); renderWorker(); closeModal(); toast(`Welcome, ${n}!`);
  },
  addWorker: async () => { const n = $('#swName').value.trim(); if (!n) return; await api('/api/workers', { method: 'POST', body: { name: n, worker: S.worker || n } }); toast('Worker added'); showSettings(); },
  toggleWorker: async el => { await api('/api/workers/' + el.dataset.id, { method: 'PATCH', body: { active: el.dataset.on === '1' } }); showSettings(); },
  changePw: async () => {
    const cur = $('#pwCur').value, a = $('#pwNew').value, b = $('#pwNew2').value;
    if (a.length < 6) return toast('New password must be at least 6 characters', 'err');
    if (a !== b) return toast('The two new passwords are different', 'err');
    await api('/api/password', { method: 'POST', body: { current: cur, new: a } });
    toast('Password changed. Other devices must log in again.'); showSettings();
  },
  logout: async () => {
    if (!await ask({ title: 'Log out this device?', message: 'You will need the company password to open Seakuda again here.', okText: 'Log out' })) return;
    await api('/api/logout', { method: 'POST' }); location.href = '/login';
  },
  exportNow: async () => { const st = await api('/api/export', { method: 'POST' }); renderExcel(st); toast(st.ok ? 'Excel updated' : st.message, st.ok ? 'ok' : 'err'); showSettings(); },
  newUnits: el => newUnits(el.dataset.p),
  openUnit: el => openUnit(+el.dataset.id),
  openSerial: el => scan(el.dataset.serial),
  goStatus: el => goList(el.dataset.p, { status: el.dataset.s, step: '' }),
  goStep: el => goList(el.dataset.p, { step: el.dataset.step, status: '' }),
  clearStep: () => { S.list.step = ''; route(); },
  filterStatus: el => { S.list.status = el.dataset.s; route(); },
  drTab: el => { S.drawerTab = el.dataset.t; renderDrawer(); },
  setState: el => setState(el.dataset.state),
  failStep: async el => {
    if (!requireWorker()) return;
    const s = S.unit.steps.find(x => x.step_id === +el.dataset.id);
    const v = el.closest('form').querySelector('[name=value]');
    const value = v ? v.value.trim() : '';
    const r = await ask({ title: `Fail “${esc(s.name)}”`, message: 'The unit will show as Failed until this step is retested.', input: { label: 'What failed?', placeholder: 'e.g. loose connector, wrong label' }, okText: 'Record FAIL', danger: true, required: true });
    if (!r) return;
    S.editing.delete(s.step_id);
    S.unit = await api(`/api/units/${S.unitId}/steps/${s.step_id}`, { method: 'POST', body: { fail: true, value, remark: r } });
    renderDrawer(); toast(`${s.name}: FAIL recorded`, 'err');
  },
  skipStep: async el => {
    if (!requireWorker()) return;
    const s = S.unit.steps.find(x => x.step_id === +el.dataset.id);
    const r = await ask({ title: `Remark for “${esc(s.name)}”`, message: 'Use this when this unit does not need this step. It will show as N/A and count as finished.', input: { label: 'Remark', placeholder: 'e.g. not required for this unit', value: s.remark || '' }, okText: 'Save remark', required: true });
    if (!r) return;
    S.editing.delete(s.step_id);
    S.unit = await api(`/api/units/${S.unitId}/steps/${s.step_id}`, { method: 'POST', body: { skip: true, remark: r } });
    renderDrawer(); toast(`${s.name}: N/A saved`);
    if (S.unit.unit.status === 'Completed') toast(`🎉 ${S.unit.unit.serial} completed all steps!`);
  },
  retest: el => { S.editing.add(+el.dataset.id); renderDrawer(); const f = $(`.step-form[data-id="${el.dataset.id}"] input`); f && f.focus(); },
  cancelEdit: el => { S.editing.delete(+el.dataset.id); renderDrawer(); },
  undoStep: async el => {
    if (!requireWorker()) return;
    const s = S.unit.steps.find(x => x.step_id === +el.dataset.id);
    const r = await ask({ title: `Un-tick “${s.name}”?`, message: 'The record is removed (it stays in the history log).', input: { label: 'Reason', placeholder: 'e.g. ticked by mistake' }, okText: 'Un-tick', danger: true, required: true });
    if (!r) return;
    S.unit = await api(`/api/units/${S.unitId}/steps/${s.step_id}`, { method: 'POST', body: { done: false, remark: r } });
    renderDrawer(); toast('Step un-ticked');
  },
  stepForm: el => stepForm(el.dataset.id),
  moveStep: el => moveStep(el.dataset.id, +el.dataset.d),
  toggleStep: async el => {
    if (!requireWorker()) return;
    await api('/api/steps/' + el.dataset.id, { method: 'PATCH', body: { active: el.dataset.on === '1' } });
    S.summary = null; showSequences(S.seqProduct);
  },
};
document.addEventListener('click', e => {
  const el = e.target.closest('[data-act]');
  if (el && ACT[el.dataset.act]) { e.preventDefault(); ACT[el.dataset.act](el, e); }
});
document.addEventListener('keydown', e => {
  if (e.key === 'F2') { e.preventDefault(); $('#scanInput').focus(); }
  if (e.key === 'Escape') { if ($('#camWrap')) stopCamera(); else if ($('#modalWrap').classList.contains('open')) closeModal(); else if (S.unitId) closeDrawer(); }
});

// ------------------------------------------------------------------ start
(async function start() {
  document.body.classList.toggle('touch', isTouch());
  if (isTouch()) $('#scanInput').placeholder = 'Scan or type serial no.';
  tick(); setInterval(tick, 15000);
  await loadMeta();
  await route();
  if (!S.worker) pickWorker(); else if (!isTouch()) $('#scanInput').focus();
  // keep summary & Excel status fresh
  setInterval(async () => {
    try {
      const m = await api('/api/meta'); renderExcel(m.excel); S.meta.workers = m.workers;
      if ((location.hash || '#/dashboard').startsWith('#/dashboard') && !S.unitId && !$('#modalWrap').classList.contains('open')) showDashboard();
    } catch (e) { /* toast already shown */ }
  }, 20000);
})();
