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
const avatar = n => `<span class="avatar" style="background:hsl(${hue(n)} 60% 33%)">${esc(initials(n))}</span>`;
const fmtT = t => { if (!t) return ''; const [d, tm] = t.split(' '); return d === today() ? `Today ${tm.slice(0, 5)}` : `${d} ${tm.slice(0, 5)}`; };
const today = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
const num = v => (v === null || v === undefined || v === '') ? null : Number(v);
const fmtN = v => v === null ? '' : (Math.round(v * 1000) / 1000).toString();

// ------------------------------------------------------------------ language (English · 中文 · Bahasa Melayu)
// The pages are written in English; what is shown is translated on the way to the screen (static/i18n.js holds the
// words). Names, serial numbers and anything workers type are left as they are.
const LANGS = [['en', 'English'], ['zh', '中文'], ['ms', 'Bahasa Melayu']];
const LANG = { cur: localStorage.getItem('seakuda.lang') || 'en', exact: new Map(), pats: [], memo: new Map(), out: new Set() };
(function langPrep() {
  const d = (window.I18N || {})[LANG.cur];
  if (!d) { LANG.cur = 'en'; return; }
  for (const [k, v] of Object.entries(d)) {
    if (!v) continue;
    if (!/\{\d+\}/.test(k)) { LANG.exact.set(k, v); continue; }
    const names = [], parts = k.split(/(\{\d+\})/);
    // a value stuck to the end of a word ("unit{2}") is only an English plural "s"
    const re = new RegExp('^' + parts.map((p, i) => /^\{\d+\}$/.test(p) ? (names.push(+p.slice(1, -1)), /[A-Za-z]$/.test(parts[i - 1] || '') ? '(s?)' : '([\\s\\S]*?)') : p.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('') + '$');
    LANG.pats.push({ re, names, v, lit: k.replace(/\{\d+\}/g, '').replace(/[^A-Za-z]/g, '').length });
  }
  LANG.pats.sort((a, b) => b.lit - a.lit);
  document.documentElement.lang = LANG.cur === 'zh' ? 'zh-CN' : LANG.cur;
})();
const LOCALE = { zh: 'zh-CN', ms: 'ms-MY' }[LANG.cur] || [];
function trCore(t, deep = 0) {
  let v = LANG.exact.get(t);
  if (v !== undefined) return v;
  // separators around the words (" · ", ". " …): translate the words, keep the rest
  const sp = t.match(/^([·•|,.:(\s←]*)(.*?)([·•|,:)…?!.\s]*)$/);
  if (sp && sp[2] && sp[2] !== t) { const w = LANG.exact.get(sp[2]) ?? LANG.exact.get(sp[2] + sp[3].trim()); if (w !== undefined) return sp[1] + w + (LANG.exact.has(sp[2]) ? sp[3] : ''); }
  const lc = t.match(/^(.+?)(:\s*[\d.,%]+)$/); // "In Progress: 3"
  if (lc && LANG.exact.has(lc[1])) return LANG.exact.get(lc[1]) + lc[2];
  for (const p of LANG.pats) {
    const m = t.match(p.re);
    if (!m) continue;
    // a short pattern ("Batch {1}") only takes values that look like values (numbers, codes, a name), not English words
    if (p.lit < 8 && m.slice(1).some(x => x !== 's' && /(^|\s)[a-z]/.test(x.trim()))) continue;
    return p.v.replace(/\{(\d+)\}/g, (_, n) => {
      const i = p.names.indexOf(+n); if (i < 0) return '';
      const x = m[i + 1];
      if (x === 's') return '';
      if (deep < 1 && /[A-Za-z]{2}/.test(x)) { const y = trCore(x.trim(), deep + 1); if (y !== undefined) return x.match(/^\s*/)[0] + y + x.match(/\s*$/)[0]; }
      return x;
    });
  }
  return undefined;
}
function tr(s) {
  if (LANG.cur === 'en' || !s || !/[A-Za-z]/.test(s)) return s;
  const t = s.replace(/\s+/g, ' ').trim();
  if (LANG.out.has(t)) return s; // already translated - never translate twice
  let v = LANG.memo.get(t);
  if (v === undefined) { v = trCore(t); v = v === undefined ? null : v; if (LANG.memo.size > 5000) LANG.memo.clear(); LANG.memo.set(t, v); }
  if (v === null) return s;
  LANG.out.add(v.replace(/\s+/g, ' ').trim());
  return s.match(/^\s*/)[0] + v + s.match(/\s*$/)[0];
}
const TR_ATTR = ['placeholder', 'title', 'aria-label', 'alt'];
const TR_SKIP = 'script,style,textarea,input,select option[data-notr],[data-notr],.mono,.ser,.sn,.lang-pick';
function trTree(root) {
  if (LANG.cur === 'en' || !root) return;
  if (root.nodeType === 3) { const p = root.parentElement; if (p && !p.closest(TR_SKIP)) { const v = tr(root.nodeValue); if (v !== root.nodeValue) root.nodeValue = v; } return; }
  if (root.nodeType !== 1 || root.closest(TR_SKIP)) return;
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, { acceptNode: n => n.parentElement && !n.parentElement.closest(TR_SKIP) ? 1 : 2 });
  const list = []; while (w.nextNode()) list.push(w.currentNode);
  for (const n of list) { const v = tr(n.nodeValue); if (v !== n.nodeValue) n.nodeValue = v; }
  for (const el of [root, ...root.querySelectorAll('[placeholder],[title],[aria-label],[alt]')]) {
    if (el.closest('[data-notr],.lang-pick')) continue;
    for (const a of TR_ATTR) { const x = el.getAttribute(a); if (x) { const v = tr(x); if (v !== x) el.setAttribute(a, v); } }
  }
}
if (LANG.cur !== 'en') {
  new MutationObserver(ms => {
    for (const m of ms) {
      if (m.type === 'attributes') { const x = m.target.getAttribute(m.attributeName); const v = x && tr(x); if (v && v !== x) m.target.setAttribute(m.attributeName, v); }
      else if (m.type === 'characterData') trTree(m.target);
      else m.addedNodes.forEach(trTree);
    }
  }).observe(document.documentElement, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: TR_ATTR });
  document.addEventListener('DOMContentLoaded', () => trTree(document.body));
  if (document.body) trTree(document.body);
}
// the language button at the top (PC) shows the language in use
{ const ll = document.getElementById('langLbl'); if (ll) ll.textContent = { en: 'English', zh: '中文', ms: 'Melayu' }[LANG.cur] || 'English'; }
function pickLang() {
  modal({
    title: 'Language', sub: 'Language / 语言 / Bahasa',
    body: `<div class="lang-pick">${LANGS.map(([c, n]) => `<button class="lp ${LANG.cur === c ? 'on' : ''}" data-l="${c}"><b>${n}</b>${LANG.cur === c ? '<span>✓</span>' : ''}</button>`).join('')}</div>`,
    foot: '<button class="btn" onclick="closeModal()">Close</button>',
    onOpen: m => m.querySelectorAll('[data-l]').forEach(b => b.onclick = () => {
      if (b.dataset.l === LANG.cur) return closeModal();
      localStorage.setItem('seakuda.lang', b.dataset.l); location.reload();
    }),
  });
}

const STATUSES = ['New', 'In Progress', 'Failed', 'On Hold', 'Completed', 'Shipped', 'Scrapped'];
const ST_COLOR = { 'New': '#94a3b8', 'In Progress': '#2563eb', 'Failed': '#dc2626', 'On Hold': '#d97706', 'Completed': '#059669', 'Shipped': '#0d9488', 'Scrapped': '#cbd5e1' };
const PROD = {
  BATTERY: { color: '#10b981', icon: '<svg class="ic" viewBox="0 0 24 24"><path d="M15.2 9V5a1.4 1.4 0 0 0-1.4-1.4H6.6" stroke-width="2.6"/><path d="M15.2 3.6V2.2" stroke-width="2"/><path d="M8.6 9.6 16.6 7.8v13.4a1.3 1.3 0 0 1-1.3 1.3H9.9a1.3 1.3 0 0 1-1.3-1.3z" fill="#fff" stroke-width="1.3"/><rect x="10.3" y="11.6" width="2.8" height="7.4" rx="1.4" fill="#0f5132" stroke="none"/><rect x="11.05" y="13" width="1.3" height="4.6" rx=".5" fill="#4ade80" stroke="none"/></svg>' },
  UPS: { color: '#6366f1', icon: '<svg class="ic" viewBox="0 0 24 24"><path d="M4.6 6.2h14.8l2.2 2.4H2.4z" fill="#c7d2fe" stroke-width="1.1"/><rect x="2.4" y="8.6" width="19.2" height="9.4" rx="1.4" fill="#fff" stroke-width="1.3"/><path d="M7.4 9.8 4.9 13.6h2.3l-.9 3 3.1-4.3H7.1l1.2-2.5z" fill="#84cc16" stroke="none"/><rect x="11.20" y="10.6" width=".75" height="2.3" rx=".35" fill="#3730a3" stroke="none"/><rect x="12.75" y="10.6" width=".75" height="2.3" rx=".35" fill="#3730a3" stroke="none"/><rect x="14.30" y="10.6" width=".75" height="2.3" rx=".35" fill="#3730a3" stroke="none"/><rect x="15.85" y="10.6" width=".75" height="2.3" rx=".35" fill="#3730a3" stroke="none"/><rect x="17.40" y="10.6" width=".75" height="2.3" rx=".35" fill="#3730a3" stroke="none"/><rect x="18.95" y="10.6" width=".75" height="2.3" rx=".35" fill="#3730a3" stroke="none"/><rect x="11.20" y="14.1" width=".75" height="2.3" rx=".35" fill="#3730a3" stroke="none"/><rect x="12.75" y="14.1" width=".75" height="2.3" rx=".35" fill="#3730a3" stroke="none"/><rect x="14.30" y="14.1" width=".75" height="2.3" rx=".35" fill="#3730a3" stroke="none"/><rect x="15.85" y="14.1" width=".75" height="2.3" rx=".35" fill="#3730a3" stroke="none"/><rect x="17.40" y="14.1" width=".75" height="2.3" rx=".35" fill="#3730a3" stroke="none"/><rect x="18.95" y="14.1" width=".75" height="2.3" rx=".35" fill="#3730a3" stroke="none"/><path d="M4.6 18v1.4M19.4 18v1.4" stroke-width="1.6"/></svg>' },
  LCD: { color: '#0ea5e9', icon: '<svg class="ic" viewBox="0 0 24 24"><rect x="5" y="1.6" width="14" height="20.8" rx="2.2" fill="#fff" stroke-width="1.3"/><rect x="6.7" y="3.2" width="10.6" height="17.6" rx="1.3" fill="#1f2937" stroke="none"/><rect x="10.7" y="4.3" width="2.6" height=".9" rx=".45" fill="#a3e635" stroke="none"/><rect x="8.1" y="6.3" width="7.8" height="8.6" rx=".6" fill="#7dd3fc" stroke="none"/><circle cx="12" cy="17.9" r="1.4" stroke="#e5e7eb" stroke-width="1"/><path d="M12 16.9v.9" stroke="#e5e7eb" stroke-width="1"/></svg>' },
  BUB: { color: '#d946ef', icon: '<svg class="ic" viewBox="0 0 24 24"><rect x="3" y="8" width="15" height="10" rx="1.8"/><path d="M20.5 11.3v3.4"/><path d="M8.4 10.4 6.6 13.3h3.2l-1.8 2.8" stroke-width="1.7"/><path d="M12.5 13h3" stroke-width="1.7"/></svg>' },
  CHARGER2: { color: '#e11d48', icon: '<svg class="ic" viewBox="0 0 24 24"><path d="M6.3 4.3V2.7h2.6v1.6" fill="#fff" stroke-width="1.2"/><rect x="4.6" y="4.3" width="6" height="11.5" rx="1.2" fill="#fff" stroke-width="1.3"/><path d="M8.1 6.1 6.199999999999999 9.9h1.7l-.6 2.9 2.2-3.9H7.8l.9-2.8z" fill="#84cc16" stroke="none"/><path d="M15.1 4.3V2.7h2.6v1.6" fill="#fff" stroke-width="1.2"/><rect x="13.4" y="4.3" width="6" height="11.5" rx="1.2" fill="#fff" stroke-width="1.3"/><path d="M16.9 6.1 15.0 9.9h1.7l-.6 2.9 2.2-3.9H16.6l.9-2.8z" fill="#84cc16" stroke="none"/><path d="M2.2 13.6h19.6v6.2a1.7 1.7 0 0 1-1.7 1.7H3.9a1.7 1.7 0 0 1-1.7-1.7z" fill="#fff" stroke-width="1.3"/><rect x="5.6" y="16.7" width="4" height="1.7" rx=".85" fill="#22c55e" stroke="none"/><rect x="14.4" y="16.7" width="4" height="1.7" rx=".85" fill="#22c55e" stroke="none"/></svg>' },
  CRADLE: { color: '#f59e0b', icon: '<svg class="ic" viewBox="0 0 24 24"><path d="M4 15h16l-2 5H6zM8 15V6a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v9M11 8h2"/></svg>' },
};
// products added by workers (codes P1, P2, ...): each gets its own colour and a box as icon
const NEW_COLORS = ['#0891b2', '#65a30d', '#7c3aed', '#ea580c', '#0f766e', '#be185d', '#a16207', '#475569'];
const prod = code => PROD[code] || { color: NEW_COLORS[(Math.max(1, +String(code).slice(1) || 1) - 1) % NEW_COLORS.length], icon: IC.box };
const coreProd = code => ['BATTERY', 'UPS', 'LCD', 'CRADLE', 'BUB'].includes(code);
const prodName = code => (S.meta?.products.find(p => p.code === code) || {}).name || code;
// production batches: lists show one batch at a time (the current one unless another is picked)
const curBatchId = () => S.meta?.current_batch;
const viewBatchId = () => S.batch || curBatchId();
const viewBatch = () => (S.meta?.batches || []).find(b => b.id === viewBatchId()) || {};
const bq = () => 'batch=' + (viewBatchId() || '');
const isCurView = () => !S.batch || S.batch === curBatchId();
const fmtD = d => d ? new Date(d + 'T00:00').toLocaleDateString(LOCALE, { day: 'numeric', month: 'short', year: 'numeric' }) : '';
const batchPill = b => b.current ? '<span class="pill bt-cur">Current</span>' : b.status === 'Closed' ? '<span class="pill bt-closed">Closed</span>' : '<span class="pill bt-open">Open</span>';
const KIND = {
  check: { label: 'Checkbox', desc: 'Tick when done' },
  number: { label: 'Measurement', desc: 'Number with limits' },
  passfail: { label: 'Pass / Fail', desc: 'Operator judges' },
  text: { label: 'Text', desc: 'e.g. S/N, version' },
};
const IC = {
  ruler: '<svg class="ic" viewBox="0 0 24 24"><path d="M3 17 17 3l4 4L7 21z"/><path d="m7.5 12.5 2 2M10.5 9.5l1.5 1.5M13.5 6.5l2 2"/></svg>',
  store: '<svg class="ic" viewBox="0 0 24 24"><path d="M3 21V8l9-5 9 5v13"/><path d="M7 21v-8h10v8"/><path d="M7 17h10"/></svg>',
  layers: '<svg class="ic" viewBox="0 0 24 24"><path d="m12 2 10 5-10 5L2 7z"/><path d="m2 17 10 5 10-5"/><path d="m2 12 10 5 10-5"/></svg>',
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
  globe: '<svg class="ic" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.5 5.6 12 3z"/></svg>',
  logout: '<svg class="ic" viewBox="0 0 24 24"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/></svg>',
  x: '<svg class="ic" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>',
  xl: '<svg class="ic" viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13l4 5M12 13l-4 5"/></svg>',
  undo: '<svg class="ic" viewBox="0 0 24 24"><path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-15-6.7L3 13"/></svg>',
  check: '<svg class="ic" viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></svg>',
  box: '<svg class="ic" viewBox="0 0 24 24"><path d="M21 8 12 3 3 8v8l9 5 9-5zM3 8l9 5 9-5M12 13v8"/></svg>',
  alert: '<svg class="ic" viewBox="0 0 24 24"><path d="M12 9v4M12 17h.01"/><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/></svg>',
  cam: '<svg class="ic" viewBox="0 0 24 24"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>',
  ship: '<svg class="ic" viewBox="0 0 24 24"><path d="M1 3h15v13H1zM16 8h4l3 3v5h-7z"/><circle cx="5.5" cy="18.5" r="2.5"/><circle cx="18.5" cy="18.5" r="2.5"/></svg>',
  wo: '<svg class="ic" viewBox="0 0 24 24"><rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2H9zM9 11h6M9 15h6"/></svg>',
  clip: '<svg class="ic" viewBox="0 0 24 24"><path d="m21.4 11.1-8.5 8.5a5.5 5.5 0 0 1-7.8-7.8l8.5-8.5a3.7 3.7 0 0 1 5.2 5.2l-8.5 8.5a1.8 1.8 0 0 1-2.6-2.6l7.8-7.8"/></svg>',
  file: '<svg class="ic" viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/></svg>',
  img: '<svg class="ic" viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-5-5L5 21"/></svg>',
  chart: '<svg class="ic" viewBox="0 0 24 24"><path d="M3 3v18h18"/><path d="M7 15h4M7 10h9M7 5h6"/></svg>',
  trend: '<svg class="ic" viewBox="0 0 24 24"><path d="m22 7-8.5 8.5-5-5L2 17"/><path d="M16 7h6v6"/></svg>',
};

// a Save button that works once at a time: a second press while saving is ignored
function once(fn) {
  let busy = false;
  return async function (...a) {
    if (busy) return;
    busy = true; this && this.classList && this.classList.add('busy');
    try { return await fn.apply(this, a); } finally { busy = false; this && this.classList && this.classList.remove('busy'); }
  };
}
// ------------------------------------------------------------------ working without connection
// The last data of every page is kept on the phone; when the connection drops, pages open from it.
// Ticking / failing steps, burn in, discharge and stock moves are saved on the phone and sent, in order and with the
// time they were really done, when the connection is back. Each change has its own id: sent twice = saved once.
const OFF = { db: null, offline: false, n: 0, bad: 0, busy: false, warned: false };
const QABLE = [/^\/api\/units\/\d+\/steps\/\d+$/, /^\/api\/burnin$/, /^\/api\/sets\/\d+\/discharge$/, /^\/api\/parts\/\d+\/stock$/];
function idb() {
  if (!OFF.db) OFF.db = new Promise((res, rej) => {
    const r = indexedDB.open('seakuda', 1);
    r.onupgradeneeded = () => { r.result.createObjectStore('cache'); r.result.createObjectStore('queue', { keyPath: 'rid' }); };
    r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error);
  });
  return OFF.db;
}
async function idbDo(store, mode, fn) {
  const d = await idb();
  return new Promise((res, rej) => { const t = d.transaction(store, mode), r = fn(t.objectStore(store)); t.oncomplete = () => res(r && r.result); t.onerror = () => rej(t.error); });
}
const cacheSet = (k, v) => idbDo('cache', 'readwrite', st => st.put(v, k)).catch(() => { });
const cacheGet = k => idbDo('cache', 'readonly', st => st.get(k)).catch(() => undefined);
const qAll = () => idbDo('queue', 'readonly', st => st.getAll()).then(a => (a || []).sort((x, y) => x.seq - y.seq)).catch(() => []);
const qPut = it => idbDo('queue', 'readwrite', st => st.put(it));
const qDel = rid => idbDo('queue', 'readwrite', st => st.delete(rid));
const pad2 = n => String(n).padStart(2, '0');
const localNow = (d = new Date()) => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
const newRid = () => (crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36) + Math.random().toString(36).slice(2));
function fetchT(path, o, ms) { // a request that gives up after ms (a weak signal must not hang the page)
  const ctl = new AbortController(), t = setTimeout(() => ctl.abort(), ms);
  return fetch(path, { ...o, signal: ctl.signal }).finally(() => clearTimeout(t));
}
// the batch this device works in: chosen here, kept here, other devices are not affected
const myBatch = () => +localStorage.getItem('seakuda.batch') || null;
const batchHead = () => myBatch() ? { 'X-Batch': String(myBatch()) } : {};
function keepBatch() { // after new batch data: keep this device's batch while it is open; if it was closed, take the one the server gives
  const m = S.meta, had = myBatch(), old = (m.batches || []).find(b => b.id === had);
  if (old && old.status === 'Open') { m.current_batch = had; m.batches.forEach(b => { b.current = b.id === had; }); return false; }
  if (!m.current_batch) return false;
  localStorage.setItem('seakuda.batch', m.current_batch);
  if (old) toast(`${old.name} was closed. You are now in ${(m.batches.find(b => b.id === m.current_batch) || {}).name}.`);
  return !!old;
}
async function useBatch(id) { // work in this batch from now on, on this device only
  localStorage.setItem('seakuda.batch', id); S.batch = null; S.summary = null; await loadMeta(); toast(`You are now in ${viewBatch().name}`);
}
window.addEventListener('storage', async e => { if (e.key === 'seakuda.batch' && e.newValue && +e.newValue !== curBatchId()) { S.batch = null; S.summary = null; await loadMeta(); if (!$('#modalWrap').classList.contains('open')) route(); } }); // changed in another tab
async function api(path, opts = {}) {
  const method = opts.method || 'GET';
  const o = { method, headers: { 'Content-Type': 'application/json', ...batchHead() } };
  if (opts.body) o.body = JSON.stringify({ worker: S.worker, ...opts.body });
  const qable = method === 'POST' && QABLE.some(r => r.test(path.split('?')[0]));
  const rid = qable ? newRid() : '';
  if (rid) o.headers['X-Req-Id'] = rid;
  let res;
  try { res = await fetchT(path, o, method === 'GET' ? 15000 : 20000); }
  catch (e) {
    if (method === 'GET') { const c = await cacheGet(path); if (c !== undefined) { setOffline(true); return c; } }
    if (qable) return queueChange(path, o, rid, opts.body || {});
    setOffline(true);
    if (!opts.quiet && !(method === 'GET' && OFF.warned)) toast(navigator.onLine === false ? 'No connection - this needs the network. Try again when the phone is back online.' : 'Cannot reach the Seakuda program. Is its window still running?', 'err');
    if (method === 'GET') OFF.warned = true;
    throw e;
  }
  setOffline(false);
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && data.login) { location.href = '/login'; throw new Error('login'); }
  if (!res.ok) { if (!opts.quiet) toast(data.error || 'Something went wrong', 'err'); const e = new Error(data.error); e.data = data; throw e; }
  if (method !== 'GET') S.dirty = true;
  else if (path.startsWith('/api/')) cacheSet(path, data);
  return data;
}
async function queueChange(path, o, rid, body) {
  const it = { rid, seq: Date.now(), path, method: o.method, body: o.body, batch: o.headers['X-Batch'], at: localNow(), worker: S.worker, what: offlineWhat(path, body) };
  await qPut(it);
  setOffline(true); countQueue();
  toast('No connection - saved on this phone. It is sent by itself when the connection is back.', 'ok');
  return offlineAnswer(path, body);
}
function offlineWhat(path, b) { // a short description for the "waiting to send" list
  const m = path.match(/^\/api\/units\/(\d+)\/steps\/(\d+)$/);
  if (m) {
    const u = S.unit && S.unit.unit.id === +m[1] ? S.unit : null, st = u && u.steps.find(x => x.step_id === +m[2]);
    const act = b.done === false ? 'Un-tick' : b.fail ? 'FAIL' : b.skip ? 'N/A' : 'Done';
    return `${u ? u.unit.serial : 'Unit ' + m[1]} · ${st ? st.name : 'step'} · ${act}${b.value ? ' ' + b.value : ''}`;
  }
  if (path === '/api/burnin') return `Burn in · ${b.serial || ''}`;
  if (/discharge$/.test(path)) return `Discharge ${b.soc ?? ''}% · ${(S.set && S.set.set_no) || ''}`;
  if (/stock$/.test(path)) return `Stock ${b.kind} ${b.qty} · ${(S.part && S.part.part && S.part.part.name) || ''}`;
  return path;
}
async function offlineAnswer(path, b) { // what the page shows until the change is really saved
  const m = path.match(/^\/api\/units\/(\d+)\/steps\/(\d+)$/);
  if (m) {
    const uid = +m[1], sid = +m[2];
    let d = S.unit && S.unit.unit.id === uid ? S.unit : await cacheGet('/api/units/' + uid);
    if (!d) return { unit: { id: uid, serial: '', status: '' }, steps: [], history: [], offline: true };
    d = JSON.parse(JSON.stringify(d));
    const st = d.steps.find(x => x.step_id === sid);
    if (st) {
      if (b.done === false) Object.assign(st, { done: 0, result: null, value: '', remark: '', done_by: null, done_at: null });
      else {
        const v = String(b.value || ''), lo = num(st.min), hi = num(st.max), x = parseFloat(v);
        const res = b.fail ? 'FAIL' : b.skip ? 'N/A' : st.kind === 'passfail' ? (v || 'PASS') : st.kind === 'number' && v !== '' && (lo !== null || hi !== null) ? ((lo === null || x >= lo) && (hi === null || x <= hi) ? 'PASS' : 'FAIL') : null;
        Object.assign(st, { done: 1, value: v, remark: b.remark || '', result: res, done_by: S.worker, done_at: localNow(), attempts: (st.attempts || 0) + 1 });
      }
      st.pending = true;
    }
    d.unit.done_count = d.steps.filter(x => x.applies && x.done && x.result !== 'FAIL').length;
    if (st && st.result === 'FAIL') d.unit.status = 'Failed';
    d.offline = true;
    cacheSet('/api/units/' + uid, d);
    return d;
  }
  if (/stock$/.test(path) && S.part && S.part.part) {
    const d = JSON.parse(JSON.stringify(S.part)), q = +b.qty || 0;
    d.part.qty = b.kind === 'in' ? d.part.qty + q : b.kind === 'out' ? d.part.qty - q : q;
    d.offline = true; return d;
  }
  return { offline: true };
}
function setOffline(v) {
  if (OFF.offline === v) return;
  OFF.offline = v; if (!v) OFF.warned = false;
  drawOffBar();
  if (!v) flushQueue();
}
async function countQueue() {
  const all = await qAll();
  OFF.n = all.filter(x => !x.failed).length; OFF.bad = all.length - OFF.n;
  drawOffBar();
}
function drawOffBar() {
  let el = $('#offBar');
  const show = OFF.offline || OFF.n || OFF.bad;
  if (!show) { if (el) el.remove(); document.body.classList.remove('has-off'); return; }
  if (!el) { el = document.createElement('button'); el.id = 'offBar'; el.className = 'off-bar'; el.onclick = showQueue; document.body.appendChild(el); }
  document.body.classList.add('has-off');
  el.classList.toggle('on', !OFF.offline); el.classList.toggle('bad', !!OFF.bad);
  el.innerHTML = `<i></i><span>${OFF.offline ? 'No connection' : OFF.busy ? 'Sending saved changes…' : 'Back online'}</span>${OFF.n ? `<b>${OFF.n} waiting to send</b>` : ''}${OFF.bad ? `<b class="x">${OFF.bad} not saved</b>` : ''}`;
}
async function flushQueue() {
  if (OFF.busy) return;
  const all = (await qAll()).filter(x => !x.failed);
  if (!all.length) return countQueue();
  OFF.busy = true; drawOffBar();
  let sent = 0;
  try {
    for (const it of all) {
      let r;
      try { r = await fetchT(it.path, { method: it.method, headers: { 'Content-Type': 'application/json', 'X-Req-Id': it.rid, 'X-Offline-At': it.at, ...(it.batch ? { 'X-Batch': it.batch } : {}) }, body: it.body }, 20000); }
      catch (e) { OFF.offline = true; break; }
      OFF.offline = false;
      if (r.status === 401) break;
      if (r.ok) { await qDel(it.rid); sent++; continue; }
      const d = await r.json().catch(() => ({}));
      it.failed = d.error || ('Error ' + r.status); await qPut(it); // refused (e.g. someone else changed it): kept for the worker to see
    }
  } finally {
    OFF.busy = false; await countQueue();
    if (sent) {
      toast(`${sent} saved change${sent > 1 ? 's' : ''} sent`, 'ok');
      if (OFF.bad) toast(`${OFF.bad} change${OFF.bad > 1 ? 's' : ''} could not be saved - tap the bar at the top to see`, 'err');
      if (S.unitId) openUnit(S.unitId, true).catch(() => { }); else refreshPage().catch(() => { });
    }
  }
}
async function showQueue() {
  const all = await qAll();
  modal({
    title: OFF.offline ? 'No connection' : 'Saved changes', sub: OFF.offline ? 'Changes made now are kept on this phone and sent by themselves when the connection is back.' : '',
    body: all.length ? `<div class="oq">${all.map(it => `<div class="oq-i ${it.failed ? 'bad' : ''}"><span class="grow"><b>${esc(it.what)}</b><small>${esc(it.worker || '')} · ${esc(it.at)}${it.failed ? `<em>${esc(it.failed)}</em>` : ''}</small></span>${it.failed ? `<button class="btn sm" data-rid="${esc(it.rid)}">Remove</button>` : '<span class="oq-w">Waiting</span>'}</div>`).join('')}</div>`
      : '<div class="empty small">Nothing is waiting to be sent.</div>',
    foot: `${all.some(x => !x.failed) && !OFF.offline ? '<button class="btn pri" id="oqSend">Send now</button>' : ''}<button class="btn" onclick="closeModal()">Close</button>`,
    onOpen: m => {
      m.querySelectorAll('[data-rid]').forEach(b => b.onclick = async () => { await qDel(b.dataset.rid); await countQueue(); closeModal(); showQueue(); });
      const sn = $('#oqSend', m); if (sn) sn.onclick = async () => { closeModal(); await flushQueue(); };
    },
  });
}
window.addEventListener('online', () => flushQueue());
setInterval(() => { if (OFF.offline || OFF.n) fetchT('/api/meta', {}, 8000).then(r => { if (r.ok || r.status === 401) setOffline(false); }).catch(() => setOffline(true)); }, 15000);
countQueue();
if ('serviceWorker' in navigator && window.isSecureContext) navigator.serviceWorker.register('/sw.js').catch(() => { });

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
// The phone keyboard. Android (Chrome) shrinks the page for it (interactive-widget in index.html). An iPhone
// does not: it slides the keyboard over the page, hiding pop-ups that sit at the bottom. So the part of the screen
// still visible is measured, pop-ups are fitted into it (html.kb-open + --vvh / --vvt / --kb in style.css), and
// the box being typed in is scrolled to the middle of what is visible.
(function keyboardFit() {
  const vv = window.visualViewport, root = document.documentElement;
  const typing = el => el && el.matches && el.matches('textarea, select, [contenteditable="true"], input:not([type=checkbox]):not([type=radio]):not([type=range]):not([type=file]):not([type=button]):not([type=submit]):not([type=color])');
  const show = el => { if (document.activeElement !== el) return;
    const box = el.closest('.modal-b, .be .be-box, .drawer') || null;
    if (box || !vv) return el.scrollIntoView({ block: 'center', behavior: 'smooth' });
    const r = el.getBoundingClientRect(); if (r.top < vv.offsetTop + 70 || r.bottom > vv.offsetTop + vv.height - 16) el.scrollIntoView({ block: 'center', behavior: 'smooth' }); };
  if (vv) {
    const fit = () => {
      if (vv.scale > 1.05) return; // zoomed in with two fingers: leave it
      const kb = Math.max(0, root.clientHeight - vv.height - vv.offsetTop);
      root.style.setProperty('--vvh', vv.height + 'px'); root.style.setProperty('--vvt', vv.offsetTop + 'px'); root.style.setProperty('--kb', kb + 'px');
      const open = kb > 120 || (typing(document.activeElement) && vv.height < root.clientHeight - 120);
      if (open !== root.classList.contains('kb-open')) { root.classList.toggle('kb-open', open); if (open && typing(document.activeElement)) setTimeout(() => show(document.activeElement), 60); }
    };
    vv.addEventListener('resize', fit); vv.addEventListener('scroll', fit); fit();
  }
  document.addEventListener('focusin', e => { if (typing(e.target)) { setTimeout(() => show(e.target), 320); setTimeout(() => show(e.target), 700); } }); // after the keyboard has slid up
  document.addEventListener('focusout', () => setTimeout(() => { if (!typing(document.activeElement) && root.classList.contains('kb-open') && (!vv || root.clientHeight - vv.height < 120)) root.classList.remove('kb-open'); }, 200));
})();
function closeModal() { $('#modalWrap').classList.remove('open'); $('#modalWrap').innerHTML = ''; }
$('#modalWrap').addEventListener('mousedown', e => { if (e.target.id === 'modalWrap') closeModal(); });

function ask({ title, message = '', input = null, okText = 'Confirm', cancelText = 'Cancel', danger = false, required = false }) {
  return new Promise(resolve => {
    const m = modal({
      title, sub: message,
      body: input !== null ? `<label class="f">${esc(input.label || '')}</label><input class="inp" id="askIn" value="${esc(input.value || '')}" placeholder="${esc(input.placeholder || '')}">` : '',
      foot: `<button class="btn" id="askNo">${cancelText}</button><button class="btn ${danger ? 'bad' : 'pri'}" id="askOk">${okText}</button>`,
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
  const a = (href, icon, label, extra = '') => `<a class="nav-a ${r === href || r.startsWith(href + '/') && (href === 'shipping' || href === 'batches' || href === 'sequences' || href === 'line') || href === 'line' && r.split('/')[0] === 'trace' ? 'on' : ''}" href="#/${href}">${icon}<span>${label}</span>${extra}</a>`;
  $('#nav').innerHTML =
    a('dashboard', IC.dash, 'Summary') +
    `<div class="nav-h">Products</div>` +
    (S.meta?.products || []).map(p => a('product/' + p.code, `<i class="dot" style="background:${prod(p.code).color}"></i>`, esc(p.name), `<em class="cnt">${cnt(p.code)}</em>`)).join('') +
    `<button class="nav-a nav-new" data-act="newProd" title="New product">${IC.plus}<span>New product</span></button>` +
    `<div class="nav-h">Final stage</div>` + a('shipping', IC.ship, 'Sets') + a('batches', IC.layers, 'Batches') + a('workorders', IC.wo, 'Work orders') + a('analysis', IC.chart, 'Failure analysis') +
    `<div class="nav-h">Store</div>` + a('inventory', IC.store, 'Inventory', S.meta?.parts_low ? `<em class="cnt low" title="Parts low on stock">${S.meta.parts_low} low</em>` : '') +
    `<div class="nav-h">Production line</div>` + a('line', IC.chart, 'Line records') +
    `<div class="nav-h">Setup</div>` +
    a('sequences', IC.seq, 'Process & Tests') + a('log', IC.log, 'Activity Log') + a('settings', IC.set, 'Workers & Excel');
  renderTabbar(r.split('/')[0]);
}
// Phone bottom tab bar: Summary · Products · Sets · [Scan] · Inventory · Batches · More (3 each side: camera in the middle)
function renderTabbar(page) {
  const first = (S.meta?.products || [])[0];
  const prodHref = '#/product/' + (S.lastProduct || (first ? first.code : 'BATTERY'));
  const t = (on, href, icon, label) => `<a class="tb ${on ? 'on' : ''}" href="${href}">${icon}<span>${label}</span></a>`;
  $('#tabbar').innerHTML =
    t(page === 'dashboard', '#/dashboard', IC.home, 'Summary') +
    t(page === 'product', prodHref, IC.box, 'Products') +
    t(page === 'shipping', '#/shipping', IC.ship, 'Sets') +
    `<button class="tb-scan" data-act="camScan" aria-label="Scan QR code"><span class="fab">${IC.cam}</span></button>` +
    `<a class="tb ${page === 'inventory' ? 'on' : ''}" href="#/inventory">${IC.store}<span>Inventory</span>${S.meta?.parts_low ? `<em class="tb-badge" title="Parts low on stock">${S.meta.parts_low}</em>` : ''}</a>` +
    t(page === 'batches', '#/batches', IC.layers, 'Batches') +
    `<button class="tb ${['sequences', 'settings', 'log', 'analysis', 'trace', 'line', 'workorders'].includes(page) ? 'on' : ''}" data-act="moreMenu">${IC.more}<span>More</span></button>`;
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
      <div class="mm-h">Production line <small>· read only</small></div>
      ${row('', IC.chart, 'Line overview', 'Today and the last 14 days at every station', '#/line')}
      ${row('', IC.clip, 'Line work orders', 'Every serial number and its station results', '#/line/wo')}
      ${row('', IC.search, 'Trace', 'Production line records of a serial number', '#/trace')}
      ${row('', IC.xl, 'FT export', 'Functional test results as CSV files', '#/line/ft')}
      <div class="mm-h">Production records</div>
      ${row('newProd', IC.plus, 'New product', 'Add another product to the records')}
      ${row('', IC.wo, 'Work orders', 'Which units belong to which work order number', '#/workorders')}
      ${row('', IC.chart, 'Failure analysis', 'Which process steps fail most', '#/analysis')}
      ${row('', IC.log, 'Activity log', 'Everything done, by whom and when', '#/log')}
      ${row('', IC.seq, 'Process & Tests', 'Add and order process steps', '#/sequences')}
      ${row('', IC.set, 'Workers & Excel', 'Workers, Excel file', '#/settings')}
      ${row('', IC.xl, 'Download Excel', st.ok ? 'Up to date · ' + esc((st.last_export || '').slice(11, 16)) : esc(st.message || ''), '/download/excel')}
      <div class="mm-h">This device</div>
      ${row('pickLang', IC.globe, 'Language', (LANGS.find(l => l[0] === LANG.cur) || LANGS[0])[1] + ' · English / 中文 / Melayu')}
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
  $('#clock').innerHTML = `<b>${d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</b>${d.toLocaleDateString(LOCALE, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })}`;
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
  S.meta = await api('/api/meta'); keepBatch();
  renderExcel(S.meta.excel);
  if (S.worker && !S.meta.workers.some(w => w.name === S.worker && w.active)) { S.worker = ''; localStorage.removeItem('seakuda.worker'); }
  renderWorker();
}

// ------------------------------------------------------------------ router
async function route() {
  const [page, arg] = (location.hash.slice(2) || 'dashboard').split('/');
  const seq = S.navSeq = (S.navSeq || 0) + 1;
  S.pageAt = Date.now(); S.dirty = false; // the page is drawn from fresh data
  if (!S.summary && page !== 'dashboard' && page !== 'product') S.summary = await api('/api/summary?' + bq());
  if (seq !== S.navSeq) return; // the user went to another page while this one was loading
  renderNav();
  if (page === 'product') return showProduct(arg);
  if (page === 'unit') { // back from the photos of a unit: its page opens again
    const d = await api('/api/units/' + (+arg)); history.replaceState(history.state, '', '#/product/' + d.unit.product); renderNav();
    await showProduct(d.unit.product); return showUnit(d);
  }
  if (page === 'sequences') return showSequences(arg);
  if (page === 'log') return showLog();
  if (page === 'shipping') return arg ? showSet(+arg) : showShipping();
  if (page === 'settings') return showSettings();
  if (page === 'analysis') return showAnalysis();
  if (page === 'trace') return showTrace(arg ? decodeURIComponent(arg) : '');
  if (page === 'line') { const [, , sub, ...rest] = location.hash.split('/'); return sub === 'wo' ? (rest.length ? showLineWo(decodeURIComponent(rest.join('/'))) : showLineWos()) : sub === 'ft' ? showLineFt() : showLineOverview(); }
  if (page === 'inventory') return showInventory();
  if (page === 'workorders') return showUnitWos();
  if (page === 'batches') return arg ? showBatchReport(+arg) : showBatches();
  return showDashboard();
}
window.addEventListener('hashchange', () => { if (!S.keepDrawer) { $('#drawerWrap').classList.remove('open'); S.unitId = null; } S.keepDrawer = false; S.logN = 0; S.list = { status: '', q: '', sort: 'updated', ...(S.pendingList || {}) }; S.pendingList = null; route(); });
function goList(code, extra) {
  if (location.hash === '#/product/' + code) { Object.assign(S.list, extra); route(); }
  else { S.pendingList = extra; location.hash = '#/product/' + code; }
}

// ------------------------------------------------------------------ trace (production line records, read only)
// Looks a serial number up in the station programs' own database (sorting, polarity, welding, assembly,
// functional test, HiPot): what is inside it, what it is inside, and every station's result.
function showTrace(q = '') {
  view().innerHTML = `
    ${lineTabs('trace')}
    <div class="page-h"><div><h1>Trace</h1><p class="ph-hide">Look up a serial number or work order in the production line records: what is inside it, what it is fitted in, and every station's result. Read only.</p></div></div>
    <div class="card tr-search"><div class="search">${IC.search}<input class="inp mono" id="trQ" aria-label="Serial number or work order" placeholder="Serial number or work order" value="${esc(q)}" autocomplete="off" enterkeyhint="search"></div>
      <button class="btn" id="trScan" aria-label="Scan">${IC.cam}<span>Scan</span></button><button class="btn pri" id="trGo">Search</button></div>
    <div id="trOut"></div>`;
  const go = v => { v = (v ?? $('#trQ').value).trim(); if (!v) return $('#trQ').focus(); const h = '#/trace/' + encodeURIComponent(v); if (location.hash !== h) location.hash = h; else traceLoad(v); };
  $('#trGo').onclick = () => go();
  $('#trQ').onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); go(); } };
  $('#trScan').onclick = () => cameraScan({ title: 'Scan the QR code', onCode: c => { $('#trQ').value = c; go(c); } });
  if (q) traceLoad(q); else if (!isTouch()) $('#trQ').focus();
}
async function traceLoad(q) {
  const out = $('#trOut'), my = S.trSeq = (S.trSeq || 0) + 1;
  out.innerHTML = '<div class="card"><div class="empty">Looking it up…</div></div>';
  let d;
  try { d = await api('/api/line/trace?q=' + encodeURIComponent(q)); }
  catch (e) { if (my === S.trSeq) out.innerHTML = `<div class="card tr-off">${IC.alert}<div><b>The production line records cannot be read right now</b><p>${esc(e.message)}</p></div></div>`; return; }
  if (my !== S.trSeq || !$('#trOut')) return;
  S.trRoutes = d.routes || {};
  const link = (sn, txt) => `<a class="tr-link mono" href="#/trace/${encodeURIComponent(sn)}">${esc(txt || sn)}</a>`;
  if (d.item) {
    const it = d.item;
    const where = d.inside.length
      ? `<div class="tr-where">Fitted in ${d.inside.map(p => `${esc(p.name || p.type)} ${link(p.serial)}`).join(' → ')}</div>` : '';
    const was = d.removed_from.length ? `<div class="tr-where faint">Taken out of ${d.removed_from.map(p => `${link(p.serial)} (${esc(p.removed)})`).join(', ')}</div>` : '';
    out.innerHTML = `<div class="card tr-card">${where}${was}${traceItem(it, 0)}</div>`;
  } else if (d.work_order) {
    const w = d.work_order;
    out.innerHTML = `<div class="card"><div class="tr-wo"><span class="tr-type">Work order</span><b class="mono">${esc(w.id)}</b>${w.status ? `<span class="pill">${esc(w.status)}</span>` : ''}
        <div class="faint small">${esc([w.name, w.model].filter(Boolean).join(' · '))}${w.created ? ' · ' + esc(w.created) : ''} · ${d.items.length} items</div>
        <a class="btn sm" style="margin-top:8px" href="#/line/wo/${encodeURIComponent(w.id)}">See every station's result</a></div>
      <div id="trF"></div>${d.items.length ? `<div class="tr-list">${d.items.map(x => `<a class="tr-row" data-n="${esc(x.name || x.type)}" href="#/trace/${encodeURIComponent(x.serial)}"><span class="tr-type">${esc(x.type)}</span><b class="mono">${esc(x.serial)}</b><span class="faint small">${esc(x.name)}</span></a>`).join('')}</div>` : '<div class="empty">Nothing registered under this work order yet</div>'}</div>`;
  } else {
    out.innerHTML = `<div class="card">${d.matches.length ? `<div class="tr-sub">No exact match. Serial numbers containing “${esc(q)}”:</div><div id="trF"></div><div class="tr-list">${d.matches.map(x => `<a class="tr-row" data-n="${esc(x.name || x.type)}" href="#/trace/${encodeURIComponent(x.serial)}"><span class="tr-type">${esc(x.type)}</span><b class="mono">${esc(x.serial)}</b><span class="faint small">${esc(x.name)}</span></a>`).join('')}</div>`
      : `<div class="empty">“${esc(q)}” is not in the production line records</div>`}</div>`;
  }
  out.querySelectorAll('.tr-run[data-d]').forEach(b => b.onclick = () => traceDetail(b));
  traceFilters(out, d);
}
// Filters on Trace: for one serial, its test history by result and by test (every try, not just the latest);
// for a work order or a list of matches, by product.
function traceFilters(out, d) {
  const box = $('#trF', out); if (!box) return;
  const F = { p: '', t: '', n: '' };
  if (d.item) {
    const runsBox = out.querySelector('.tr-card > .tr-runs'); if (!runsBox) return;
    const rows = [...runsBox.querySelectorAll(':scope > .tr-runw')], oldB = runsBox.querySelector(':scope > .tr-oldb');
    if (rows.length < 3) return;
    const draw = () => {
      const byT = rows.filter(r => !F.t || r.dataset.t === F.t), byP = rows.filter(r => !F.p || r.dataset.p === F.p);
      const cnt = (l, k) => l.filter(r => r.dataset.p === k).length;
      box.innerHTML = `<div class="ln-fbar tr-fbar">${lineChipRow('p', [['', 'All results', byT.length], ['pass', 'PASS', cnt(byT, 'pass')], ['fail', 'FAIL', cnt(byT, 'fail')], ['done', 'Done', cnt(byT, 'done')]].filter(x => x[2] || !x[0] || x[0] === F.p), F.p)}
        ${lineChipRow('t', [['', 'All tests', byP.length], ...lineCountBy(byP, r => r.dataset.t).map(([k, n]) => [k, k.replace(/^Functional test · Final_First$/, 'Final 1 test').replace(/^Functional test · Final_Second$/, 'Final 2 test'), n])], F.t)}</div>`;
      lineChipBind(box, F, draw);
      const on = F.p || F.t;
      runsBox.classList.toggle('fold', !on && !runsBox.dataset.open); // a filter looks through every try
      if (oldB) oldB.hidden = !!on;
      let n = 0; rows.forEach(r => { const ok = (!F.p || r.dataset.p === F.p) && (!F.t || r.dataset.t === F.t); r.hidden = !ok; n += ok; });
      let e = runsBox.querySelector(':scope > .tr-fnone'); if (!n && !e) runsBox.insertAdjacentHTML('afterbegin', '<div class="empty tr-fnone">Nothing matches</div>'); else if (n && e) e.remove();
    };
    if (oldB) oldB.addEventListener('click', () => { runsBox.dataset.open = runsBox.classList.contains('fold') ? '' : '1'; });
    draw();
  } else {
    const rows = [...out.querySelectorAll('.tr-list > .tr-row')]; if (rows.length < 3) return;
    const draw = () => {
      box.innerHTML = `<div class="ln-fbar tr-fbar">${lineChipRow('n', [['', 'All', rows.length], ...lineCountBy(rows, r => r.dataset.n).map(([k, n]) => [k, k, n])], F.n)}</div>`;
      lineChipBind(box, F, draw);
      rows.forEach(r => r.hidden = !!F.n && r.dataset.n !== F.n);
    };
    draw();
  }
}
// One item: a compact head (type, name, serial, where it came from), a strip with each station's latest result,
// then every run as one row of a single list (tap a row for its steps, cells or picture). Parts fitted in it follow,
// indented under a line, each closed to its head and strip until tapped.
const TR_ST = { BS: 'Sorting', PC: 'Polarity', WD: 'Welding', FT: 'Functional', HP: 'HiPot' };
function traceItem(it, depth) {
  const v = p => p === true ? '<span class="tr-v ok">PASS</span>' : p === false ? '<span class="tr-v bad">FAIL</span>' : '<span class="tr-v">DONE</span>';
  // the strip: the latest run of each station, with how many runs there were
  const by = {}; it.results.forEach(r => (by[r.station] = by[r.station] || []).push(r));
  const strip = Object.entries(by).map(([k, rs]) => { const last = rs[rs.length - 1];
    return `<span class="tr-chip ${last.pass === true ? 'ok' : last.pass === false ? 'bad' : ''}"><b>${esc(TR_ST[k] || k)}</b>${last.pass === true ? 'PASS' : last.pass === false ? 'FAIL' : 'Done'}${rs.length > 1 ? `<small>${rs.length}×</small>` : ''}</span>`; }).join('');
  const seen = new Set(), latest = r => { const k = r.station + r.label; if (seen.has(k)) return false; seen.add(k); return true; };
  const ordered = it.results.slice().reverse(), older = ordered.filter(r => !latest(r)).length;
  seen.clear();
  const runs = ordered.map(r => `<div class="tr-runw ${latest(r) ? '' : 'tr-old'}" data-t="${esc(r.label)}" data-p="${r.pass === true ? 'pass' : r.pass === false ? 'fail' : 'done'}"><button class="tr-run" ${r.detail ? `data-d="${r.station}/${r.id}"` : 'disabled'}>
      ${v(r.pass)}<span class="tr-rl"><b>${esc(r.label)}</b><small>${esc(r.summary)}</small></span>
      <span class="tr-rt">${esc(r.when)}${r.who ? `<small>${esc(r.who)}</small>` : ''}</span>${r.detail ? '<i class="tr-chev">›</i>' : '<i class="tr-chev"></i>'}</button><div class="tr-det" hidden></div></div>`).join('');
  const stOf = {}; it.results.forEach(r => { const k = r.station === 'FT' && /PCBA/.test(r.label) ? 'PCBA' : r.station; stOf[k] = { when: r.when, pass: r.pass }; });
  const say = lineStatusHtml({ model: it.model, kind: it.kind, st: stOf }, S.trRoutes);
  const meta = [it.model && 'Model ' + esc(it.model), it.work_order && 'WO ' + esc(it.work_order),
    it.installed ? 'Fitted ' + esc(it.installed.when) + (it.installed.who ? ' · ' + esc(it.installed.who) : '')
      : it.registered && 'Registered ' + esc(it.registered) + (it.registered_by ? ' · ' + esc(it.registered_by) : '')].filter(Boolean).join(' · ');
  const head = `<div class="tr-head"><div class="tr-h1"><span class="tr-type k-${esc(it.kind)}">${esc(it.type)}</span><b class="tr-name">${esc(it.name || it.model)}</b>
      <span class="tr-sn mono">${depth ? `<a class="tr-link" href="#/trace/${encodeURIComponent(it.serial)}" onclick="event.stopPropagation()">${esc(it.serial)}</a>` : esc(it.serial)}</span></div>
      <div class="tr-meta">${meta}</div>${say}${strip ? `<div class="tr-strip">${strip}</div>` : ''}</div>`;
  const body = `${runs ? `<div class="tr-runs${older ? ' fold' : ''}">${runs}${older ? `<button class="ln-more tr-oldb" onclick="this.parentNode.classList.toggle('fold');this.textContent=this.parentNode.classList.contains('fold')?this.dataset.s:this.dataset.h" data-s="Show ${older} earlier tries" data-h="Hide earlier tries">Show ${older} earlier tries</button>` : ''}</div>` : '<div class="tr-none">No station results</div>'}
    ${it.parts.length ? `<div class="tr-parts"><div class="tr-ph">Inside · ${it.parts.length}</div>${it.parts.map(p => traceItem(p, depth + 1)).join('')}</div>` : ''}`;
  if (!depth) return `<div class="tr-top">${head}</div><div id="trF"></div>${body}`;
  return `<details class="tr-item"><summary>${head}</summary><div class="tr-ib">${body}</div></details>`;
}
async function traceDetail(b) {
  const box = b.nextElementSibling;
  if (!box.hidden) { box.hidden = true; b.classList.remove('open'); return; }
  box.hidden = false; b.classList.add('open');
  if (box.dataset.done) return;
  box.innerHTML = '<div class="faint small">Loading…</div>';
  try {
    const [st] = b.dataset.d.split('/'), d = await api('/api/line/detail/' + b.dataset.d);
    const n = v => v === null || v === undefined ? '' : (+v.toFixed(4)).toString();
    const tbl = (head, rows) => `<div class="tbl-wrap"><table class="t tr-t"><thead><tr>${head.map(h => `<th>${h}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`;
    if (st === 'BS') box.innerHTML = tbl(['Cell', 'Voltage V', 'Resistance mΩ'], d.cells.map(c => `<tr><td>${c.n}</td><td>${n(c.v)}</td><td>${n(c.r)}</td></tr>`));
    else if (st === 'WD') box.innerHTML = tbl(['Weld', 'Where', 'Result', 'Peak kA', 'mΩ'], d.welds.map(w => `<tr class="${w.ok ? '' : 'tr-bad'}"><td>${esc(w.n)}</td><td>${esc(w.where)}</td><td>${esc(w.result)}</td><td>${n(w.ka)}</td><td>${n(w.mohm)}</td></tr>`));
    else if (st === 'FT') box.innerHTML = tbl(['Step', 'Test', 'Value', 'Limits', 'Result'], d.steps.map(x => `<tr class="${/fail/i.test(x.result) ? 'tr-bad' : ''}"><td>${x.n}</td><td>${esc(x.item || [x.device, x.action].filter(Boolean).join(' '))}</td><td>${esc(x.value)}${x.unit ? ' ' + esc(x.unit) : ''}</td><td class="faint">${x.low || x.high ? esc(x.low) + ' – ' + esc(x.high) : ''}</td><td>${esc(x.result)}</td></tr>`));
    else if (st === 'HP') box.innerHTML = tbl(['Step', 'Test', 'Set', 'Measured', 'Limit', 'Time s', 'Result'], d.steps.map(x => `<tr class="${x.pass === false ? 'tr-bad' : ''}"><td>${x.n}</td><td>${esc(x.kind)}</td><td>${n(x.set)}</td><td>${n(x.measured)}</td><td>${n(x.high)}</td><td>${n(x.time)}</td><td>${x.pass === null ? '' : x.pass ? 'PASS' : 'FAIL'}</td></tr>`));
    else if (st === 'PC') box.innerHTML = `<a href="${d.image}" target="_blank" rel="noopener"><img class="tr-img" src="${d.image}" alt="Polarity check picture"></a>`;
    box.dataset.done = 1;
  } catch (e) { box.innerHTML = `<div class="small" style="color:var(--red)">${esc(e.message)}</div>`; }
}

// ------------------------------------------------------------------ production line pages (read only)
// The station programs' own records (sorting, polarity, welding, assembly, functional test, HiPot). Kept apart
// from Seakuda's own products and batches: their own section, a "read only" note on every page, and nothing here
// ever writes to that database.
const LINE_ST = [['BS', 'Sorting'], ['PC', 'Polarity'], ['WD', 'Welding'], ['BC', 'Assembly'], ['PCBA', 'Board test'], ['FT', 'Functional'], ['HP', 'HiPot']];
const LINE_NAME = { BS: 'battery sorting', PC: 'polarity check', WD: 'welding', BC: 'assembly', PCBA: 'board test', FT: 'functional test', HP: 'HiPot safety test' };
// One plain sentence a worker can act on: where this unit stands on its own route. The route is what the line has
// recorded for that model (a UPS goes through HiPot, a battery through sorting and welding, a board through its test).
function lineStatus(r, routes) {
  const route = (routes || {})[r.model] || [], st = r.st || {};
  const bad = [...route, 'BC'].find(k => st[k] && st[k].pass === false);
  if (bad) return { c: 'bad', t: `Failed the ${LINE_NAME[bad]} (${st[bad].when.slice(5)}) – needs repair and a retest` };
  const next = route.find(k => !st[k]);
  if (next === 'PCBA') return { c: '', t: 'No board test result here – board tests since 9 Dec are kept at the test station' };
  if (next) return { c: 'wait', t: `Next: ${LINE_NAME[next]}` };
  if (!route.length) return { c: '', t: r.kind === 'part' ? 'This kind of part is not tested on the line' : 'No test results yet' };
  return { c: 'ok', t: route.length > 1 ? `Passed all its tests (${route.map(k => LINE_NAME[k]).join(', ')})` : `Passed the ${LINE_NAME[route[0]]}` };
}
const lineStatusHtml = (r, routes) => { const x = lineStatus(r, routes); return `<div class="ln-say ${x.c}"><i>${x.c === 'ok' ? '✓' : x.c === 'bad' ? '✕' : x.c === 'wait' ? '⏳' : 'ⓘ'}</i>${esc(x.t)}</div>`; };
const lineChips = r => LINE_ST.filter(([k]) => r.st[k]).map(([k, l]) => { const x = r.st[k];
  return `<span class="tr-chip ${x.pass === true ? 'ok' : x.pass === false ? 'bad' : ''}" title="${esc(x.when + (x.note ? ' · ' + x.note : '') + (x.runs > 1 ? ' · tested ' + x.runs + ' times, the latest counts' : ''))}"><b>${l}</b>${x.pass === true ? 'PASS' : x.pass === false ? 'FAIL' : 'Done'}<small>${esc(x.when.slice(5, 10))}${x.runs > 1 ? ' · ' + x.runs + '×' : ''}</small></span>`; }).join('');
// the head of one unit / battery / board card: type, name, serial; model; the plain sentence; the station chips
function lineUnitHead(r, routes, meta = []) {
  return `<div class="tr-head"><div class="tr-h1"><span class="tr-type k-${esc(r.kind || '')}">${esc(r.type)}</span><b class="tr-name">${esc(r.name || r.model)}</b>
      <a class="tr-sn tr-link mono" href="#/trace/${encodeURIComponent(r.serial)}" onclick="event.stopPropagation()">${esc(r.serial)}</a></div>
    <div class="tr-meta">${[r.model && 'Model ' + esc(r.model), ...meta].filter(Boolean).join(' · ')}</div>
    ${lineStatusHtml(r, routes)}${lineChips(r) ? `<div class="tr-strip">${lineChips(r)}</div>` : ''}</div>`;
}
function lineHelp() {
  const row = (k, t) => `<div class="lh-row"><b>${k}</b><span>${t}</span></div>`;
  modal({ title: 'What do these mean?', sub: 'The production line, in the order a product goes through it.', body: `<div class="lh">
    ${row('Sorting', 'Each battery cell is measured (voltage, resistance) so matching cells go together. No pass or fail: it is recorded as Done.')}
    ${row('Polarity', 'A camera checks every cell faces the right way (28-cell battery only).')}
    ${row('Welding', 'The cells are welded together; every weld is checked. NG = a bad weld.')}
    ${row('Assembly', 'Each part is scanned into the product, so we know which board and battery are inside which unit.')}
    ${row('Board test', 'The circuit board (PCBA) is tested on its own before it is built in.')}
    ${row('Functional', 'The finished product is switched on and tested step by step (the 48V Battery also has Final 1 and Final 2 tests).')}
    ${row('HiPot', 'High-voltage safety test of the finished UPS.')}
    <div class="lh-k"><span class="tr-chip ok"><b>Functional</b>PASS<small>12-11 · 3×</small></span><span>The latest result, its date, and how many times it was tested. Only the latest counts: a unit that failed and then passed is fine.</span></div>
    <div class="lh-k"><span class="ln-say ok" style="margin:0"><i>✓</i>Passed all its tests</span><span>Each item says in one line where it stands: passed, failed (needs repair and a retest), or the next step it is waiting for.</span></div>
    <p class="faint small">These pages only show what the production line recorded. Nothing here can change it.</p></div>`, foot: `<button class="btn pri" onclick="closeModal()">OK</button>` });
}

function lineTabs(on) {
  const t = (k, href, label) => `<a class="ln-tab ${on === k ? 'on' : ''}" href="${href}">${label}</a>`;
  return `<div class="ln-bar"><span class="ln-src">${IC.layers}<span>Production line records · read only</span></span><button class="ln-help" onclick="lineHelp()">? What do these mean?</button>
    <div class="ln-tabs">${t('ov', '#/line', 'Overview')}${t('wo', '#/line/wo', 'Work orders')}${t('trace', '#/trace', 'Trace')}${t('ft', '#/line/ft', 'FT export')}</div></div>`;
}
const lineErr = e => `<div class="card tr-off">${IC.alert}<div><b>The production line records cannot be read right now</b><p>${esc(e.message)}</p></div></div>`;
const lineLink = sn => `<a class="tr-link mono" href="#/trace/${encodeURIComponent(sn)}">${esc(sn)}</a>`;
const lineVerdict = p => p === true ? '<span class="tr-v ok">PASS</span>' : p === false ? '<span class="tr-v bad">FAIL</span>' : '<span class="tr-v">Done</span>';
const lineStTxt = s => { const t = s.replace(/_/g, ' '); return t[0].toUpperCase() + t.slice(1).toLowerCase(); }; // PROCESSING -> Processing
const lineWoStatus = s => s ? `<span class="ln-status s-${esc(s.toLowerCase())}">${esc(lineStTxt(s))}</span>` : '';

async function showLineOverview(again) {
  const seq = S.navSeq;
  clearTimeout(S.lineTm); // while the page stays open it fetches the latest every minute (the server keeps it 30 s)
  S.lineTm = setTimeout(() => { if (seq === S.navSeq && location.hash.replace(/\/$/, '') === '#/line' && !document.hidden) showLineOverview(true); }, 60000);
  if (again) { try { const y = scrollY; await lineOverviewDraw(await api('/api/line/overview')); scrollTo(0, y); } catch (e) { /* keep what is shown */ } return; }
  view().innerHTML = `${lineTabs('ov')}<div class="page-h"><div><h1>Line overview</h1><p class="ph-hide">Today and the last 14 days at every station of the production line. Updates by itself every minute.</p></div></div><div id="lnOut"><div class="card"><div class="empty">Loading…</div></div></div>`;
  let d; try { d = await api('/api/line/overview'); } catch (e) { if (seq === S.navSeq) $('#lnOut').innerHTML = lineErr(e); return; }
  if (seq !== S.navSeq) return;
  lineOverviewDraw(d);
}
function lineOverviewDraw(d) {
  if (!$('#lnOut')) return;
  const T = d.today, tests = T.BS + T.PC + T.WD + T.FT + T.HP, ng = T.WD_ng + T.FT_ng + T.HP_ng;
  const kpi = (lab, n, sub, icon, col, bg) => `<div class="card kpi"><div class="kic" style="background:${bg};color:${col}">${icon}</div><div class="lab">${lab}</div><div class="num">${n}</div><div class="sub">${sub}</div></div>`;
  const per = [['products', 'Finished products'], ['BS', 'Sorting'], ['PC', 'Polarity'], ['WD', 'Welding'], ['FT', 'Functional test'], ['HP', 'HiPot']];
  const day = x => new Date(x + 'T00:00').toLocaleDateString(LOCALE, { day: 'numeric', month: 'short' });
  const rows = per.map(([k, lab]) => {
    const vals = d.days.map(x => x[k]), max = Math.max(...vals), tot = vals.reduce((a, b) => a + b, 0);
    const bars = d.days.map((x, i) => { const h = max ? Math.max(vals[i] ? 3 : 0, Math.round(vals[i] / max * 30)) : 0;
      return `<g><rect class="ln-hit" x="${i * 20}" y="0" width="20" height="34"><title>${esc(day(x.d))}: ${vals[i]}</title></rect><rect class="ln-b${i === 13 ? ' now' : ''}" x="${i * 20 + 3}" y="${34 - h}" width="14" height="${h}" rx="2"/></g>`; }).join('');
    return `<div class="ln-row"><div class="ln-lab"><b>${lab}</b><small>${tot} in 14 days${max ? ` · most ${max} a day` : ''}</small></div>
      <svg class="ln-sp" viewBox="0 0 280 34" preserveAspectRatio="none" role="img" aria-label="${esc(lab)}, last 14 days: ${vals.join(', ')}">${bars}<line x1="0" y1="34" x2="280" y2="34"/></svg></div>`;
  }).join('');
  $('#lnOut').innerHTML = `
    <div class="kpis ln-kpis">
      ${kpi('Finished products today', T.products, 'Registered at assembly', IC.box, '#2563eb', '#e8efff')}
      ${kpi('Tests today', tests, `Sorting ${T.BS} · Polarity ${T.PC} · Welding ${T.WD} · Functional ${T.FT} · HiPot ${T.HP}`, IC.seq, '#7c3aed', '#efe8fe')}
      ${kpi('Failed today', ng, `Welding ${T.WD_ng} · Functional ${T.FT_ng} · HiPot ${T.HP_ng}`, IC.alert, '#dc2626', '#fde8e8')}
      ${kpi('Waiting for HiPot', T.no_hipot, 'Finished in the last 14 days, no HiPot result yet', IC.trend, '#0d9488', '#dcf3f1')}
    </div>
    <div class="card ln-card"><div class="card-h ln-ch"><h3>Last 14 days</h3><span class="faint small">${esc(day(d.days[0].d))} – ${esc(day(d.days[13].d))} · the darker bar is today</span></div>
      <div class="card-b ln-days">${rows}</div></div>
    <div class="ln-cols">
      <div class="card"><div class="card-h"><h3>Recent finished products</h3></div><div id="lnRf"></div><div class="lw-list" id="lnR"></div></div>
      <div class="card"><div class="card-h"><h3>Recent failures</h3><span class="grow"></span><span class="faint small">grouped per unit</span></div><div id="lnDf"></div><div class="lw-list" id="lnD"></div></div>
    </div>
    <div class="card"><div class="card-h"><h3>Work orders</h3><span class="grow"></span><a class="btn sm ghost" href="#/line/wo">View all</a></div><div class="ln-list">${lineWoRows(d.work_orders.filter(w => !w.test).slice(0, 6))}</div></div>`;
  const F = S.lnF = S.lnF || { p: '', f: '', st: '' };
  const draw = () => {
    const rs = d.recent.filter(x => !F.p || x.name === F.p);
    $('#lnRf').innerHTML = `<div class="ln-fbar">${lineChipRow('p', [['', 'All', d.recent.length], ...lineCountBy(d.recent, x => x.name).map(([k, n]) => [k, k, n])], F.p)}</div>`;
    $('#lnR').innerHTML = rs.length ? rs.map(x => `<div class="lw-card">${lineUnitHead(x, d.routes, [x.registered && 'Built ' + esc(x.registered)])}</div>`).join('') : '<div class="empty">None yet</div>';
    const byS = d.defects.filter(x => !F.st || x.station === F.st), byF = d.defects.filter(x => !F.f || (F.f === 'fixed') === x.fixed);
    $('#lnDf').innerHTML = `<div class="ln-fbar">${lineChipRow('f', [['', 'All', byS.length], ['open', 'Still failing', byS.filter(x => !x.fixed).length], ['fixed', 'Fixed', byS.filter(x => x.fixed).length]], F.f)}
      ${lineChipRow('st', [['', 'Any test', byF.length], ...lineCountBy(byF, x => x.station).map(([k, n]) => [k, LINE_NAME[k] ? LINE_NAME[k][0].toUpperCase() + LINE_NAME[k].slice(1) : k, n])], F.st)}</div>`;
    const ds = byS.filter(x => !F.f || (F.f === 'fixed') === x.fixed);
    $('#lnD').innerHTML = ds.length ? ds.map(x => `<a class="lw-card ln-fail ${x.fixed ? 'fixed' : ''}" href="#/trace/${encodeURIComponent(x.serial)}">
          <div class="tr-h1"><b class="tr-name">${esc(x.name || '')}</b><span class="tr-sn tr-link mono">${esc(x.serial)}</span></div>
          <div class="ln-say ${x.fixed ? 'ok' : 'bad'}"><i>${x.fixed ? '✓' : '✕'}</i>${x.fixed ? 'Passed when tested again – fixed' : 'Still failing – needs repair and a retest'}</div>
          <div class="tr-meta">Failed the ${esc(LINE_NAME[x.station] || x.station)} ${x.times === 1 ? 'once' : x.times + ' times'} · last ${esc(x.when.slice(5))}</div>
          ${x.what ? `<div class="tr-meta">What failed: ${esc(x.what)}</div>` : ''}</a>`).join('') : `<div class="empty">${d.defects.length ? 'Nothing matches' : 'No failures'}</div>`;
    lineChipBind($('#lnRf'), F, draw); lineChipBind($('#lnDf'), F, draw);
  };
  draw();
}
function lineChipRow(key, opts, cur) {
  return opts.length > 2 ? `<div class="chips ln-chips" data-k="${key}">${opts.map(([v, l, n]) => `<button class="chip ${cur === v ? 'on' : ''}" data-v="${esc(v)}">${esc(l)} <span class="c">${n}</span></button>`).join('')}</div>` : '';
}
function lineChipBind(root, F, draw) {
  root.querySelectorAll('.ln-chips').forEach(row => row.onclick = e => { const b = e.target.closest('.chip'); if (!b) return; F[row.dataset.k] = b.dataset.v; draw(); });
}
const lineCountBy = (list, f) => { const m = new Map(); list.forEach(x => { const k = f(x); if (k) m.set(k, (m.get(k) || 0) + 1); }); return [...m].sort((a, b) => b[1] - a[1]); };
function lineWoRows(ws) {
  return ws.length ? ws.map(w => `<a class="ln-li" href="#/line/wo/${encodeURIComponent(w.id)}"><span class="grow"><b class="mono">${esc(w.id)}</b><small>${esc(w.name || w.model || '')}${w.last ? ' · last ' + esc(w.last) : ''}</small></span>
    <span class="ln-made"><b>${w.made}</b><small>made</small></span>${lineWoStatus(w.status)}<i class="tr-chev">›</i></a>`).join('') : '<div class="empty">No work orders</div>';
}
async function showLineWos() {
  const seq = S.navSeq;
  view().innerHTML = `${lineTabs('wo')}<div class="page-h"><div><h1>Work orders</h1><p class="ph-hide">The production line's work orders. Open one to see every serial number and its result at each station.</p></div></div>
    <div class="card"><div class="toolbar"><div class="search">${IC.search}<input class="inp" id="lwQ" placeholder="Search work order or product" aria-label="Search work orders"></div></div><div id="lwF"></div><div class="ln-list" id="lwList"><div class="empty">Loading…</div></div></div>`;
  let ws; try { ws = await api('/api/line/workorders'); } catch (e) { if (seq === S.navSeq) $('#lwList').outerHTML = lineErr(e); return; }
  if (seq !== S.navSeq) return;
  const nt = ws.filter(w => w.test).length;
  const F = S.lwListF = S.lwListF || { p: '', s: '' }, prod = w => w.name || w.model;
  const draw = () => { const q = $('#lwQ').value.trim().toLowerCase(), all = S.lineShowTest || q;
    const base = ws.filter(w => (all || !w.test) && (!q || (w.id + ' ' + w.name + ' ' + w.model).toLowerCase().includes(q)));
    const byP = base.filter(w => !F.p || prod(w) === F.p), byS = base.filter(w => !F.s || w.status === F.s);
    $('#lwF').innerHTML = `<div class="ln-fbar">${lineChipRow('p', [['', 'All products', byS.length], ...lineCountBy(byS, prod).map(([k, n]) => [k, k, n])], F.p)}
      ${lineChipRow('s', [['', 'Any status', byP.length], ...lineCountBy(byP, w => w.status).map(([k, n]) => [k, lineStTxt(k), n])], F.s)}</div>`;
    lineChipBind($('#lwF'), F, draw);
    $('#lwList').innerHTML = lineWoRows(base.filter(w => (!F.p || prod(w) === F.p) && (!F.s || w.status === F.s)))
      + (nt && !q ? `<button class="ln-more" id="lwT">${S.lineShowTest ? 'Hide' : 'Show'} ${nt} trial / empty work orders</button>` : '');
    const b = $('#lwT'); if (b) b.onclick = () => { S.lineShowTest = !S.lineShowTest; draw(); }; };
  $('#lwQ').oninput = draw; draw();
}
async function showLineWo(id) {
  const seq = S.navSeq;
  view().innerHTML = `${lineTabs('wo')}<div class="page-h"><div><a class="ln-back" href="#/line/wo">‹ Work orders</a><h1 class="mono">${esc(id)}</h1><p id="lwSub">Loading…</p></div></div><div id="lwOut"></div>`;
  let d; try { d = await api('/api/line/workorder/' + encodeURIComponent(id)); } catch (e) { if (seq === S.navSeq) { $('#lwSub').textContent = ''; $('#lwOut').innerHTML = lineErr(e); } return; }
  if (seq !== S.navSeq) return;
  const w = d.work_order, rows = d.rows, cols = LINE_ST.filter(([k]) => rows.some(r => r.st[k]));
  const failed = r => cols.some(([k]) => r.st[k] && r.st[k].pass === false);
  $('#lwSub').innerHTML = `${esc([w.name, w.model].filter(Boolean).join(' · '))} ${lineWoStatus(w.status)} · ${rows.length} serial numbers${rows.filter(failed).length ? ` · <b style="color:var(--red)">${rows.filter(failed).length} with a failed result</b>` : ''}`;
  // the same look as Trace: one compact card per unit or battery the work order registered, a chip per station
  // (latest result, its date, how many runs), and the parts fitted inside folded underneath
  const kids = {}, tops = [];
  rows.forEach(r => { if (r.depth && r.in) (kids[r.in] = kids[r.in] || []).push(r); else tops.push(r); });
  const sub = r => (kids[r.serial] || []).flatMap(k => [k, ...sub(k)]);
  const head = (r, top) => lineUnitHead(r, d.routes, [top && r.registered && 'Registered ' + esc(r.registered), top && r.in && 'fitted in ' + esc(r.in)]);
  const inside = r => { const ks = kids[r.serial] || []; if (!ks.length) return '';
    const bad = sub(r).filter(failed).length;
    return `<details class="lw-in"><summary>Inside · ${ks.length}${bad ? ` <span class="lw-bad">${bad} failed</span>` : ''}</summary><div class="lw-kids">${ks.map(k => `<div class="lw-kid">${head(k)}${inside(k)}</div>`).join('')}</div></details>`; };
  $('#lwOut').innerHTML = `<div class="card"><div class="toolbar"><div class="search">${IC.search}<input class="inp" id="lwQ" placeholder="Search serial number" aria-label="Search serial number"></div>
      <span class="grow"></span><span class="faint small" id="lwCnt"></span></div><div id="lwF"></div>
    <div class="lw-list" id="lwRows"></div></div>`;
  // where a whole unit stands, the parts inside included: failed somewhere / passed everything / not finished yet
  const grp = r => [r, ...sub(r)].some(failed) ? 'bad' : lineStatus(r, d.routes).c === 'ok' ? 'ok' : 'wait';
  tops.forEach(r => r._g = grp(r));
  const F = { g: S.lwG && S.lwG.id === id ? S.lwG.g : '', p: '' };
  const draw = () => {
    S.lwG = { id, g: F.g };
    const q = $('#lwQ').value.trim(), onlyF = F.g === 'bad';
    const base = tops.filter(r => !q || [r, ...sub(r)].some(x => x.serial.includes(q)));
    const byP = base.filter(r => !F.p || r.name === F.p), byG = base.filter(r => !F.g || r._g === F.g);
    $('#lwF').innerHTML = `<div class="ln-fbar">${lineChipRow('g', [['', 'All', byP.length], ...[['bad', 'Failed'], ['wait', 'Not finished'], ['ok', 'Passed all']].map(([k, l]) => [k, l, byP.filter(r => r._g === k).length]).filter(x => x[2] || x[0] === F.g)], F.g)}
      ${lineChipRow('p', [['', 'All products', byG.length], ...lineCountBy(byG, r => r.name).map(([k, n]) => [k, k, n])], F.p)}</div>`;
    lineChipBind($('#lwF'), F, draw);
    const list = base.filter(r => (!F.g || r._g === F.g) && (!F.p || r.name === F.p));
    $('#lwCnt').textContent = list.length === tops.length ? `${tops.length} units` : `${list.length} of ${tops.length} units`;
    $('#lwRows').innerHTML = list.length ? list.map(r => { const bad = [r, ...sub(r)].some(failed);
      return `<div class="lw-card ${bad ? 'lw-fail' : ''}">${head(r, true)}${inside(r)}</div>`; }).join('') : '<div class="empty">Nothing matches</div>';
    if (q || onlyF) $('#lwRows').querySelectorAll('details.lw-in').forEach(d => d.open = true); // show where the match / failure is
  };
  $('#lwQ').oninput = draw; draw();
}
async function showLineFt() {
  const f = S.lineFt = S.lineFt || { wo: '', model: '', type: '', start: '', end: '' };
  view().innerHTML = `${lineTabs('ft')}<div class="page-h"><div><h1>FT export</h1><p class="ph-hide">Functional test results as CSV files, one file per test run (named serial number + test time), packed in one ZIP. The same columns as the production line's own export.</p></div></div>
    <div class="card ln-ft"><div class="ln-ftg">
      <label><span>Work order</span><select class="inp" id="ftWo"></select></label>
      <label><span>Product / part</span><select class="inp" id="ftModel"></select></label>
      <label><span>Test type</span><select class="inp" id="ftType"></select></label>
      <label><span>From date</span><input class="inp" type="date" id="ftStart" value="${esc(f.start)}"></label>
      <label><span>To date</span><input class="inp" type="date" id="ftEnd" value="${esc(f.end)}"></label></div>
      <div class="ln-ftf"><div id="ftCnt" class="grow small">Loading…</div><button class="btn" id="ftClear">Clear</button><button class="btn pri" id="ftGo" disabled>${IC.xl}Download ZIP</button></div></div>`;
  const qs = () => new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString();
  const opt = (sel, list, all, cur) => { sel.innerHTML = `<option value="">${all}</option>` + list.map(([v, t]) => `<option value="${esc(v)}">${esc(t)}</option>`).join(''); sel.value = list.some(([v]) => v === cur) ? cur : ''; return sel.value; };
  let my = 0;
  const load = async () => {
    const n = ++my; $('#ftGo').disabled = true; $('#ftCnt').textContent = 'Counting…';
    let d; try { d = await api('/api/line/ft/options?' + qs()); } catch (e) { if (n === my && $('#ftCnt')) $('#ftCnt').innerHTML = `<span style="color:var(--red)">${esc(e.message)}</span>`; return; }
    if (n !== my || !$('#ftCnt')) return;
    const w0 = f.wo, m0 = f.model, t0 = f.type;
    f.wo = opt($('#ftWo'), d.work_orders.map(w => [w.id, w.id + (w.name ? ' · ' + w.name : '')]), 'All work orders', f.wo);
    f.model = opt($('#ftModel'), d.models.map(m => [m.id, `${m.name || m.id} (${m.id})`]), 'All products and parts', f.model);
    f.type = opt($('#ftType'), d.types.map(t => [t, t]), 'All test types', f.type);
    if (f.wo !== w0 || f.model !== m0 || f.type !== t0) return load(); // a choice no longer fits: count again without it
    $('#ftCnt').innerHTML = d.runs ? `<b>${d.runs}</b> test runs match · ${d.passed} passed, ${d.runs - d.passed} failed · ${esc(d.first)} to ${esc(d.last)}` : '<span class="faint">No test runs match these choices</span>';
    $('#ftGo').disabled = !d.runs || d.runs > 5000;
    if (d.runs > 5000) $('#ftCnt').innerHTML += '<br><span style="color:var(--red)">Too many for one download (most 5000): choose a work order, product or dates.</span>';
  };
  $('#ftWo').onchange = e => { f.wo = e.target.value; load(); };
  $('#ftModel').onchange = e => { f.model = e.target.value; load(); };
  $('#ftType').onchange = e => { f.type = e.target.value; load(); };
  $('#ftStart').onchange = e => { f.start = e.target.value; load(); };
  $('#ftEnd').onchange = e => { f.end = e.target.value; load(); };
  $('#ftClear').onclick = () => { S.lineFt = null; showLineFt(); };
  $('#ftGo').onclick = once(async function () {
    const lbl = this.innerHTML; this.innerHTML = 'Preparing…';
    try {
      const r = await fetch('/api/line/ft/export?' + qs());
      if (!r.ok) throw new Error((await r.json()).error);
      const name = (/filename="([^"]+)"/.exec(r.headers.get('Content-Disposition') || '') || [])[1] || 'FT_results.zip';
      const a = document.createElement('a'); a.href = URL.createObjectURL(await r.blob()); a.download = name; document.body.appendChild(a); a.click(); a.remove();
      toast('Downloaded ' + name, 'ok');
    } catch (e) { toast(e.message || 'Could not download', 'err'); }
    this.innerHTML = lbl;
  });
  load();
}

// ------------------------------------------------------------------ dashboard
async function showDashboard() {
  const seq = S.navSeq, sm = await api('/api/summary?' + bq());
  if (seq !== S.navSeq) return;
  S.summary = sm;
  renderNav(); renderExcel(S.summary.excel);
  const P = S.summary.products;
  const sum = f => P.reduce((a, p) => a + f(p), 0);
  const c = (p, s) => p.counts[s] || 0;
  const wip = sum(p => c(p, 'New') + c(p, 'In Progress'));
  const kpi = (lab, n, sub, icon, col, bg, act = '') => `<div class="card kpi ${act ? 'click' : ''}" ${act}><div class="kic" style="background:${bg};color:${col}">${icon}</div><div class="lab">${lab}</div><div class="num">${n}</div><div class="sub">${sub}</div></div>`;
  view().innerHTML = `${batchBar()}
    <div class="page-h one"><div><h1>Production Summary</h1><p class="ph-hide">Live status of all Seakuda products · ${new Date().toLocaleDateString(LOCALE, { weekday: 'long', day: 'numeric', month: 'long' })}</p></div>
      <div class="sp"></div><a class="btn hide-m" href="/download/excel">${IC.xl}Download Excel</a><a class="btn hide-m" href="#/shipping">${IC.ship}Sets</a>${isCurView() ? `<button class="btn pri" data-act="newUnits">${IC.plus}New units</button>` : ''}</div>
    ${lowStockAlert(S.summary.parts_low)}
    ${photosOpenAlert(S.summary.photos_open)}
    <div class="kpis strip">
      ${kpi('Total units', sum(p => p.total), 'All products in ' + esc(viewBatch().name || 'this batch'), IC.box, '#2563eb', '#e8efff')}
      ${kpi('Work in progress', wip, 'New + in progress', IC.seq, '#7c3aed', '#efe8fe')}
      ${kpi(sum(p => c(p, 'On Hold')) ? 'Failed / on hold' : 'Failed', sum(p => c(p, 'Failed') + c(p, 'On Hold')), 'Needs attention · tap to go through them', IC.alert, '#dc2626', '#fde8e8', 'data-act="queueFailed"')}
      ${kpi('Ready', sum(p => p.in_set ? c(p, 'Completed') : 0), 'All steps completed', IC.trend, '#0d9488', '#dcf3f1')}
    </div>
    <div class="dash-cols">
      <div class="prod-grid">${P.map(prodCard).join('')}</div>
      <div class="card feed-card"><div class="card-h"><h3>Recent activity</h3><span class="sp grow"></span><a class="btn sm ghost" href="#/log">View all</a></div>
        <div class="card-b feed">${S.summary.recent.length ? S.summary.recent.map(feedItem).join('') : '<div class="empty">No activity yet</div>'}</div></div>
    </div>`;
}
const stepBusy = s => s.waiting || s.fails || (s.none_done && s.none_done.ids.length);
const pipeMoreText = (all, n) => all ? 'Show fewer steps' : `Show all ${n} steps`;
function prodCard(p) {
  const pc = prod(p.code);
  const segs = STATUSES.filter(s => p.counts[s]).map(s => `<i style="width:${100 * p.counts[s] / p.total}%;background:${ST_COLOR[s]}" title="${s}: ${p.counts[s]}"></i>`).join('');
  const maxW = Math.max(1, ...p.steps.map(s => Math.max(s.waiting, s.none_done ? s.none_done.ids.length : 0)));
  return `<div class="card prod">
    <div class="prod-top"><div class="prod-ic" style="background:${pc.color}">${pc.icon}</div>
      <div><h3>${esc(p.name)}</h3><div class="small muted">${p.steps.length} process steps</div></div>
      <div class="tot"><b>${p.total}</b><span class="small muted">units</span></div></div>
    <div class="bar" style="margin-top:14px;height:10px">${segs || ''}</div>
    <div class="legend">${STATUSES.filter(s => p.counts[s]).map(s => `<span data-act="${s === 'Failed' || s === 'On Hold' ? 'queueFailed' : 'goStatus'}" data-p="${p.code}" data-s="${s}"><i style="background:${ST_COLOR[s]}"></i>${s} <b>${p.counts[s]}</b></span>`).join('') || '<span class="faint">No units yet</span>'}</div>
    ${targetBox(p)}
    <div class="pipe-h"><span>Process pipeline</span><span class="grow"></span><span>at this step</span></div>
    <div class="pipe ${S.pipeAll?.has(p.code) ? 'all' : ''}" data-p="${p.code}">${p.steps.length && !p.steps.some(stepBusy) ? '<div class="pipe-none">No unit is waiting at a step</div>' : ''}${(nos => p.steps.map((s, i) => ({ ...s, stage: nos[i] })))(stepNos(p.steps)).map((s, i, all) => `<div class="pipe-row ${stepBusy(s) ? '' : 'quiet'} ${s.fails ? 'has-fail' : ''} ${s.waiting ? 'here' : ''}" data-act="stepUnits" data-id="${s.id}" data-t="now" title="Click to see which units did this step">
        <span class="n ${/[A-Z]/.test(s.stage) ? 'par' : ''}" title="${s.parallel && i ? 'Runs at the same time as the step above' : ''}">${s.stage}</span><span class="nm"><span class="t">${esc(s.name)}</span><span class="tags">${s.waiting ? (s.only_ids ? `<span class="wip" data-act="queueIds" data-ids="${s.only_ids.join(',')}" data-title="${esc(p.name)} · only ${esc(s.name)} left" title="Units with only this step left - click to see them">${s.waiting} in progress</span>` : `<span class="wip" data-act="stepUnits" data-id="${s.id}" data-t="now" title="Units now at this step - click to see them">${s.waiting} in progress</span>`) : ''}${s.fails ? `<span class="f" data-act="stepUnits" data-id="${s.id}" data-t="fail" title="Show units that failed here">${s.fails} fail</span>` : ''}</span></span>
        <div class="bar"><i style="width:${100 * s.waiting / maxW}%;background:${pc.color}"></i></div>
        <span class="w ${s.waiting ? '' : 'zero'}">${s.waiting}</span></div>${s.none_done ? `
      <div class="pipe-row pipe-both ${s.none_done.ids.length ? 'here' : 'quiet'}" ${s.none_done.ids.length ? `data-act="queueIds" data-ids="${s.none_done.ids.join(',')}" data-title="${esc(p.name)} · ${esc(s.none_done.names)} both not done"` : ''} title="Units that have done neither of these steps yet (not a separate process step)">
        <span class="n"></span><span class="nm"><span class="t">${esc(s.none_done.names)}: ${s.none_done.both ? 'both not done' : '2 or more not done'}</span></span>
        <div class="bar"><i style="width:${100 * s.none_done.ids.length / maxW}%;background:${pc.color}"></i></div>
        <span class="w ${s.none_done.ids.length ? '' : 'zero'}">${s.none_done.ids.length}</span></div>` : ''}`).join('') || `<div class="small muted" style="padding:6px">No steps yet. <a href="#/sequences/${p.code}">Add them in Process &amp; Tests</a></div>`}</div>
    ${p.steps.length ? `<button class="pipe-more ${p.steps.some(s => !stepBusy(s)) ? '' : 'only-ph'}" data-act="pipeAll" data-p="${p.code}" data-n="${p.steps.length}">${pipeMoreText(S.pipeAll?.has(p.code), p.steps.length)}</button>` : ''}
    <div class="row" style="margin-top:14px"><a class="btn sm" href="#/product/${p.code}">Open ${esc(p.name)}</a>${p.burnin != null ? `<button class="btn sm bi-btn" data-act="goBurnIn" data-p="${p.code}">Burn In list <b>${p.burnin}</b></button>` : ''}</div>
  </div>`;
}
// step numbers: steps that run at the same time share a number with a letter (5A, 5B); others 1, 2, 3...
function stepNos(steps) {
  const groups = [];
  steps.forEach(s => { if (s.parallel && groups.length) groups[groups.length - 1].push(s); else groups.push([s]); });
  const out = [];
  groups.forEach((g, gi) => g.forEach((s, j) => out.push(g.length > 1 ? `${gi + 1}${'ABCDEFGH'[j] || j + 1}` : String(gi + 1))));
  return out;
}
// batch target for a product: how many units still need to be completed
function targetBox(p) {
  if (!p.target) return viewBatch().status === 'Closed' ? '' : `<div class="tgt none"><span>No target set for ${esc(viewBatch().name || 'this batch')}</span><button class="btn sm" data-act="setTarget">${IC.edit}Set target</button></div>`;
  const done = (p.counts.Completed || 0) + (p.counts.Shipped || 0), need = Math.max(0, p.target - done);
  return `<div class="tgt ${need ? '' : 'ok'}"><div class="tgt-top">
      <span class="tgt-need">${need ? `<b>${need}</b> more needed` : `${IC.check}<b>Target reached</b>`}</span>
      <span class="tgt-of"><b>${done}</b> of ${p.target} completed</span></div>
    <div class="tgt-bar"><i style="width:${Math.min(100, 100 * done / p.target)}%"></i></div>${(p.moved_out || []).length ? `<div class="tgt-mv">${movedText(p.moved_out)}</div>` : ''}</div>`;
}
// tap a process step: which units did it (done), failed it, are at it now, or have not reached it yet
const STEP_TABS = [['done', 'Done'], ['now', 'In progress'], ['fail', 'Failed'], ['todo', 'Not yet']];
async function stepUnits(id, tab = 'now') {
  const d = await api(`/api/steps/${id}/units?${bq()}`);
  const draw = t => {
    const list = d[t], title = `${prodName(d.step.product)} · ${d.step.name} · ${STEP_TABS.find(x => x[0] === t)[1]}`;
    S.anQueue = { title, ids: list.map(u => u.id) };
    const row = u => `<button class="an-ev su-row" data-act="anOpen" data-id="${u.id}">
        <span class="su-ic ${t}">${t === 'done' ? (u.result === 'N/A' ? '–' : IC.check) : t === 'fail' ? IC.x : t === 'now' ? IC.seq : ''}</span>
        <span class="grow"><span class="sn">${serTail(u.serial)}</span><small>${t === 'done' || t === 'fail'
          ? `${esc(u.done_by || '')} · ${esc(fmtT(u.done_at))}${u.value ? ' · <b>' + esc(u.value) + '</b>' : ''}${u.result === 'N/A' ? ' · not needed' : ''}${u.remark ? ' · “' + esc(u.remark) + '”' : ''}${u.attempts > 1 ? ` · ${u.attempts} tries` : ''}`
          : t === 'now' ? 'At this step now' : esc(u.status)}</small></span>${pill(u.status)}</button>`;
    $('#suTabs').innerHTML = STEP_TABS.map(([k, l]) => `<button class="${k === t ? 'on' : ''} su-${k}" data-k="${k}">${l} <b>${d[k].length}</b></button>`).join('');
    $('#suList').innerHTML = list.map(row).join('') || `<div class="empty small">${t === 'done' ? 'No unit has done this step yet' : t === 'now' ? 'No unit is at this step now' : t === 'fail' ? 'No unit failed this step' : 'Every unit has reached this step'}</div>`;
    $('#suGo').hidden = !list.length; $('#suGo').textContent = `Go through them (${list.length})`;
  };
  modal({
    title: esc(d.step.name), sub: `${esc(prodName(d.step.product))} · ${esc(viewBatch().name || '')} · tap a unit to open it`,
    body: `<div class="su-tabs" id="suTabs"></div><div class="an-list su-list" id="suList"></div>`,
    foot: `<button class="btn" onclick="closeModal()">Close</button><button class="btn pri" id="suGo" data-act="anQueue">Go through them</button>`,
    onOpen: m => { $('#suTabs', m).onclick = e => { const b = e.target.closest('button'); if (b) draw(b.dataset.k); }; },
  });
  if (tab === 'now' && !d.now.length) tab = ['fail', 'todo', 'done'].find(k => d[k].length) || 'now';
  draw(tab);
}
// older "Serial mismatch checked" entries were saved as "SET-x: UPS:<tested>><packed>" - show them as a sentence
const logDetail = l => l.action === 'Serial mismatch checked'
  ? l.detail.replace(/^(\S+): /, '$1 - ').replace(/([A-Z]+):(\S+?)>(\S+?)(,|$)/g, (m, c, t, p, end) => `${prodName(c)} tested ${t}, packed ${p}${end ? ';' : ''}`)
  : l.detail;
// the same, as HTML: a part in the line opens that part
const logHtml = l => {
  let s = logDetail(l) || '', out = '';
  for (const [t, id] of l.parts || []) {
    const i = s.indexOf(t); if (i < 0) continue;
    out += `${esc(s.slice(0, i))}<a class="lg-part" data-act="partOpen" data-id="${id}">${esc(t)}</a>`; s = s.slice(i + t.length);
  }
  return out + esc(s);
};
const logBatch = l => l.batch ? `<span class="lg-b">${IC.layers}${esc(l.batch)}</span>` : ''; // the batch an activity belongs to
function feedItem(l) {
  return `<div class="feed-i">${avatar(l.worker)}<div class="grow"><div><b>${esc(l.worker)}</b> · ${esc(l.action)}${l.serial ? ` · <a data-act="openSerial" data-serial="${esc(l.serial)}">${esc(l.serial)}</a>` : ''}</div>
    <div class="muted small feed-d">${logHtml(l)}</div><div class="t">${fmtT(l.ts)}${l.product ? ' · ' + esc(prodName(l.product)) : ''}${l.batch ? ' · ' + logBatch(l) : ''}</div></div></div>`;
}

// ------------------------------------------------------------------ product list
function prodSwitch(code) {
  return `<div class="prod-switch">${(S.meta?.products || []).map(p => {
    const n = (S.summary?.products.find(x => x.code === p.code) || {}).total;
    return `<a class="${p.code === code ? 'on' : ''}" href="#/product/${p.code}"><i style="background:${prod(p.code).color}"></i>${esc(p.name)}${n !== undefined ? `<em>${n}</em>` : ''}</a>`;
  }).join('')}</div>`;
}
// add a product, or rename / remove one that a worker added
function prodForm(code) {
  if (!requireWorker()) return;
  const m = modal({ title: code ? 'Edit product' : 'New product', sub: '',
    body: `<label class="f" for="npName">Product name</label><input class="inp" id="npName" maxlength="30" autocomplete="off" enterkeyhint="done" value="${code ? esc(prodName(code)) : ''}">
      ${code ? '<button type="button" class="btn np-del" id="npDel">Remove product</button>' : '<p class="small muted np-i">It gets its own page, target and Excel sheet. You add its process steps yourself. It is not part of the shipping sets.</p>'}`,
    foot: `<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" id="npSave">${code ? 'Save' : 'Add product'}</button>` });
  const inp = $('#npName', m), fresh = async () => { S.summary = null; await loadMeta(); renderNav(); };
  $('#npSave', m).onclick = once(async () => {
    const name = inp.value.trim(); if (!name) { toast('Please enter a name.', 'err'); return inp.focus(); }
    const r = await api('/api/products' + (code ? '/' + code : ''), { method: code ? 'PATCH' : 'POST', body: { name } });
    await fresh(); closeModal(); toast(code ? 'Saved' : `${r.name} added`);
    if (code) showProduct(code); else location.hash = '#/product/' + r.code;
  });
  inp.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); $('#npSave', m).click(); } };
  if (code) $('#npDel', m).onclick = async () => {
    const name = prodName(code);
    if (!await ask({ title: `Remove ${esc(name)}?`, message: 'The product and its process steps are removed. Its parts list stays in the inventory. A product that has units cannot be removed.', okText: 'Remove', danger: true })) return;
    await api('/api/products/' + code, { method: 'DELETE', body: {} });
    if (S.lastProduct === code) S.lastProduct = ''; await fresh(); closeModal(); toast(`${name} removed`); location.hash = '#/dashboard';
  };
  setTimeout(() => inp.focus(), 50);
}
async function showProduct(code) {
  const pc = prod(code);
  if (S.lastProduct !== code) S.listLimit = 500;
  S.lastProduct = code;
  const pUnits = fetchUnits(code), pBurn = api('/api/burnin?' + new URLSearchParams({ product: code, batch: viewBatchId() || '' }));
  pUnits.catch(() => { }); pBurn.catch(() => { });
  const seq = S.navSeq, sm = await api('/api/summary?' + bq()); // always fresh, so the status counts match the list
  if (seq !== S.navSeq) return;
  S.summary = sm;
  renderNav();
  const ps = S.summary.products.find(p => p.code === code) || { counts: {}, total: 0, steps: [] };
  view().innerHTML = `${batchBar()}
    ${prodSwitch(code)}
    <div class="page-h one"><div class="prod-ic" style="background:${pc.color};width:48px;height:48px;border-radius:13px;display:grid;place-items:center">${pc.icon}</div>
      <div><h1>${esc(prodName(code))}${ps.item_no ? ` <span class="prod-no mono">${esc(ps.item_no)}</span>` : ''}</h1><p class="ph-hide">${ps.total} units${ps.target ? ` · target ${ps.target} (${Math.max(0, ps.target - (ps.counts.Completed || 0) - (ps.counts.Shipped || 0))} more needed)` : ''} · ${ps.steps.length} process steps · click a unit to update its progress</p></div>
      <div class="sp"></div>
      <a class="btn hide-m" href="#/sequences/${code}">${IC.seq}Edit process</a>${coreProd(code) ? '' : `<button class="btn hide-m" data-act="editProd" data-p="${code}">${IC.edit}Edit product</button>`}
      ${isCurView() ? `<button class="btn pri lg" data-act="newUnits" data-p="${code}">${IC.plus}New ${esc(prodName(code))}</button>` : ''}<button class="btn ph-dots" data-act="prodMore" data-p="${code}" aria-label="More">${IC.more}</button></div>
    ${burnStep(ps) ? '<div class="card bi-card" id="biList"></div>' : ''}
    <div class="card">
      <div class="toolbar">
        <div class="chips">${['', ...STATUSES.filter(s => s !== 'Shipped' || ps.in_set || ps.counts[s])].map(s => `<button class="chip ${S.list.status === s ? 'on' : ''}" data-act="filterStatus" data-s="${s}">${s || 'All'} <span class="c">${s ? (ps.counts[s] || 0) : ps.total}</span></button>`).join('')}</div>
        <span class="grow"></span>
        <div class="search">${IC.search}<input class="inp" id="listQ" aria-label="Search serial or remark" placeholder="Search serial or remark…" value="${esc(S.list.q)}"></div><button class="btn ph-filt" type="button" data-act="phFilt" aria-label="Filter and sort"><svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 6h16M7 12h10M10 18h4"/></svg></button>
        <select class="inp ${S.list.step ? 'on' : ''}" id="listStep" aria-label="Process step" title="Show only units at this process step">
          <option value="">All processes</option>${(nos => ps.steps.map((st, i) => `<option value="${st.id}">At ${nos[i]}. ${esc(st.name)}</option>`).join(''))(stepNos(ps.steps))}</select>
        <select class="inp" id="listSort" aria-label="Sort">
          <option value="updated">Recently updated</option><option value="created">Newest first</option><option value="serial">Serial A–Z</option></select>
      </div>
      <div class="tbl-wrap" id="unitTable"><div class="empty">Loading…</div></div>
    </div>
    ${(ps.moved_out || []).length ? '<div class="card mv-out" id="movedOut"></div>' : ''}`;
  if ((ps.moved_out || []).length) loadMoved(code);
  $('#listSort').value = S.list.sort;
  $('#listStep').value = S.list.step || '';
  $('#listStep').onchange = e => { S.list.step = e.target.value; e.target.classList.toggle('on', !!S.list.step); loadUnits(code); };
  $('#listSort').onchange = e => { S.list.sort = e.target.value; loadUnits(code); };
  let tm; $('#listQ').oninput = e => { clearTimeout(tm); tm = setTimeout(() => { S.list.q = e.target.value; loadUnits(code); }, 250); };
  await Promise.all([loadUnits(code, pUnits), burnStep(ps) && loadBurnIn(code, burnStep(ps), pBurn)]);
}
// Burn In list: units of this product now at the Burn In step; ticking Burn In takes them off the list
const burnStep = ps => (ps.steps || []).find(s => s.name.trim().toLowerCase() === 'burn in');
async function loadBurnIn(code, st, pre) {
  const units = await (pre || api('/api/burnin?' + new URLSearchParams({ product: code, batch: viewBatchId() || '' })));
  const el = $('#biList'); if (!el) return;
  const typing = document.activeElement && document.activeElement.id === 'biScan';
  el.classList.toggle('shut', !units.length && !S.biOpen);
  el.innerHTML = `<div class="bi-h" data-act="biOpen"><div class="grow"><b>Burn In list <em class="ph-only">${units.length}</em></b><span class="muted small">${units.length ? `${units.length} unit${units.length > 1 ? 's' : ''} in burn in · tick Burn In when finished and it leaves the list` : 'Empty · scan a unit below when it goes into burn in'}</span></div>${units.length ? '' : `<i class="bi-chev ph-only">${IC.down}</i>`}</div>
    ${isCurView() ? `<form class="bi-scan" id="biForm" autocomplete="off"><input class="inp mono" id="biScan" aria-label="Scan a serial number into the Burn In list" placeholder="Scan serial no." enterkeyhint="go"><button class="btn cam-only" type="button" data-act="biCam" title="Scan with the camera">${IC.cam}</button><button class="btn bi-pick" type="button" data-act="biPick" data-p="${esc(code)}" title="Choose from the units waiting for Burn In">${IC.seq}<span>Choose</span></button><button class="btn pri" type="submit">Add</button></form>` : ''}
    ${units.length ? `<div class="bi-list">${units.map(u => {
      const other = (u.next_step || '').split(' / ').filter(n => n.trim() && n.trim().toLowerCase() !== 'burn in');
      const sn = u.serial, cut = Math.max(0, sn.length - 10);
      return `<div class="bi-row" data-act="openUnit" data-id="${u.id}"><span class="mono bi-sn">${sn.length > 10 ? `<span class="sn"><span class="sn-h">${esc(sn.slice(0, cut))}</span><span class="sn-m">${esc(sn.slice(cut, -6))}</span><b>${esc(sn.slice(-6))}</b></span>` : serTail(sn)}</span>
        <span class="bi-note small muted">Since ${esc(fmtT(u.added_at))} · ${esc(u.added_by || '')}${u.status === 'Failed' ? ' · <b style="color:var(--red)">Failed</b>' : other.length ? ' · ' + esc(other.join(', ')) + ' also not done' : ''}</span>
        ${isCurView() ? `<button class="btn sm ok" data-act="burnDone" data-id="${u.id}" data-s="${st.id}">${IC.check}Burn In done</button><button class="btn sm ghost" data-act="burnOff" data-id="${u.id}" title="Take off the list (scanned by mistake)">${IC.x}</button>` : ''}</div>`;
    }).join('')}</div>` : ''}`;
  const f = $('#biForm');
  if (f) {
    f.onsubmit = async e => {
      e.preventDefault();
      if (!requireWorker()) return;
      const inp = $('#biScan'), serial = inp.value.trim(); if (!serial) return;
      try {
        const r = await api('/api/burnin', { method: 'POST', body: { serial, product: code } });
        toast(`${r.serial} added to the Burn In list`, 'ok');
      } catch (err) { inp.select(); return; }
      await loadBurnIn(code, st); $('#biScan')?.focus();
    };
    if (typing) $('#biScan').focus();
  }
}
// choose units for the Burn In list: the ones whose next step is Burn In (or Burn In and another step both not done)
async function biPick(code) {
  if (!requireWorker()) return;
  const list = await api('/api/burnin/ready?' + new URLSearchParams({ product: code, batch: viewBatchId() || '' }));
  const m = modal({
    title: 'Add to the Burn In list', sub: list.length ? 'Units waiting for Burn In. Tick the ones going into burn in now.' : '',
    body: list.length ? `<div class="bp-tools"><label class="bp-all"><input type="checkbox" id="bpAll"> Select all</label><span class="muted small" id="bpN">0 selected</span></div>
      <div class="bp-list">${list.map(u => {
        const other = (u.next_step || '').split(' / ').filter(n => n.trim() && n.trim().toLowerCase() !== 'burn in');
        return `<label class="bp-row"><input type="checkbox" value="${esc(u.serial)}"><span class="mono bp-sn">${serTail(u.serial)}</span>
          <span class="small muted">${u.status === 'Failed' ? '<b style="color:var(--red)">Failed</b>' : other.length ? esc(other.join(', ')) + ' also not done' : 'Next: Burn In'}</span></label>`;
      }).join('')}</div>`
      : '<div class="bp-empty muted">No units are waiting for Burn In right now.</div>',
    foot: `<button class="btn" onclick="closeModal()">${list.length ? 'Cancel' : 'Close'}</button>${list.length ? '<button class="btn pri" id="bpGo" disabled>Add</button>' : ''}`,
  });
  if (!list.length) return;
  const boxes = [...m.querySelectorAll('.bp-list input')], go = $('#bpGo', m), all = $('#bpAll', m);
  const upd = () => {
    const n = boxes.filter(b => b.checked).length;
    $('#bpN', m).textContent = `${n} selected`; go.disabled = !n; go.textContent = n ? `Add ${n} to the list` : 'Add';
    all.checked = n === boxes.length; all.indeterminate = n > 0 && n < boxes.length;
    boxes.forEach(b => b.closest('.bp-row').classList.toggle('on', b.checked));
  };
  boxes.forEach(b => b.onchange = upd);
  all.onchange = () => { boxes.forEach(b => b.checked = all.checked); upd(); };
  go.onclick = async () => {
    go.disabled = true;
    let ok = 0;
    for (const b of boxes.filter(x => x.checked)) {
      try { await api('/api/burnin', { method: 'POST', body: { serial: b.value, product: code } }); ok++; } catch (e) { /* the message is shown */ }
    }
    closeModal();
    if (ok) toast(`${ok} unit${ok > 1 ? 's' : ''} added to the Burn In list`, 'ok');
    S.summary = null; route();
  };
}
function fetchUnits(code) {
  const limit = S.listLimit || 500;
  const qs = new URLSearchParams({ product: code, status: S.list.status, q: S.list.q, sort: S.list.sort, step: S.list.step || '', batch: viewBatchId() || '', limit, view: 'list' });
  return api('/api/units?' + qs).then(units => ({ units, limit }));
}
// units made in this batch that were moved to another one: not counted here, but still listed and one tap away
async function loadMoved(code) {
  const us = await api('/api/units?' + new URLSearchParams({ product: code, batch: viewBatchId() || '', moved: 1, view: 'list' })), el = $('#movedOut');
  if (!el) return;
  el.innerHTML = `<div class="card-h"><h3>Moved to another batch</h3><span class="small muted">Made here, counted in the other batch</span></div>
    ${us.map(u => `<button class="mv-u" data-act="openUnit" data-id="${u.id}"><span class="grow"><b class="mono">${esc(u.serial)}</b><small>Now in ${esc(u.batch_name || '')}</small></span>${pill(u.status)}</button>`).join('')}`;
}
async function loadUnits(code, pre) {
  const my = S.unitsSeq = (S.unitsSeq || 0) + 1;
  const { units, limit } = await (pre || fetchUnits(code));
  if (my !== S.unitsSeq) return; // a newer list (other product, filter or search) is on its way
  const el = $('#unitTable'); if (!el) return;
  if (!units.length) {
    el.innerHTML = S.list.q ? `<div class="empty"><b>No unit matches “${esc(S.list.q)}”</b><p>The search looks in every batch.</p></div>`
      : `<div class="empty"><div class="big">📦</div><b>No units here yet</b><p>${isCurView() ? `Scan a serial number or press “New ${esc(prodName(code))}” to start.` : `${esc(viewBatch().name || 'This batch')} has no ${esc(prodName(code))} units in this view.`}</p></div>`;
    return;
  }
  el.innerHTML = `<table class="t"><thead><tr><th>Serial No.</th><th>Status</th><th>Progress</th><th>Next step / Failed at</th><th>Last update</th></tr></thead><tbody>
    ${units.map(u => {
      const pct = u.total_count ? 100 * u.done_count / u.total_count : 0;
      const col = u.status === 'Failed' ? 'var(--red)' : u.status === 'Completed' || u.status === 'Shipped' ? 'var(--green)' : prod(code).color;
      return `<tr class="${u.status === 'Completed' || u.status === 'Shipped' ? 'u-ok' : ''}" data-act="openUnit" data-id="${u.id}"><td class="ser">${esc(u.serial)}${u.batch_id !== viewBatchId() ? ` <span class="pill bt-tag" title="This unit is in another batch">${esc(u.batch_name || '')}</span>` : ''}${u.home_name ? ` <span class="pill bt-tag" title="Made in another batch and moved here">From ${esc(u.home_name)}</span>` : ''}${u.work_order ? `<small class="u-wo"><span>Work order</span> ${esc(u.work_order)}</small>` : ''}</td>
        <td class="c-st">${pill(u.status)}</td><td class="c-prog"><div class="prog"><div class="bar"><i style="width:${pct}%;background:${col}"></i></div><span>${u.done_count}/${u.total_count}</span></div></td>
        <td class="c-next">${u.fail_step ? `<span class="fail-at">${IC.x}Failed at: ${esc(u.fail_step)}</span>${u.fail_remark || u.fail_value ? `<div class="fail-rmk">${u.fail_value ? `<b>${esc(u.fail_value)}</b>${u.fail_remark ? ' · ' : ''}` : ''}${u.fail_remark ? '“' + esc(u.fail_remark) + '”' : ''}</div>` : ''}` : u.next_step ? esc(u.next_step) : '<span class="faint">—</span>'}</td>
        <td class="small c-upd"><div>${esc(u.updated_by || u.created_by)}</div><div class="faint">${fmtT(u.updated_at || u.created_at)}</div></td></tr>`;
    }).join('')}</tbody></table>${units.length >= limit ? `<div class="list-more"><span>Showing the first ${limit} units.</span><button class="btn sm" data-act="listMore">Show 500 more</button></div>` : ''}`;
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
        ${woField('')}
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
      box.innerHTML = `<div class="row"><input class="inp mono" id="npScan" aria-label="Serial number" placeholder="Scan serial number…" autocomplete="off"><button class="btn" id="npAdd">Add</button><button class="btn cam-only" id="npCam" title="Scan with the camera">${IC.cam}Camera</button></div>`;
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
  $('#npSave', m).onclick = once(async () => {
    const pending = $('#npScan', m); if (pending && pending.value.trim()) { addSerial(pending.value); pending.value = ''; }
    if (!serials.length) return toast('Add at least one serial number', 'err');
    const r = await api('/api/units', { method: 'POST', body: { product, serials, remark: $('#npRemark', m).value, work_order: $('#woNo', m).value } });
    closeModal(); toast(`${serials.length} ${prodName(product)} unit${serials.length > 1 ? 's' : ''} created`);
    S.summary = null;
    if (location.hash !== '#/product/' + product) { S.keepDrawer = r.ids.length === 1; location.hash = '#/product/' + product; } else route();
    if (r.ids.length === 1) openUnit(r.ids[0]);
  });
  drawProd(); drawIn(); drawChips(); woPick(m);
}

// ------------------------------------------------------------------ unit drawer
async function openUnit(id, keepQueue = false, scanned = false) {
  S.scannedId = scanned ? id : null; // opened by scanning its QR (counts as "battery QR scanned" for the discharge check)
  showUnit(await api('/api/units/' + id), keepQueue);
}
// Slide the unit page in at once after a scan; it fills in when the details arrive
function showUnitLoading(serial) {
  S.queue = null; S.unitId = null;
  $('#drawer').innerHTML = `<div class="dr-head"><div class="dr-top"><div class="ring"><svg viewBox="0 0 58 58"><circle cx="29" cy="29" r="25" fill="none" stroke="#eef1f6" stroke-width="4.5"/></svg><b></b></div>
    <div class="grow"><div class="small muted">Opening…</div><h2>${esc(serial)}</h2></div>
    <button class="btn icon ghost" data-act="closeDrawer" title="Close">${IC.x}</button></div></div>
    <div class="dr-body"><div class="loading-steps">${'<i></i>'.repeat(4)}</div></div>`;
  $('#drawerWrap').classList.add('open');
}
function showUnit(d, keepQueue = false) {
  if (!keepQueue) S.queue = null;
  S.unitId = d.unit.id; S.editing.clear(); S.drawerTab = 'steps';
  S.unit = d; renderDrawer();
  $('#drawerWrap').classList.add('open');
}
// Go through a list of units one by one (e.g. all failed units): 1 of 3, Next ›
async function openQueue(title, units) {
  if (!units.length) return toast('No units to show', 'err');
  S.queue = { title, ids: units.map(u => u.id), i: 0 };
  await openUnit(S.queue.ids[0], true);
}
async function queueStep(d) {
  const q = S.queue; if (!q) return;
  q.i = (q.i + d + q.ids.length) % q.ids.length;
  await openUnit(q.ids[q.i], true);
  $('.dr-body') && ($('.dr-body').scrollTop = 0);
}
function closeDrawer() {
  S.queue = null;
  $('#drawerWrap').classList.remove('open'); S.unitId = null;
  if (S.dirty || Date.now() - (S.pageAt || 0) > 30000) refreshPage(); // nothing changed: the page stays exactly as it was
  if (!isTouch()) setTimeout(() => $('#scanInput').focus(), 50);
}
// rebuild the current page with fresh data, staying at the same scroll position
async function refreshPage() {
  S.dirty = false;
  const tw = $('#unitTable'), keep = [view().scrollTop, window.scrollY, tw ? tw.scrollTop : 0];
  S.summary = null;
  await route();
  view().scrollTop = keep[0]; window.scrollTo(0, keep[1]);
  const t2 = $('#unitTable'); if (t2) t2.scrollTop = keep[2];
}
function renderDrawer() {
  const { unit: u, steps, history, set: uset, batch: ub } = S.unit;
  const pc = prod(u.product);
  const pct = u.total_count ? u.done_count / u.total_count : 0;
  const col = u.status === 'Failed' ? '#dc2626' : pct === 1 ? '#059669' : pc.color;
  const C = 2 * Math.PI * 25;
  const locked = u.state === 'scrapped' || u.state === 'shipped' || (ub && ub.status === 'Closed');
  const banner = {
    'Failed': ['red', IC.alert, `FAILED at: <b>${esc(u.fail_step || '')}</b>. Fix the problem and press “Retest” on that step.`],
    'On Hold': ['amber', IC.alert, 'This unit is ON HOLD. Press “Resume” to continue work.'],
    'Scrapped': ['gray', IC.x, 'This unit is SCRAPPED. Records are locked.'],
    'Shipped': ['teal', IC.box, `Shipped ${fmtT(u.shipped_at)}${u.ship_ref ? ' · Ref: ' + esc(u.ship_ref) : ''}. Records are locked.`],
    'Completed': ['green', IC.check, `All steps done and passed · completed ${fmtT(u.completed_at)}.${(S.meta?.products.find(p => p.code === u.product) || {}).in_set ? ' Ready.' : ''}`],
  }[u.status];
  const q = S.queue;
  $('#drawer').innerHTML = `
    ${q ? `<div class="q-bar"><span class="grow"><b>${esc(q.title)}</b> · ${q.i + 1} of ${q.ids.length}</span>
      ${q.ids.length > 1 ? `<button class="btn sm" data-act="queuePrev">‹ Prev</button><button class="btn sm pri" data-act="queueNext">Next ›</button>` : ''}</div>` : ''}
    <div class="dr-head">
      <div class="dr-top">
        <div class="ring"><svg viewBox="0 0 58 58"><circle cx="29" cy="29" r="25" fill="none" stroke="#eef1f6" stroke-width="4.5"/><circle cx="29" cy="29" r="25" fill="none" stroke="${col}" stroke-width="4.5" stroke-linecap="round" stroke-dasharray="${C * pct} ${C}"/></svg><b>${Math.round(pct * 100)}<small>%</small></b></div>
        <div class="grow"><div class="row"><span class="small" style="color:${pc.color};font-weight:700;text-transform:uppercase;letter-spacing:.08em">${esc(prodName(u.product))}</span>${pill(u.status)}</div>
          <h2>${esc(u.serial)}</h2></div>
        ${ub && ub.status === 'Closed' ? '' : `<button class="btn icon ghost ph-dots" data-act="unitMore" aria-label="More">${IC.more}</button>`}<button class="btn icon ghost" data-act="closeDrawer" title="Close (Esc)">${IC.x}</button>
      </div>
      <div class="dr-meta"><span>Steps <b>${u.done_count}/${u.total_count}</b></span>${u.work_order ? `<span>Work order <b>${esc(u.work_order)}</b></span>` : ub && ub.status === 'Closed' ? '' : '<button class="dr-wo" data-act="editUnit">Add work order number</button>'}<span class="ph-hide">Created <b>${fmtT(u.created_at)}</b> by <b>${esc(u.created_by)}</b></span>
        ${u.remark ? `<span>Remark <b>${esc(u.remark)}</b></span>` : ''}</div>
      ${uset ? `<div class="dr-set on">${IC.ship}<span class="grow">${uset.status === 'Shipped' ? 'Shipped in set' : 'In set'} <b>${esc(uset.set_no)}</b>${uset.serial ? ` <span class="ser small">· ${esc(uset.serial)}</span>` : ''}${u.status === 'Failed' && uset.status !== 'Shipped' ? '<small class="dr-set-fail">Failed: retest it, or replace it in the set</small>' : ''}</span><button class="btn sm pri" data-act="openSet" data-id="${uset.id}">Open set</button></div>`
        : (S.meta?.products.find(p => p.code === u.product) || {}).in_set ? `<div class="dr-set">${IC.ship}<span class="grow">Not in a set yet</span></div>` : ''}
      ${ub && (!ub.current || S.unit.home || moveTo(ub).length) ? `<div class="dr-set ${ub.current && !S.unit.home ? '' : 'dr-bt'}">${IC.layers}<span class="grow">${ub.status === 'Closed' ? 'In closed batch' : 'In batch'} <b>${esc(ub.name)}</b>${ub.status === 'Closed' ? ' · <span>read-only</span>' : ''}${S.unit.home ? `<small class="bt-from">Made in ${esc(S.unit.home.name)}</small>` : ''}${u.set_id && u.state !== 'shipped' && moveTo(ub).length ? '<small class="bt-from">To move it, take it out of the set first</small>' : ''}</span>
        ${u.state !== 'shipped' && u.state !== 'scrapped' && !u.set_id && moveTo(ub).length ? `<button class="btn sm" data-act="moveUnitBatch">${moveTo(ub).length === 1 ? `Move to ${esc(moveTo(ub)[0].name)}` : 'Move to another batch'}</button>` : ''}</div>` : ''}
      ${drDischarge(u, uset)}
      ${S.unit.photos ? `<div class="dr-set dr-ph ${S.unit.photos.n ? 'on' : ''}">${IC.cam}<span class="grow">Outside photos <b>${S.unit.photos.n} / ${S.unit.photos.of}</b>${S.unit.photos.check && !locked ? `<small class="ph-chk"><span>Not saved yet</span>: ${S.unit.photos.check}</small>` : ''}</span>${S.unit.photos.n || !locked ? `<a class="btn sm" href="/unit3d/${u.id}">${S.unit.photos.check && !locked ? 'Check photos' : S.unit.photos.n ? 'View in 3D' : 'Add photos'}</a>` : ''}</div>` : ''}
      <div class="dr-actions ${u.state === 'active' ? 'hide-m' : ''}">
        ${ub && ub.status === 'Closed' ? '<span class="small muted">Closed batch · read-only</span>' : `<button class="btn sm" data-act="editUnit">${IC.edit}Edit details</button>
        ${u.state !== 'active' ? `<button class="btn sm" data-act="setState" data-state="active">${u.state === 'hold' ? 'Resume' : 'Reactivate'}</button>` : ''}
        ${u.state !== 'scrapped' && u.state !== 'shipped' ? `<button class="btn sm ghost dr-scrap" style="color:var(--red)" data-act="setState" data-state="scrapped">Scrap</button>` : ''}`}
      </div>
      <div class="tabs"><button class="tab ${S.drawerTab === 'steps' ? 'on' : ''}" data-act="drTab" data-t="steps">Process checklist</button>
        <button class="tab ${S.drawerTab === 'hist' ? 'on' : ''}" data-act="drTab" data-t="hist">History (${history.length})</button></div>
    </div>
    <div class="dr-body">
      ${banner ? `<div class="banner ${banner[0]}">${banner[1]}<span>${banner[2]}</span></div>` : ''}
      ${S.drawerTab === 'steps'
        ? `<div class="steps">${stepList(steps, u, locked)}</div>`
        : `<div class="card"><div class="card-b hist">${history.map(h => `<div class="hist-i"><div class="t">${esc(h.ts)}<br><b style="color:var(--ink)">${esc(h.worker)}</b></div><div><b>${esc(h.action)}</b><div class="muted">${esc(h.detail)}</div></div></div>`).join('') || '<div class="empty">No history</div>'}</div></div>`}
    </div>`;
  bindStepForms();
  // PC: the cursor goes back to the scan box, so the next label scanned opens that unit and is never typed into
  // a step by accident (click a step's box first to type or scan a value into it). Phones: no keyboard pops up.
  if (!isTouch()) setTimeout(() => { const a = document.activeElement; if (!a || !a.closest('.step-form, .modal, #camWrap')) $('#scanInput').focus(); }, 60);
}
function limitText(s) {
  const lo = num(s.min), hi = num(s.max), u = s.unit ? ' ' + esc(s.unit) : '';
  if (lo !== null && hi !== null) return `Limit ${fmtN(lo)} – ${fmtN(hi)}${u}`;
  if (lo !== null) return `Limit ≥ ${fmtN(lo)}${u}`;
  if (hi !== null) return `Limit ≤ ${fmtN(hi)}${u}`;
  return '';
}
const fmtSize = b => b < 1024 ? b + ' B' : b < 1048576 ? Math.round(b / 1024) + ' KB' : (b / 1048576).toFixed(1) + ' MB';
// Files attached to a step (any type). Pictures and PDFs open in the browser; other files download.
const FTYPE = { pdf: '#dc2626', xls: '#16a34a', xlsx: '#16a34a', csv: '#16a34a', doc: '#2563eb', docx: '#2563eb', ppt: '#ea580c', pptx: '#ea580c', zip: '#64748b', rar: '#64748b', txt: '#475569' };
function stepFiles(s, locked) {
  const files = s.files || [];
  if (!files.length) return locked ? '' : `<div class="step-files sf-none"><button class="att-add" data-act="attachFile" data-id="${s.step_id}">${IC.clip}Attach file</button></div>`;
  return `<div class="step-files"><div class="sf-h"><span>${IC.clip}Attachments <b>${files.length}</b></span>
      ${locked ? '' : `<button class="att-add" data-act="attachFile" data-id="${s.step_id}">${IC.plus}Add</button>`}</div>
    <div class="sf-list">${files.map(f => {
      const isImg = /^image\/(png|jpe?g|gif|webp)$/i.test(f.mime || ''), x = (f.name.includes('.') ? f.name.split('.').pop() : 'file').slice(0, 4).toLowerCase();
      const thumb = isImg ? `<img src="/api/files/${f.id}?thumb=1" alt="" loading="lazy">` : `<b style="background:${FTYPE[x] || '#64748b'}">${esc(x.toUpperCase())}</b>`;
      return `<div class="sf-i"><a href="/api/files/${f.id}" target="_blank" rel="noopener"><span class="sf-t">${thumb}</span>
        <span class="sf-n"><span>${esc(f.name)}</span><small>${f.result ? `<em class="sf-res ${f.result}">${f.result}</em>` : ''}${fmtSize(f.size || 0)} · ${esc(f.uploaded_by)} · ${fmtT(f.uploaded_at)}</small></span></a>
        ${locked ? '' : `<button data-act="delFile" data-id="${f.id}" title="Remove file" aria-label="Remove ${esc(f.name)}">${IC.x}</button>`}</div>`;
    }).join('')}</div></div>`;
}
// open and failed steps first, so the next one is in view when the page opens; finished steps after them
function stepList(steps, u, locked) {
  const nos = stepNos(steps), all = steps.map((s, i) => ({ html: stepCard(s, nos[i], u, locked), done: !s.applies || (s.done && s.result !== 'FAIL') }));
  const open = all.filter(x => !x.done), done = all.filter(x => x.done), h = (t, l) => `<div class="st-h">${t} <b>${l.length}</b></div>`;
  if (locked || !open.length || !done.length) return all.map(x => x.html).join('');
  return h('To do', open) + open.map(x => x.html).join('') + h('Finished', done) + done.map(x => x.html).join('');
}
function stepCard(s, i, u, locked) {
  const editing = S.editing.has(s.step_id);
  const isNext = (u.next_steps ? u.next_steps.includes(',' + s.step_id + ',') : u.next_step_id === s.step_id) && !locked && !u.fail_step;
  const cls = ['step', !s.applies ? 'na' : '', s.done && s.result === 'FAIL' ? 'fail' : s.done ? 'done' : '', isNext ? 'next' : ''].join(' ');
  const lim = limitText(s);
  let out = `<div class="${cls}" data-step="${s.step_id}"><div class="num">${s.done ? (s.result === 'FAIL' ? '✕' : s.result === 'N/A' ? '–' : '✓') : i}</div><div>
    <div class="step-name" ${s.done && s.result !== 'FAIL' && !editing ? 'data-act="stepOpen"' : ''}>${esc(s.name)}${(s.files || []).length ? `<span class="st-clip ph-only">${IC.clip}${s.files.length}</span>` : ''}${s.done && s.result !== 'FAIL' && !editing ? `<i class="st-chev ph-only">${IC.down}</i>` : ''}<span class="kind k-type">${KIND[s.kind].label}</span>${!s.applies ? '<span class="kind">not required</span>' : ''}${isNext ? '<span class="kind" style="color:var(--blue);border-color:#bcd0ff">next</span>' : ''}</div>
    ${s.instructions ? `<div class="step-ins">${esc(s.instructions)}</div>` : ''}${lim ? `<div class="step-lim">${lim}</div>` : ''}`;
  if (s.done && !editing) {
    const shown = s.result === 'N/A' || (s.kind === 'check' && s.result === 'FAIL') ? '' : s.kind === 'check' ? '<span style="color:var(--green)">Done</span>' : s.kind === 'passfail' ? '' : `${esc(s.value)}${s.unit ? ' <span class="muted" style="font-weight:500">' + esc(s.unit) + '</span>' : ''}`;
    out += `<div class="step-done">${shown ? `<span class="val">${shown}</span>` : ''}${s.result ? `<span class="res ${s.result === 'N/A' ? 'NA' : s.result}">${s.result}</span>` : ''}
      ${s.attempts > 1 ? `<span class="att">Attempt ${s.attempts}</span>` : ''}${s.pending ? '<span class="pend">Waiting to send</span>' : ''}
      <span class="by">by <b>${esc(s.done_by)}</b> · ${fmtT(s.done_at)}${s.remark ? ' · “' + esc(s.remark) + '”' : ''}</span><span class="sp"></span>
      ${locked ? '' : `<span class="sd-btns"><button class="btn sm ${s.result === 'FAIL' ? 'pri' : ''}" data-act="retest" data-id="${s.step_id}">${s.result === 'FAIL' ? 'Retest' : 'Redo'}</button>
      <button class="btn sm ghost sd-undo" data-act="undoStep" data-id="${s.step_id}" title="Un-tick this step" aria-label="Un-tick this step">${IC.undo}</button></span>`}</div>`;
  } else if (!locked && s.applies) {
    if (!s.done && s.name.trim().toLowerCase() === 'burn in') out += S.unit.burnin
      ? `<div class="bi-on">In burn in since <b>${esc(fmtT(S.unit.burnin.added_at))}</b> · ${esc(S.unit.burnin.added_by || '')}</div>`
      : `<button class="btn bi-start" type="button" data-act="burnStart">Start burn in (add to Burn In list)</button>`;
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
  return out + stepFiles(s, locked) + '</div></div>';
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
      if (!requireWorker() || f.dataset.busy) return;
      const value = e.submitter?.dataset.v || f.querySelector('[name=value]')?.value || '';
      const remark = '';
      const sid = +f.dataset.id;
      f.dataset.busy = 1; f.classList.add('busy');
      let d;
      try { d = await api(`/api/units/${S.unitId}/steps/${sid}`, { method: 'POST', body: { value, remark, done: true } }); }
      finally { delete f.dataset.busy; f.classList.remove('busy'); }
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
      ${woField(u.work_order)}
      <div class="full"><label class="f">Remark</label><input class="inp" id="euRemark" value="${esc(u.remark)}"></div></div>`,
    foot: `<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" id="euSave">Save changes</button>`,
  });
  woPick(m);
  $('#euSave', m).onclick = once(async () => {
    await api('/api/units/' + u.id, { method: 'PATCH', body: { serial: $('#euSerial', m).value, remark: $('#euRemark', m).value, work_order: $('#woNo', m).value } });
    closeModal(); toast('Unit updated'); openUnit(u.id, true); if (location.hash === '#/workorders') showUnitWos();
  });
}
async function setState(state) {
  if (!requireWorker()) return;
  const u = S.unit.unit;
  const body = { state };
  if (state === 'scrapped') {
    const r = await ask({ title: `Scrap ${esc(u.serial)}?`, message: 'The unit will be locked. You can reactivate it later if needed.', input: { label: 'Reason', placeholder: 'e.g. cell damaged' }, okText: 'Scrap unit', danger: true, required: true });
    if (!r) return; body.reason = r;
  }
  await api('/api/units/' + u.id, { method: 'PATCH', body });
  toast('Status updated'); openUnit(u.id, true);
}

// ------------------------------------------------------------------ camera scanner (live QR, phones / tablets)
// Reads QR codes from the live camera. Two readers work together:
//  1. on the phone itself (built-in detector on Android, jsQR everywhere) - instant, no internet needed
//  2. the Seakuda program on the laptop (stronger reader) - gets only the small square around the QR code
const CAM = { stream: null, timer: null, on: false, stats: null, ctl: null };
const isTouch = () => matchMedia('(pointer:coarse)').matches || innerWidth < 900;
const liveCamOK = () => !!(window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia);

async function decodeBlob(blob, timeoutMs = 15000) {
  const fd = new FormData(); fd.append('image', blob, 'scan.jpg');
  const ctl = CAM.ctl = new AbortController(); const timer = setTimeout(() => ctl.abort(), timeoutMs);
  let r;
  try { r = await fetch('/api/decode', { method: 'POST', body: fd, signal: ctl.signal }); }
  catch (e) { throw new Error(e.name === 'AbortError' ? 'timeout' : 'no connection'); }
  finally { clearTimeout(timer); }
  const d = await r.json().catch(() => ({}));
  if (r.status === 401 && d.login) { location.href = '/login'; throw new Error('login'); }
  if (!r.ok) throw new Error(d.error || `Reader error (${r.status})`);
  return d.text || null;
}
function scanReport(stage, detail = '') { // tells the laptop how a scan went (for fixing problems)
  try { fetch('/api/scan/report', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ stage, detail: String(detail) }) }).catch(() => { }); } catch (e) { }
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
// Sharpen a canvas in place (helps slightly blurry QR codes)
function sharpen(canvas) {
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  const W = canvas.width, H = canvas.height, src = ctx.getImageData(0, 0, W, H), d = src.data;
  const out = ctx.createImageData(W, H), o = out.data;
  for (let y = 1; y < H - 1; y++) for (let x = 1; x < W - 1; x++) {
    const i = (y * W + x) * 4;
    for (let c = 0; c < 3; c++) {
      const v = 5 * d[i + c] - d[i + c - 4] - d[i + c + 4] - d[i + c - W * 4] - d[i + c + W * 4];
      o[i + c] = v < 0 ? 0 : v > 255 ? 255 : v;
    }
    o[i + 3] = 255;
  }
  ctx.putImageData(out, 0, 0);
  return canvas;
}
// How sharp is the picture? (average edge strength relative to contrast; low = blurry / out of focus)
function sharpness(canvas) {
  const W = canvas.width, H = canvas.height, d = canvas.getContext('2d', { willReadFrequently: true }).getImageData(0, 0, W, H).data;
  let g = 0, n = 0, sum = 0, sum2 = 0;
  for (let y = 2; y < H - 2; y += 2) for (let x = 2; x < W - 2; x += 2) {
    const i = (y * W + x) * 4, v = d[i + 1];
    g += Math.abs(v - d[i + 9]) + Math.abs(v - d[i + 1 + W * 8]); sum += v; sum2 += v * v; n++;
  }
  const mean = sum / n, sd = Math.sqrt(Math.max(1, sum2 / n - mean * mean));
  return (g / n) / sd;
}
function jsqrRead(canvas) {
  if (!window.jsQR) return null;
  const img = canvas.getContext('2d', { willReadFrequently: true }).getImageData(0, 0, canvas.width, canvas.height);
  const r = window.jsQR(img.data, canvas.width, canvas.height, { inversionAttempts: 'dontInvert' });
  return r && r.data ? r.data.trim() : null;
}
function stopCamera() {
  // free the (slow) connection at once: cancel any picture still uploading, send the scan record later
  if (CAM.ctl) { try { CAM.ctl.abort(); } catch (e) { } CAM.ctl = null; }
  if (CAM.stats && CAM.stats.frames) { const rep = JSON.stringify(CAM.stats); setTimeout(() => scanReport('live', rep), 5000); }
  CAM.stats = null; CAM.on = false; clearTimeout(CAM.timer);
  if (CAM.stream) CAM.stream.getTracks().forEach(t => t.stop());
  CAM.stream = null;
  const w = $('#camWrap'); if (w) w.remove();
}
// continuous = keep the camera open and report every new code (used to register many units in a row)
async function cameraScan({ title = 'Scan QR code', continuous = false, onCode }) {
  if (!liveCamOK()) { toast('The camera only works on the https:// address of Seakuda.', 'err'); return; }
  stopCamera();
  const w = document.createElement('div');
  w.id = 'camWrap'; w.className = 'cam-wrap';
  w.innerHTML = `<div class="cam-top"><b>${esc(title)}</b><span class="grow"></span><button class="cam-x" id="camClose" title="Close">✕</button></div>
    <div class="cam-view" id="camView"><video id="camVid" playsinline muted autoplay></video><div class="cam-frame"><i id="camBox"></i></div></div>
    <div class="cam-bottom">
      <div class="cam-msg" id="camMsg">Starting camera…</div>
      <div class="cam-hint">Hold the phone about 20 cm away and fit the QR code inside the square.</div>
      ${continuous ? '<div class="cam-got" id="camGot"></div>' : ''}
      <div class="cam-btns"><div class="seg cam-zoom" id="camZoom" hidden></div><button class="btn" id="camTorch" hidden>💡 Light</button>
      ${continuous ? '<button class="btn pri" id="camDone">Done</button>' : ''}</div>
    </div>`;
  document.body.appendChild(w);
  const vid = $('#camVid', w), msg = $('#camMsg', w), view = $('#camView', w), box = $('#camBox', w);
  $('#camClose', w).onclick = stopCamera;
  if (continuous) $('#camDone', w).onclick = stopCamera;
  try {
    // Full HD: enough detail for the QR code inside the square, and light enough for the phone to read fast
    CAM.stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: { ideal: 'environment' }, width: { ideal: 1920 }, height: { ideal: 1080 } } });
  } catch (e) {
    stopCamera();
    toast(e.name === 'NotAllowedError' ? 'Camera permission was blocked. Allow the camera for this site in the browser settings.' : 'Cannot open the camera: ' + (e.message || e.name), 'err');
    scanReport('live-error', e.name + ' ' + (e.message || ''));
    return;
  }
  if (!document.body.contains(w)) { CAM.stream.getTracks().forEach(t => t.stop()); CAM.stream = null; return; }
  vid.srcObject = CAM.stream; CAM.on = true;
  vid.play().catch(() => { });
  msg.textContent = 'Looking for the QR code…';
  const track = CAM.stream.getVideoTracks()[0];
  const caps = track.getCapabilities ? track.getCapabilities() : {};
  const st = CAM.stats = { res: '', frames: 0, phoneReader: '', sent: 0, laptopOk: 0, laptopErr: 0, found: null, zoom: caps.zoom ? `${caps.zoom.min}-${caps.zoom.max}` : 'no', maxRes: caps.width ? `${caps.width.max}x${caps.height.max}` : '?', sharp: [] };
  try { if ((caps.focusMode || []).includes('continuous')) await track.applyConstraints({ advanced: [{ focusMode: 'continuous' }] }); } catch (e) { }
  // Zoom (where the phone allows it): lets you hold the phone further away, where it can focus
  if (caps.zoom && caps.zoom.max >= 1.5) {
    const zb = $('#camZoom', w); const levels = [1, 2, 3].filter(z => z >= caps.zoom.min && z <= caps.zoom.max);
    const setZoom = z => { track.applyConstraints({ advanced: [{ zoom: z }] }).catch(() => { }); zb.querySelectorAll('button').forEach(b => b.classList.toggle('on', +b.dataset.z === z)); };
    zb.innerHTML = levels.map(z => `<button data-z="${z}">${z}×</button>`).join(''); zb.hidden = false;
    zb.onclick = e => { const b = e.target.closest('button'); if (b) setZoom(+b.dataset.z); };
    setZoom(levels.includes(2) ? 2 : levels[0]);
  }
  if (caps.torch) {
    let lit = false; const tb = $('#camTorch', w); tb.hidden = false;
    tb.onclick = () => { lit = !lit; track.applyConstraints({ advanced: [{ torch: lit }] }).catch(() => { }); tb.classList.toggle('pri', lit); };
  }
  let detector = null;
  try {
    if ('BarcodeDetector' in window && (await BarcodeDetector.getSupportedFormats()).includes('qr_code')) detector = new BarcodeDetector({ formats: ['qr_code'] });
  } catch (e) { detector = null; }
  st.phoneReader = [detector ? 'detector' : '', window.jsQR ? 'jsQR' : ''].filter(Boolean).join('+') || 'none';
  const seen = new Set(); let last = '', lastAt = 0;
  const hit = text => {
    text = (text || '').trim(); if (!text || !CAM.on) return;
    if (text === last && Date.now() - lastAt < 2500) return;
    last = text; lastAt = Date.now();
    if (continuous && seen.has(text.toLowerCase())) { msg.textContent = `Already added: ${text}`; return; }
    beep(); st.found = text;
    if (!continuous) { stopCamera(); onCode(text); return; }
    seen.add(text.toLowerCase());
    const ok = () => { if (!CAM.on) return; msg.innerHTML = `<span class="cam-ok">✓ ${esc(text)}</span> — scan the next one`; $('#camGot', w).insertAdjacentHTML('afterbegin', `<span class="schip">${esc(text)}</span>`); };
    const r = onCode(text); // may return a promise: then wait for the server's answer before showing ✓
    if (r && r.then) {
      msg.textContent = `Checking ${text}…`;
      r.then(ok, e => { seen.delete(text.toLowerCase()); if (CAM.on) msg.innerHTML = `<span class="cam-bad">✕ ${esc(e && e.message || 'Not accepted: ' + text)}</span>`; });
    } else ok();
  };
  // The part of the video inside the on-screen square (plus a margin), at full camera detail
  const crop = document.createElement('canvas'), full = document.createElement('canvas'), up = document.createElement('canvas');
  const squareInVideo = () => {
    const VW = vid.videoWidth, VH = vid.videoHeight, vr = view.getBoundingClientRect(), br = box.getBoundingClientRect();
    const scale = Math.max(vr.width / VW, vr.height / VH); // object-fit: cover
    const side = Math.min(VW, VH, Math.round(br.width * 1.15 / scale)); // the square plus a small margin
    return { x: Math.round((VW - side) / 2), y: Math.round((VH - side) / 2), side };
  };
  let inflight = false, lastSent = 0, n = 0, blurrySince = 0, firstAt = 0, busyMs = 0;
  const t0 = performance.now();
  const loop = async () => {
    if (!CAM.on) return;
    if (vid.readyState >= 2 && vid.videoWidth) {
      const f0 = performance.now(); if (!firstAt) { firstAt = f0; st.msToFirstFrame = Math.round(f0 - t0); }
      n++; st.frames = n; st.res = `${vid.videoWidth}x${vid.videoHeight}`;
      let text = null;
      try {
        const q = squareInVideo();
        const cs = Math.min(q.side, 800);
        crop.width = crop.height = cs;
        crop.getContext('2d', { willReadFrequently: true }).drawImage(vid, q.x, q.y, q.side, q.side, 0, 0, cs, cs);
        if (detector) { try { const r = await detector.detect(vid); text = r.length ? r[0].rawValue : null; } catch (e) { detector = null; } }
        if (!text) text = jsqrRead(crop);
        if (!text && n % 4 === 2 && window.jsQR) { // sharpened copy for slightly blurry codes
          up.width = up.height = cs;
          up.getContext('2d', { willReadFrequently: true }).drawImage(crop, 0, 0);
          text = jsqrRead(sharpen(up));
        }
        if (n % 6 === 0) { // blur warning: iPhones can't focus closer than ~15-20 cm
          const sh = sharpness(crop); if (st.sharp.length < 40) st.sharp.push(Math.round(sh * 100) / 100);
          if (sh < 0.17) { blurrySince = blurrySince || Date.now(); if (Date.now() - blurrySince > 1200 && !st.found) msg.textContent = 'Picture is blurry — move the phone a little further away'; }
          else if (blurrySince) { blurrySince = 0; msg.textContent = 'Looking for the QR code…'; }
        }
        if (!text && n % 8 === 5) { // whole picture now and then, in case the QR code is outside the square
          const sc = Math.min(1, 640 / Math.max(vid.videoWidth, vid.videoHeight));
          full.width = Math.round(vid.videoWidth * sc); full.height = Math.round(vid.videoHeight * sc);
          full.getContext('2d', { willReadFrequently: true }).drawImage(vid, 0, 0, full.width, full.height);
          text = jsqrRead(full);
        }
        busyMs += performance.now() - f0; st.avgFrameMs = Math.round(busyMs / n);
        if (text) { st.msToFound = Math.round(performance.now() - t0); return hit(text), CAM.on && (CAM.timer = setTimeout(loop, 150)); }
        // laptop reader: only after 1.5 s without luck on the phone (so it never slows a quick scan), one small picture at a time
        if (!inflight && performance.now() - firstAt > 1500 && Date.now() - lastSent > 400) {
          inflight = true; lastSent = Date.now(); st.sent++;
          const us = Math.min(cs, 480); const upc = document.createElement('canvas'); upc.width = upc.height = us;
          upc.getContext('2d').drawImage(crop, 0, 0, us, us);
          upc.toBlob(b => {
            if (!b) { inflight = false; return; }
            decodeBlob(b, 8000).then(t => { st.laptopOk++; if (t) hit(t); })
              .catch(e => { st.laptopErr++; if (st.laptopErr === 5 && !st.found && CAM.on) msg.textContent = 'Slow connection to Seakuda — keep the QR code steady in the square…'; })
              .finally(() => { inflight = false; });
          }, 'image/jpeg', 0.7);
        }
      } catch (e) { /* keep trying */ }
    }
    if (CAM.on) CAM.timer = setTimeout(loop, 40);
  };
  loop();
}

// ------------------------------------------------------------------ scanner / global search
async function scan(serial) {
  serial = serial.trim(); if (!serial) return;
  const t0 = performance.now();
  const d = await api('/api/lookup?detail=1&serial=' + encodeURIComponent(serial));
  const ms = Math.round(performance.now() - t0);
  $('#scanInput').value = '';
  if (d && d.bom) { // a product number: that product's parts list
    $('#drawerWrap').classList.remove('open'); S.unitId = null; S.invView = 'bom';
    if (location.hash !== '#/inventory') location.hash = '#/inventory'; else showInventory();
    toast(`${d.name} - parts list`); setTimeout(() => bomOpen(d.bom), 600); return;
  }
  if (d && d.part_id) { // the part number of something in the store
    $('#drawerWrap').classList.remove('open'); S.unitId = null;
    if (location.hash !== '#/inventory') location.hash = '#/inventory';
    return openPart(d.part_id);
  }
  if (d && d.which_part) {
    $('#drawerWrap').classList.remove('open'); S.unitId = null;
    if (location.hash !== '#/inventory') location.hash = '#/inventory';
    return pickPart(d.which_part, d.part_no);
  }
  if (d && d.set_id) { // the serial number of a set
    $('#drawerWrap').classList.remove('open'); S.unitId = null;
    location.hash = '#/shipping/' + d.set_id; toast('Set ' + d.set_no); return;
  }
  if (d) {
    if (d.unit) { S.scannedId = d.unit.id; showUnit(d); } else await openUnit(d.id, false, true); // (older server without detail)
    const total = Math.round(performance.now() - t0);
    if (isTouch()) setTimeout(() => scanReport('open', `lookup ${ms} ms, total ${total} ms`), 3000); // open the unit first (one request), then load the product list behind it
    const pc = (d.unit || d).product;
    if (location.hash !== '#/product/' + pc) { S.keepDrawer = true; location.hash = '#/product/' + pc; }
  } else {
    if (!S.unitId) $('#drawerWrap').classList.remove('open');
    const ok = await ask({ title: 'Serial number not found', message: `“${esc(serial)}” is not registered yet. Register it as a new unit?`, okText: 'Register new unit' });
    if (ok) newUnits(null, serial);
  }
}
$('#scanInput').addEventListener('keydown', e => { if (e.key === 'Enter') scan(e.target.value); });

// ------------------------------------------------------------------ failure analysis: which process steps fail most
const PERIODS = [['1', 'Today'], ['7', '7 days'], ['30', '30 days'], ['', 'All time']];
async function showAnalysis() {
  const days = S.anDays ?? '';
  const seq = S.navSeq, [d, sm] = await Promise.all([api('/api/analysis?days=' + days + '&' + bq()), api('/api/summary?' + bq())]);
  if (seq !== S.navSeq) return;
  const fpy = Object.fromEntries(sm.products.map(p => [p.code, p]));
  d.products.forEach(p => { const x = fpy[p.code] || {}; p.fpy = x.first_pass_yield ?? null; p.done_today = x.completed_today || 0; p.new_today = x.created_today || 0; });
  const period = PERIODS.find(p => p[0] === days)[1].toLowerCase();
  view().innerHTML = `${batchBar()}
    <div class="page-h"><div><h1>Failure analysis</h1><p class="ph-hide">How many times each process step has failed${days ? ' · ' + (days === '1' ? 'today' : 'last ' + period) : ''}. Click a bar to see the serial numbers.</p></div>
      <div class="sp"></div><div class="seg">${PERIODS.map(([v, l]) => `<button class="${v === days ? 'on' : ''}" data-act="anDays" data-d="${v}">${l}</button>`).join('')}</div></div>
    <div class="an-grid">${d.products.map(p => anCard(p, days)).join('')}</div>`;
}
function anCard(p, days) {
  const pc = prod(p.code), max = Math.max(1, ...p.steps.map(s => s.fails));
  const top = p.fails ? p.steps.reduce((a, s) => s.fails > a.fails ? s : a) : null;
  return `<div class="card an-card"><div class="card-b">
    <div class="row an-h"><div class="prod-ic sm" style="background:${pc.color}">${pc.icon}</div><div class="grow"><b>${esc(p.name)}</b>
      <div class="small muted">${p.fails ? `<b style="color:var(--ink)">${p.fails}</b> failure${p.fails > 1 ? 's' : ''} · most at <b style="color:var(--ink)">${esc(top.name)}</b>` : 'No failures'}</div></div>
      <div class="an-fpy" title="Completed units in this batch that passed every step on the first try"><b>${p.fpy === null ? '–' : p.fpy + '%'}</b><span>First-pass yield</span></div></div>
    <div class="an-today small muted">Today: ${p.new_today} started · ${p.done_today} completed</div>
    ${p.steps.length ? `<div class="an-bars">${p.steps.map(s => `
      <button class="an-row ${s.fails ? '' : 'zero'}" ${s.fails ? `data-act="anStep" data-id="${s.id}"` : 'disabled'} title="${esc(s.name)}: ${s.fails} failure${s.fails === 1 ? '' : 's'} on ${s.units} unit${s.units === 1 ? '' : 's'}${s.still_failed ? ' · ' + s.still_failed + ' still failed now' : ''}">
        <span class="an-name">${esc(s.name)}</span>
        <span class="an-track"><i style="width:${s.fails ? Math.max(2, 100 * s.fails / max) : 0}%;background:${pc.color}"></i></span>
        <span class="an-n">${s.fails || '–'}${s.still_failed ? `<em title="Still failed now">${s.still_failed} open</em>` : ''}</span>
      </button>`).join('')}</div>` : '<div class="empty small">No process steps yet</div>'}
  </div></div>`;
}
async function anStep(id) {
  const days = S.anDays ?? '';
  const d = await api(`/api/analysis/step/${id}?days=${days}&${bq()}`);
  const ids = [...new Set(d.events.map(e => e.unit_id))];
  S.anQueue = { title: `${prodName(d.step.product)} · failed at ${d.step.name}`, ids };
  modal({
    title: `Failed at ${esc(d.step.name)}`, sub: `${esc(prodName(d.step.product))} · ${d.events.length} failure${d.events.length === 1 ? '' : 's'} on ${ids.length} unit${ids.length === 1 ? '' : 's'}`,
    body: `<div class="an-list">${d.events.map(e => `<button class="an-ev" data-act="anOpen" data-id="${e.unit_id}">
        <span class="grow"><b class="ser">${esc(e.serial)}</b><small>${fmtT(e.at)} · ${esc(e.worker || '')}${e.remark ? ' · “' + esc(e.remark) + '”' : ''}${e.value ? ' · ' + esc(e.value) : ''}</small></span>
        ${e.still_failed ? '<span class="pill st-Failed">Still failed</span>' : `<span class="pill st-${e.status.replace(/ /g, '')}">${esc(e.status)}</span>`}
      </button>`).join('') || '<div class="empty">No failures in this period</div>'}</div>`,
    foot: `<button class="btn" onclick="closeModal()">Close</button>${ids.length ? `<button class="btn pri" data-act="anQueue">Go through them (${ids.length})</button>` : ''}`,
  });
}

// ------------------------------------------------------------------ shipping sets (final stage: all products packed together)
const setProducts = () => (S.meta?.products || []).filter(p => p.in_set);
// a long serial: the common start is faded, the last 6 digits (what people compare) stand out
const serTail = sn => sn.length > 8 ? `<span class="sn"><span class="sn-h">${esc(sn.slice(0, -6))}</span><b>${esc(sn.slice(-6))}</b></span>` : `<span class="sn"><b>${esc(sn)}</b></span>`;
const serTailText = sn => sn.length > 8 ? '…' + sn.slice(-6) : sn;
// how far a packed unit is through its own process steps
const unitDone = u => u.status === 'Completed' || u.status === 'Shipped';
function unitTag(u) {
  if (unitDone(u)) return `<span class="us us-done" title="All process steps done">${IC.check}Done</span>`;
  if (u.status === 'Failed') return `<span class="us us-fail" title="Failed at ${esc(u.fail_step || '')}">${IC.x}Failed</span>`;
  return `<span class="us us-wip" title="${u.next_step ? 'Next step: ' + esc(u.next_step) : ''}">${u.done_count}/${u.total_count} steps</span>`;
}
function setSlots(set) { // one line per product: icon + serial + how far that unit is (or Not packed)
  return setProducts().map(p => {
    const u = set.units.find(x => x.product === p.code), pc = prod(p.code);
    return `<div class="ss-line ${u ? 'on' : 'off'}"><span class="ss-ic" style="${u ? `background:${pc.color}` : ''}" title="${esc(p.name)}">${pc.icon}</span><span class="pn">${esc(p.name)}</span>
      ${u ? serTail(u.serial) + unitTag(u) : '<span class="miss">Not packed</span>'}</div>`;
  }).join('');
}
// a set's state, most urgent first
function setStateOf(set, nP) {
  const n = set.units.length, failed = set.units.filter(u => u.status === 'Failed').length, wip = set.units.filter(u => !unitDone(u) && u.status !== 'Failed').length;
  if (set.status === 'Shipped') return ['ok', IC.ship + 'Shipped', ''];
  if ((set.serial_check || {}).mismatch && !set.serial_check.acked) return ['bad', IC.alert + 'Serial mismatch', 'A cycle test file tested a different serial number'];
  if (failed) return ['bad', IC.alert + `${failed} failed`, 'A packed unit failed a test'];
  if (n < nP) return ['', `${nP - n} not packed`, ''];
  if (wip) return ['wip', `${wip} still in progress`, 'All products are packed, but some have process steps left'];
  if (!set.dis_at) return ['warn', IC.alert + `Discharge to ${set.ship_soc_max ?? 30}%`, 'Discharge the battery before shipping'];
  return ['ok', IC.check + 'Ready to ship', 'All products packed, all steps done, battery discharged'];
}
function ssCard(set, nP) {
  const n = set.units.length, done = n >= nP, shipped = set.status === 'Shipped', [stc, stl, stt] = setStateOf(set, nP);
  const hay = [set.set_no, set.serial || '', set.ship_ref || '', ...set.units.map(u => u.serial)].join(' ').toLowerCase();
  const state = `<span class="ss-state ${stc}" title="${stt}">${stl}</span>`;
  return `<a class="card ss-card ${stc === 'ok' ? 'done' : ''} ${shipped ? 'shipped' : ''}" href="#/shipping/${set.id}" data-s="${esc(hay)}">
    <div class="ss-head"><div class="grow"><b class="ss-name">${esc(set.set_no)}</b>${set.serial ? `<div class="ss-sub">Serial ${serTail(set.serial)}</div>` : ''}</div>${state}</div>
    <div class="ss-prog">${setProducts().map(p => { const u = set.units.find(x => x.product === p.code); return `<i class="${!u ? '' : unitDone(u) ? 'on' : u.status === 'Failed' ? 'fail' : 'wip'}"></i>`; }).join('')}</div>
    <div class="ss-slots">${setSlots(set)}</div>
    <div class="ss-foot">${shipped ? `Shipped ${fmtT(set.shipped_at)} · ${esc(set.ship_ref || '')}` : `${fmtT(set.created_at)} · ${esc(set.created_by)}`}${(set.files || []).length ? ` · ${IC.clip}${set.files.length}` : ''}${set.remark ? ' · ' + esc(set.remark) : ''}</div></a>`;
}
async function showShipping() {
  const seq = S.navSeq, sets = await api('/api/sets?' + bq());
  if (seq !== S.navSeq) return;
  const packing = sets.filter(x => x.status === 'Packing'), shipped = sets.filter(x => x.status === 'Shipped');
  const nP = setProducts().length, vb = viewBatch(), canAdd = isCurView() && vb.status !== 'Closed';
  const ssv = S.ssView || 'cards';
  view().innerHTML = `${batchBar()}
    <div class="page-h one"><div><h1>Sets</h1><p class="ph-hide">Final stage: one of each product (${setProducts().map(p => esc(p.name)).join(' + ')}) is packed together as a set.</p></div>
      <div class="sp"></div>${canAdd ? `<button class="btn pri lg" data-act="newSet">${IC.plus}New set</button>` : ''}</div>
    <div class="ss-tabs">${[['cards', 'Sets', sets.length], ['dis', 'Battery discharge', packing.filter(x => x.units.some(u => u.product === 'BATTERY') && !x.dis_at).length], ['soc', 'SOC Chart', sets.filter(x => (x.files || []).some(isCsv)).length]].map(([v, l, n]) => `<button class="${ssv === v ? 'on' : ''}" data-act="ssView" data-v="${v}"><span class="ss-tl">${l === 'Battery discharge' ? '<span class="ph-hide">Battery discharge</span><span class="ph-only">Discharge</span>' : l}</span><span class="c">${n}</span></button>`).join('')}</div>
    ${ssv === 'soc' ? '<div id="socTab"></div>' : ssv === 'dis' ? dischargeList(sets) : `<div class="ss-top"><h3 class="sec-h">Packing <span class="c">${packing.length}</span>
        <span class="ss-sum"><b>${packing.filter(x => setStateOf(x, nP)[0] === 'ok').length}</b> ready to ship · <b>${packing.filter(x => setStateOf(x, nP)[0] !== 'ok').length}</b> not ready yet</span></h3>
      ${sets.length ? `<div class="search ss-find">${IC.search}<input class="inp" id="ssQ" aria-label="Find a set" placeholder="Find a set by any serial number or name…" autocomplete="off"></div>` : ''}</div>
    <div class="ss-grid">${packing.map(x => ssCard(x, nP)).join('')
      || `<div class="card empty" style="grid-column:1/-1"><div class="big">📦</div><b>No sets being packed</b><p>${canAdd ? 'Press “New set”, then scan or choose one serial number of each product.' : `Nothing is still packing in ${esc(vb.name || 'this batch')}.`}</p></div>`}</div>
    ${shipped.length ? `<h3 class="sec-h ss-shipped-h">Shipped <span class="c">${shipped.length}</span></h3><div class="ss-grid">${shipped.map(x => ssCard(x, nP)).join('')}</div>` : ''}
    <div class="empty small" id="ssNone" hidden>No set has that serial number or name.</div>`}`;
  if (ssv === 'dis') return bindDischargeList();
  if (ssv === 'soc') return socTab(sets);
  const q = $('#ssQ');
  if (q) q.oninput = () => { const v = q.value.trim().toLowerCase(); let k = 0; document.querySelectorAll('.ss-card').forEach(c => { c.hidden = !!v && !c.dataset.s.includes(v); k += !c.hidden; }); $('#ssNone').hidden = k > 0; };
}
// every packed battery: discharged to 30% for shipping or not yet
function dischargeList(sets) {
  const all = sets.map(set => ({ set, bat: set.units.find(u => u.product === 'BATTERY') })).filter(r => r.bat && (r.set.status === 'Packing' || r.set.dis_at));
  const nDone = all.filter(r => r.set.dis_at).length, nTodo = all.length - nDone, f = S.disF || 'done';
  const max = (sets[0] || {}).ship_soc_max ?? 30, pct = all.length ? Math.round(100 * nDone / all.length) : 0;
  const shown = all.filter(r => f === 'all' || (f === 'done') === !!r.set.dis_at)
    .sort((a, b) => (!!a.set.dis_at - !!b.set.dis_at) || (b.set.dis_at || '').localeCompare(a.set.dis_at || '') || a.set.set_no.localeCompare(b.set.set_no));
  const row = ({ set, bat }) => `<a class="dl-row ${set.dis_at ? 'ok' : 'todo'}" href="#/shipping/${set.id}" data-s="${esc((bat.serial + ' ' + set.set_no).toLowerCase())}">
      <span class="dl-ic">${set.dis_at ? IC.check : IC.alert}</span>
      <span class="dl-main"><span class="sn">${serTail(bat.serial)}</span><span class="dl-sub">${esc(set.set_no)}${set.dis_at ? ` · ${esc(set.dis_by)} · ${esc(fmtT(set.dis_at))}` : ''}</span></span>
      ${set.dis_at ? `<span class="dl-val"><b>${esc(set.dis_soc)}%</b>${set.dis_scanned ? `<small>${IC.cam}scanned</small>` : '<small>typed</small>'}</span>`
        : `<span class="dl-go">Discharge${IC.chev || '›'}</span>`}</a>`;
  return `<div class="card dl-sum"><div class="card-b">
      <div class="dl-big"><b>${nDone}</b><span>of ${all.length} batteries discharged to ${max}%</span></div>
      <div class="dl-bar"><i style="width:${pct}%"></i></div>
      <div class="dl-tools"><div class="seg">${[['done', 'Discharged', nDone], ['todo', 'Not yet', nTodo], ['all', 'All', all.length]].map(([v, l, n]) => `<button class="${f === v ? 'on' : ''}" data-act="disF" data-v="${v}">${l} <span class="muted">${n}</span></button>`).join('')}</div>
        <div class="search dl-find">${IC.search}<input class="inp" id="dlQ" aria-label="Find battery or set" placeholder="Find battery or set…" autocomplete="off"></div></div>
    </div></div>
    ${shown.length ? `<div class="card dl-list">${shown.map(row).join('')}</div><div class="empty small" id="dlNone" hidden>No battery or set matches.</div>`
      : `<div class="card empty"><div class="big">${f === 'todo' ? '✅' : '🔋'}</div><b>${f === 'todo' ? (all.length ? 'All packed batteries are discharged' : 'No batteries are packed in sets yet') : 'No battery has been discharged yet'}</b></div>`}`;
}
function bindDischargeList() {
  const q = $('#dlQ');
  if (q) q.oninput = () => { const v = q.value.trim().toLowerCase(); let k = 0; document.querySelectorAll('.dl-row').forEach(r => { r.hidden = !!v && !r.dataset.s.includes(v); k += !r.hidden; }); $('#dlNone').hidden = k > 0; };
}
async function showSet(id) {
  const seq = S.navSeq;
  const set = await api('/api/sets/' + id);
  if (seq !== S.navSeq) return; // the user went to another page meanwhile
  S.set = set;
  const P = setProducts();
  const closedB = set.batch && set.batch.status === 'Closed';
  const open = set.status === 'Packing' && !closedB, full = set.units.length === P.length;
  view().innerHTML = `
    <div class="page-h one"><div><a class="small pg-back" href="#/shipping" ${set.batch && set.batch.id !== viewBatchId() ? `data-act="viewBatchSets" data-id="${set.batch.id}"` : ''}>← All sets</a>${set.batch ? ` <span class="small muted">· ${esc(set.batch.name)}</span>` : ''}<h1 class="ser set-title" style="font-size:24px">${esc(set.set_no)}<button class="btn sm ghost" data-act="renameSet" title="Rename this set">${IC.edit}</button></h1>
      <p>${set.status !== 'Shipped' ? (full ? `All ${P.length} products packed · ${(w => w ? `<b style="color:var(--blue)">${w} still in progress</b>` : '<b style="color:var(--green)">all steps done</b>')(set.units.filter(u => !unitDone(u)).length)}` : `${set.units.length} of ${P.length} products packed`) : `Shipped ${fmtT(set.shipped_at)} by ${esc(set.shipped_by)} · DO / invoice <b>${esc(set.ship_ref)}</b>`}${set.remark ? ' · ' + esc(set.remark) : ''}</p></div>
      <div class="sp"></div>
      ${open ? `<button class="btn ghost hide-m" style="color:var(--red)" data-act="deleteSet">Delete set</button>` : ''}
      <button class="btn hide-m" data-act="setRemark">${IC.edit}Remark</button>${closedB ? '' : `<button class="btn ph-dots" data-act="setMore" aria-label="More">${IC.more}</button>`}
</div>
    <div class="card set-serial"><div class="card-b"><div class="ss-lab">Set serial no.</div>
      ${set.serial ? `<b class="ser ss-val">${esc(set.serial)}</b>` : '<span class="muted ss-val">Not added yet</span>'}
      <div class="ss-btns"><button class="btn sm ${set.serial ? '' : 'pri'}" data-act="setSerialCam">${IC.cam}Scan QR</button><button class="btn sm" data-act="setSerialType">${IC.edit}${set.serial ? 'Change' : 'Type'}</button></div></div></div>
    ${setFilesCard(set)}
    ${dischargeCard(set)}
    ${closedB ? `<div class="banner gray">${IC.layers}<span>This set belongs to <b>${esc(set.batch.name)}</b>, which is closed. It can be viewed but not changed.</span></div>`
      : open ? '' : `<div class="banner teal">${IC.ship}<span>This set is shipped. Its units are locked.</span></div>`}
    <div class="slot-grid">${P.map(p => {
      const u = set.units.find(x => x.product === p.code), pc = prod(p.code);
      const bad = u && u.status === 'Failed';
      return `<div class="card slot ${u ? 'filled' : ''} ${bad ? 'failed' : ''}">
        <div class="row"><div class="prod-ic sm" style="background:${pc.color}">${pc.icon}</div><b>${esc(p.name)}</b><span class="grow"></span>${bad ? '<span class="pill st-Failed">Failed</span>' : u ? '<span class="pill st-Completed">Packed</span>' : '<span class="pill st-New">Missing</span>'}</div>
        ${u ? `<div class="slot-st"><span class="muted small">Process steps</span>${bad ? `<span class="us us-wip" title="Failed at ${esc(u.fail_step || '')}">${u.done_count}/${u.total_count} steps</span>` : unitTag(u)}</div><div class="slot-ser"><a class="ser" data-act="openUnit" data-id="${u.id}">${esc(u.serial)}</a>${open && !bad ? `<button class="btn sm ghost" data-act="setRemove" data-id="${u.id}" title="Remove from set">${IC.x}</button>` : ''}</div>
          ${bad ? `<div class="slot-fail">${IC.alert}<span>Failed at <b>${esc(u.fail_step || 'a step')}</b>. It stays in the set until it passes a retest or is replaced.</span></div>
            ${open ? `<div class="row slot-btns"><span class="slot-rl">Replace with:</span><button class="btn sm pri" data-act="setPick" data-p="${p.code}" data-r="${u.id}">${IC.seq}Choose from list</button><button class="btn sm pri" data-act="setCamOne" data-p="${p.code}" data-r="${u.id}">${IC.cam}Scan QR</button></div>` : ''}` : ''}`
          : open ? `<div class="row slot-btns"><button class="btn sm" data-act="setPick" data-p="${p.code}">${IC.seq}Choose from list</button><button class="btn sm" data-act="setCamOne" data-p="${p.code}">${IC.cam}Scan QR</button></div>` : '<div class="muted small">—</div>'}
      </div>`;
    }).join('')}</div>`;
  if (closedB) view().querySelectorAll('[data-act=setAttach],[data-act=setDelFile],[data-act=setSerialCam],[data-act=setSerialType],[data-act=setRemark],[data-act=renameSet],[data-act=dischargeUndo],[data-act=serialChecked],.dc-row').forEach(e => e.remove());
}
// Before shipping: the battery must be discharged to 30% (ticked, optionally confirmed by scanning the battery QR)
function dischargeCard(set) {
  const max = set.ship_soc_max ?? 30, bat = set.units.find(u => u.product === 'BATTERY');
  const hint = set.last_soc ? `<div class="dc-hint">${IC.trend}Last reading in the test file: <b>${esc(String(set.last_soc.soc))}%</b> <span class="muted">(${esc(set.last_soc.file)}, ${esc(fmtT(set.last_soc.at))})</span></div>` : '';
  if (set.dis_at) return `<div class="card dc done"><div class="card-b"><div class="dc-h">${IC.check}<div class="grow"><b>Battery discharged to ${esc(set.dis_soc)}%</b>
      <div class="small muted">${esc(set.dis_by)} · ${esc(fmtT(set.dis_at))}${set.dis_scanned ? ' · battery QR scanned' : ''}</div></div>
      <button class="btn sm ghost" data-act="dischargeUndo">Un-tick</button></div></div></div>`;
  return `<div class="card dc"><div class="card-b"><div class="dc-h">${IC.alert}<div class="grow"><b>Before shipping: discharge the battery to ${max}%</b>
      <div class="small">Measure the battery %, then scan the battery's QR code to confirm (or confirm without scanning).</div></div></div>
    ${hint}
    ${bat ? `<div class="dc-row"><label class="dc-in"><span>Battery %</span><input class="inp" id="dcSoc" type="number" inputmode="decimal" min="0" max="100" step="any" placeholder="e.g. ${max}"></label>
      <button class="btn pri" data-act="dischargeScan">${IC.cam}Scan battery QR &amp; confirm</button>
      <button class="btn" data-act="dischargeTick">${IC.check}Confirm without scanning</button></div>`
      : '<div class="small muted" style="margin-top:8px">Pack the battery into this set first.</div>'}
  </div></div>`;
}
// the same discharge check inside a battery's page: no second scan needed when the battery was just scanned
function drDischarge(u, uset) {
  if (u.product !== 'BATTERY' || !uset || uset.status !== 'Packing') return '';
  const max = uset.ship_soc_max ?? 30;
  if (uset.dis_at) return `<div class="dr-dis done">${IC.check}<span class="grow">Discharged to <b>${esc(uset.dis_soc)}%</b> for shipping · ${esc(uset.dis_by)}, ${esc(fmtT(uset.dis_at))}</span></div>`;
  const scanned = S.scannedId === u.id;
  return `<div class="dr-dis">${IC.alert}<div class="grow"><b>Before shipping: discharge to ${max}%</b>
      <div class="small">${scanned ? 'Battery QR scanned ✓ - enter the % and confirm.' : 'Enter the battery % and confirm.'}</div>
      <div class="dr-dis-row"><input class="inp" id="drSoc" aria-label="Battery %" type="number" inputmode="decimal" min="0" max="100" step="any" placeholder="Battery % (e.g. ${max})">
      <button class="btn pri sm" data-act="dischargeUnit">${IC.check}Confirm</button></div></div></div>`;
}
function dischargeSoc() {
  const v = ($('#dcSoc') || {}).value?.trim();
  if (!v) { toast('Enter the battery % you measured first', 'err'); $('#dcSoc')?.focus(); return null; }
  return v;
}
// Files attached to a set (cycle test results, usually CSV) + SOC chart
const isCsv = f => /\.csv$/i.test(f.name);
// serials recorded in the cycle test files vs. the units packed in the set
function serialCheck(set) {
  const sc = set.serial_check || { files: [], mismatch: 0 };
  if (!sc.files.length) return '';
  const bad = [];
  sc.files.forEach(f => f.checks.filter(k => k.state === 'mismatch').forEach(k => bad.push({ f, k })));
  const chips = f => f.checks.map(k => `<span class="sc-chip ${k.state === 'mismatch' && sc.acked ? 'acked' : k.state}" title="${esc(prodName(k.product))} tested: ${esc(k.tested.join(', '))}">${k.state === 'ok' ? IC.check : IC.alert}${esc(prodName(k.product))} ${k.state === 'ok' ? 'matches' : k.state === 'missing' ? 'not packed yet' : 'different'}</span>`).join('');
  return `${bad.length ? `<div class="sc-warn ${sc.acked ? 'acked' : ''}">${sc.acked ? IC.check : IC.alert}<div><b>Serial number mismatch${sc.acked ? ` · checked by ${esc(sc.acked_by)}, ${esc(fmtT(sc.acked_at))}` : ''}</b>${bad.map(({ f, k }) => `<div>${esc(f.name)} tested ${esc(prodName(k.product))} <b class="ser">${esc(k.tested[0])}</b>, but this set has <b class="ser">${esc(k.packed)}</b>.${k.where ? (k.where.set_no ? ` That unit is in ${esc(k.where.set_no)}.` : ' That unit is in the system but not in a set.') : ' That serial is not in the system.'}</div>`).join('')}
      ${sc.acked ? '' : `<small>Check the labels: either the wrong unit was tested, or the wrong unit is packed.</small>
      <button class="btn sm" data-act="serialChecked">${IC.check}Mark as checked</button>`}</div></div>` : ''}
    <div class="sc-list">${sc.files.map(f => `<div class="sc-row"><span class="sc-f">${esc(f.name)}</span>${chips(f)}</div>`).join('')}</div>`;
}
function setFilesCard(set) {
  const files = set.files || [], nCsv = files.filter(isCsv).length;
  return `<div class="card set-files"><div class="card-b">
    <div class="sf-h"><span>${IC.clip}Cycle test results &amp; files <b>${files.length}</b></span>
      <span class="row" style="gap:8px"><button class="btn sm" data-act="setAttach">${IC.plus}Attach file</button>
      <button class="btn sm pri" data-act="socChart" ${nCsv ? '' : 'disabled title="Attach a cycle test CSV first"'}>${IC.trend}SOC chart</button></span></div>
    ${files.length ? `<div class="sf-list">${files.map(f => {
      const x = (f.name.includes('.') ? f.name.split('.').pop() : 'file').slice(0, 4).toLowerCase();
      return `<div class="sf-i"><a href="/api/setfiles/${f.id}" target="_blank" rel="noopener"><span class="sf-t"><b style="background:${FTYPE[x] || '#64748b'}">${esc(x.toUpperCase())}</b></span>
        <span class="sf-n"><span>${esc(f.name)}</span><small>${f.result ? `<em class="sf-res ${f.result}">${f.result}</em>` : ''}${fmtSize(f.size || 0)} · ${esc(f.uploaded_by)} · ${fmtT(f.uploaded_at)}</small></span></a>
        <button data-act="setDelFile" data-id="${f.id}" title="Remove file" aria-label="Remove ${esc(f.name)}">${IC.x}</button></div>`;
    }).join('')}</div>` : '<div class="muted small">No files yet. Attach the cycle test result (CSV) here, then press SOC chart.</div>'}
    ${serialCheck(set)}
  </div></div>`;
}
// upload files with a progress label on the button; resolves with the server's JSON
function uploadFiles(url, files, btn, extra) {
  return new Promise((resolve, reject) => {
    const big = files.find(f => f.size > 50 * 1048576);
    if (big) { toast(`${big.name} is larger than 50 MB`, 'err'); return reject(new Error('too big')); }
    const fd = new FormData(); fd.append('worker', S.worker); Object.entries(extra || {}).forEach(([k, v]) => fd.append(k, v)); files.forEach(f => fd.append('files', f, f.name));
    const label = btn.innerHTML; btn.disabled = true;
    const x = new XMLHttpRequest(); x.open('POST', url);
    x.upload.onprogress = e => { if (e.lengthComputable) btn.innerHTML = `Uploading ${Math.round(100 * e.loaded / e.total)}%`; };
    const done = () => { btn.disabled = false; btn.innerHTML = label; };
    x.onload = () => {
      let d = {}; try { d = JSON.parse(x.responseText); } catch (e) { }
      if (x.status === 401) { location.href = '/login'; return; }
      done();
      if (x.status !== 200) { toast(d.error || 'Upload failed', 'err'); return reject(new Error(d.error)); }
      resolve(d);
    };
    x.onerror = () => { done(); toast('Upload failed - check the connection', 'err'); reject(new Error('network')); };
    x.send(fd);
  });
}
const SERIES = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647'];
// SOC Chart tab: more colours so many sets can be shown together (repeats only after 20 sets)
const SOC_COLORS = [...SERIES, '#0891b2', '#a16207', '#9333ea', '#65a30d', '#be185d', '#1e3a8a', '#ea580c', '#0f766e', '#7c2d12', '#64748b', '#c026d3', '#15803d'];
async function socChart(ids) {
  const set = S.set, csv = set.files.filter(isCsv);
  ids = ids || csv.slice(-SERIES.length).map(f => f.id);
  const m = modal({ title: 'SOC chart', sub: esc(set.set_no) + ' · loading…', wide: true, body: '<div class="loading-steps"><i></i><i></i><i></i></div>',
    foot: `<button class="btn" onclick="closeModal()">Close</button>` });
  m.classList.add('xwide');
  let data;
  try { data = await Promise.all(ids.map(id => socFile(id, 1200))); }
  catch (e) { closeModal(); return; }
  const ts = s => new Date(s.replace(' ', 'T')).getTime() / 1000;
  data.sort((a, b) => ts(a.start) - ts(b.start)); // files in the order they were tested
  const view = data.length > 1 ? (S.socView || 'combined') : 'combined';
  const xMode = S.socX || 'elapsed';
  const color = id => SERIES[csv.findIndex(f => f.id === id) % SERIES.length];
  const t0 = ts(data[0].start);
  let series, marks = [];
  if (view === 'combined') { // one test: files joined end to end on one line
    const pts = [];
    data.forEach((d, k) => {
      const base = ts(d.start);
      if (k) marks.push({ x: base, label: `File ${k + 1}` });
      d.points.forEach(p => pts.push({ x: base + p[0], y: p[1], m: p[2], f: d.name, brk: false }));
      if (pts.length) pts[pts.length - 1].brk = true; // no line across the gap between files
    });
    series = [{ name: data.length > 1 ? `Combined (${data.length} files)` : data[0].name, color: SERIES[0], pts }];
  } else {
    series = data.map(d => ({ name: d.name, color: color(d.id), pts: d.points.map(p => ({ x: ts(d.start) + p[0], y: p[1], m: p[2], f: d.name })), own: ts(d.start) }));
  }
  // x values: clock time, or seconds from the start (of the whole test, or of each file when comparing)
  series.forEach(s => s.pts.forEach(p => { p.x = xMode === 'clock' ? p.x : p.x - (view === 'compare' ? s.own : t0); }));
  marks.forEach(mk => { if (xMode !== 'clock') mk.x -= t0; });
  const total = data.reduce((a, d) => a + d.readings, 0), skipped = data.reduce((a, d) => a + d.skipped, 0);
  m.querySelector('.modal-h p').innerHTML = `${esc(set.set_no)} · ${data.length} file${data.length > 1 ? 's' : ''} · MB_SOC (%) over time`;
  m.querySelector('.modal-b').innerHTML = `
    <div class="soc-bar">
      ${data.length > 1 ? `<div class="seg" data-k="view">${[['combined', 'Combined'], ['compare', 'Compare files']].map(([v, l]) => `<button class="${v === view ? 'on' : ''}" data-v="${v}">${l}</button>`).join('')}</div>` : ''}
      <div class="seg" data-k="x">${[['elapsed', 'Time from start'], ['clock', 'Clock time']].map(([v, l]) => `<button class="${v === xMode ? 'on' : ''}" data-v="${v}">${l}</button>`).join('')}</div>
      ${csv.length > 1 ? `<div class="soc-pick">${csv.map(f => `<label><input type="checkbox" value="${f.id}" ${ids.includes(f.id) ? 'checked' : ''}>${view === 'compare' ? `<i style="background:${color(f.id)}"></i>` : ''}${esc(f.name)}</label>`).join('')}</div>` : ''}</div>
    <div class="soc-legend">${view === 'combined'
      ? data.map((d, k) => `<span><b class="soc-k">${k + 1}</b><b>${esc(d.name)}</b><small>${esc(d.start.slice(5, 16))} → ${esc(d.end.slice(5, 16))} · ${d.readings.toLocaleString()} readings</small></span>`).join('')
        + `<span class="soc-tot">${total.toLocaleString()} readings${skipped ? ` · ${skipped} without battery left out` : ''}</span>`
      : data.map(d => `<span><i style="background:${color(d.id)}"></i><b>${esc(d.name)}</b><small>${esc(d.start.slice(5, 16))} → ${esc(d.end.slice(5, 16))} · ${d.readings.toLocaleString()} readings${d.skipped ? ` · ${d.skipped} without battery left out` : ''}</small></span>`).join('')}</div>
    <div class="soc-wrap"><svg class="soc-svg" viewBox="${matchMedia('(max-width:700px)').matches ? '0 0 400 300' : '0 0 900 380'}" preserveAspectRatio="none"></svg><div class="soc-tip" hidden></div></div>`;
  m.querySelectorAll('.soc-bar .seg button').forEach(b => b.onclick = () => { if (b.parentElement.dataset.k === 'view') S.socView = b.dataset.v; else S.socX = b.dataset.v; socChart(ids); });
  m.querySelectorAll('.soc-pick input').forEach(c => c.onchange = () => {
    const sel = [...m.querySelectorAll('.soc-pick input:checked')].map(x => +x.value);
    if (!sel.length) { c.checked = true; return; }
    if (sel.length > SERIES.length) { c.checked = false; return toast(`At most ${SERIES.length} files at once`, 'err'); }
    socChart(sel);
  });
  drawSoc(m, series, marks, xMode, view);
}
function drawSoc(m, series, marks, xMode, view, opt = {}) {
  const svg = m.querySelector('.soc-svg'), tip = m.querySelector('.soc-tip');
  const W = svg.viewBox.baseVal.width || 900, H = svg.viewBox.baseVal.height || 380, L = 44, R = 14, T = 18, B = 34, pw = W - L - R, ph = H - T - B;
  let lo = Infinity, hi = -Infinity;
  series.forEach(s => s.pts.forEach(p => { if (p.x < lo) lo = p.x; if (p.x > hi) hi = p.x; }));
  const x0 = opt.x0 ?? (lo === Infinity ? 0 : lo), x1 = Math.max(opt.x1 ?? -Infinity, hi, x0 + 60);
  const X = v => L + (v - x0) / (x1 - x0) * pw, Y = v => T + (1 - v / 100) * ph;
  const fmtX = v => {
    if (xMode === 'clock') { const t = new Date(v * 1000); return t.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) + (x1 - x0 > 86400 ? ' ' + t.toLocaleDateString(LOCALE, { day: 'numeric', month: 'short' }) : ''); }
    const h = Math.floor(v / 3600), mm = Math.floor(v % 3600 / 60); return `${h}h${String(mm).padStart(2, '0')}`;
  };
  const span = x1 - x0, stepT = [600, 1800, 3600, 7200, 10800, 21600, 43200, 86400].find(s => span / s <= 8) || 86400;
  const ticks = []; for (let v = Math.ceil(x0 / stepT) * stepT; v <= x1; v += stepT) ticks.push(v);
  let g = '';
  for (const v of [0, 25, 50, 75, 100]) g += `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" class="soc-grid"/><text x="${L - 8}" y="${Y(v) + 4}" text-anchor="end" class="soc-ax">${v}%</text>`;
  for (const v of ticks) g += `<text x="${X(v)}" y="${H - 10}" text-anchor="middle" class="soc-ax">${fmtX(v)}</text>`;
  for (const mk of marks) g += `<line x1="${X(mk.x)}" x2="${X(mk.x)}" y1="${T}" y2="${T + ph}" class="soc-mark"/><text x="${X(mk.x) + 4}" y="${T - 5}" class="soc-ax">${esc(mk.label)} starts</text>`;
  for (const s of series) { // split at file breaks
    let seg = [];
    const flush = () => { if (seg.length > 1) g += `<polyline fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke" points="${seg.join(' ')}"/>`; seg = []; };
    s.pts.forEach(p => { seg.push(X(p.x).toFixed(1) + ',' + Y(p.y).toFixed(1)); if (p.brk) flush(); });
    flush();
  }
  g += `<line class="soc-cross" y1="${T}" y2="${T + ph}" x1="-10" x2="-10"/>` + series.map((s, i) => `<circle class="soc-dot" r="4" cx="-10" cy="-10" fill="${s.color}" data-i="${i}"/>`).join('');
  svg.innerHTML = g;
  const cross = svg.querySelector('.soc-cross'), dots = svg.querySelectorAll('.soc-dot');
  const near = (arr, v) => { let lo = 0, hi = arr.length - 1; while (lo < hi) { const mid = (lo + hi) >> 1; if (arr[mid].x < v) lo = mid + 1; else hi = mid; } return lo > 0 && Math.abs(arr[lo - 1].x - v) < Math.abs(arr[lo].x - v) ? lo - 1 : lo; };
  const move = e => {
    const r = svg.getBoundingClientRect(), px = (e.clientX - r.left) / r.width * W;
    if (px < L || px > W - R) return leave();
    const v = x0 + (px - L) / pw * (x1 - x0);
    cross.setAttribute('x1', px); cross.setAttribute('x2', px);
    const rows = [];
    series.forEach((s, i) => {
      const k = near(s.pts, v), p = s.pts[k], inside = Math.abs(p.x - v) < Math.max(60, span / 200);
      dots[i].setAttribute('cx', inside ? X(p.x) : -10); dots[i].setAttribute('cy', inside ? Y(p.y) : -10);
      if (inside) rows.push({ c: s.color, y: p.y, md: p.m, n: p.f });
    });
    tip.hidden = false; tip.innerHTML = '';
    const head = document.createElement('b'); head.textContent = fmtX(v); tip.appendChild(head);
    if (!rows.length) { const d = document.createElement('div'); d.textContent = 'No reading here'; tip.appendChild(d); }
    rows.forEach(r0 => { const d = document.createElement('div'); const i = document.createElement('i'); i.style.background = r0.c; d.appendChild(i);
      const t = document.createElement('span'); t.textContent = `${r0.y}%${r0.md ? ' · ' + r0.md : ''} — ${r0.n}`; d.appendChild(t); tip.appendChild(d); });
    const wrap = svg.parentElement.getBoundingClientRect(), left = e.clientX - wrap.left;
    tip.style.left = Math.max(4, Math.min(left + 14, wrap.width - tip.offsetWidth - 4)) + 'px'; tip.style.top = '8px';
  };
  const leave = () => { tip.hidden = true; cross.setAttribute('x1', -10); cross.setAttribute('x2', -10); dots.forEach(d => { d.setAttribute('cx', -10); d.setAttribute('cy', -10); }); };
  svg.onpointermove = move; svg.onpointerdown = move; svg.onpointerleave = leave;
}
// SOC readings of cycle test files, kept for this visit: a file never changes (a new upload is a new file).
// n = about how many points per file (a chart cannot show more than its width anyway).
S.socCache = {};
function socModes(d) { // each reading gets its mode (sent only where it changes), for the hover box
  let k = 0;
  d.points.forEach(p => { while (k + 1 < d.modes.length && d.modes[k + 1][0] <= p[0]) k++; p[2] = d.modes.length ? d.modes[k][1] : ''; });
  return d;
}
async function socFile(id, n) {
  const key = id + ':' + n;
  if (!S.socCache[key]) S.socCache[key] = socModes(await api(`/api/setfiles/${id}/soc?n=${n}`));
  return S.socCache[key];
}
async function socFiles(ids, n) { // several files in one request; returns {id: data}
  const need = ids.filter(id => !S.socCache[id + ':' + n]);
  if (need.length) (await api(`/api/setfiles/soc?n=${n}&ids=` + need.join(','))).forEach((d, i) => { if (d) S.socCache[need[i] + ':' + n] = socModes(d); });
  return Object.fromEntries(ids.filter(id => S.socCache[id + ':' + n]).map(id => [id, S.socCache[id + ':' + n]]));
}
// Sets page, "SOC Chart" tab: every set's cycle test on one chart, then one small chart per set
async function socTab(sets) {
  const box = $('#socTab');
  const list = sets.filter(x => (x.files || []).some(isCsv)).sort((a, b) => a.id - b.id);
  if (!list.length) { box.innerHTML = '<div class="card empty"><b>No cycle test files yet</b><p>Attach a cycle test CSV to a set and its SOC chart shows here.</p></div>'; return; }
  box.innerHTML = '<div class="loading-steps"><i></i><i></i><i></i></div>';
  const ts = t => new Date(t.replace(' ', 'T')).getTime() / 1000;
  // each set: its files joined end to end, time counted from the start of the set's first file
  const got = await socFiles(list.flatMap(set => set.files.filter(isCsv).map(f => f.id)), 400);
  const data = list.map(set => {
    const files = set.files.filter(isCsv).map(f => got[f.id]).filter(Boolean);
    files.sort((a, b) => ts(a.start) - ts(b.start));
    if (!files.length) return null;
    const t0 = ts(files[0].start), pts = [], marks = [];
    files.forEach((d, k) => {
      const base = ts(d.start) - t0;
      if (k) marks.push({ x: base, label: `File ${k + 1}` });
      d.points.forEach(p => pts.push({ x: base + p[0], y: p[1], m: p[2], f: set.set_no, brk: false }));
      if (pts.length) pts[pts.length - 1].brk = true;
    });
    return { set, files, pts, marks, span: pts.length ? pts[pts.length - 1].x : 0, last: pts.length ? pts[pts.length - 1].y : null };
  });
  const ok = data.filter(d => d && d.pts.length);
  if (!$('#socTab')) return; // left the tab while loading
  if (!ok.length) { box.innerHTML = '<div class="card empty"><b>No SOC readings found</b><p>The attached files have no Date/Time and MB_SOC columns.</p></div>'; return; }
  // every set gets its own colour (fixed by its place in the list, so it never changes when others are ticked on/off)
  const color = d => SOC_COLORS[ok.indexOf(d) % SOC_COLORS.length];
  let sel = S.socSets ? S.socSets.filter(id => ok.some(d => d.set.id === id)) : ok.map(d => d.set.id); // all sets the first time
  const maxSpan = Math.max(...ok.map(d => d.span));
  const dur = v => `${Math.floor(v / 3600)}h${String(Math.floor(v % 3600 / 60)).padStart(2, '0')}`;
  box.innerHTML = `
    <div class="card soc-all"><div class="card-h"><h3>All sets</h3><span class="small muted">MB_SOC (%) · time from the start of each set's test</span></div>
      <div class="card-b">
        <div class="soc-sets-h"><button class="btn sm ghost" data-k="all">Show all</button><button class="btn sm ghost" data-k="none">Hide all</button><span class="small muted">${isTouch() ? 'Tick the sets to show' : 'Tick the sets to show · hover a name to highlight its line'}</span></div>
        <div class="soc-pick soc-sets">${ok.map(d => `<label data-id="${d.set.id}"><input type="checkbox" value="${d.set.id}" ${sel.includes(d.set.id) ? 'checked' : ''}><i style="background:${color(d)}"></i>${esc(d.set.set_no)}</label>`).join('')}</div>
        <div class="soc-wrap"><svg class="soc-svg" viewBox="${matchMedia('(max-width:700px)').matches ? '0 0 400 300' : '0 0 900 380'}" preserveAspectRatio="none"></svg><div class="soc-tip" hidden></div></div>
      </div></div>
    <h3 class="sec-h">Each set <span class="c">${ok.length}</span></h3>
    <div class="soc-grid-sets">${ok.map(d => `<div class="card soc-mini" data-id="${d.set.id}"><div class="card-b">
        <div class="soc-mini-h"><a href="#/shipping/${d.set.id}"><b>${esc(d.set.set_no)}</b></a>
          <span class="small muted">${d.files.length} file${d.files.length > 1 ? 's' : ''} · ${dur(d.span)}${d.last !== null ? ` · ends at <b>${d.last}%</b>` : ''}</span></div>
        <div class="soc-wrap"><svg class="soc-svg" viewBox="0 0 460 210" preserveAspectRatio="none"></svg><div class="soc-tip" hidden></div></div>
      </div></div>`).join('')}</div>`;
  // colours follow the set: the n-th ticked set keeps the n-th colour
  const drawAll = () => {
    box.querySelectorAll('.soc-sets label').forEach(l => l.classList.toggle('off', !sel.includes(+l.dataset.id)));
    const shown = ok.filter(d => sel.includes(d.set.id));
    drawSoc(box.querySelector('.soc-all'), shown.map(d => ({ name: d.set.set_no, color: color(d), pts: d.pts })), [], 'elapsed', 'compare', { x0: 0 });
    box.querySelectorAll('.soc-all polyline').forEach(pl => { const k = shown.findIndex(d => color(d) === pl.getAttribute('stroke')); pl.dataset.id = k < 0 ? '' : shown[k].set.id; });
  };
  const save = () => { S.socSets = sel.slice(); drawAll(); };
  box.querySelectorAll('.soc-sets-h button').forEach(b => b.onclick = () => {
    sel = b.dataset.k === 'all' ? ok.map(d => d.set.id) : [];
    box.querySelectorAll('.soc-sets input').forEach(c => c.checked = sel.includes(+c.value)); save();
  });
  // hover / touch a set name: its line stands out, the others fade
  box.querySelectorAll('.soc-sets label').forEach(l => {
    l.onmouseenter = () => box.querySelector('.soc-all').classList.add('focus') || box.querySelectorAll('.soc-all polyline').forEach(pl => pl.classList.toggle('hl', pl.dataset.id === l.dataset.id));
    l.onmouseleave = () => box.querySelector('.soc-all').classList.remove('focus');
  });
  drawAll();
  box.querySelectorAll('.soc-sets input').forEach(c => c.onchange = () => {
    const id = +c.value;
    sel = c.checked ? [...sel, id] : sel.filter(x => x !== id);
    save();
  });
  ok.forEach(d => drawSoc(box.querySelector(`.soc-mini[data-id="${d.set.id}"]`), [{ name: d.set.set_no, color: SERIES[0], pts: d.pts }], d.marks, 'elapsed', 'combined', { x0: 0, x1: maxSpan }));
}
async function setAdd(body) {
  if (!requireWorker()) return null;
  let r;
  try { r = await api(`/api/sets/${S.set.id}/units`, { method: 'POST', body, quiet: true }); }
  catch (e) {
    const o = e.data && e.data.other_set, ob = e.data && e.data.other_batch;
    if (ob) { // it belongs to another batch: say so, and move it only after a yes
      stopCamera();
      if (await ask({ title: `It is in ${esc(ob.from)}`, message: `<p>${esc(e.data.unit.product)} <b class="ser">${esc(e.data.unit.serial)}</b></p><p>Move it to ${esc(ob.to)} and pack it in this set?</p>`, okText: 'Move and pack' })) return setAdd({ ...body, move_ok: 1 });
      throw e;
    }
    if (!o) { if (e.data) toast(e.message || 'Something went wrong', 'err'); throw e; }
    // the product is packed in another set: say which one and offer to open it
    stopCamera();
    const go = await ask({ title: 'Already in another set', message: `${esc(e.data.unit.product)} <b class="ser">${esc(e.data.unit.serial)}</b> belongs to set <b>${esc(o.set_no)}</b>.<br>Remove it from that set first if it should go in this one.`, okText: `Open set ${esc(o.set_no)}`, cancelText: 'Stay here' });
    if (go) location.hash = '#/shipping/' + o.id;
    throw e;
  }
  if (r.added) toast(`${r.added.name} ${r.added.serial} ${body.replace ? 'put in as the replacement' : 'packed'}`); else if (r.message) toast(r.message);
  await showSet(S.set.id);
  return r;
}
async function setPick(code, replace = 0) {
  const all = await api('/api/sets/available?product=' + code);
  const list = all.filter(u => u.in_set_id !== S.set.id); // not the ones already in this set
  const ready = list.filter(u => !u.in_set_id && u.status !== 'Failed').length, failed = list.filter(u => !u.in_set_id && u.status === 'Failed').length, taken = list.filter(u => u.in_set_id).length;
  modal({
    title: replace ? `Replace failed ${esc(prodName(code))} ${esc(serTailText((S.set.units.find(x => x.id === replace) || {}).serial || ''))}` : `Choose ${esc(prodName(code))}`, sub: `${ready} ready to pack (Completed first)${failed ? ` · ${failed} failed, in red` : ''}${taken ? ` · ${taken} already in another set, in orange` : ''}.`,
    body: list.length ? `<div class="search" style="margin-bottom:10px">${IC.search}<input class="inp" id="pkQ" placeholder="Filter serial…"></div>
      <div class="pick-list">${list.map(u => `<button class="pick-i ${u.in_set_id ? 'taken' : ''} ${u.status === 'Failed' ? 'failed' : ''}" data-act="setPickUnit" data-f="${esc(u.status === 'Failed' ? (u.fail_step || 'a step') : '')}" data-sn="${esc(u.serial)}" data-id="${u.id}" data-r="${replace}" data-s="${esc(u.serial.toLowerCase())}"><b class="ser">${esc(u.serial)}</b>
        <span class="row" style="gap:6px">${u.batch_id !== (S.set.batch || {}).id ? `<span class="pill bt-tag" title="From another batch">${esc(u.batch_name || '')}${u.batch_status === 'Closed' ? ' (closed)' : ''}</span>` : ''}${u.in_set_id ? `<span class="pill in-set">In ${esc(u.in_set_no)}</span>` : ''}<span class="pill st-${u.status.replace(/ /g, '')}">${u.status === 'Failed' ? `${IC.alert}Failed${u.fail_step ? ' at ' + esc(u.fail_step) : ''}` : esc(u.status)}</span></span></button>`).join('')}</div>`
      : `<div class="empty" style="padding:20px">No ${esc(prodName(code))} units are available.</div>`,
    foot: `<button class="btn" onclick="closeModal()">Close</button>`,
    onOpen: m => { const q = $('#pkQ', m); if (q) { if (!isTouch()) q.focus(); q.oninput = () => m.querySelectorAll('.pick-i').forEach(b => b.hidden = !b.dataset.s.includes(q.value.trim().toLowerCase())); } },
  });
}

// ------------------------------------------------------------------ production batches
const moveTo = from => (S.meta?.batches || []).filter(b => b.status === 'Open' && b.id !== from.id); // where a unit can be moved
const movedText = list => (list || []).map(m => `<span>${m.n} moved to ${esc(m.name)}</span>`).join(' · ');
// top of Summary / products / Sets / Failure analysis: which batch is shown (tap to see an older one)
function batchBar() {
  const b = viewBatch(); if (!b.id) return '';
  const info = [b.customer ? esc(b.customer) : '', b.due ? 'delivery ' + fmtD(b.due) : ''].filter(Boolean).join(' · ');
  const cur = isCurView();
  return `<div class="bt-bar ${cur ? '' : 'old'} ${cur && !info ? 'bare' : ''}"><button class="bt-pick" data-act="pickBatch" title="Choose your batch">${IC.layers}<span><small>${cur ? 'Current batch' : b.status === 'Closed' ? 'Viewing closed batch · read-only' : 'Viewing older batch'}</small><b>${esc(b.name)}</b></span>${IC.down}</button>
    <span class="bt-info">${info}</span>${cur ? '' : `<button class="btn sm pri" data-act="viewBatch" data-id="">Back to current</button>`}</div>`;
}
function goBatch() { // show the chosen batch: on the page that is open if it lists a batch, else on the Summary
  const pg = (location.hash.slice(2) || 'dashboard').split('/')[0];
  if (['dashboard', 'product', 'shipping', 'analysis', 'workorders'].includes(pg) && !location.hash.match(/^#\/shipping\/\d/)) route(); else location.hash = '#/dashboard';
}
function pickBatch() {
  const bs = S.meta?.batches || [];
  modal({
    title: 'Choose your batch', sub: 'This changes only your device. New units and sets go into the batch you choose. A closed batch can only be viewed.',
    body: `<div class="bt-list">${bs.map(b => `<button class="bt-row ${b.id === viewBatchId() ? 'on' : ''}" data-act="${b.status === 'Open' && !b.current ? 'useBatch' : 'viewBatch'}" data-id="${b.current ? '' : b.id}">
        <span class="grow"><b>${esc(b.name)}</b><small>${b.sets.created} sets · ${b.sets.finished} finished · ${b.units} units${b.customer ? ' · ' + esc(b.customer) : ''}</small></span>${batchPill(b)}</button>`).join('')}</div>`,
    foot: `<a class="btn" href="#/batches" onclick="closeModal()">${IC.layers}Manage batches</a><button class="btn" onclick="closeModal()">Close</button>`,
  });
}
async function showBatches() {
  const seq = S.navSeq, bs = await api('/api/batches');
  if (seq !== S.navSeq) return;
  S.meta.batches = bs; S.meta.current_batch = (bs.find(b => b.current) || {}).id;
  view().innerHTML = `
    <div class="page-h one bt-head"><div><h1>Batches</h1><p class="ph-hide">Each production run is a batch. When a batch is closed, all its records, results and files are kept and can still be viewed.</p></div>
      <div class="sp"></div><button class="btn pri lg" data-act="newBatch">${IC.plus}Start new batch</button></div>
    <div class="bt-grid">${bs.map(batchCard).join('')}</div>`;
}
const noPo = b => /^batch \d+$/i.test(b.name); // an older batch that has no purchase number yet
function batchCard(b) {
  const st = b.sets, tgt = b.target_sets, left = b.leftovers || {}, closed = b.status === 'Closed';
  const pct = tgt ? Math.min(100, Math.round(100 * st.finished / tgt)) : 0;
  const tg = Object.entries((() => { try { return JSON.parse(b.targets || '{}'); } catch (e) { return {}; } })());
  const info = [b.customer && `<span class="bt-cus">${esc(b.customer)}</span>`, b.due && `<span>Delivery ${fmtD(b.due)}</span>`, `<span class="bt-dates">Started ${fmtT(b.created_at)}</span>`, b.closed_at && `<span class="bt-dates">Closed ${fmtT(b.closed_at)} by ${esc(b.closed_by)}</span>`].filter(Boolean);
  return `<div class="card bt-card ${b.current ? 'cur' : ''} ${closed ? 'closed' : ''}">
    <div class="bt-h"><div class="grow">${noPo(b) ? '' : '<small class="bt-po">Purchase number</small>'}<b class="bt-name">${esc(b.name)}</b><div class="bt-meta">${info.join('')}</div></div>${batchPill(b)}</div>
    ${noPo(b) ? `<button class="bt-wo-row none" data-act="editBatch" data-id="${b.id}" data-f="btName">${IC.plus}<span>Add purchase number</span></button>` : ''}
    <div class="bt-stats"><div><b>${st.created}${tgt ? `<small> / ${tgt}</small>` : ''}</b><span>Sets</span></div><div><b>${st.finished}</b><span>Finished</span></div><div><b>${b.units}</b><span>Units</span></div></div>
    ${tgt ? `<div class="bt-prog"><div class="dl-bar"><i style="width:${pct}%"></i></div><div class="small muted bt-pct">${st.finished} of ${tgt} planned sets finished</div></div>` : ''}
    ${tg.length ? `<div class="bt-tgts"><small>Target units</small><div>${tg.map(([c, n]) => `<span><i class="dot" style="background:${prod(c).color}"></i>${esc(prodName(c))} <b>${n}</b></span>`).join('')}</div></div>` : ''}
    ${!closed && (left.sets || left.units) ? `<div class="small bt-left">${left.sets} set${left.sets === 1 ? '' : 's'} not finished · ${left.units} unit${left.units === 1 ? '' : 's'} not in a finished set</div>` : ''}
    ${b.remark ? `<div class="small bt-rmk">${esc(b.remark)}</div>` : ''}
    <div class="bt-btns"><button class="btn sm pri" data-act="viewBatch" data-id="${b.current ? '' : b.id}">View</button><a class="btn sm" href="#/batches/${b.id}">${IC.chart}Report</a><a class="btn sm" href="/download/excel/batch/${b.id}">${IC.xl}Excel</a><button class="btn sm" data-act="editBatch" data-id="${b.id}">${IC.edit}Edit</button></div>
    ${closed ? `<div class="bt-more"><button data-act="reopenBatch" data-id="${b.id}">Reopen</button></div>` : b.current ? '' : `<div class="bt-more"><button data-act="currentBatch" data-id="${b.id}">Make current</button><button data-act="closeBatch" data-id="${b.id}">Close batch</button></div>`}
  </div>`;
}
function batchForm(b, focus) { // b = null: start a new batch
  const bs = S.meta.batches || [], cur = bs.find(x => x.current), left = (cur && cur.leftovers) || {};
  const old = b && noPo(b), v = b || { name: '' };
  const tg = (() => { try { return JSON.parse(v.targets || '{}'); } catch (e) { return {}; } })();
  const askClose = !b && cur && cur.status === 'Open';
  const m = modal({
    title: b ? `Edit ${esc(b.name)}` : 'Start new batch', sub: b ? '' : 'On your device, new units and new sets go into this batch from now on. Other devices keep their own batch.',
    body: `<div class="fgrid">
      <div class="full"><label class="f" for="btName">Purchase number</label><input class="inp" id="btName" value="${old ? '' : esc(v.name)}" maxlength="60" placeholder="e.g. PO-12345" autocomplete="off">${old ? `<div class="small muted bt-old">Until it is filled in, this batch is called ${esc(b.name)}.</div>` : ''}</div>
      <div><label class="f">Planned sets <span class="faint">(optional)</span></label><input class="inp" id="btTgt" type="number" inputmode="numeric" min="0" step="1" value="${v.target_sets ?? ''}" placeholder="e.g. 8"></div>
      <div><label class="f">Delivery date <span class="faint">(optional)</span></label><input class="inp" id="btDue" type="date" value="${esc(v.due || '')}"></div>
      <div class="full"><label class="f">Customer <span class="faint">(optional)</span></label><input class="inp" id="btCus" value="${esc(v.customer || '')}" maxlength="80"></div>
      <div class="full"><label class="f">Remark <span class="faint">(optional)</span></label><input class="inp" id="btRmk" value="${esc(v.remark || '')}" maxlength="300"></div></div>
      <div class="bt-tg"><div class="bt-tg-h"><b>Target units per product</b> <span class="faint">(optional)</span><span class="grow"></span>
        <label class="bt-tg-all">Same for all <input class="inp" id="btAll" type="number" inputmode="numeric" min="0" placeholder="e.g. 10"></label></div>
        <div class="bt-tg-grid">${(S.meta.products || []).map(p => `<label><span><i class="dot" style="background:${prod(p.code).color}"></i>${esc(p.name)}</span><input class="inp bt-tgt" data-p="${p.code}" type="number" inputmode="numeric" min="0" value="${tg[p.code] ?? ''}"></label>`).join('')}</div>
        <div class="small muted">Shown on the Summary page as “N more needed”.</div></div>
      ${askClose ? `<div class="bt-close">
        <label class="chk"><input type="checkbox" id="btClose" checked><span>Close <b>${esc(cur.name)}</b> now. It becomes read-only, but everything in it can still be viewed.</span></label>
        ${left.sets || left.units ? `<label class="chk" id="btMoveL"><input type="checkbox" id="btMove" checked><span>Move what is unfinished in ${esc(cur.name)} into the new batch: <b>${left.sets}</b> set${left.sets === 1 ? '' : 's'} not finished and <b>${left.units}</b> unit${left.units === 1 ? '' : 's'} not in a finished set. Finished sets stay in ${esc(cur.name)}.</span></label>` : ''}</div>` : ''}`,
    foot: `<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" id="btSave">${b ? 'Save' : 'Start batch'}</button>`,
  });
  const c = $('#btClose', m), ml = $('#btMoveL', m);
  $('#btAll', m).oninput = e => m.querySelectorAll('.bt-tgt').forEach(i => { i.value = e.target.value; });
  if (c && ml) c.onchange = () => { ml.hidden = !c.checked; };
  $('#btSave', m).onclick = once(async () => {
    const d = { name: $('#btName', m).value, target_sets: $('#btTgt', m).value, due: $('#btDue', m).value, customer: $('#btCus', m).value, remark: $('#btRmk', m).value,
      targets: Object.fromEntries([...m.querySelectorAll('.bt-tgt')].map(i => [i.dataset.p, i.value])) };
    if (!d.name.trim() && old) d.name = b.name;
    if (!d.name.trim()) { toast('Please enter the purchase number', 'err'); return $('#btName', m).focus(); }
    if (!requireWorker()) return;
    if (b) { await api('/api/batches/' + b.id, { method: 'PATCH', body: d }); toast('Batch saved'); }
    else {
      const r = await api('/api/batches', { method: 'POST', body: { ...d, close_current: !!(c && c.checked), move_leftovers: !!($('#btMove', m) || {}).checked } });
      toast(`${d.name.trim()} started. New units and sets go into it.`); S.batch = null; localStorage.setItem('seakuda.batch', r.id);
    }
    closeModal(); S.summary = null; await loadMeta(); route();
  });
  setTimeout(() => { $(focus ? '#' + focus : '#btName', m).focus(); }, 50);
}
// a work order number: typed, or one that was used before in these records (never the production line's own numbers)
const woField = v => `<div class="full"><label class="f" for="woNo">Work order number <span class="faint">(optional)</span></label><div class="wo-f"><input class="inp" id="woNo" value="${esc(v || '')}" maxlength="40" autocomplete="off"><button type="button" class="btn" id="woBtn" hidden>${IC.down}Choose</button></div><div id="woL" hidden></div></div>`;
async function woPick(m) {
  const box = $('#woL', m), inp = $('#woNo', m), btn = $('#woBtn', m);
  let all; try { all = await api('/api/units/workorders'); } catch (e) { return; }
  if (!all.length) return; // no number used yet: just type it
  const draw = () => {
    const on = inp.value.trim().toLowerCase(), q = all.some(w => w.id.toLowerCase() === on) ? '' : on, list = all.filter(w => !q || w.id.toLowerCase().includes(q));
    box.innerHTML = list.length ? `<div class="small muted wo-t">Used before</div><div class="wo-l">${list.map(w => { const y = w.id.toLowerCase() === on;
      return `<button type="button" class="wo-i ${y ? 'on' : ''}" data-id="${esc(w.id)}" aria-pressed="${y}"><i>${y ? IC.check : ''}</i><b class="grow mono">${esc(w.id)}</b><small>${w.n} unit${w.n > 1 ? 's' : ''}</small></button>`; }).join('')}</div>` : '';
  };
  const show = on => { box.hidden = !on; btn.classList.toggle('on', on); if (on) { draw(); box.scrollIntoView({ block: 'nearest' }); } };
  btn.hidden = false; btn.onclick = () => show(box.hidden);
  box.onclick = e => { const r = e.target.closest('.wo-i'); if (!r) return; inp.value = r.classList.contains('on') ? '' : r.dataset.id; if (inp.value) show(false); else draw(); };
  inp.addEventListener('input', () => show(true));
}
// Work orders page: every unit under its work order number. New numbers are made with woForm
async function showUnitWos() {
  const seq = S.navSeq, all = await api('/api/units/by-workorder');
  if (seq !== S.navSeq) return;
  const bid = viewBatchId(), us = all.filter(u => u.batch_id === bid), cur = isCurView(); // only the chosen batch, like the other pages
  if (S.uwB !== bid) { S.uwB = bid; S.uwOpen = null; S.uwQ = ''; }
  const g = new Map(); us.forEach(u => { const k = u.work_order || ''; g.has(k) ? g.get(k).push(u) : g.set(k, [u]); });
  const keys = [...g.keys()].filter(Boolean).sort((a, b) => b.localeCompare(a, undefined, { numeric: true })), none = g.get('') || [];
  const order = (S.meta.products || []).map(p => p.code), open = S.uwOpen = S.uwOpen || new Set(isTouch() || us.length > 300 ? [] : [...keys, '']);
  const byProd = l => order.map(c => [c, l.filter(u => u.product === c)]).filter(([, x]) => x.length);
  const card = (k, l) => `<details class="card uw" data-k="${esc(k)}" ${open.has(k) ? 'open' : ''}><summary><span class="grow">${k ? `<b class="mono">${esc(k)}</b>` : '<b>No work order yet</b>'}
      <small>${byProd(l).map(([c, x]) => `<span><i class="dot" style="background:${prod(c).color}"></i>${esc(prodName(c))} <b>${x.length}</b></span>`).join('')}</small></span><em>${l.length}</em>${IC.down}</summary>
    ${k && cur ? `<div class="uw-bar"><button class="btn sm" data-act="addWo" data-k="${esc(k)}">${IC.plus}Add units</button></div>` : ''}
    ${byProd(l).map(([c, x]) => `<section><div class="uw-p"><i class="dot" style="background:${prod(c).color}"></i>${esc(prodName(c))}</div><div class="uw-l">${x.map(u => `<div class="uw-u" data-q="${esc(u.serial.toLowerCase())}"><button data-act="openUnit" data-id="${u.id}"><span><b class="mono">${esc(u.serial)}</b></span>${pill(u.status)}</button></div>`).join('')}</div></section>`).join('')}</details>`;
  view().innerHTML = `${batchBar()}<div class="page-h one"><div><h1>Work orders</h1><p class="ph-hide">See which units belong to which work order number.</p></div>
      <div class="sp"></div>${cur ? `<button class="btn pri lg" data-act="newWo">${IC.plus}New work order</button>` : ''}</div>
    ${all.length ? `<div class="uw-s"><div class="search">${IC.search}<input class="inp" id="uwQ" aria-label="Search work order or serial number" placeholder="${isTouch() || innerWidth < 700 ? 'Search' : 'Search work order or serial number'}" value="${esc(S.uwQ || '')}" autocomplete="off"><button type="button" class="uw-x" id="uwX" aria-label="Clear" hidden>${IC.x}</button></div><button type="button" class="btn" id="uwScan">${IC.cam}Scan</button></div>` : ''}
    <div class="uw-g">${keys.map(k => card(k, g.get(k))).join('')}${none.length ? card('', none) : ''}<div class="card" id="uw0" ${us.length ? 'hidden' : ''}><div class="empty">${us.length ? 'Nothing found' : 'No units here yet'}</div></div></div>`;
  let quiet = false; // opened by the search: not remembered
  view().querySelectorAll('.uw').forEach(x => x.addEventListener('toggle', () => { if (!quiet && !(S.uwQ || '').trim()) open[x.open ? 'add' : 'delete'](x.dataset.k); }));
  const find = () => {
    const q = (S.uwQ || '').trim().toLowerCase(); let any = false; quiet = true; $('#uwX').hidden = !q;
    view().querySelectorAll('.uw').forEach(c => {
      const whole = !q || c.dataset.k.toLowerCase().includes(q); let n = 0;
      c.querySelectorAll('.uw-u').forEach(u => { const y = whole || u.dataset.q.includes(q); u.hidden = !y; if (y) n++; });
      c.querySelectorAll('section').forEach(x => { x.hidden = !x.querySelector('.uw-u:not([hidden])'); });
      c.hidden = !n; c.open = q ? n > 0 : open.has(c.dataset.k); if (n) any = true;
    });
    const other = q && !any ? [...new Set(all.filter(u => u.batch_id !== bid && (u.serial.toLowerCase().includes(q) || (u.work_order || '').toLowerCase().includes(q))).map(u => u.batch))] : [];
    $('#uw0 .empty').textContent = other.length ? `Not in this batch. Found in ${other.join(', ')}` : q ? 'Nothing found' : 'No units here yet';
    $('#uw0').hidden = any; setTimeout(() => { quiet = false; }, 50);
  };
  if (!all.length) return;
  const set = v => { S.uwQ = $('#uwQ').value = v; find(); };
  $('#uwQ').oninput = e => { S.uwQ = e.target.value; find(); };
  $('#uwX').onclick = () => set('');
  $('#uwScan').onclick = () => cameraScan({ title: 'Scan a unit to see its work order', onCode: t => { // shows only that unit, under its number
    const v = t.trim(), u = all.find(x => x.serial.toLowerCase() === v.toLowerCase()); set(u ? u.serial : v);
    if (!u && !all.some(x => (x.work_order || '').toLowerCase() === v.toLowerCase())) toast(`${v} is not registered yet`, 'err');
    else if (u && u.batch_id !== bid) toast(`${u.serial} is in ${u.batch}${u.work_order ? ` · Work order ${u.work_order}` : ''}`);
    else if (u) toast(u.work_order ? `Work order ${u.work_order}` : 'This unit has no work order yet');
  } });
  if (S.uwQ) find();
}
// a new work order number (or, with a number, more units for it): scan or tick units of the current batch
async function woForm(wo) {
  if (!requireWorker()) return;
  const all = await api('/api/units/by-workorder'), low = x => String(x || '').trim().toLowerCase(), cur = (S.meta.batches || []).find(b => b.current) || {};
  const mine = all.filter(u => u.cur && !(wo && low(u.work_order) === low(wo))).sort((a, b) => !!a.work_order - !!b.work_order), ids = new Set();
  const m = modal({ wide: true, title: wo ? `Add units to ${esc(wo)}` : 'New work order', sub: '',
    body: `${wo ? '' : '<label class="f" for="nwNo">Work order number</label><input class="inp" id="nwNo" maxlength="40" autocomplete="off" enterkeyhint="next"><div class="small muted" id="nwHas"></div>'}
      <label class="f nw-l" for="nwScan">Units of the current batch</label><div class="nw-b">${IC.layers}<b>${esc(cur.name || '')}</b></div>
      <div class="nw-s"><input class="inp mono" id="nwScan" autocomplete="off" enterkeyhint="go" placeholder="Serial No."><button type="button" class="btn cam-only" id="nwCam">${IC.cam}Scan</button></div>
      <div class="nw-t"><button type="button" class="btn sm" id="nwAll">Select all</button><span class="grow"></span><b id="nwN"></b></div><div class="nw-g" id="nwG"></div>`,
    foot: '<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" id="nwSave">Save</button>' });
  const no = $('#nwNo', m), scanI = $('#nwScan', m), free = () => shown().filter(u => !u.work_order);
  const shown = () => { const q = low(scanI.value); return mine.filter(u => !q || low(u.serial).includes(q)); };
  const draw = () => {
    const l = shown(), f = free();
    $('#nwG', m).innerHTML = (S.meta.products || []).map(p => [p, l.filter(u => u.product === p.code)]).filter(([, x]) => x.length).map(([p, x]) => `<div class="uw-p"><i class="dot" style="background:${prod(p.code).color}"></i>${esc(p.name)}</div>${x.map(u =>
      `<label class="nw-u ${ids.has(u.id) ? 'on' : ''}"><input type="checkbox" value="${u.id}" ${ids.has(u.id) ? 'checked' : ''}><span class="grow"><b class="mono">${esc(u.serial)}</b>${u.work_order ? `<small>Now in ${esc(u.work_order)}</small>` : ''}</span>${pill(u.status)}</label>`).join('')}`).join('') || `<div class="empty">${mine.length ? 'Nothing found' : 'No units here yet'}</div>`;
    $('#nwN', m).textContent = `${ids.size} chosen`; $('#nwAll', m).textContent = f.length && f.every(u => ids.has(u.id)) ? 'Deselect all' : 'Select all'; $('#nwAll', m).disabled = !f.length;
    $('#nwSave', m).textContent = ids.size ? `Save ${ids.size} unit${ids.size > 1 ? 's' : ''}` : 'Save';
  };
  const add = t => { // a scanned or typed serial number
    const u = all.find(x => low(x.serial) === low(t)); if (!low(t)) return;
    if (!u) return toast(`${t.trim()} is not registered yet`, 'err');
    if (!u.cur) return toast(`${u.serial} is in ${u.batch}, not in the current batch`, 'err');
    if (wo && low(u.work_order) === low(wo)) return toast(`${u.serial} is already in ${wo}`);
    toast(ids.has(u.id) ? `${u.serial} is already chosen` : `${u.serial} chosen`); ids.add(u.id); scanI.value = ''; draw();
  };
  scanI.oninput = draw;
  scanI.onkeydown = e => { if (e.key !== 'Enter') return; e.preventDefault(); const l = shown(); add(l.length === 1 ? l[0].serial : scanI.value); scanI.select(); };
  $('#nwCam', m).onclick = () => cameraScan({ title: 'Scan the units for this work order', continuous: true, onCode: add });
  $('#nwG', m).onchange = e => { const i = +e.target.value; e.target.checked ? ids.add(i) : ids.delete(i); draw(); };
  $('#nwAll', m).onclick = () => { const f = free(), on = !f.every(u => ids.has(u.id)); f.forEach(u => on ? ids.add(u.id) : ids.delete(u.id)); draw(); };
  const isSerial = () => no && all.some(u => low(u.serial) === low(no.value));
  const wrong = () => { toast('This is a serial number. Type the work order number here.', 'err'); no.select(); };
  if (no) {
    no.oninput = () => { const n = all.filter(u => u.work_order && low(u.work_order) === low(no.value)).length; $('#nwHas', m).textContent = n ? `This number already has ${n} unit${n > 1 ? 's' : ''}. The chosen units are added to it.` : ''; };
    no.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); isSerial() ? wrong() : scanI.focus(); } };
  }
  $('#nwSave', m).onclick = once(async () => {
    const v = wo || no.value.trim();
    if (!v) { toast('Please enter the work order number', 'err'); return no.focus(); }
    if (isSerial()) return wrong();
    if (!ids.size) return toast('Scan or tick at least one unit', 'err');
    const mv = mine.filter(u => ids.has(u.id) && u.work_order && low(u.work_order) !== low(v));
    if (mv.length && !await new Promise(ok => sheet([['y', IC.check, `Change to ${esc(v)}`, 'pri']], () => ok(true), { warn: 1, title: 'Already in another work order', text: `${mv.length} of these units already have another work order number.`, no: () => ok(false) }))) return;
    const r = await api('/api/units/workorder', { method: 'POST', body: { ids: [...ids], work_order: v } });
    closeModal(); toast(`Saved to work order ${r.work_order}`); (S.uwOpen = S.uwOpen || new Set()).add(r.work_order); S.uwQ = ''; showUnitWos();
  });
  draw(); if (!isTouch()) setTimeout(() => (no || scanI).focus(), 50);
}
async function showBatchReport(id) {
  const seq = S.navSeq, r = await api(`/api/batches/${id}/report`), b = r.batch, sc = r.set_counts;
  if (seq !== S.navSeq) return;
  const P = r.products.filter(p => p.total || p.target || p.moved_out.length);
  const fails = r.products.reduce((a, p) => a + p.fails, 0), maxF = Math.max(1, ...r.top_fails.map(f => f.n));
  const c = (p, k) => p.counts[k] || 0;
  const mv = p => (p.moved_out || []).length || (p.moved_in || []).length ? `<div class="small bt-mv">${[movedText(p.moved_out), (p.moved_in || []).map(m => `<span>${m.n} came from ${esc(m.name)}</span>`).join(' · ')].filter(Boolean).join(' · ')}</div>` : '';
  const bl = t => `<small class="ph-only br-l">${t}</small>`; // phones show each row as a small card, the label with its number
  const kpi = (lab, n, sub) => `<div class="card kpi"><div class="lab">${lab}</div><div class="num">${n}</div><div class="sub">${sub}</div></div>`;
  view().innerHTML = `
    <div class="page-h"><div><a class="small pg-back" href="#/batches">← All batches</a><h1 class="bt-title">${esc(b.name)} ${batchPill(b)}</h1>
      <p>${[b.customer && esc(b.customer), b.due && 'Delivery ' + fmtD(b.due), 'Started ' + fmtT(b.created_at), b.closed_at && 'Closed ' + fmtT(b.closed_at) + ' by ' + esc(b.closed_by)].filter(Boolean).join(' · ')}</p></div>
      <div class="sp"></div><button class="btn" data-act="viewBatch" data-id="${b.current ? '' : b.id}">${IC.layers}View this batch</button><a class="btn" href="/download/excel/batch/${b.id}">${IC.xl}Excel</a><button class="btn hide-m" onclick="print()">Print</button></div>
    <div class="kpis bt-kpis">
      ${kpi('Sets finished', sc.finished + (b.target_sets ? `<small> / ${b.target_sets}</small>` : ''), b.target_sets ? 'of the planned sets' : `${sc.created} sets made`)}
      ${kpi('Sets made', sc.created, `${sc.finished} finished · ${sc.packing} not finished`)}
      ${kpi('Units', P.reduce((a, p) => a + p.total, 0), P.map(p => `${p.total} ${esc(p.name)}`).join(' · ') || 'none')}
      ${kpi('Failures', fails, fails ? 'test results that failed (incl. retested)' : 'no test failed')}
    </div>
    <div class="card"><div class="card-h"><h3>Products</h3></div><div class="tbl-wrap"><table class="t bt-tbl br-t"><thead><tr><th>Product</th><th>Target</th><th>Units</th><th>Completed</th><th>Shipped</th><th>In progress</th><th>Failed now</th><th>Scrapped</th><th>First-pass yield</th><th>Failures</th></tr></thead><tbody>
      ${P.map(p => `<tr><td><span class="row"><i class="dot" style="background:${prod(p.code).color}"></i><b>${esc(p.name)}</b></span>${mv(p)}</td><td>${bl('Target')}${p.target ?? '–'}</td><td>${bl('Units')}${p.total}</td><td>${bl('Completed')}${c(p, 'Completed')}</td><td>${bl('Shipped')}${c(p, 'Shipped')}</td><td>${bl('In progress')}${c(p, 'New') + c(p, 'In Progress') + c(p, 'On Hold')}</td>
        <td>${bl('Failed now')}${c(p, 'Failed') ? `<b style="color:var(--red)">${c(p, 'Failed')}</b>` : 0}</td><td>${bl('Scrapped')}${c(p, 'Scrapped')}</td><td>${bl('First-pass yield')}${p.first_pass_yield === null ? '–' : p.first_pass_yield + '%'}</td><td>${bl('Failures')}${p.fails}</td></tr>`).join('') || '<tr><td colspan="10" class="muted">No units in this batch</td></tr>'}</tbody></table></div></div>
    <div class="dash-cols bt-cols">
      <div class="card"><div class="card-h"><h3>Where units failed most</h3></div><div class="card-b">
        ${r.top_fails.length ? `<div class="an-bars">${r.top_fails.map(f => `<div class="an-row"><span class="an-name">${esc(f.step)} <span class="faint">· ${esc(prodName(f.product))}</span></span>
          <span class="an-track"><i style="width:${Math.max(2, 100 * f.n / maxF)}%;background:${prod(f.product).color}"></i></span><span class="an-n">${f.n}</span></div>`).join('')}</div>
          <div class="small muted" style="margin-top:8px">Number of failed test results per process step.</div>` : '<div class="empty small">No failures in this batch 🎉</div>'}</div></div>
      <div class="card"><div class="card-h"><h3>Sets</h3></div><div class="tbl-wrap"><table class="t br-t br-s"><thead><tr><th>Set</th><th>Status</th><th>DO / invoice</th><th>Battery</th><th>Test file</th></tr></thead><tbody>
        ${r.sets.map(x => `<tr data-go="#/shipping/${x.id}" data-act="goHref"><td><b>${esc(x.set_no)}</b></td><td>${x.status === 'Shipped' ? pill('Shipped') : x.finished ? pill('Completed').replace(/Completed(?=<)/, 'Finished') : pill('In Progress').replace('In Progress', 'Packing')}</td><td class="${x.ship_ref || x.shipped_at ? '' : 'br-no'}">${bl('DO / invoice')}${esc(x.ship_ref || '')}${x.shipped_at ? `<div class="faint small">${fmtT(x.shipped_at)}</div>` : ''}</td>
          <td>${bl('Battery')}${x.dis_at ? `${esc(x.dis_soc)}%` : '<span class="faint">not discharged</span>'}</td><td>${bl('Test file')}${x.csv ? IC.check : '<span class="faint">none</span>'}</td></tr>`).join('') || '<tr><td colspan="5" class="muted">No sets</td></tr>'}</tbody></table></div></div>
    </div>
    ${b.status === 'Open' && (r.leftovers.sets || r.leftovers.units) ? `<div class="banner amber">${IC.alert}<span>Not finished yet: ${r.leftovers.sets} set(s) not finished, ${r.leftovers.units} unit(s) not in a finished set.</span></div>` : ''}`;
}

// ------------------------------------------------------------------ sequences
async function showSequences(code) {
  code = code || S.seqProduct || S.meta.products[0].code; S.seqProduct = code;
  const seq = S.navSeq, steps = await api('/api/steps?product=' + code);
  if (seq !== S.navSeq) return;
  const pc = prod(code);
  view().innerHTML = `
    <div class="page-h"><div><h1>Process & Test Sequences</h1><p class="ph-hide">The steps every unit must go through. Changes apply to units still in production; completed units keep their own record.</p></div></div>
    <div class="chips" style="margin-bottom:16px">${S.meta.products.map(p => `<a class="chip ${p.code === code ? 'on' : ''}" href="#/sequences/${p.code}" style="text-decoration:none"><i class="dot" style="width:9px;height:9px;border-radius:3px;background:${prod(p.code).color}"></i>${esc(p.name)}</a>`).join('')}</div>
    <div class="card">
      <div class="card-h sq-h" style="padding-bottom:14px;border-bottom:1px solid var(--line)"><div class="prod-ic" style="background:${pc.color};width:36px;height:36px;border-radius:10px">${pc.icon}</div>
        <h3>${esc(prodName(code))} sequence</h3><span class="muted small">${steps.filter(s => s.active).length} active steps</span><span class="grow"></span>
        <span class="sq-b"><button class="btn" data-act="stepPick">${IC.list || IC.seq}Add existing test</button><button class="btn pri" data-act="stepForm">${IC.plus}Add step / test</button></span></div>
      <div class="seq-list">${(nos => steps.map((s, i) => `<div class="seq ${s.active ? '' : 'off'}">
          <div class="num">${nos[i]}</div>
          <div><div class="nm">${esc(s.name)} <span class="kind">${KIND[s.kind].label}</span>${s.parallel && i ? ' <span class="kind par">⇉ same time as step above</span>' : ''}${s.active ? '' : ' <span class="kind">disabled</span>'}</div>
            <div class="meta">${limitText(s) ? `<span style="color:var(--violet);font-weight:600">${limitText(s)}</span>` : (s.kind === 'number' && s.unit ? `<span>Unit: ${esc(s.unit)}</span>` : '')}
              ${s.instructions ? `<span>${esc(s.instructions)}</span>` : ''}<span class="faint">added by ${esc(s.created_by)}</span></div></div>
          <div class="acts">
            <button class="btn sm icon ghost" data-act="moveStep" data-id="${s.id}" data-d="-1" ${i === 0 ? 'disabled' : ''} title="Move up">${IC.up}</button>
            <button class="btn sm icon ghost" data-act="moveStep" data-id="${s.id}" data-d="1" ${i === steps.length - 1 ? 'disabled' : ''} title="Move down">${IC.down}</button>
            <button class="btn sm icon ghost ph-dots" data-act="seqMore" data-id="${s.id}" aria-label="More">${IC.more}</button>
            <button class="btn sm hide-m" data-act="stepForm" data-id="${s.id}">${IC.edit}Edit</button>
            <button class="btn sm ghost hide-m" data-act="toggleStep" data-id="${s.id}" data-on="${s.active ? 0 : 1}">${s.active ? 'Disable' : 'Enable'}</button>
          </div></div>`).join(''))(stepNos(steps)) || '<div class="empty">No steps yet - add the first one.</div>'}</div>
    </div>`;
  S.seqSteps = steps;
}
// tests the other products already have: tick the ones this product needs too, they are added in the order they were ticked
async function stepPick() {
  if (!requireWorker()) return;
  const code = S.seqProduct, low = x => String(x || '').trim().toLowerCase(), all = await api('/api/steps'), g = new Map();
  const have = new Set(all.filter(s => s.product === code).map(s => low(s.name)));
  all.filter(s => s.product !== code && s.active).forEach(s => { // the same test of several products is one line
    const k = [low(s.name), s.kind, s.unit, s.min, s.max, low(s.instructions)].join('|'); g.has(k) ? g.get(k).ps.push(s.product) : g.set(k, { s, ps: [s.product] });
  });
  const list = [...g.values()].sort((a, b) => have.has(low(a.s.name)) - have.has(low(b.s.name)) || a.s.name.localeCompare(b.s.name, undefined, { numeric: true })); let ids = [];
  const m = modal({ wide: true, title: `Add existing test to ${esc(prodName(code))}`, sub: 'Tick the tests in the order they are done. You can move or edit them afterwards.',
    body: `${list.length > 8 ? `<div class="search sp-s">${IC.search}<input class="inp" id="spQ" aria-label="Search" placeholder="Search" autocomplete="off"></div>` : ''}<div class="nw-g sp-g" id="spG"></div>`,
    foot: '<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" id="spSave">Add</button>' });
  const draw = () => {
    const q = low(($('#spQ', m) || {}).value), l = list.filter(x => !q || low(x.s.name).includes(q));
    $('#spG', m).innerHTML = l.map(({ s, ps }) => { const no = have.has(low(s.name)), n = ids.indexOf(s.id) + 1;
      return `<label class="nw-u ${n ? 'on' : ''} ${no ? 'sp-no' : ''}"><input type="checkbox" value="${s.id}" ${n ? 'checked' : ''} ${no ? 'disabled' : ''}><span class="grow"><b>${esc(s.name)}</b><small class="sp-p">${[...new Set(ps)].map(p => `<span><i class="dot" style="background:${prod(p).color}"></i>${esc(prodName(p))}</span>`).join('')}${s.kind !== 'check' ? `<span>${KIND[s.kind].label}</span>` : ''}${limitText(s) ? `<span>${limitText(s)}</span>` : ''}</small></span>${no ? '<span class="small muted">Already added</span>' : n ? `<em class="sp-n">${n}</em>` : ''}</label>`; }).join('') || `<div class="empty">${list.length ? 'Nothing found' : 'The other products have no tests yet'}</div>`;
    $('#spSave', m).textContent = ids.length ? `Add ${ids.length} test${ids.length > 1 ? 's' : ''}` : 'Add'; $('#spSave', m).disabled = !ids.length;
  };
  $('#spG', m).onchange = e => {
    const i = +e.target.value, nm = low((list.find(x => x.s.id === i) || {}).s.name);
    ids = ids.filter(x => x !== i && low(list.find(y => y.s.id === x).s.name) !== nm); if (e.target.checked) ids.push(i); draw(); // one per name
  };
  if ($('#spQ', m)) $('#spQ', m).oninput = draw;
  $('#spSave', m).onclick = once(async () => {
    const r = await api('/api/steps/copy', { method: 'POST', body: { product: code, ids } });
    closeModal(); toast(r.n > 1 ? `${r.n} tests added` : 'Step added'); S.summary = null; showSequences(code);
  });
  draw();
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
      <label class="f" style="margin-top:14px">Instructions for the worker (optional)</label><textarea class="inp" id="sfIns" rows="2">${esc(s.instructions)}</textarea>
      <label class="chk sf-par"><input type="checkbox" id="sfPar" ${s.parallel ? 'checked' : ''}><span><b>Runs at the same time as the step above</b><br><span class="muted small">e.g. Burn In and Cycle Test done in parallel: units count as being at both steps until each is done.</span></span></label>`,
    foot: `<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" id="sfSave">${id ? 'Save changes' : 'Add step'}</button>`,
  });
  const draw = () => { $('#sfKind', m).querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.k === kind)); $('#sfNum', m).style.display = kind === 'number' ? '' : 'none'; };
  $('#sfKind', m).onclick = e => { const b = e.target.closest('button'); if (b) { kind = b.dataset.k; draw(); } };
  draw(); $('#sfName', m).focus();
  $('#sfSave', m).onclick = once(async () => {
    const body = { product: S.seqProduct, name: $('#sfName', m).value, kind, unit: $('#sfUnit', m).value, min: $('#sfMin', m).value, max: $('#sfMax', m).value, instructions: $('#sfIns', m).value, parallel: $('#sfPar', m).checked };
    if (id) await api('/api/steps/' + id, { method: 'PATCH', body }); else await api('/api/steps', { method: 'POST', body });
    closeModal(); toast(id ? 'Step updated' : 'Step added'); S.summary = null; showSequences(S.seqProduct);
  });
}
async function moveStep(id, d) {
  if (!requireWorker()) return;
  const ids = S.seqSteps.map(s => s.id), i = ids.indexOf(+id), j = i + d;
  [ids[i], ids[j]] = [ids[j], ids[i]];
  const r = await api('/api/steps/reorder', { method: 'POST', body: { product: S.seqProduct, ids } });
  unpairedNote(r); S.summary = null; showSequences(S.seqProduct);
}
// a "same time as the step above" step whose neighbour changed now runs after it: say so
function unpairedNote(r) {
  if (r && r.unpaired && r.unpaired.length) toast(`${r.unpaired.join(', ')} now run${r.unpaired.length > 1 ? '' : 's'} after the step above, because the step above changed. Edit it to run at the same time again.`, 'err');
}

// ------------------------------------------------------------------ inventory (parts and components in the store)
// outside photos that were taken but never checked and saved: one tap opens the unit's photos
function photosOpenAlert(l) {
  if (!l || !l.length) return '';
  return `<div class="po-alert">${IC.cam}<div class="grow"><b>Outside photos not saved yet</b><small>Open the unit, check the blue lines and press "Yes, save".</small>
    <div class="po-l">${l.slice(0, 3).map(x => `<a href="/unit3d/${x.id}">${esc(prod(x.product).name || x.product)} ${serTail(x.serial)}<em>${esc(x.who || '')} · ${esc(fmtT(x.at))}</em></a>`).join('')}</div>${l.length > 3 ? `<small>${l.length - 3} more units</small>` : ''}</div></div>`;
}
function lowStockAlert(low) {
  if (!low || !low.length) return '';
  const show = low.slice(0, 3).map(p => `<b>${esc(p.name)}</b> ${fmtQ(p.qty)}/${fmtQ(p.min_qty)} ${esc(p.unit || '')}`).join(' · ');
  return `<button class="low-alert" data-act="goLowStock">${IC.alert}<span class="grow"><b>${low.length} part${low.length > 1 ? 's' : ''} low on stock</b> - order more<small>${show}${low.length > 3 ? ` · and ${low.length - 3} more` : ''}</small></span><span class="la-go">View</span></button>`;
}
const fmtQ = v => v === null || v === undefined ? '' : Number(v).toLocaleString(undefined, { maximumFractionDigits: 3 });
async function showInventory() {
  S.inv = S.inv || { q: '', category: '', location: '', low: '', product: '', sort: 'name' };
  const f = S.inv;
  view().innerHTML = `
    <div class="page-h inv-h"><div><h1>Inventory</h1><p id="invSub">Parts and components in the store</p></div>
      <div class="sp"></div><a class="btn inv-card" href="/measure-card" target="_blank" rel="noopener" title="Print the measuring card (once), to measure screws and small parts">${IC.ruler}<span>Measuring card</span></a><a class="btn inv-xl" href="/download/inventory" title="Export the inventory to Excel" aria-label="Export Excel">${IC.xl}<span>Export Excel</span></a>${S.invView === 'bom' ? `<button class="btn pri lg inv-add" data-act="bomNew">${IC.plus}New product</button><button class="btn pri inv-addm" data-act="bomNew">${IC.plus}New product</button>` : `<button class="btn pri lg inv-add" data-act="partNew">${IC.plus}Add part</button><button class="btn pri inv-addm" data-act="partAddAsk">${IC.plus}Add part</button>`}<button class="btn inv-menu" data-act="invMenu" aria-label="More: Excel, labels, measuring card">${IC.more}</button></div>
    <div class="ss-tabs inv-tabs">${[['parts', 'Parts'], ['bom', 'Parts per product'], ['moves', 'In / Out']].map(([v, n]) => `<button class="${(S.invView || 'parts') === v ? 'on' : ''}" data-act="invView" data-v="${v}">${n}${v === 'parts' ? `<span class="c" id="invTot" title="Parts in the inventory" ${S.invTotal == null ? 'hidden' : ''}>${fmtQ(S.invTotal)}</span>` : ''}</button>`).join('')}</div>
    ${S.invView === 'moves' ? '<div id="mvView"></div>' : S.invView === 'bom' ? '<div id="bomView"><div class="empty">Loading…</div></div>' : `<div class="card inv-bar ${S.invFiltOpen ? 'f-open' : ''}">
      <div class="inv-row1"><div class="search grow">${IC.search}<input class="inp" id="invQ" type="search" enterkeyhint="search" aria-label="Search parts" placeholder="${matchMedia('(max-width:700px)').matches ? 'Search parts' : 'Search name, part no., location…'}" value="${esc(f.q)}" autocomplete="off"></div>
        <button class="btn inv-filt ${S.invFiltOpen ? 'on' : ''}" id="invFilt" aria-label="Filter and sort" title="Filter and sort"><svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 6h16M7 12h10M10 18h4"/></svg><span class="inv-fn" id="invFn"></span></button>
        <div class="inv-tools">
          <button class="btn inv-tool cam-only" data-act="partCam" title="Scan a part number label (QR / barcode)">${IC.cam}<span>Scan label</span></button>
          <button class="btn inv-tool" data-act="partPhotoFind" title="Point the camera at a part to find which one it is">${IC.img}<span>Find by photo</span></button>
          <button class="btn inv-tool" data-act="partMeasure" title="Measure a part (e.g. a screw) on the measuring card">${IC.ruler}<span>Measure</span></button></div></div>
      <div class="inv-row2">
        <select class="inp inv-psel" id="invPsel" aria-label="Product"></select>
        <select class="inp" id="invCat" aria-label="Category"></select>
        <select class="inp" id="invLoc" aria-label="Location"></select>
        <button class="chip ${f.low ? 'on' : ''}" id="invLow" title="Only parts at or below their low-stock level">Low stock <span class="c">0</span></button>
        <select class="inp" id="invSort" aria-label="Sort"><option value="name">Name A–Z</option><option value="part_no">Part number</option><option value="low">Low stock first</option><option value="qty">Fewest first</option><option value="updated">Recently changed</option></select>
      </div></div>
    <div class="inv-prods" id="invProds"></div>
    <div id="invList"><div class="empty">Loading…</div></div>
    <div class="inv-foot"><button class="btn sm" data-act="labelsList">${IC.file}Print QR labels</button></div>`}`;
  if (S.invView === 'bom' || S.invView === 'moves') api('/api/parts').then(d => invTotal(d.total)).catch(() => { });
  if (S.invView === 'bom') return loadBom();
  if (S.invView === 'moves') return showMoves();
  $('#invSort').value = f.sort;
  let tm; $('#invQ').oninput = e => { clearTimeout(tm); tm = setTimeout(() => { f.q = e.target.value.trim(); loadParts(); }, 250); };
  // phone: filters fold away behind one button (the list matters most); the button shows how many are set
  const updFilt = () => { const n = [f.category, f.location, f.low, f.product, f.sort && f.sort !== 'name'].filter(Boolean).length, b = $('#invFn'); if (b) { b.textContent = n || ''; b.hidden = !n; } };
  $('#invFilt').onclick = () => { S.invFiltOpen = !S.invFiltOpen; $('.inv-bar').classList.toggle('f-open', S.invFiltOpen); $('#invFilt').classList.toggle('on', S.invFiltOpen); };
  updFilt(); S.invUpdFilt = updFilt;
  $('#invPsel').onchange = e => { f.product = e.target.value; loadParts(); };
  $('#invCat').onchange = e => { f.category = e.target.value; loadParts(); };
  $('#invLoc').onchange = e => { f.location = e.target.value; loadParts(); };
  $('#invSort').onchange = e => { f.sort = e.target.value; loadParts(); };
  $('#invLow').onclick = () => { f.low = f.low ? '' : '1'; $('#invLow').classList.toggle('on', !!f.low); loadParts(); };
  await loadParts();
}
const dayName = d => d === today() ? 'Today' : (() => { const y = new Date(); y.setDate(y.getDate() - 1); return d === `${y.getFullYear()}-${String(y.getMonth() + 1).padStart(2, '0')}-${String(y.getDate()).padStart(2, '0')}`; })() ? 'Yesterday'
      : new Date(d + 'T00:00').toLocaleDateString(LOCALE, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
// In / Out: everything taken out of the store and put into it, newest first
const MV_PAGE = 50;
function showMoves() {
  const f = S.mv = S.mv || { q: '', dir: '', worker: '', date: '' };
  $('#mvView').innerHTML = `<div class="card mv-bar"><div class="toolbar ${f.worker || f.date ? 'f-open' : ''}">
      <div class="search">${IC.search}<input class="inp" id="mvQ" type="search" enterkeyhint="search" aria-label="Search the history" placeholder="Part, worker, used for…" value="${esc(f.q)}" autocomplete="off"></div>
      <button class="btn ph-filt" type="button" data-act="phFilt" aria-label="Filter"><svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 6h16M7 12h10M10 18h4"/></svg></button>
      <label class="lg-f"><span>Worker</span><select class="inp" id="mvW"><option value="">All workers</option></select></label>
      <label class="lg-f"><span>Date</span><input class="inp" id="mvD" type="date" value="${f.date}"></label></div>
      <div class="mv-dir" role="group">${[['', 'All'], ['out', 'Taken out'], ['in', 'Added']].map(([v, n]) => `<button type="button" class="chip ${f.dir === v ? 'on' : ''}" data-v="${v}" aria-pressed="${f.dir === v}">${n}</button>`).join('')}<span class="grow"></span><button type="button" class="btn sm ghost" id="mvClear" hidden>Clear filters</button></div></div>
    <div id="mvList"><div class="empty">Loading…</div></div>`;
  const go = () => { S.mvN = MV_PAGE; loadMoves(); };
  let tm; $('#mvQ').oninput = e => { clearTimeout(tm); tm = setTimeout(() => { f.q = e.target.value.trim(); go(); }, 250); };
  $('#mvW').onchange = e => { f.worker = e.target.value; go(); };
  $('#mvD').onchange = e => { f.date = e.target.value; go(); };
  $('#mvView').querySelectorAll('.mv-dir .chip').forEach(b => b.onclick = () => { f.dir = b.dataset.v; $('#mvView').querySelectorAll('.mv-dir .chip').forEach(x => { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', x === b); }); go(); });
  $('#mvClear').onclick = () => { S.mv = null; showMoves(); };
  S.mvN = MV_PAGE; return loadMoves();
}
async function loadMoves() {
  const f = S.mv, my = S.mvSeq = (S.mvSeq || 0) + 1, d = await api('/api/partmoves?' + new URLSearchParams({ ...f, limit: S.mvN }));
  if (my !== S.mvSeq || !$('#mvList')) return; // a newer search is on its way, or the page was left
  $('#mvW').innerHTML = '<option value="">All workers</option>' + [...new Set([...d.workers, ...(f.worker ? [f.worker] : [])])].map(w => `<option ${w === f.worker ? 'selected' : ''}>${esc(w)}</option>`).join('');
  const filtered = f.q || f.dir || f.worker || f.date; $('#mvClear').hidden = !filtered;
  let day = '';
  $('#mvList').innerHTML = d.moves.length ? d.moves.map(v => {
    const dd = v.at.slice(0, 10), head = dd === day ? '' : `${day ? '</div>' : ''}<div class="lg-day">${esc(dayName(dd))}</div><div class="card mv-day">`; day = dd;
    return `${head}<div class="mv-r" ${v.active ? `data-act="partOpen" data-id="${v.part_id}" tabindex="0"` : ''}>
      <div class="inv-ph">${v.photo ? `<img src="/api/partphotos/${v.photo}?thumb=1" alt="" loading="lazy">` : IC.box}</div>
      <div class="grow"><b class="mv-n">${esc(v.name)}</b>${v.part_no && !v.no_name ? `<span class="mono mv-pn">${esc(v.part_no)}</span>` : ''}${v.reason ? `<span class="mv-why">${esc(v.reason)}</span>` : ''}
        <small><span>${esc(v.worker || '')}</span> · ${esc(v.at.slice(11, 16))}</small></div>
      <div class="mv-q"><b class="${v.delta < 0 ? 'out' : 'in'}">${v.delta > 0 ? '+' : '−'}${fmtQ(Math.abs(v.delta))}</b><small><span>Stock</span> ${fmtQ(v.qty_after)}</small></div></div>`;
  }).join('') + `</div>${d.more ? '<div class="lg-more"><button class="btn" id="mvMore">Show more</button></div>' : ''}`
    : `<div class="card empty"><b>${filtered ? 'Nothing matches' : 'Nothing taken in or out yet'}</b></div>`;
  if ($('#mvMore')) $('#mvMore').onclick = e => { e.target.disabled = true; S.mvN += MV_PAGE; loadMoves().catch(() => { S.mvN -= MV_PAGE; e.target.disabled = false; }); };
}
// how many different parts are in the inventory, on the Parts tab (all of them, also while a filter is on)
const invTotal = n => { S.invTotal = n; const el = $('#invTot'); if (el) { el.textContent = fmtQ(n); el.hidden = false; } };
async function loadParts() {
  const my = S.invSeq = (S.invSeq || 0) + 1, f = S.inv;
  const d = await api('/api/parts?' + new URLSearchParams(f));
  if (my !== S.invSeq || !$('#invList')) return;
  S.invData = d; invTotal(d.total);
  if (S.meta && S.meta.parts_low !== d.low) { S.meta.parts_low = d.low; renderNav(); }
  const opts = (list, cur, all) => `<option value="">${all}</option>` + [...new Set([...list, ...(cur ? [cur] : [])])].map(x => `<option ${x === cur ? 'selected' : ''}>${esc(x)}</option>`).join('');
  $('#invCat').innerHTML = opts(d.categories, f.category, 'Category: all'); $('#invCat').classList.toggle('on', !!f.category);
  $('#invLoc').innerHTML = opts(d.locations, f.location, 'Location: all'); $('#invLoc').classList.toggle('on', !!f.location);
  $('#invLow .c').textContent = d.low;
  if (S.invUpdFilt) S.invUpdFilt();
  $('#invSub').innerHTML = `<span>Parts and components in the store</span>${d.low ? ` · <span>${d.low} low on stock</span>` : ''}`; // how many: on the Parts tab
  // one tap: only the parts of one product
  const chip = (v, name, n, dot) => `<button class="ip-c ${(f.product || '') === v ? 'on' : ''}" data-act="invProd" data-v="${v}" aria-pressed="${(f.product || '') === v}">${dot || ''}<span>${esc(name)}</span><em>${n}</em></button>`;
  if (f.product && f.product !== '-' && !d.products.some(x => x.product === f.product)) { f.product = ''; return loadParts(); }
  const pb = $('#invProds'), sx = pb.scrollLeft;
  pb.innerHTML = d.products.length ? chip('', 'All', d.total) + d.products.map(x => chip(x.product, x.name, x.n, prodDot(x.product))).join('') + (d.no_product || f.product === '-' ? chip('-', 'No product', d.no_product) : '') : '';
  pb.scrollLeft = sx;
  $('#invPsel').innerHTML = [['', 'Product: all'], ...d.products.map(x => [x.product, x.name]), ['-', 'No product']].map(([v, n]) => `<option value="${v}" ${v === (f.product || '') ? 'selected' : ''}>${esc(n)}</option>`).join('');
  $('#invPsel').classList.toggle('on', !!f.product);
  const filtered = f.q || f.category || f.location || f.low || f.product;
  $('#invList').innerHTML = (f.low ? '' : lowStockAlert(d.low_parts)) + (d.parts.length ? `<div class="inv-grid">${d.parts.map(partCard).join('')}</div>`
    : `<div class="card empty"><div class="big">📦</div><b>${filtered ? 'Nothing matches' : 'No parts yet'}</b><p>${filtered ? 'Try another search, or clear the filters.' : 'Press “Add part” to add the first component or part in the store.'}</p></div>`);
}
const prodDot = code => `<i class="ip-d" style="background:${prod(code).color}"></i>`;
const PIN = '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 21s7-6.1 7-11.5A7 7 0 0 0 5 9.500C5 14.900 12 21 12 21z"/><circle cx="12" cy="9.500" r="2.500"/></svg>';
function partCard(p) {
  const out = !(p.qty > 0);
  return `<div class="card inv-card ip ${p.low || out ? 'low' : ''}" data-act="partOpen" data-id="${p.id}" tabindex="0">
    <div class="inv-ph">${p.photo ? `<img src="/api/partphotos/${p.photo}?thumb=1" alt="" loading="lazy">` : IC.box}</div>
    <div class="inv-b"><b class="inv-name">${esc(p.name)}</b>${p.part_no && !p.no_name ? `<span class="mono inv-pn">${esc(p.part_no)}</span>` : ''}
      <span class="ip-loc ${p.location ? '' : 'none'}">${PIN}<span>${p.location ? esc(p.location) : 'No location'}</span></span>
      <span class="ip-use">${p.used_in.length ? p.used_in.map(x => `<span class="ip-p">${prodDot(x.product)}<span>${esc(x.name)}</span> ×${fmtQ(x.qty)}</span>`).join('') : '<span class="ip-p none">No product</span>'}${p.category ? `<span class="ip-cat">${esc(p.category)}</span>` : ''}</span></div>
    <div class="inv-q"><b>${fmtQ(p.qty)}</b><small>${esc(p.unit || '')}</small>${out ? '<span class="inv-lowtag">None left</span>' : p.low ? '<span class="inv-lowtag">Low</span>' : ''}</div>
  </div>`;
}
// a hidden file / camera picker. It is put on the page (not left floating): on iPhones a picker that is not on the
// page can be thrown away while the camera app is open, and then "Use Photo" does nothing.
function fileInput() {
  document.querySelectorAll('input.pick-tmp').forEach(x => x.remove());
  const i = document.createElement('input');
  i.className = 'pick-tmp'; i.setAttribute('aria-hidden', 'true'); i.tabIndex = -1;
  i.style.cssText = 'position:fixed;left:0;top:0;width:1px;height:1px;opacity:0;pointer-events:none';
  document.body.appendChild(i);
  return i;
}
// On a phone: ask first, take a photo or choose one. Newer Android phones open only the gallery for a plain picture
// field, without any way to use the camera. any = other files (PDF ...) may be chosen too
function pickFiles(got, { any = false } = {}) {
  const open = (cam, all) => {
    const inp = fileInput(); inp.type = 'file';
    if (!all) inp.accept = 'image/*';
    if (cam) inp.setAttribute('capture', 'environment'); else inp.multiple = true;
    inp.onchange = () => { const list = [...inp.files]; if (list.length) got(list); };
    inp.click();
  };
  if (!navigator.maxTouchPoints || matchMedia('(pointer:fine)').matches) return open(false, any);
  const w = document.createElement('div');
  w.className = 'pick-sheet';
  w.innerHTML = `<div role="dialog" aria-modal="true"><button class="btn pri" data-k="cam">${IC.cam}Take photo</button>
    <button class="btn" data-k="lib">${IC.img || IC.clip}Choose from phone</button>
    ${any ? `<button class="btn" data-k="file">${IC.file}Choose a file</button>` : ''}<button class="btn ghost" data-k="">Cancel</button></div>`;
  w.onclick = e => {
    const b = e.target.closest('button'); if (!b && e.target !== w) return;
    e.stopPropagation(); w.remove();
    if (b && b.dataset.k) open(b.dataset.k === 'cam', b.dataset.k === 'file');
  };
  document.body.appendChild(w);
}
// take (or choose) a picture: the PC compares it with the photos of every part and shows the closest ones
const photoReady = () => { fetch('/api/parts/identify/ready', { method: 'POST' }).catch(() => { }); };
function findPartByPhoto() { // the phone's own camera app takes the picture (works on every address)
  photoReady();
  const inp = fileInput(); inp.type = 'file'; inp.accept = 'image/*'; inp.setAttribute('capture', 'environment');
  inp.onchange = async () => { if (inp.files[0]) photoMatches(await smallPhoto(inp.files[0])); };
  inp.click();
}
// a phone photo is several MB: made 1280 px (about 0.2 MB) before it is sent, so the answer comes much faster
async function smallPhoto(file, max = 1280) {
  try {
    const bmp = await createImageBitmap(file, { imageOrientation: 'from-image' });
    const k = Math.min(1, max / Math.max(bmp.width, bmp.height));
    if (k === 1 && file.size < 600000) return file;
    const c = document.createElement('canvas'); c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k);
    c.getContext('2d').drawImage(bmp, 0, 0, c.width, c.height);
    const b = await new Promise(r => c.toBlob(r, 'image/jpeg', 0.85));
    return b ? new File([b], 'photo.jpg', { type: 'image/jpeg' }) : file;
  } catch (e) { return file; } // a format the browser cannot open (e.g. HEIC on a PC): the server copes
}
// a sure match: a label was read, or the best part is clearly ahead of the next one (tested: never wrong on 90 hard test photos)
// a different part scores up to about 35% (similar colours), a photo of the same part 55-90%: below 45 it is not taken as a match
const sureMatch = (x, i = 0) => !i && x && (x.label || (x.match >= 45 && (x.gap == null || x.gap >= 12)) || (x.match >= 40 && x.gap != null && x.gap >= 25));
async function identifyPhoto(blob, signal, quick) {
  const fd = new FormData(); fd.append('photo', blob, blob.name || 'photo.jpg'); if (quick) fd.append('quick', '1');
  const r = await fetch('/api/parts/identify', { method: 'POST', body: fd, signal });
  const d = await r.json(); if (!r.ok) throw new Error(d.error || 'Could not check the picture');
  return d;
}
// a confirmed match: the picture is kept with that part, so it is found better next time
function learnPhoto(pid, blob) {
  if (!blob || !S.worker) return;
  const fd = new FormData(); fd.append('worker', S.worker); fd.append('ref', '1'); fd.append('files', blob, blob.name || 'match.jpg');
  fetch(`/api/parts/${pid}/photos`, { method: 'POST', body: fd }).catch(() => { });
}
async function photoMatches(file) {
  const url = URL.createObjectURL(file);
  modal({ title: 'Which part is it?', sub: 'Comparing with the photos in the inventory…', body: `<div class="fp"><img class="fp-q" src="${url}" alt=""><div class="loading-steps"><i></i><i></i><i></i></div></div>` });
  let d;
  try { d = await identifyPhoto(file); } catch (e) { closeModal(); return toast(e.message, 'err'); }
  S.findPhoto = file;
  const good = d.matches.filter(x => x.label || x.match >= 35);
  const lbl = (x, i) => x.label ? ['good', 'Label read'] : sureMatch(x, i) ? ['good', 'Best match'] : ['ok', 'Possible'];
  const warn = { blurry: 'The picture is blurry - hold the phone still, or tap the part on the screen to focus.', dark: 'The picture is dark - turn on more light.' };
  modal({
    title: 'Which part is it?', sub: d.parts_with_photos ? (good.length ? 'Closest parts - tap the right one.' : 'Compared with the photos of the parts.') : 'No part has a photo yet, so there is nothing to compare with.',
    body: `<div class="fp"><img class="fp-q" src="${url}" alt="Your picture">
      ${(d.warn || []).map(w => `<div class="banner amber">${IC.alert}<span>${warn[w] || w}</span></div>`).join('')}
      ${good.length ? `<div class="fp-list">${good.map((x, i) => `<button class="fp-i ${sureMatch(x, i) ? 'first' : ''}" data-act="fpPick" data-id="${x.id}">
          <span class="inv-ph">${x.photo ? `<img src="/api/partphotos/${x.photo}?thumb=1" alt="">` : IC.box}</span>
          <span class="grow"><b>${esc(x.name)}</b>${x.part_no && !x.no_name ? `<small class="mono">${esc(x.part_no)}</small>` : ''}<small>${x.location ? '📍 ' + esc(x.location) + ' · ' : ''}<b class="fp-q2 ${x.low ? 'low' : ''}">${fmtQ(x.qty)} ${esc(x.unit || '')}</b> in stock</small></span>
          <span class="fp-m ${lbl(x, i)[0]}">${lbl(x, i)[1]}<small>${x.label ? '' : x.match + '%'}</small></span></button>`).join('')}</div>
        <label class="chk fp-learn"><input type="checkbox" id="fpLearn" checked><span>Keep this picture with the part I choose, so it is found better next time</span></label>`
        : `<div class="empty small">${d.parts_with_photos ? `<b>No saved part looks like this.</b> If it is a new part, add it - or measure it to find it by size.` : 'Add photos to parts so they can be found by picture.'}</div>`}
      <p class="small muted fp-tip">Tip: the part alone, filling most of the picture, on a plain background, in good light. A QR code or barcode label is read exactly.</p></div>`,
    foot: `<button class="btn" onclick="closeModal()">Close</button><button class="btn" data-act="partPhotoFind">${IC.cam}Take again</button><button class="btn" data-act="partMeasure" title="Measure the part on the measuring card (to tell sizes apart)">${IC.ruler}Measure</button><button class="btn pri" id="fpNew">${IC.plus}Add as new part</button>`,
    onOpen: m => { $('#fpNew', m).onclick = () => partForm(null, S.findPhoto); },
  });
}
// live: point the phone at a part - name, part number, stock and location show at once
async function partLiveScan() {
  if (!liveCamOK()) return findPartByPhoto(); // not on the https:// address: the phone's camera app instead
  photoReady();
  stopCamera();
  const w = document.createElement('div');
  w.id = 'camWrap'; w.className = 'cam-wrap pls';
  w.innerHTML = `<div class="cam-top"><b>Point the camera at a part</b><span class="grow"></span><button class="cam-x" id="camClose" title="Close">✕</button></div>
    <div class="cam-view" id="camView"><video id="camVid" playsinline muted autoplay></video><div class="pls-frame"></div></div>
    <div class="pls-res" id="plsRes"><div class="pls-wait">Starting camera…</div></div>
    <div class="pls-btns"><button class="btn" id="plsShot">${IC.img}Show all matches</button></div>`;
  document.body.appendChild(w);
  $('#camClose', w).onclick = stopCamera;
  const vid = $('#camVid', w), res = $('#plsRes', w);
  try { CAM.stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: { ideal: 'environment' }, width: { ideal: 1280 }, height: { ideal: 720 } } }); }
  catch (e) { stopCamera(); toast(e.name === 'NotAllowedError' ? 'Camera permission was blocked. Allow the camera for this site in the browser settings.' : 'Cannot open the camera - taking a picture instead.', 'err'); return findPartByPhoto(); }
  if (!document.body.contains(w)) { CAM.stream.getTracks().forEach(t => t.stop()); CAM.stream = null; return; }
  vid.srcObject = CAM.stream; CAM.on = true; vid.play().catch(() => { });
  const track = CAM.stream.getVideoTracks()[0], caps = track.getCapabilities ? track.getCapabilities() : {};
  try { if ((caps.focusMode || []).includes('continuous')) await track.applyConstraints({ advanced: [{ focusMode: 'continuous' }] }); } catch (e) { }
  res.innerHTML = '<div class="pls-wait">Looking… hold the part in the frame</div>';
  const cv = document.createElement('canvas');
  let shown = null, cand = null, seen = 0, frame = null, misses = 0, lastAt = 0;
  const grab = () => new Promise(r => {
    const W = vid.videoWidth, H = vid.videoHeight; if (!W) return r(null);
    // only what is inside the guide frame on the screen (the video is shown cropped to fill the screen)
    const view = vid.getBoundingClientRect(), sc = Math.max(view.width / W, view.height / H);
    const vw = view.width / sc, vh = view.height / sc, sx = (W - vw) / 2 + vw * 0.10, sy = (H - vh) / 2 + vh * 0.12, sw = vw * 0.80, sh = vh * 0.76;
    // 560 px is plenty to tell parts apart and about half the upload of 720 px (faster on a slow connection)
    const k = Math.min(1, 560 / Math.max(sw, sh)), c2 = document.createElement('canvas'); c2.width = Math.round(sw * k); c2.height = Math.round(sh * k);
    c2.getContext('2d').drawImage(vid, sx, sy, sw, sh, 0, 0, c2.width, c2.height);
    // made directly (5-10 ms): the browser's background way (toBlob) can take a whole second per picture
    const u = c2.toDataURL('image/jpeg', 0.72), bin = atob(u.slice(u.indexOf(',') + 1)), buf = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) buf[i] = bin.charCodeAt(i);
    r(new File([buf], 'live.jpg', { type: 'image/jpeg' }));
  });
  const card = p => `<div class="pls-card ${p.low ? 'low' : ''}">
      <span class="inv-ph">${p.photo ? `<img src="/api/partphotos/${p.photo}?thumb=1" alt="">` : IC.box}</span>
      <span class="grow"><b class="pls-name">${esc(p.name)}</b>${p.part_no && !p.no_name ? `<span class="mono pls-pn">${esc(p.part_no)}</span>` : ''}
        <span class="pls-loc">${[p.location && '📍 ' + esc(p.location), p.category && esc(p.category)].filter(Boolean).join(' · ')}</span></span>
      <span class="pls-q"><b>${fmtQ(p.qty)}</b><small>${esc(p.unit || '')}</small>${p.low ? '<em>Low</em>' : ''}</span></div>
    <div class="pls-acts"><button class="btn" data-k="out">− Take out</button><button class="btn ok" data-k="in">+ Add</button><button class="btn pri" data-k="open">Open</button></div>
    <div class="pls-sure">${p.label ? 'Label read' : `Match ${p.match}%`}</div>`;
  res.onclick = async e => {
    const b = e.target.closest('[data-k]'); if (!b || !shown) return;
    const p = shown, k = b.dataset.k; stopCamera();
    learnPhoto(p.id, p.label ? null : frame);
    if (location.hash !== '#/inventory') location.hash = '#/inventory';
    await openPart(p.id); if (k !== 'open') partMove(k);
  };
  $('#plsShot', w).onclick = async () => { const f = await grab(); stopCamera(); if (f) photoMatches(f); };
  const wait = () => '<div class="pls-wait">Looking… hold the part in the frame</div>';
  const show = (top, f) => {
    if (!shown || shown.id !== top.id || shown.qty !== top.qty) { shown = top; frame = f; res.innerHTML = card(top); if (navigator.vibrate) navigator.vibrate(40); }
  };
  let deep = false, quickTop = null;
  const tick = async () => {
    if (!CAM.on || !document.body.contains(w)) return;
    try {
      const f = await grab();
      if (f) {
        CAM.ctl = CAM.ctl && !CAM.ctl.signal.aborted ? CAM.ctl : new AbortController();
        // a fast look (about 0.2 s): the frame against the saved photos, both as taken and cut out
        const t0 = Date.now(), d = await identifyPhoto(f, CAM.ctl.signal, true), top = d.matches[0];
        if (CAM.on && top && top.label && d.matches.length > 1) { stopCamera(); if (location.hash !== '#/inventory') location.hash = '#/inventory'; return pickPart(d.matches, top.part_no); }
        if (!CAM.on || t0 < lastAt) return; // an older look that came back late: the newer one already counts
        lastAt = t0; quickTop = top && top.match >= 20 ? top : null;
        if (sureMatch(top)) {
          misses = 0;
          seen = cand === top.id ? seen + 1 : 1; cand = top.id;
          // shown at once; switching to a different part needs it twice in a row, so the card does not jump around
          if (!shown || seen >= 2 || top.label || top.match >= 70) show(top, f);
        } else {
          // the part left the frame (nothing like it any more): clear at once
          if ((!quickTop || !shown || quickTop.id !== shown.id) && ++misses >= 2 && shown) { shown = null; cand = null; seen = 0; res.innerHTML = wait(); }
          else if (!shown) res.innerHTML = d.parts_with_photos ? (d.warn || []).includes('dark') ? '<div class="pls-wait">Too dark - more light please</div>' : wait() : '<div class="pls-wait">No part has a photo yet - add photos to parts first</div>';
          // a likely part but not sure: one careful look (background cut away, a few seconds) on the side
          if (quickTop && !deep && (!shown || shown.id !== quickTop.id)) {
            deep = true;
            identifyPhoto(f, CAM.ctl.signal, false).then(d2 => {
              const t2 = d2.matches[0];
              // still the same part in the frame now? then it is shown
              if (CAM.on && sureMatch(t2) && quickTop && quickTop.id === t2.id) { misses = 0; cand = t2.id; seen = 2; show(t2, f); }
            }).catch(() => { }).finally(() => { deep = false; });
          }
        }
      }
    } catch (e) { if (!CAM.on) return; }
    if (CAM.on) setTimeout(tick, 60); // the next look starts right away
  };
  // two looks at a time, a moment apart: while one picture is being checked the next is already on its way
  tick(); CAM.timer = setTimeout(tick, 200);
}

// QR labels: tick the parts to print (the ones in the list now, so a filter there also shortens this list)
async function labelsPick() {
  const parts = $('#invList') && S.invData ? S.invData.parts : (await api('/api/parts')).parts, on = new Set();
  if (!parts.length) return toast('No parts in the list', 'err');
  const m = modal({
    title: 'Print QR labels', sub: 'Tick the parts to print.', wide: true,
    body: `<div class="ql-top"><div class="search grow">${IC.search}<input class="inp" id="qlQ" type="search" enterkeyhint="search" aria-label="Search parts" placeholder="Search parts" autocomplete="off"></div>
        <button type="button" class="btn" id="qlAll"></button></div>
      <div class="ql">${parts.map(p => `<label class="ql-i" data-s="${esc([p.name, p.part_no, p.location, p.category].filter(Boolean).join(' ').toLowerCase())}"><input type="checkbox" value="${p.id}">
        <span class="inv-ph">${p.photo ? `<img src="/api/partphotos/${p.photo}?thumb=1" alt="" loading="lazy">` : IC.box}</span>
        <span class="grow"><b>${esc(p.name)}</b>${p.part_no && !p.no_name ? `<small class="mono">${esc(p.part_no)}</small>` : ''}</span></label>`).join('')}</div>
      <div class="empty small" id="qlNone" hidden>Nothing matches</div>`,
    foot: `<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" id="qlGo">${IC.file}<span>Print labels</span> <span class="ql-n" id="qlN"></span></button>`,
  });
  const all = $('#qlAll', m), rowsQ = [...m.querySelectorAll('.ql-i')], shown = () => rowsQ.filter(r => !r.hidden);
  const draw = () => {
    rowsQ.forEach(r => { const c = r.firstElementChild; c.checked = on.has(+c.value); r.classList.toggle('on', c.checked); });
    const s = shown(); all.textContent = s.length && s.every(r => r.firstElementChild.checked) ? 'Deselect all' : 'Select all'; all.disabled = !s.length;
    $('#qlN', m).textContent = on.size || ''; $('#qlN', m).hidden = !on.size; $('#qlGo', m).disabled = !on.size;
  };
  m.querySelector('.ql').onchange = e => { const id = +e.target.value; if (e.target.checked) on.add(id); else on.delete(id); draw(); };
  // all = the ones shown: with a search it ticks only what was found
  all.onclick = () => { const s = shown(), off = s.every(r => r.firstElementChild.checked); s.forEach(r => { const id = +r.firstElementChild.value; if (off) on.delete(id); else on.add(id); }); draw(); };
  $('#qlQ', m).oninput = e => { const q = e.target.value.trim().toLowerCase(); rowsQ.forEach(r => { r.hidden = !r.dataset.s.includes(q); }); $('#qlNone', m).hidden = !!shown().length; draw(); };
  $('#qlGo', m).onclick = () => { window.open('/labels?ids=' + parts.filter(p => on.has(p.id)).map(p => p.id).join(','), '_blank'); closeModal(); };
  draw();
}

// ---- parts list per product: what one unit is made of, and how many more units the stock is enough for
async function loadBom() {
  const all = await api('/api/bom');
  const el = $('#bomView'); if (!el) return;
  S.bomAll = all;
  // a simple list: tap a product to see its parts
  el.innerHTML = `<p class="small muted bl-tip">How many can be built with the parts in store. Tap a product to see its parts.</p>
    <div class="bl">${all.map(b => `<button class="bl-r" data-act="bomOpen" data-p="${b.product}">${bomIcon(b)}
      <span class="grow"><b>${esc(b.name)}</b><small>${b.lines.length ? `<span>${b.lines.length}</span> <span>${b.lines.length === 1 ? 'part' : 'parts'}</span>` : 'No parts yet'}</small></span>
      ${b.lines.length ? `<span class="bl-n ${bomTone(b)}"><b>${fmtQ(b.can_build ?? 0)}</b><small>can build</small></span>` : ''}<i class="bl-c">›</i></button>`).join('')}</div>`;
}
const bomIcon = b => b.own ? `<span class="prod-ic sm bom-own">${IC.box}</span>` : `<span class="prod-ic sm" style="background:${prod(b.product).color}">${prod(b.product).icon}</span>`;
const bomTone = b => !b.can_build ? 'none' : b.can_build < 5 ? 'few' : '';
// one product: its parts, and what can be done with them
async function bomOpen(code) {
  const b = await api('/api/bom?product=' + code), short = b.lines.length > 1 ? b.limited_by : [];
  modal({
    title: esc(b.name), sub: b.item_no ? `No. <span class="mono">${esc(b.item_no)}</span>` : '',
    body: b.lines.length ? `<div class="bom-can ${bomTone(b)}"><b>${fmtQ(b.can_build ?? 0)}</b><span>can be built with the parts in store${short.length ? `<small>Fewest: ${short.map(esc).join(', ')}</small>` : ''}</span></div>
      <div class="bom-lines">${b.lines.map(l => `<div class="bom-l" data-act="partOpen" data-id="${l.id}"><span class="inv-ph">${l.photo ? `<img src="/api/partphotos/${l.photo}?thumb=1" alt="" loading="lazy">` : IC.box}</span>
        <span class="grow"><b>${esc(l.name)}</b><small>${fmtQ(l.per_unit)} ${esc(l.unit || '')} per unit</small></span>
        <span class="bom-st ${l.enough_for === 0 ? 'none' : l.low ? 'few' : ''}"><b>${fmtQ(l.qty)}</b><small>in stock</small></span></div>`).join('')}</div>
      ${b.step ? `<p class="small muted bom-auto">${IC.check}<span>Taken out of stock when <b>${esc(b.step.name)}</b> is ticked</span></p>` : ''}`
      : '<div class="empty">No parts yet. Press Edit to add them.</div>',
    foot: `${b.item_no ? `<a class="btn" href="/labels?prods=${encodeURIComponent(b.product)}" target="_blank" rel="noopener">${IC.file}QR label</a>` : ''}<button class="btn" data-act="bomEdit" data-p="${b.product}">${IC.edit}Edit</button>${b.lines.length ? `<button class="btn pri" data-act="bomUse" data-p="${b.product}">− Take out parts</button>` : ''}`,
  });
}
async function bomEdit(code) {
  if (!requireWorker()) return;
  const b = await api('/api/bom?product=' + code), inv = await api('/api/parts?sort=name'), steps = b.own ? [] : await api('/api/steps?product=' + code);
  let lines = b.lines.map(l => ({ part_id: l.id, qty: l.per_unit }));
  const pname = id => { const p = inv.parts.find(x => x.id === id); return p ? p.name + (p.part_no && !p.no_name ? ' · ' + p.part_no : '') : '?'; };
  const m = modal({
    title: `Parts list · ${esc(b.name)}`, sub: `The parts one ${esc(b.name)} is made of.`, wide: true,
    body: `<label class="f" for="bomNo">Product number</label><input class="inp mono" id="bomNo" value="${esc(b.item_no || '')}" placeholder="e.g. SK-UPS-1000" autocomplete="off" style="margin-bottom:14px">
      <label class="f">Parts in one ${esc(b.name)}</label><div id="bomRows"></div>
      <div class="bom-add"><input class="inp" id="bomPick" list="bomParts" placeholder="Add a part: type its name or part number…" autocomplete="off"><datalist id="bomParts">${inv.parts.map(p => `<option value="${esc(p.name + (p.part_no && !p.no_name ? ' · ' + p.part_no : ''))}">`).join('')}</datalist></div>
      ${b.own ? '' : `<label class="f" style="margin-top:16px">Take these parts out of stock by themselves</label>
      <select class="inp" id="bomStep"><option value="">No - only count how many units can be built</option>${steps.filter(st => st.active).map(st => `<option value="${st.id}" ${b.step && b.step.id === st.id ? 'selected' : ''}>When “${esc(st.name)}” is ticked</option>`).join('')}</select>
      <p class="small muted" style="margin:6px 0 0">If chosen: when that step is ticked for a unit, one set of these parts leaves the stock (once per unit, written in the stock history with the unit's serial). Un-ticking it puts them back.</p>`}`,
    foot: `${b.own ? '<button class="btn ghost" style="color:var(--red)" id="bomDel">Remove this product</button><span class="grow"></span>' : ''}<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" id="bomSave">Save list</button>`,
  });
  const draw = () => {
    $('#bomRows', m).innerHTML = lines.length ? lines.map((l, i) => `<div class="bom-row"><span class="grow">${esc(pname(l.part_id))}</span>
      <input class="inp" type="number" inputmode="decimal" min="0" step="any" value="${l.qty}" data-i="${i}" aria-label="How many per unit"><span class="small muted">per unit</span>
      <button class="btn sm ghost" data-del="${i}" aria-label="Remove">${IC.x}</button></div>`).join('') : '<div class="muted small" style="padding:8px 0">No parts yet - add them below.</div>';
    $('#bomRows', m).querySelectorAll('input').forEach(i => i.oninput = () => { lines[+i.dataset.i].qty = i.value; });
    $('#bomRows', m).querySelectorAll('[data-del]').forEach(x => x.onclick = () => { lines.splice(+x.dataset.del, 1); draw(); });
  };
  draw();
  $('#bomPick', m).onchange = e => {
    const v = e.target.value.trim(), p = inv.parts.find(x => x.name + (x.part_no && !x.no_name ? ' · ' + x.part_no : '') === v) || inv.parts.find(x => x.part_no && x.part_no.toLowerCase() === v.toLowerCase());
    if (!p) return toast('Choose a part from the list (add it on the Parts tab first if it is not there)', 'err');
    if (!lines.some(l => l.part_id === p.id)) lines.push({ part_id: p.id, qty: 1 });
    e.target.value = ''; draw();
  };
  if ($('#bomDel', m)) $('#bomDel', m).onclick = async () => {
    if (!await ask({ title: `Remove ${esc(b.name)}?`, message: 'Its parts list is removed. The parts themselves stay in the store.', okText: 'Remove', danger: true })) return bomEdit(code);
    await api('/api/bomgroups/' + code, { method: 'DELETE', body: {} }); closeModal(); toast(`${b.name} removed`); loadBom();
  };
  $('#bomSave', m).onclick = once(async () => {
    await api('/api/bom/' + code, { method: 'PUT', body: { lines, step_id: +($('#bomStep', m) || {}).value || null, item_no: $('#bomNo', m).value } });
    closeModal(); toast('Parts list saved'); loadBom();
  });
}

async function bomNew(then) {
  if (!requireWorker()) return;
  const name = await ask({ title: 'New product or kit', message: 'Any product, model or kit that uses parts from the store (e.g. UPS 2000VA, Repair kit). It gets its own parts list.', input: { label: 'Name', placeholder: 'e.g. UPS 2000VA' }, okText: 'Add', required: true });
  if (!name || !name.trim()) return null;
  const b = await api('/api/bomgroups', { method: 'POST', body: { name } });
  toast(`${b.name} added`);
  if (then) return b;
  loadBom(); bomEdit(b.product); return b;
}
async function bomUse(code) {
  if (!requireWorker()) return;
  const b = (S.bomAll || []).find(x => x.product === code) || await api('/api/bom?product=' + code);
  if (!b.lines.length) return toast(`${b.name} has no parts listed yet`, 'err');
  const m = modal({
    title: `Take out parts · ${esc(b.name)}`, sub: `One set = ${b.lines.map(l => `${fmtQ(l.per_unit)} ${esc(l.name)}`).join(', ')}`,
    body: `<label class="f" for="buN">For how many units</label>
      <div class="pm-step"><button type="button" class="pm-b" data-d="-1">−</button><input class="inp" id="buN" type="number" inputmode="numeric" min="1" step="1" value="1"><button type="button" class="pm-b" data-d="1">+</button></div>
      <div class="bu-list" id="buList"></div>
      <label class="f" for="buWhy" style="margin-top:12px">Used for (optional)</label><input class="inp" id="buWhy" placeholder="e.g. repair order 1234" autocomplete="off">`,
    foot: `<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" id="buSave">Take out</button>`,
  });
  const n = $('#buN', m), draw = () => { const k = Math.max(1, parseInt(n.value) || 1);
    $('#buList', m).innerHTML = b.lines.map(l => { const need = l.per_unit * k, ok = need <= l.qty; return `<div class="bu-l ${ok ? '' : 'bad'}"><span class="grow">${esc(l.name)}</span><span>${fmtQ(need)} ${esc(l.unit || '')}</span><small>${ok ? `${fmtQ(l.qty - need)} left` : `only ${fmtQ(l.qty)}`}</small></div>`; }).join(''); };
  n.oninput = draw; m.querySelectorAll('.pm-b').forEach(x => x.onclick = () => { n.value = Math.max(1, (parseInt(n.value) || 1) + +x.dataset.d); draw(); }); draw();
  $('#buSave', m).onclick = once(async () => {
    await api(`/api/bom/${code}/use`, { method: 'POST', body: { count: n.value, reason: $('#buWhy', m).value } });
    closeModal(); toast('Parts taken out'); if ($('#bomView')) loadBom(); else partsChanged();
  });
}
// from a part's page (or right after adding it): put the part in a product's parts list
async function partUsedIn(pid, back) {
  if (!requireWorker()) return;
  const all = S.bomAll = await api('/api/bom');
  const m = modal({
    title: 'Used in which product?', sub: 'The part is added to that product\'s parts list.',
    body: `<label class="f">Product</label><select class="inp" id="uiP">${all.map(b => `<option value="${b.product}">${esc(b.name)}</option>`).join('')}<option value="__new">+ New product or kit…</option></select>
      <label class="f" style="margin-top:12px">How many in one unit</label><input class="inp" id="uiQ" type="number" inputmode="decimal" min="0" step="any" value="1">`,
    foot: `<button class="btn" id="uiBack">Cancel</button><button class="btn pri" id="uiSave">Save</button>`,
  });
  $('#uiBack', m).onclick = () => back ? back() : closeModal();
  $('#uiSave', m).onclick = once(async () => {
    let code = $('#uiP', m).value; const q = $('#uiQ', m).value;
    if (code === '__new') { const b = await bomNew(true); if (!b) return partUsedIn(pid, back); code = b.product; }
    S.part = await api(`/api/parts/${pid}/usedin`, { method: 'POST', body: { product: code, qty: q } });
    toast('Parts list updated'); partDetail();
  });
}

// ---- measuring card: lay the part on the printed card, take a photo, get its size in mm and the parts of that size
function measurePart(skipHelp) {
  // until the first good measurement on this phone, explain the printed card before the camera opens
  if (!skipHelp && !localStorage.getItem('seakuda.measured')) {
    return modal({
      title: 'Measure a part', sub: 'You need the printed Seakuda measuring card.',
      body: `<ol class="ms-how"><li><b>Print the measuring card</b> on A4 at 100% size (not "fit to page").</li>
        <li><b>Lay the part flat</b> in the white area of the card.</li>
        <li><b>Take the photo straight from above</b>, so all 4 black corner squares are in the picture, in good light.</li></ol>`,
      foot: `<a class="btn" href="/measure-card" target="_blank" rel="noopener">${IC.file}Print card</a><button class="btn pri" id="msGo">${IC.cam}Start</button>`,
      onOpen: m => { $('#msGo', m).onclick = () => { closeModal(); measurePart(true); }; },
    });
  }
  if (liveCamOK() && !S.measurePhotoOnly) return measureLive();
  S.measurePhotoOnly = false;
  const inp = fileInput(); inp.type = 'file'; inp.accept = 'image/*'; inp.setAttribute('capture', 'environment');
  inp.onchange = () => { const file = inp.files[0]; if (file) measureFile(file); };
  inp.click();
}

// live: the camera stays open, the size shows about once a second; when it reads the same a few times in a row
// a sharp picture is taken and measured, and the usual result opens
async function measureLive() {
  stopCamera();
  const w = document.createElement('div');
  w.id = 'camWrap'; w.className = 'cam-wrap msl';
  w.innerHTML = `<div class="cam-top"><b>Measure: lay the part on the card</b><span class="grow"></span><button class="cam-x" id="camClose" title="Close">✕</button></div>
    <div class="cam-view" id="camView"><video id="camVid" playsinline muted autoplay></video><svg class="msl-ov" id="mslOv" preserveAspectRatio="xMidYMid slice"></svg></div>
    <div class="msl-res" id="mslRes"><div class="pls-wait">Starting camera…</div></div>
    <div class="pls-btns msl-btns"><button class="btn" id="mslPhoto">${IC.cam}Take photo instead</button><button class="btn pri" id="mslUse" disabled>${IC.check}Use this</button></div>`;
  document.body.appendChild(w);
  $('#camClose', w).onclick = stopCamera;
  $('#mslPhoto', w).onclick = () => { stopCamera(); S.measurePhotoOnly = true; measurePart(true); };
  const vid = $('#camVid', w), res = $('#mslRes', w), ov = $('#mslOv', w), use = $('#mslUse', w);
  try { CAM.stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: { ideal: 'environment' }, width: { ideal: 1920 }, height: { ideal: 1080 } } }); }
  catch (e) {
    stopCamera(); toast(e.name === 'NotAllowedError' ? 'Camera permission was blocked. Allow the camera for this site in the browser settings.' : 'Cannot open the camera - taking a picture instead.', 'err');
    S.measurePhotoOnly = true; return measurePart(true);
  }
  if (!document.body.contains(w)) { CAM.stream.getTracks().forEach(t => t.stop()); CAM.stream = null; return; }
  vid.srcObject = CAM.stream; CAM.on = true; vid.play().catch(() => { });
  const track = CAM.stream.getVideoTracks()[0], caps = track.getCapabilities ? track.getCapabilities() : {};
  try { if ((caps.focusMode || []).includes('continuous')) await track.applyConstraints({ advanced: [{ focusMode: 'continuous' }] }); } catch (e) { }
  res.innerHTML = '<div class="pls-wait">Hold the phone straight above the card, all 4 black corner squares in view</div>';
  const cv = document.createElement('canvas');
  const grab = (max, q) => new Promise(r => {
    const W = vid.videoWidth, H = vid.videoHeight; if (!W) return r(null);
    const k = Math.min(1, max / Math.max(W, H)); cv.width = Math.round(W * k); cv.height = Math.round(H * k);
    cv.getContext('2d').drawImage(vid, 0, 0, cv.width, cv.height);
    cv.toBlob(b => r(b ? new File([b], 'measure.jpg', { type: 'image/jpeg' }) : null), 'image/jpeg', q);
  });
  const hist = [];
  let last = null, done = false;
  const same = (a, b) => Math.abs(a.L - b.L) <= 0.6 && Math.abs(a.D - b.D) <= 0.25;
  const finish = async () => {
    if (done) return; done = true; CAM.on = false;
    const f = await grab(3000, 0.92); stopCamera();
    if (f) measureFile(f);
  };
  use.onclick = finish;
  const draw = d => {
    const W = vid.videoWidth, H = vid.videoHeight;
    ov.setAttribute('viewBox', `0 0 ${W} ${H}`);
    const pts = a => a.map(([x, y]) => `${(x * W).toFixed(1)},${(y * H).toFixed(1)}`).join(' ');
    ov.innerHTML = d ? `<polygon class="msl-card" points="${pts(d.card)}"/><polygon class="msl-box" points="${pts(d.box)}"/>` : '';
  };
  const loop = async () => {
    if (!CAM.on || done || !document.body.contains(w)) return;
    const f = await grab(1280, 0.8);
    if (f) {
      const fd = new FormData(); fd.append('photo', f, 'live.jpg');
      CAM.ctl = new AbortController();
      try {
        const r = await fetch('/api/parts/measure?live=1', { method: 'POST', body: fd, signal: CAM.ctl.signal }); const d = await r.json();
        if (done || !CAM.on) return;
        if (!r.ok) throw new Error(d.error);
        const L = d.screw ? d.shank : d.length, D = d.screw ? d.dia : d.width;
        last = { L, D }; hist.push(last); if (hist.length > 3) hist.shift();
        draw(d); use.disabled = false;
        const steady = hist.length === 3 && same(hist[0], hist[1]) && same(hist[1], hist[2]);
        res.innerHTML = `<div class="msl-size">${d.screw ? (d.thread && d.std_len ? `${d.thread} × ${fmtQ(d.std_len)}` : `${d.thread ? d.thread + ' × ' : ''}${fmtQ(L)} mm`) : `${fmtQ(d.length)} × ${fmtQ(d.width)} mm`}</div>
          <div class="msl-sub">${d.screw ? `length ${fmtQ(L)} mm · Ø ${fmtQ(D)} mm` : 'length × width'} · ${steady ? '<b>Steady - measuring…</b>' : `hold still${'.'.repeat(hist.length)}`}</div>`;
        if (steady) return finish();
      } catch (e) {
        if (e.name === 'AbortError' || done) return;
        hist.length = 0; draw(null); use.disabled = true;
        const msg = String(e.message || '');
        res.innerHTML = `<div class="msl-hint">${IC.alert}<span>${esc(/No measuring card/.test(msg) ? 'Point the camera at the measuring card - all 4 black corner squares in view.'
          : /corner squares could be seen/.test(msg) ? msg.replace(/ Hold the phone[^.]*\./, '') + ' Hold the phone higher.'
          : /No part was found/.test(msg) ? 'Card found. Lay the part flat in the white middle of the card.' : msg || 'Looking…')}</span></div>`;
      }
    }
    CAM.timer = setTimeout(loop, 120);
  };
  loop();
}

async function measureFile(file) {
    const into = S.measureInto; S.measureInto = null; // started in the Add part / Edit form: the form stays open
    if (into) into.busy(); else modal({ title: 'Measuring…', sub: 'Finding the card and the part', body: '<div class="loading-steps"><i></i><i></i><i></i></div>' });
    const fd = new FormData(); fd.append('photo', file, file.name || 'photo.jpg');
    let d;
    try { const r = await fetch('/api/parts/measure', { method: 'POST', body: fd }); d = await r.json(); if (!r.ok) throw new Error(d.error); }
    catch (e) {
      if (into) return into.fail(e.message || 'Please try again');
      return modal({ title: 'Could not measure', body: `<div class="banner amber">${IC.alert}<span>${esc(e.message || 'Please try again')}</span></div>
        <ol class="ms-how"><li>Lay the part flat in the white area of the <b>printed measuring card</b>.</li><li>Hold the phone <b>straight above</b> it, so all 4 black corner squares are in the picture.</li><li>Good light, no shadow or glare on the card.</li></ol>`,
        foot: `<a class="btn" href="/measure-card" target="_blank" rel="noopener">${IC.file}Print card</a><span class="grow"></span><button class="btn" onclick="closeModal()">Close</button><button class="btn pri" data-act="partMeasureNow">${IC.cam}Take again</button>` });
    }
    localStorage.setItem('seakuda.measured', '1');
    const L = d.screw ? d.shank : d.length, D = d.screw ? d.dia : d.width;
    if (into) return into.done(d, d.screw ? (d.std_len || L) : d.length, d.screw ? (d.thread ? parseFloat(d.thread.slice(1)) : D) : d.width);
    // not in the inventory yet (no part of this size): offer to add it, with the size and a photo filled in
    const known = d.matches.some(x => x.fits);
    let forPart = S.measureFor && S.part && S.part.part.id === S.measureFor ? S.part.part : null;
    // found by its photo but no size saved yet: offer to save the measured size to it
    const lookAlike = !forPart && d.matches[0] && d.matches[0].no_size && d.matches[0].fits ? d.matches[0] : null;
    if (lookAlike) forPart = lookAlike;
    const mLen = d.screw ? (d.std_len || L) : d.length, mDia = d.screw ? (d.thread ? parseFloat(d.thread.slice(1)) : D) : d.width;
    const addNew = async () => {
      const name = d.screw ? `${d.thread ? d.thread + ' x ' : ''}${fmtQ(d.std_len || L)} screw` : '';
      const len = mLen, dia = mDia;
      let pic = null;
      try { if (d.photo) pic = new File([await (await fetch(d.photo)).blob()], 'measured.jpg', { type: 'image/jpeg' }); } catch (e) { /* no photo then */ }
      partForm(null, pic, { name, category: d.screw ? 'Screws' : '', size_len: len, size_dia: dia });
    };
    const m = modal({
      title: d.screw ? (d.thread && d.std_len ? `${d.thread} × ${fmtQ(d.std_len)}` : `${d.thread ? d.thread + ' × ' : ''}${fmtQ(L)} mm`) : `${fmtQ(d.length)} × ${fmtQ(d.width)} mm`,
      sub: d.screw ? `${d.std_len ? `Standard size ${d.thread || ''} × ${fmtQ(d.std_len)} · measured ` : 'Screw: '}length ${fmtQ(L)} mm without the head (${fmtQ(d.length)} mm with it), thread Ø ${fmtQ(D)} mm, head Ø ${fmtQ(d.head_dia)} mm` : `Length ${fmtQ(d.length)} mm, width ${fmtQ(d.width)} mm`,
      body: `${forPart ? `<div class="ms-new ms-for">${IC.ruler}<div>${lookAlike ? `<b>Looks like ${esc(forPart.name)}</b><span>Found by its photo - no size saved for it yet. Save this size to it?</span><br>` : `<b>Save to ${esc(forPart.name)}?</b>`}<span>Length <b>${fmtQ(mLen)} mm</b>, diameter / width <b>${fmtQ(mDia)} mm</b>${forPart.size_len != null || forPart.size_dia != null ? ` (now ${forPart.size_len != null ? fmtQ(forPart.size_len) : '-'} mm, ${forPart.size_dia != null ? fmtQ(forPart.size_dia) : '-'} mm)` : ''}, and this measured photo is kept with the part.</span></div></div>` : known ? '' : `<div class="ms-new">${IC.plus}<div><b>Not in the inventory yet</b><span>No part of this size is saved. Add it now? The size and a photo are filled in for you.</span></div></div>`}<div class="ms"><div class="ms-pics">${d.photo ? `<img class="ms-cut" src="${d.photo}" alt="The part">` : ''}${d.zoom ? `<img class="ms-zoom" src="${d.zoom}" alt="Close-up of the measured part">` : ''}</div>
        ${d.matches.length ? `<div class="fp-list">${d.matches.map((x, i) => `<button class="fp-i ${x.fits && !i ? 'first' : ''}" data-act="partOpen" data-id="${x.id}">
            <span class="inv-ph">${x.photo ? `<img src="/api/partphotos/${x.photo}?thumb=1" alt="">` : IC.box}</span>
            <span class="grow"><b>${esc(x.name)}</b>${x.part_no && !x.no_name ? `<small class="mono">${esc(x.part_no)}</small>` : ''}<small>${[x.size_len != null && `${fmtQ(x.size_len)} mm`, x.size_dia != null && `Ø ${fmtQ(x.size_dia)} mm`].filter(Boolean).join(' · ')} · ${fmtQ(x.qty)} ${esc(x.unit || '')} in stock</small></span>
            <span class="fp-m ${x.fits ? 'good' : 'weak'}">${x.no_size ? (x.fits ? 'Looks like it' : 'Maybe') : x.fits ? 'Fits' : 'Different size'}${x.look ? `<small>photo ${x.look}%</small>` : ''}</span></button>`).join('')}</div>`
          : `<div class="empty small">No part has a size yet. Enter the length and diameter in a part's details (Edit) and it can be found by measuring.</div>`}
        <p class="small muted fp-tip">The blue box shows what was measured. Hold the phone straight above the card for the best result (about ±0.3 mm).</p></div>`,
      foot: forPart
        ? `<button class="btn" onclick="closeModal()">Cancel</button><button class="btn" data-act="partMeasureNow">${IC.ruler}Measure again</button><button class="btn pri ms-save">${IC.check}Save to this part</button>`
        : known
        ? `<a class="btn" href="/measure-card" target="_blank" rel="noopener">${IC.file}Card</a><span class="grow"></span><button class="btn" onclick="closeModal()">Close</button><button class="btn pri" data-act="partMeasureNow">${IC.ruler}Measure again</button>`
        : `<button class="btn" onclick="closeModal()">Not now</button><button class="btn" data-act="partMeasureNow">${IC.ruler}Measure again</button><button class="btn pri ms-add">${IC.plus}Add to inventory</button>`,
    });
    const ab = m.querySelector('.ms-add'); if (ab) ab.onclick = addNew;
    const sb = m.querySelector('.ms-save');
    if (sb) sb.onclick = once(async () => {
      if (!requireWorker()) return;
      S.part = await api('/api/parts/' + forPart.id, { method: 'PATCH', body: { size_len: mLen, size_dia: mDia } });
      try {
        if (d.photo) S.part = await uploadFiles(`/api/parts/${forPart.id}/photos`, [new File([await (await fetch(d.photo)).blob()], 'measured.jpg', { type: 'image/jpeg' })], sb, { keep_bg: '1' }); // already only the part
      } catch (e) { /* the size is saved even if the photo is not */ }
      S.measureFor = null; toast('Size and photo saved', 'ok'); partDetail(); partsChanged();
    });
}
async function openPart(id) { S.part = await api('/api/parts/' + id); partDetail(); }
// remove (or bring back) parts of a photo's background by hand: paint over the picture. Its own layer above
// everything, so a form underneath (Add part) keeps what was typed.
// how much of a point is kept: the mask comes as black and white, or (painted here before) as white that is more or
// less see-through. Very faint = nothing: newer iPhones add tiny noise to what a page reads from a picture.
const keptOf = (d, i) => { const v = d[i] * d[i + 3] / 255; return v < 16 ? 0 : v > 239 ? 255 : v; };
// Edit photo (Add part / Edit part): turn, crop, and with or without its background. `pic` is only changed on Done, and saved with the part.
// The photo and what is kept of it (mask) are always changed together, so they can never end up facing different ways
async function photoEditor(pic, done) {
  const load = src => new Promise((ok, no) => { const i = new Image(); i.onload = () => ok(i); i.onerror = () => no(new Error('picture')); i.src = src; });
  const canvas = (w, h) => { const c = document.createElement('canvas'); c.width = Math.max(1, Math.round(w)); c.height = Math.max(1, Math.round(h)); return c; };
  const blobOf = (c, type) => new Promise((ok, no) => c.toBlob(b => b ? ok(b) : no(new Error('picture')), type, 0.92));
  const m = document.createElement('div'); m.className = 'be-wrap';
  m.innerHTML = `<div class="be-box ph-ed"><div class="be-head"><b>Edit photo</b></div>
    <div class="be"><div class="be-stage white"><div class="pe-box"><canvas id="peCv"></canvas><div class="pe-crop" id="peCrop" hidden><i data-c="tl"></i><i data-c="tr"></i><i data-c="bl"></i><i data-c="br"></i></div></div><div class="pls-wait" id="peWait">Loading…</div></div>
      <div class="seg pe-bg" id="peBg" hidden><button type="button" data-k="0">No background</button><button type="button" data-k="1">Original</button></div>
      <div class="pe-tools" id="peTools"><button type="button" class="btn" data-t="left"><b>↺</b><span>Rotate left</span></button><button type="button" class="btn" data-t="right"><b>↻</b><span>Rotate right</span></button><button type="button" class="btn" data-t="crop"><svg class="ic" viewBox="0 0 24 24"><path d="M6 2v14a2 2 0 0 0 2 2h14M2 6h14a2 2 0 0 1 2 2v14"/></svg><span>Crop</span></button><button type="button" class="btn" data-t="bg">${IC.edit}<span>Background</span></button></div>
      <div class="pe-tools two" id="peCropT" hidden><button type="button" class="btn" data-t="nocrop">Cancel crop</button><button type="button" class="btn pri" data-t="docrop">${IC.check}Crop</button></div></div>
    <div class="be-foot"><button type="button" class="btn" id="peCancel">Cancel</button><span class="grow"></span><button type="button" class="btn pri" id="peDone">${IC.check}Done</button></div></div>`;
  document.body.appendChild(m);
  const close = () => m.remove(), cv = $('#peCv', m), cropBox = $('#peCrop', m);
  $('#peCancel', m).onclick = close;
  // the photo and its mask as two pictures of the same size; the mask is see-through where the background goes
  let ph, mk = null, keep = pic.keep || !pic.cut, changed = false, painted = false, busy = false, box = null;
  const maskOf = (src, w, h) => {
    const c = canvas(w, h), x = c.getContext('2d'); x.drawImage(src, 0, 0, c.width, c.height);
    const d = x.getImageData(0, 0, c.width, c.height); for (let i = 0; i < d.data.length; i += 4) { d.data[i + 3] = keptOf(d.data, i); d.data[i] = d.data[i + 1] = d.data[i + 2] = 255; }
    x.putImageData(d, 0, 0); return c;
  };
  try {
    const [img, mi] = await Promise.all([load(pic.url), pic.cut && pic.maskUrl ? load(pic.maskUrl) : null]);
    const k = Math.min(1, 2000 / Math.max(img.naturalWidth, img.naturalHeight));
    ph = canvas(img.naturalWidth * k, img.naturalHeight * k); ph.getContext('2d').drawImage(img, 0, 0, ph.width, ph.height);
    if (mi) mk = maskOf(mi, ph.width, ph.height);
  } catch (e) { toast('Could not open the picture', 'err'); return close(); }
  if (!m.isConnected) return;
  $('#peWait', m).remove();
  const flat = max => { // as it will look: the part on white, or the whole photo
    const k = Math.min(1, max / Math.max(ph.width, ph.height)), c = canvas(ph.width * k, ph.height * k), x = c.getContext('2d');
    x.drawImage(ph, 0, 0, c.width, c.height);
    if (mk && !keep) { x.globalCompositeOperation = 'destination-in'; x.drawImage(mk, 0, 0, c.width, c.height); x.globalCompositeOperation = 'destination-over'; x.fillStyle = '#fff'; x.fillRect(0, 0, c.width, c.height); }
    return c;
  };
  const show = () => {
    const c = flat(1400); cv.width = c.width; cv.height = c.height; cv.getContext('2d').drawImage(c, 0, 0);
    $('#peBg', m).hidden = !mk || !!box; $('#peBg', m).querySelectorAll('button').forEach(b => b.classList.toggle('on', (b.dataset.k === '1') === keep));
    $('#peTools', m).hidden = !!box; $('#peCropT', m).hidden = !box; cropBox.hidden = !box;
    if (box) Object.assign(cropBox.style, { left: box.x * 100 + '%', top: box.y * 100 + '%', width: box.w * 100 + '%', height: box.h * 100 + '%' });
  };
  const turn = (c, right) => { const o = canvas(c.height, c.width), x = o.getContext('2d'); if (right) { x.translate(o.width, 0); x.rotate(Math.PI / 2); } else { x.translate(0, o.height); x.rotate(-Math.PI / 2); } x.drawImage(c, 0, 0); return o; };
  const part = (c, b) => { const o = canvas(c.width * b.w, c.height * b.h); o.getContext('2d').drawImage(c, Math.round(c.width * b.x), Math.round(c.height * b.y), o.width, o.height, 0, 0, o.width, o.height); return o; };
  const empty = c => { const s = canvas(100, 100), x = s.getContext('2d'); x.drawImage(c, 0, 0, 100, 100); const d = x.getImageData(0, 0, 100, 100).data; let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i] > 127) n++; return n < 40; };
  const doCrop = () => {
    const full = box.w > 0.995 && box.h > 0.995, b = box;
    if (!full) {
      const nm = mk && part(mk, b);
      if (nm && !keep && empty(nm)) { toast('There is no part inside the box', 'err'); return false; }
      ph = part(ph, b); mk = nm && !empty(nm) ? nm : null; if (!mk) keep = true; changed = true;
    }
    box = null; return true;
  };
  const T = {
    left: () => { ph = turn(ph); mk = mk && turn(mk); changed = true; }, right: () => { ph = turn(ph, true); mk = mk && turn(mk, true); changed = true; },
    crop: () => { box = { x: 0.06, y: 0.06, w: 0.88, h: 0.88 }; }, nocrop: () => { box = null; }, docrop: () => { doCrop(); },
    bg: async () => bgEditor({
      photo: URL.createObjectURL(await blobOf(ph, 'image/jpeg')), mask: mk && !keep ? URL.createObjectURL(await blobOf(mk, 'image/png')) : null,
      save: (blob, { mask }) => { mk = maskOf(mask, ph.width, ph.height); keep = false; painted = true; show(); },
    }),
  };
  m.querySelectorAll('[data-t]').forEach(b => b.onclick = async () => { if (busy) return; busy = true; try { await T[b.dataset.t](); show(); } catch (e) { toast('This photo cannot be changed here', 'err'); } busy = false; });
  $('#peBg', m).onclick = e => { const b = e.target.closest('button'); if (b) { keep = b.dataset.k === '1'; show(); } };
  // the crop box: pull a corner, or move the whole box
  cropBox.onpointerdown = e => {
    e.preventDefault(); cropBox.setPointerCapture(e.pointerId);
    const c = e.target.dataset.c || '', r = cv.getBoundingClientRect(), s = { ...box }, x0 = e.clientX, y0 = e.clientY, mw = Math.min(1, 48 / r.width), mh = Math.min(1, 48 / r.height), lim = (v, a, b) => Math.max(a, Math.min(b, v));
    cropBox.onpointermove = ev => {
      const dx = (ev.clientX - x0) / r.width, dy = (ev.clientY - y0) / r.height;
      if (!c) { box.x = lim(s.x + dx, 0, 1 - s.w); box.y = lim(s.y + dy, 0, 1 - s.h); }
      else {
        if (c[1] === 'l') { box.x = lim(s.x + dx, 0, s.x + s.w - mw); box.w = s.x + s.w - box.x; } else box.w = lim(s.w + dx, mw, 1 - s.x);
        if (c[0] === 't') { box.y = lim(s.y + dy, 0, s.y + s.h - mh); box.h = s.y + s.h - box.y; } else box.h = lim(s.h + dy, mh, 1 - s.y);
      }
      show();
    };
    cropBox.onpointerup = cropBox.onpointercancel = () => { cropBox.onpointermove = null; };
  };
  $('#peDone', m).onclick = once(async () => {
    if (box && !doCrop()) return;
    try {
      if (changed || painted) {
        const f = changed ? await blobOf(ph, 'image/jpeg') : null, mb = mk ? await blobOf(mk, 'image/png') : null, k = keep; keep = false; const cut = mk ? flat(700).toDataURL('image/jpeg', 0.85) : null; keep = k;
        if (f) { pic.file = new File([f], (pic.name || (pic.file && pic.file.name) || 'photo').replace(/\.[^.]*$/, '') + '.jpg', { type: 'image/jpeg' }); pic.url = URL.createObjectURL(f); pic.turned = true; }
        pic.cut = cut; pic.mask = mb || undefined; pic.maskUrl = mb ? URL.createObjectURL(mb) : null; if (painted) pic.painted = true;
      }
      pic.keep = keep; done(); close();
    } catch (e) { toast('This photo cannot be changed here', 'err'); }
  });
  show();
}
async function bgEditor({ photo, mask: maskSrc, auto, save }) {
  // automatic removal: the part photo's own, or else the photo sent to the PC to work it out (as Add part does)
  auto = auto || (async () => {
    const fd = new FormData(); fd.append('photo', await (await fetch(photo)).blob(), 'photo.jpg');
    const d = await (await fetch('/api/photo/cut', { method: 'POST', body: fd })).json();
    if (!d.mask) throw new Error('No part found in the picture'); return (await fetch(d.mask)).blob();
  });
  const load = src => new Promise((ok, no) => { const i = new Image(); i.onload = () => ok(i); i.onerror = no; i.src = src; });
  const m = document.createElement('div'); m.className = 'be-wrap';
  // kept simple for a phone: one row of tools, the picture as big as it fits, the live result in its corner
  // (tap it to see the whole result), and "start over" choices in one small line under the picture
  m.innerHTML = `<div class="be-box"><div class="be-head"><b>Edit background</b><small id="beTip">Scribble roughly over the background – the whole area goes.</small></div>
    <div class="be"><div class="be-tools">
        <div class="seg be-mode"><button class="on" data-m="erase">Remove</button><button data-m="keep">Bring back</button></div>
        <button class="be-smart on" id="beSmart" title="Smart: a rough stroke finds the whole area. Tap for an exact brush." aria-pressed="true">✨<span> Smart</span></button>
        <button class="be-ib" id="beSize" title="Brush size" aria-label="Brush size: medium"><i class="be-dot" style="--d:12px"></i></button>
        <button class="be-ib" id="beUndo" disabled title="Undo" aria-label="Undo">↶</button></div>
      <div class="be-stage"><canvas id="beCv"></canvas><button type="button" class="be-res" id="beRes" aria-pressed="false">Result</button><div class="be-zoom"><button type="button" id="beOut" aria-label="Zoom out" disabled>−</button><button type="button" id="beIn" aria-label="Zoom in">+</button></div><div class="be-busy" id="beBusy" hidden>Finding the area…</div><div class="pls-wait" id="beWait">Loading…</div></div>
      <div class="be-start"><button class="btn" id="beAll">↺ Keep everything</button><button class="btn" id="beAuto" title="Work out the background again, automatically">✨ <span class="be-l">Remove background</span><span class="be-s">Auto remove</span></button></div></div>
    <div class="be-foot"><button class="btn" id="beCancel">Cancel</button><span class="grow"></span><button class="btn pri" id="beSave">${IC.check}Save</button></div></div>`;
  document.body.appendChild(m);
  const close = () => m.remove();
  $('#beCancel', m).onclick = close;
  let img, mk;
  try { [img, mk] = await Promise.all([load(photo), maskSrc ? load(maskSrc) : Promise.resolve(null)]); }
  catch (e) { toast('Could not open the picture', 'err'); return close(); }
  const W = img.naturalWidth, H = img.naturalHeight, cv = $('#beCv', m), g = cv.getContext('2d');
  cv.width = W; cv.height = H; $('#beWait', m).remove();
  // the mask: opaque = kept, transparent = removed
  const mask = document.createElement('canvas'); mask.width = W; mask.height = H; const mg = mask.getContext('2d');
  const setMask = im => {
    mg.globalCompositeOperation = 'copy';
    if (im) mg.drawImage(im, 0, 0, W, H); else { mg.fillStyle = '#fff'; mg.fillRect(0, 0, W, H); }
    mg.globalCompositeOperation = 'source-over';
    const d = mg.getImageData(0, 0, W, H); for (let i = 0; i < d.data.length; i += 4) { d.data[i + 3] = keptOf(d.data, i); d.data[i] = d.data[i + 1] = d.data[i + 2] = 255; } mg.putImageData(d, 0, 0);
  };
  setMask(mk);
  // shown live as the result: what is kept as it is, what is removed only as a faint ghost (so it can be brought
  // back), the stroke being painted in red / green until the smart brush has worked out its area
  const tmp = document.createElement('canvas'); tmp.width = W; tmp.height = H; const tg = tmp.getContext('2d');
  const hints = document.createElement('canvas'); hints.width = W; hints.height = H; const hg = hints.getContext('2d'); // every smart stroke
  const cur = document.createElement('canvas'); cur.width = W; cur.height = H; const cg = cur.getContext('2d'); // the stroke being painted
  let frame = 0, result = false; // result: on white, as it will be saved
  const paintNow = () => {
    frame = 0;
    g.globalCompositeOperation = 'source-over'; g.clearRect(0, 0, W, H);
    if (!result) { g.globalAlpha = 0.16; g.drawImage(img, 0, 0); g.globalAlpha = 1; }
    tg.globalCompositeOperation = 'source-over'; tg.clearRect(0, 0, W, H); tg.drawImage(img, 0, 0);
    tg.globalCompositeOperation = 'destination-in'; tg.drawImage(mask, 0, 0);
    g.drawImage(tmp, 0, 0);
    g.globalAlpha = 0.5; g.drawImage(cur, 0, 0); g.globalAlpha = 1;
  };
  const draw = () => { if (!frame) frame = requestAnimationFrame(paintNow); }; // once a frame, so painting stays smooth on a phone
  draw();
  $('#beRes', m).onclick = function () { result = !result; this.classList.toggle('on', result); this.setAttribute('aria-pressed', result); $('.be-stage', m).classList.toggle('white', result); draw(); };
  // closer in for the small edges: two fingers, the mouse wheel or + / -. The brush keeps its size on the screen, so it gets finer
  const stage = $('.be-stage', m), view = { z: 1, x: 0, y: 0 };
  const place = () => {
    const w = cv.offsetWidth, h = cv.offsetHeight, l = cv.offsetLeft, t = cv.offsetTop, keepIn = (v, off, len, box) => len * view.z <= box ? (box - len * view.z) / 2 - off : Math.min(-off, Math.max(box - off - len * view.z, v));
    if (view.z <= 1.01) { view.z = 1; view.x = view.y = 0; } else { view.x = keepIn(view.x, l, w, stage.clientWidth); view.y = keepIn(view.y, t, h, stage.clientHeight); }
    cv.style.transformOrigin = '0 0'; cv.style.transform = view.z === 1 ? '' : `translate(${view.x}px,${view.y}px) scale(${view.z})`;
    $('#beOut', m).disabled = view.z === 1; $('#beIn', m).disabled = view.z >= 8;
  };
  const zoomAt = (z, cx, cy) => { // the point under the finger stays where it is
    const r = stage.getBoundingClientRect(), px = cx - r.left - cv.offsetLeft, py = cy - r.top - cv.offsetTop; z = Math.min(8, Math.max(1, z));
    view.x = px - (px - view.x) * z / view.z; view.y = py - (py - view.y) * z / view.z; view.z = z; place();
  };
  const step = f => { const r = stage.getBoundingClientRect(); zoomAt(view.z * f, r.left + r.width / 2, r.top + r.height / 2); };
  $('#beIn', m).onclick = () => step(2); $('#beOut', m).onclick = () => step(0.5);
  stage.addEventListener('wheel', e => { e.preventDefault(); zoomAt(view.z * (e.deltaY < 0 ? 1.25 : 0.8), e.clientX, e.clientY); }, { passive: false });
  const fingers = new Map(); let pinch = null;
  const two = () => { const [a, b] = [...fingers.values()]; return { x: (a[0] + b[0]) / 2, y: (a[1] + b[1]) / 2, d: Math.hypot(a[0] - b[0], a[1] - b[1]) || 1 }; };
  let mode = 'erase', size = 22, last = null, smart = true, busy = false, token = '';
  $('#beSmart', m).onclick = function () {
    if (allKept) { if (!smart) { smart = true; this.classList.add('on'); this.setAttribute('aria-pressed', true); this.innerHTML = '✨<span> Smart</span>'; $('#beTip', m).textContent = 'Scribble roughly over the background – the whole area goes.'; } return runAuto(); }
    smart = !smart; this.classList.toggle('on', smart); this.setAttribute('aria-pressed', smart); this.innerHTML = smart ? '✨<span> Smart</span>' : '✎<span> Exact</span>';
    $('#beTip', m).textContent = smart ? 'Scribble roughly over the background – the whole area goes.' : 'Exact brush: only where you paint.'; };
  const undo = [], undoBtn = $('#beUndo', m);
  m.querySelectorAll('.be-mode button').forEach(b => b.onclick = () => { mode = b.dataset.m; m.querySelectorAll('.be-mode button').forEach(x => x.classList.toggle('on', x === b)); });
  const SIZES = [[10, 7, 'small'], [22, 12, 'medium'], [44, 20, 'large']];
  $('#beSize', m).onclick = function () { const k = (SIZES.findIndex(x => x[0] === size) + 1) % 3; size = SIZES[k][0];
    this.firstChild.style.setProperty('--d', SIZES[k][1] + 'px'); this.setAttribute('aria-label', 'Brush size: ' + SIZES[k][2]); };
  const snap = () => { undo.push([mg.getImageData(0, 0, W, H), hg.getImageData(0, 0, W, H)]); if (undo.length > 12) undo.shift(); undoBtn.disabled = false; };
  undoBtn.onclick = () => { const u = undo.pop(); if (u) { mg.putImageData(u[0], 0, 0); hg.putImageData(u[1], 0, 0); draw(); } undoBtn.disabled = !undo.length; };
  let wasAll = false, allKept = !maskSrc; // nothing removed (just opened that way, or "Keep everything")
  const autoBtn = $('#beAuto', m);
  const runAuto = once(async function () {
    const lbl = autoBtn.innerHTML; autoBtn.disabled = true; autoBtn.innerHTML = 'Removing…'; $('#beBusy', m).textContent = 'Removing the background…'; $('#beBusy', m).hidden = false; busy = true; $('.be-stage', m).classList.add('working');
    try { const nm = await load(URL.createObjectURL(await auto())); snap(); setMask(nm); hg.clearRect(0, 0, W, H); allKept = false; draw(); }
    catch (e) { toast(e.message || 'Could not work it out', 'err'); }
    autoBtn.disabled = false; autoBtn.innerHTML = lbl; $('#beBusy', m).hidden = true; busy = false; $('.be-stage', m).classList.remove('working'); $('#beBusy', m).textContent = 'Finding the area…';
  });
  autoBtn.onclick = () => runAuto();
  $('#beAll', m).onclick = () => { snap(); setMask(null); hg.clearRect(0, 0, W, H); allKept = true; draw(); };
  const at = e => { const r = cv.getBoundingClientRect(); return [(e.clientX - r.left) * W / r.width, (e.clientY - r.top) * H / r.height, W / r.width]; };
  const line = (c, x, y, k, col, op) => {
    c.globalCompositeOperation = op; c.strokeStyle = c.fillStyle = col; c.lineWidth = size * 2 * k; c.lineCap = c.lineJoin = 'round';
    c.beginPath(); if (last) { c.moveTo(last[0], last[1]); c.lineTo(x, y); c.stroke(); } else { c.arc(x, y, size * k, 0, 7); c.fill(); }
  };
  const paint = (x, y, k) => {
    if (smart) line(cg, x, y, k, mode === 'erase' ? '#ef4444' : '#22c55e', 'source-over'); // shown, worked out on lifting the finger
    else line(mg, x, y, k, '#fff', mode === 'erase' ? 'destination-out' : 'source-over');
    last = [x, y]; draw();
  };
  // the smart brush: the picture, what is kept now and the strokes go (small) to the PC, which finds the area
  const SK = Math.min(1, 900 / Math.max(W, H)), SW = Math.max(1, Math.round(W * SK)), SH = Math.max(1, Math.round(H * SK));
  const small = (src, bg) => { const c = document.createElement('canvas'); c.width = SW; c.height = SH; const x = c.getContext('2d');
    if (bg) { x.fillStyle = bg; x.fillRect(0, 0, SW, SH); } x.imageSmoothingEnabled = !!bg; x.drawImage(src, 0, 0, SW, SH); return c; };
  const blobOf = (c, t = 'image/png') => new Promise(r => c.toBlob(r, t, 0.9));
  const smartStroke = async () => {
    busy = true; $('#beBusy', m).hidden = false;
    const erase = mode === 'erase';
    try {
      const fd = new FormData();
      if (token) fd.append('token', token); else fd.append('photo', await blobOf(small(img, '#fff'), 'image/jpeg'), 'p.jpg');
      fd.append('mask', await blobOf(small(mask, '#000')), 'm.png');
      // the strokes as red (remove) / green (bring back), solid
      hg.globalCompositeOperation = 'source-over'; hg.drawImage(cur, 0, 0);
      fd.append('hints', await blobOf(small(hints)), 'h.png'); fd.append('last', await blobOf(small(cur)), 'l.png');
      let r = await fetch('/api/photo/smart', { method: 'POST', body: fd });
      if (r.status === 410 && token) { token = ''; fd.delete('token'); fd.append('photo', await blobOf(small(img, '#fff'), 'image/jpeg'), 'p.jpg'); r = await fetch('/api/photo/smart', { method: 'POST', body: fd }); }
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'The smart brush did not work');
      token = r.headers.get('X-Token') || token;
      const res = await load(URL.createObjectURL(await r.blob()));
      // its answer, made full size with soft edges: everything marked becomes removed / kept
      const a = document.createElement('canvas'); a.width = SW; a.height = SH; const ag = a.getContext('2d'); ag.drawImage(res, 0, 0);
      const d = ag.getImageData(0, 0, SW, SH); for (let i = 0; i < d.data.length; i += 4) { d.data[i] = d.data[i + 1] = d.data[i + 2] = 255; } ag.putImageData(d, 0, 0);
      mg.globalCompositeOperation = erase ? 'destination-out' : 'source-over'; mg.imageSmoothingEnabled = true; mg.drawImage(a, 0, 0, W, H);
      mg.globalCompositeOperation = 'source-over';
    } catch (e) {
      toast(e.message || 'The smart brush did not work', 'err');
      mg.globalCompositeOperation = erase ? 'destination-out' : 'source-over'; mg.drawImage(cur, 0, 0); mg.globalCompositeOperation = 'source-over'; // at least where painted
    }
    cg.clearRect(0, 0, W, H); busy = false; $('#beBusy', m).hidden = true; draw();
  };
  cv.onpointerdown = e => {
    fingers.set(e.pointerId, [e.clientX, e.clientY]);
    if (fingers.size === 2) { // a second finger: not painting but zooming, what the first one painted is taken back
      e.preventDefault(); cv.setPointerCapture(e.pointerId);
      if (last && !busy) { last = null; cg.clearRect(0, 0, W, H); undoBtn.onclick(); allKept = wasAll; }
      pinch = two(); return;
    }
    if (busy || pinch || fingers.size > 1) return; e.preventDefault(); wasAll = allKept; cv.setPointerCapture(e.pointerId); snap(); last = null; allKept = false; const [x, y, k] = at(e); paint(x, y, k); };
  cv.onpointermove = e => {
    if (fingers.has(e.pointerId)) fingers.set(e.pointerId, [e.clientX, e.clientY]);
    if (pinch) {
      if (fingers.size < 2) return;
      const n = two(); view.x += n.x - pinch.x; view.y += n.y - pinch.y; zoomAt(view.z * n.d / pinch.d, n.x, n.y); pinch = n; return;
    }
    if (!last || busy || !cv.hasPointerCapture(e.pointerId)) return; const [x, y, k] = at(e); paint(x, y, k); };
  cv.onpointerup = cv.onpointercancel = e => {
    fingers.delete(e.pointerId); if (pinch) { if (!fingers.size) pinch = null; return; }
    if (last && smart && !busy) smartStroke(); last = null; };
  $('#beSave', m).onclick = once(async function () {
    const blob = await new Promise(r => mask.toBlob(r, 'image/png'));
    try { await save(blob, { img, mask }); close(); } catch (e) { toast(e.message || 'Could not save', 'err'); }
  });
}

// a small menu from the bottom of the screen: [key, icon, text, class, link]
// several parts share the scanned number: ask which one
const pickPart = (list, no) => sheet(list.map(p => [String(p.id), `<span class="inv-ph">${p.photo ? `<img src="/api/partphotos/${p.photo}?thumb=1" alt="">` : IC.box}</span>`,
  `<span class="grow"><b>${p.no_name ? 'No name' : esc(p.name)}</b><small>${esc(p.location || '')}</small></span><span class="pk-q">${fmtQ(p.qty)} ${esc(p.unit || '')}</span>`, 'pk-part']), id => openPart(+id),
  { title: 'Which part?', text: `<span>These parts have the same part number</span> <b class="mono">${esc(no)}</b>` });
function sheet(items, got, head) {
  const w = document.createElement('div'); w.className = 'pick-sheet';
  w.innerHTML = `<div role="dialog" aria-modal="true">${head ? `<div class="pk-h">${head.warn ? IC.alert : ''}<b>${head.title}</b><p>${head.text}</p></div>` : ''}${items.map(([k, ic, text, cls, href]) => href ? `<a class="btn ${cls || ''}" href="${href}" target="_blank" rel="noopener">${ic}${text}</a>`
    : `<button class="btn ${cls || ''}" data-k="${k}">${ic}${text}</button>`).join('')}<button class="btn ghost" data-k="">Cancel</button></div>`;
  w.onclick = e => {
    const b = e.target.closest('button,a'); if (!b && e.target !== w) return;
    e.stopPropagation(); w.remove(); if (b && b.dataset.k) got(b.dataset.k); else if (head && head.no) head.no();
  };
  document.body.appendChild(w);
}
function partDetail() {
  const { part: p, photos, moves, used_in: used = [], learned } = S.part, out = !(p.qty > 0);
  const row = (k, v) => v ? `<div class="p2-i"><span>${k}</span><b>${v}</b></div>` : '';
  const size = [p.size_len !== null && p.size_len !== undefined && `${fmtQ(p.size_len)} mm`, p.size_dia !== null && p.size_dia !== undefined && `Ø ${fmtQ(p.size_dia)} mm`].filter(Boolean).join(' · ');
  const FEW = 3;
  const m = modal({
    title: esc(p.name), sub: p.part_no && !p.no_name ? `<span class="mono">${esc(p.part_no)}</span>` : '', wide: true,

    body: `<div class="p2">
      <div class="p2-top">${photos.length > 1 ? `<span class="p2-many"><b>${photos.length}</b> <span>photos</span></span>` : ''}
        <div class="p2-ph ${photos.length > 1 ? 'many' : ''}">${photos.map(ph => `<a href="/api/partphotos/${ph.id}" target="_blank" rel="noopener"><img src="/api/partphotos/${ph.id}" style="background:url(/api/partphotos/${ph.id}?thumb=1) center/contain no-repeat" alt="${esc(p.name)}"></a>`).join('')
          || `<button class="p2-noph" data-act="partPhotoAdd">${IC.cam}<span>Add photo</span></button>`}</div>
        <div class="p2-st ${p.low || out ? 'low' : ''}">
          <div class="p2-q"><b>${fmtQ(p.qty)}</b><span>${esc(p.unit || '')}</span>${out ? '<em>None left</em>' : p.low ? '<em>Low</em>' : ''}</div>
          <small>In stock</small>
          <div class="p2-btns"><button class="btn" data-act="partMove" data-k="out">− Take out</button><button class="btn ok" data-act="partMove" data-k="in">+ Add stock</button></div>
          <button class="p2-count" data-act="partMove" data-k="count" title="Set the number actually counted on the shelf">Count</button></div></div>
      <div class="p2-info">${row('Location', p.location ? esc(p.location) : '<i>No location</i>')}
        <div class="p2-i"><span>Used in</span><b>${used.length ? used.map(x => `<span class="ip-p">${prodDot(x.product)}<span>${esc(x.name)}</span> ×${fmtQ(x.qty)}</span>`).join('') : `<button class="p2-link" data-act="partUsedIn">${IC.plus}Add to a product</button>`}</b></div>
        ${row('Size', size)}${row('Category', esc(p.category))}${row('Low-stock level', p.min_qty !== null ? `${fmtQ(p.min_qty)} ${esc(p.unit || '')}` : '')}${row('Description', esc(p.description))}</div>
      <h4 class="p2-h">Stock history</h4>
      ${moves.length ? `<div class="p2-hist">${moves.map((v, i) => `<div class="p2-mv" ${i >= FEW ? 'hidden' : ''}><b class="${v.delta < 0 ? 'out' : 'in'}">${v.delta > 0 ? '+' : ''}${fmtQ(v.delta)}</b>
        <span class="grow">${v.reason ? `${esc(v.reason)}` : v.delta < 0 ? 'Taken out' : 'Stock added'}<small>${esc(v.worker || '')} · ${fmtT(v.at)}</small></span><span class="p2-after">${fmtQ(v.qty_after)}</span></div>`).join('')}
        ${moves.length > FEW ? '<button class="p2-all" id="p2All">Show all</button>' : ''}</div>` : '<div class="muted small">No stock changes yet.</div>'}
      <p class="p2-by">Added: ${esc(p.created_by || '')} · ${fmtT(p.created_at)}<br>Last change: ${esc(p.updated_by || '')} · ${fmtT(p.updated_at)}${learned ? `<br>${learned} more picture${learned > 1 ? 's' : ''} kept from confirmed photo searches (help find it)` : ''}</p>
    </div>`,
    foot: `<button class="btn p2-more" id="p2More">${IC.more}More</button><span class="grow p2-gap"></span><button class="btn" onclick="closeModal()">Close</button><button class="btn pri" data-act="partEdit">${IC.edit}Edit</button>`,
  });
  if ($('#p2All', m)) $('#p2All', m).onclick = e => { m.querySelectorAll('.p2-mv[hidden]').forEach(x => { x.hidden = false; }); e.target.remove(); };
  $('#p2More', m).onclick = () => sheet([
    ['partPhotoAdd', IC.cam, 'Add photo'], ['partMeasureThis', IC.ruler, 'Measure'], ['partUsedIn', IC.plus, 'Add to a product'],
    ['qr', IC.file, 'QR label', '', `/labels?ids=${p.id}`], ['partRemove', IC.x, 'Remove this part', 'p2-rm']], k => ACT[k]($('#p2More', m)));
}
// take out / add stock / count
function partMove(kind) {
  if (!requireWorker()) return;
  const p = S.part.part, u = esc(p.unit || '');
  const t = { out: ['Take out', 'How many are taken out', 'Used for (unit serial, set, repair, scrap…)', 'Take out'], in: ['Add stock', 'How many came in', 'From (supplier, PO / delivery no.) - optional', 'Add'],
    count: ['Count', 'How many are on the shelf now', 'Note - optional', 'Save count'] }[kind];
  const recent = [...new Set(S.part.moves.filter(x => kind === 'out' ? x.delta < 0 : kind === 'in' ? x.delta > 0 : false).map(x => x.reason).filter(Boolean))].slice(0, 6);
  const m = modal({
    title: `${t[0]} · ${esc(p.name)}`, sub: `Now in stock: <b>${fmtQ(p.qty)}</b> ${u}`,
    body: `<label class="f" for="pmQty">${t[1]} (${u || 'pcs'})</label>
      <div class="pm-step"><button type="button" class="pm-b" data-d="-1" aria-label="One less">−</button><input class="inp" id="pmQty" type="number" inputmode="decimal" min="0" step="any" value="${kind === 'count' ? p.qty : 1}"><button type="button" class="pm-b" data-d="1" aria-label="One more">+</button></div>
      ${kind === 'count' ? '' : `<div class="pm-quick">${[1, 5, 10, 20, 50, 100].map(n => `<button type="button" class="chip" data-n="${n}">${n}</button>`).join('')}</div>`}
      <div class="pm-after" id="pmAfter"></div>
      <label class="f" for="pmWhy" style="margin-top:12px">${t[2]}</label><input class="inp" id="pmWhy" autocomplete="off" list="pmWhyL"><datalist id="pmWhyL">${recent.map(r => `<option value="${esc(r)}">`).join('')}</datalist>
      ${recent.length ? `<div class="pm-quick pm-recent">${recent.map(r => `<button type="button" class="chip" data-r="${esc(r)}">${esc(r)}</button>`).join('')}</div>` : ''}`,
    foot: `<button class="btn" id="pmBack">Cancel</button><button class="btn pri" id="pmSave">${t[3]}</button>`,
  });
  const qi = $('#pmQty', m), after = () => {
    const n = parseFloat(qi.value), v = isNaN(n) ? null : kind === 'out' ? p.qty - n : kind === 'in' ? p.qty + n : n;
    $('#pmAfter', m).innerHTML = v === null ? '' : v < 0 ? `<b class="bad">Not enough in stock (only ${fmtQ(p.qty)})</b>` : `After this: <b>${fmtQ(Math.round(v * 1000) / 1000)}</b> ${u}${p.min_qty !== null && v <= p.min_qty ? ' · <b class="bad">low on stock</b>' : ''}`;
  };
  qi.oninput = after; after();
  m.querySelectorAll('.pm-b').forEach(b => b.onclick = () => { qi.value = Math.max(0, (parseFloat(qi.value) || 0) + +b.dataset.d); after(); });
  m.querySelectorAll('[data-n]').forEach(b => b.onclick = () => { qi.value = b.dataset.n; after(); });
  m.querySelectorAll('[data-r]').forEach(b => b.onclick = () => { $('#pmWhy', m).value = b.dataset.r; });
  if (!isTouch()) setTimeout(() => { qi.focus(); qi.select(); }, 50);
  $('#pmBack', m).onclick = partDetail;
  $('#pmSave', m).onclick = once(async () => {
    S.part = await api(`/api/parts/${p.id}/stock`, { method: 'POST', body: { kind, qty: $('#pmQty', m).value, reason: $('#pmWhy', m).value } });
    toast(kind === 'count' ? 'Count saved' : kind === 'in' ? 'Stock added' : 'Taken out'); partDetail(); partsChanged();
    const np = S.part.part;
    if (np.low && kind !== 'in') toast(`⚠ ${np.name} is low on stock: ${fmtQ(np.qty)} ${np.unit || ''} left (alert level ${fmtQ(np.min_qty)}). Please order more.`, 'err');
  });
  m.querySelectorAll('input').forEach(i => i.onkeydown = e => { if (e.key === 'Enter') $('#pmSave', m).click(); });
}
const partsChanged = () => { if ($('#invList')) loadParts(); else if ($('#mvList')) loadMoves(); };
// add / edit a part
function partForm(p, photo, pre, check) {
  if (!requireWorker()) return;
  const d = S.invData || { categories: [], locations: [], units: ['pcs', 'm', 'kg', 'box', 'roll', 'set'] }, v = p || { unit: 'pcs', ...(pre || {}) };
  const list = (id, xs) => `<datalist id="${id}">${xs.map(x => `<option value="${esc(x)}">`).join('')}</datalist>`;
  const m = modal({
    title: p ? `Edit ${esc(p.name)}` : 'Add part', sub: p ? 'Changes are written in the Activity Log.' : 'A component or part kept in the store.', wide: true,
    body: `<div class="fgrid pf-grid">
      <div class="full"><label class="f">Name <span class="muted">(optional)</span></label><input class="inp" id="pfName" value="${esc(v.no_name ? '' : v.name || '')}" placeholder="e.g. M3 x 8 screw, 12V fan, LCD cable"></div>
      <div><label class="f">Part number <span class="muted">(optional)</span></label><input class="inp mono" id="pfNo" value="${esc(v.part_no || '')}" placeholder="e.g. SK-FAN-1225" autocomplete="off"></div>
      <div><label class="f">Category <span class="muted">(optional)</span></label><select class="inp" id="pfCatS" aria-label="Category"></select>
        <div class="pf-cat" id="pfCatN" hidden><input class="inp" id="pfCat" maxlength="60" value="${esc(v.category || '')}" placeholder="New category name" aria-label="New category name" autocomplete="off"><button type="button" class="btn ghost pf-ux" id="pfCatX" title="Back to the list" aria-label="Back to the list">${IC.x}</button></div></div>
      <div><label class="f">Location <span class="muted">(optional - fill in later)</span></label><select class="inp" id="pfLocS" aria-label="Location"></select>
        <div class="pf-cat" id="pfLocN" hidden><input class="inp" id="pfLoc" maxlength="80" value="${esc(v.location || '')}" placeholder="e.g. Rack A-02, Drawer 5" aria-label="New location name" autocomplete="off"><button type="button" class="btn ghost pf-ux" id="pfLocX" title="Back to the list" aria-label="Back to the list">${IC.x}</button></div></div>
      <div><label class="f">Unit</label><input class="inp" id="pfUnit" list="pfUnits" value="${esc(v.unit || 'pcs')}">${list('pfUnits', d.units)}</div>
      ${p ? '' : `<div><label class="f">Quantity in stock now</label><input class="inp" id="pfQty" type="number" inputmode="decimal" min="0" step="any" placeholder="0"></div>`}
      <div><label class="f">Low-stock level <span class="muted">(optional)</span></label><input class="inp" id="pfMin" type="number" inputmode="decimal" min="0" step="any" value="${v.min_qty ?? ''}" placeholder="warn at or below"></div>
      <div class="full pf-use" id="pfUses"></div>
      <div><label class="f">Length, mm <span class="muted">(optional)</span></label><input class="inp" id="pfLen" type="number" inputmode="decimal" min="0" step="any" value="${v.size_len ?? ''}" placeholder="screw: without head, e.g. 8"></div>
      <div><label class="f">Diameter / width, mm <span class="muted">(optional)</span></label><input class="inp" id="pfDia" type="number" inputmode="decimal" min="0" step="any" value="${v.size_dia ?? ''}" placeholder="screw: thread, e.g. 3"></div>
      <div class="full pf-ms"><button type="button" class="btn" id="pfMeasure">${IC.ruler}Measure on the card</button><span class="small" id="pfMsg" role="status"></span><a class="small" href="/measure-card" target="_blank" rel="noopener">Print card</a></div>
      <div class="full small muted" style="margin-top:-6px">The size lets the measuring card tell parts that look alike apart (M3×8 and M3×10 screws).</div>
      <div class="full"><label class="f">Description</label><textarea class="inp" id="pfDesc" rows="3" placeholder="Size, supplier, which product it is for…">${esc(v.description || '')}</textarea></div>
      <div class="full ${photo || (p && S.part && S.part.part.id === p.id && S.part.photos.length) ? 'pf-first' : ''}"><label class="f">Photos <span class="muted">(optional)</span></label>
        <div class="pf-pics" id="pfPicList"><button type="button" class="pd-add pf-add" id="pfPicAdd">${IC.cam}<span>Add photo</span></button></div>
        <div class="small muted pf-pics-tip">The background is removed automatically. Tap a photo to rotate, crop or change its background.</div></div>
    </div>`,
    foot: `<button class="btn" id="pfBack">Cancel</button><button class="btn pri" id="pfSave">${p ? 'Save' : 'Add part'}</button>`,
  });
  if (!photo && !p) setTimeout(() => $('#pfName', m).focus(), 50); // from the camera: the keyboard would hide the photo
  // from the camera: compare the photo with the parts already saved, and warn when it looks like one of them,
  // so the same part is not added twice (tap it to open it and add stock there instead)
  let dupe = null;
  if (check && photo) identifyPhoto(photo).then(d => {
    const good = d.matches.filter(x => x.label || x.match >= 25).slice(0, 3); // a soft question from 25%: it only asks
    if (!good.length || !m.isConnected) return;
    dupe = { ...good[0], sure: sureMatch(d.matches[0], 0) && d.matches[0].id === good[0].id, asked: false };
    const sure = dupe.sure;
    const box = document.createElement('div'); box.className = `full pf-dupe ${sure ? 'sure' : ''}`;
    box.innerHTML = `<div class="pf-dh">${IC.alert}<div><b>${sure ? 'This part is already in the inventory' : 'Is it one of these parts?'}</b>
        <span>${sure ? 'The photo matches a saved part. Tap it to open it and add stock there, instead of adding it twice.' : 'The photo looks a bit like these saved parts. If it is one of them, tap it.'}</span></div></div>
      <div class="fp-list">${good.map(x => `<button type="button" class="fp-i" data-id="${x.id}"><span class="inv-ph">${x.photo ? `<img src="/api/partphotos/${x.photo}?thumb=1" alt="">` : IC.box}</span>
        <span class="grow"><b>${esc(x.name)}</b>${x.part_no && !x.no_name ? `<small class="mono">${esc(x.part_no)}</small>` : ''}<small>${x.location ? '📍 ' + esc(x.location) + ' · ' : ''}<b class="fp-q2 ${x.low ? 'low' : ''}">${fmtQ(x.qty)} ${esc(x.unit || '')}</b> in stock</small></span>
        <span class="fp-m ${x.label || sureMatch(x, good.indexOf(x)) ? 'good' : 'ok'}">${x.label ? 'Label read' : x.match + '%'}</span></button>`).join('')}</div>
      <button type="button" class="btn sm pf-dnew">It is a different part – add it as new</button>`;
    box.querySelectorAll('.fp-i').forEach(b => b.onclick = () => openPart(+b.dataset.id));
    box.querySelector('.pf-dnew').onclick = () => { dupe = null; box.remove(); $('#pfName', m).focus(); };
    $('.pf-grid', m).prepend(box);
    if (sure && navigator.vibrate) navigator.vibrate(200);
  }).catch(() => { });
  // photos: each one shown with its background removed (worked out on the server), or as taken
  // a photo that is already saved has an id: it is only changed on the server when Save is pressed
  const pics = [], gone = [];
  const picList = $('#pfPicList', m);
  const showPic = pic => {
    const t = document.createElement('div'); t.className = 'pf-pic';
    pic.url = pic.id ? `/api/partphotos/${pic.id}/edit/photo` : URL.createObjectURL(pic.file);
    const paint = () => {
      t.innerHTML = `<button type="button" class="pf-open" ${pic.busy ? 'disabled' : ''} aria-label="Edit photo"><img src="${!pic.keep && pic.cut ? pic.cut : pic.thumb && !pic.cut && !pic.turned ? pic.thumb : pic.url}" alt=""></button>${pic.busy ? '<span class="pf-busy">Removing background…</span>' : ''}
        <button type="button" class="pf-x" aria-label="Remove picture">${IC.x}</button>${pic.busy ? '' : `<span class="pf-bg">${IC.edit}<span>Edit photo</span></span>`}`;
      t.querySelector('.pf-x').onclick = () => { pics.splice(pics.indexOf(pic), 1); if (pic.id) gone.push(pic.id); t.remove(); };
      t.querySelector('.pf-open').onclick = () => photoEditor(pic, paint);
    };
    pic.paint = paint; paint(); picList.insertBefore(t, $('#pfPicAdd', m));
    if (pic.id) return;
    const fd = new FormData(); fd.append('photo', pic.file, pic.file.name || 'photo.jpg');
    pic.busy = true; paint();
    fetch('/api/photo/cut', { method: 'POST', body: fd }).then(r => r.json()).then(d => { pic.cut = d.preview || null; pic.maskUrl = d.mask || null; })
      .catch(() => { pic.cut = null; }).finally(() => { pic.busy = false; if (t.isConnected) paint(); });
  };
  const addPic = f => { if (!f || !/^image\//.test(f.type || 'image/')) return; const pic = { file: f, keep: false }; pics.push(pic); showPic(pic); };
  if (picList) {
    if (p && S.part && S.part.part.id === p.id) for (const ph of S.part.photos) {
      const th = `/api/partphotos/${ph.id}?thumb=1`, pic = { id: ph.id, name: ph.name, thumb: th, wasCut: ph.cut, cut: ph.cut ? th : null, keep: !ph.cut, maskUrl: ph.cut ? `/api/partphotos/${ph.id}/edit/mask` : null };
      pics.push(pic); showPic(pic);
    }
    if (photo) addPic(photo);
    $('#pfPicAdd', m).onclick = () => {
      pickFiles(list => list.forEach(addPic));
    };
  }
  // category and location: pick one from the list, or "+ New …" to type one. The text box always holds the chosen name
  const listOrNew = (key, names, none, fresh) => {
    const sel = $(`#${key}S`, m), inp = $(`#${key}`, m), box = $(`#${key}N`, m), clean = s => (s || '').trim().replace(/\s+/g, ' ');
    let was = '';
    const o = {
      names,
      get: () => { const c = clean(inp.value), k = s => s.toLowerCase().replace(/\s/g, ''); return o.names.find(x => x === c) || o.names.find(x => k(x) === k(c)) || c; }, // in the list already (also in other capitals or spacing): that one
      set: name => {
        inp.value = name || ''; inp.value = o.get();
        const xs = inp.value && !o.names.includes(inp.value) ? [...o.names, inp.value] : o.names;
        sel.innerHTML = `<option value="">${none}</option>` + xs.map(x => `<option value="${esc(x)}" ${x === inp.value ? 'selected' : ''}>${esc(x)}</option>`).join('') + `<option value="__new">${fresh}</option>`;
        sel.hidden = false; box.hidden = true;
      },
      later: xs => { o.names = xs; if (m.isConnected && !sel.hidden && document.activeElement !== sel) o.set(inp.value); },
    };
    sel.onchange = () => {
      if (sel.value !== '__new') { inp.value = sel.value; return; }
      was = inp.value; inp.value = ''; sel.hidden = true; box.hidden = false; inp.focus();
    };
    $(`#${key}X`, m).onclick = () => o.set(was);
    inp.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); o.set(inp.value); } };
    o.set(inp.value);
    return o;
  };
  const cat = listOrNew('pfCat', d.categories, 'No category', '+ New category…'), loc = listOrNew('pfLoc', d.locations, 'No location', '+ New location…');
  // opened before the inventory was looked at: the lists come a moment later
  if (!S.invData) api('/api/parts').then(x => { cat.later(x.categories); loc.later(x.locations); }).catch(() => { });
  // measure without leaving the form: the size (and for a new part an empty name, category and photo) is filled in
  $('#pfMeasure', m).onclick = () => {
    const say = (t, bad) => { const el = $('#pfMsg', m); el.textContent = t; el.classList.toggle('bad', !!bad); };
    say('');
    S.measureInto = {
      busy: () => say('Measuring…'), fail: t => say(t, true),
      done: async (d, len, dia) => {
        $('#pfLen', m).value = len; $('#pfDia', m).value = dia; say(`${fmtQ(len)} × ${fmtQ(dia)} mm`);
        if (p) return;
        if (d.screw && !$('#pfName', m).value.trim()) $('#pfName', m).value = `${d.thread ? d.thread + ' x ' : ''}${fmtQ(d.std_len || len)} screw`;
        if (d.screw && !cat.get()) cat.set('Screws');
        if (d.photo && !pics.length) try { addPic(new File([await (await fetch(d.photo)).blob()], 'measured.jpg', { type: 'image/jpeg' })); } catch (e) { /* no photo then */ }
      },
    };
    measurePart(true);
  };
  // which products use the part, and how many in one unit: one line per product
  const was = p && S.part && S.part.part.id === p.id ? S.part.used_in || [] : [], useBox = $('#pfUses', m);
  let uses = was.map(x => ({ product: x.product, name: x.name, qty: x.qty })), prods = S.bomAll || [];
  if (!uses.length) uses.push({ product: '', qty: 1 });
  const drawUses = () => {
    useBox.innerHTML = `<div class="pf-uh"><label class="f">Used in product <span class="muted">(optional)</span></label><label class="f">How many in one unit</label></div>` + uses.map((u, i) => {
      const opts = prods.some(b => b.product === u.product) || !u.product ? prods : [{ product: u.product, name: u.name }, ...prods];
      return `<div class="pf-u">${u.fresh ? `<input class="inp pf-un" data-i="${i}" maxlength="60" value="${esc(u.name || '')}" placeholder="New product name" aria-label="New product name" autocomplete="off">` : `<select class="inp" data-i="${i}" aria-label="Used in product"><option value="">Not now</option>${opts.map(b => `<option value="${b.product}"${b.product === u.product ? ' selected' : ''}>${esc(b.name)}</option>`).join('')}<option value="__new">+ New product…</option></select>`}
        <input class="inp pf-uq" data-i="${i}" type="number" inputmode="decimal" min="0" step="any" value="${esc(String(u.qty))}" aria-label="How many in one unit"><button type="button" class="btn ghost pf-ux" data-i="${i}" title="Remove" aria-label="Remove">${IC.x}</button></div>`;
    }).join('') + (uses.some(u => u.fresh) ? '<div class="small muted pf-ut">A new product is only for the inventory. It is not added to the production records.</div>' : '');
    useBox.querySelectorAll('select').forEach(s => s.onchange = () => {
      const u = uses[s.dataset.i];
      if (s.value !== '__new') { u.product = s.value; return; }
      u.product = ''; u.name = ''; u.fresh = true; drawUses(); useBox.querySelector(`.pf-un[data-i="${s.dataset.i}"]`).focus();
    });
    useBox.querySelectorAll('.pf-un').forEach(n => n.oninput = () => { uses[n.dataset.i].name = n.value; });
    useBox.querySelectorAll('.pf-uq').forEach(n => n.oninput = () => { uses[n.dataset.i].qty = n.value; });
    useBox.querySelectorAll('.pf-ux').forEach(b => b.onclick = () => { uses.splice(+b.dataset.i, 1); if (!uses.length) uses.push({ product: '', qty: 1 }); drawUses(); });
  };
  drawUses();
  api('/api/bom').then(all => { S.bomAll = prods = all; if (useBox.isConnected && !useBox.contains(document.activeElement)) drawUses(); }).catch(() => { });
  $('#pfBack', m).onclick = () => p ? partDetail() : closeModal();
  $('#pfSave', m).onclick = once(async function () {
    const clean = s => (s || '').trim().replace(/\s+/g, ' ');
    const body = { name: $('#pfName', m).value, part_no: $('#pfNo', m).value, category: cat.get(), location: loc.get(),
      unit: $('#pfUnit', m).value, min_qty: $('#pfMin', m).value, description: $('#pfDesc', m).value, size_len: $('#pfLen', m).value, size_dia: $('#pfDia', m).value };
    if (!body.name.trim() && !body.part_no.trim() && !pics.length) { $('#pfName', m).focus(); return toast('Enter a name or a part number, or add a photo', 'err'); }
    if (uses.some(u => u.fresh && !clean(u.name))) { useBox.querySelector('.pf-un').focus(); return toast('Please enter the product name', 'err'); }
    for (const u of uses) if (u.fresh) { // the name is already in the list: use that one
      const b = prods.find(x => x.name.toLowerCase() === clean(u.name).toLowerCase()); if (b) { u.product = b.product; u.fresh = false; drawUses(); }
    }
    const use = uses.filter(u => u.product || u.fresh);
    if (use.some(u => !(+u.qty > 0))) return toast('Enter how many of this part one unit uses', 'err');
    if (new Set(use.map(u => u.product || clean(u.name).toLowerCase())).size < use.length) return toast('The same product is chosen twice', 'err');
    const saveUses = async () => { // only what was changed
      const id = S.part.part.id, put = (product, qty) => api(`/api/parts/${id}/usedin`, { method: 'POST', body: { product, qty } });
      for (const x of was) if (!use.some(u => u.product === x.product)) S.part = await put(x.product, 0);
      for (const u of use) { const x = was.find(y => y.product === u.product); if (!x || +x.qty !== +u.qty) S.part = await put(u.product, u.qty); }
    };
    if (dupe && (dupe.sure || !dupe.asked)) { // it looks like a part that is already there: say so before adding (a sure match: until answered)
      dupe.asked = true;
      const box = $('.pf-dupe', m); box.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); box.classList.remove('shake'); void box.offsetWidth; box.classList.add('shake');
      return toast(dupe.sure ? `It looks like ${dupe.name} is already in the inventory. Tap it to add stock, or tap “It is a different part”.`
        : `Check first: it may be ${dupe.name}, already in the inventory. Press “Add part” again to add it as new.`, 'err');
    }
    // the same name is not allowed; the same part number is, after asking
    const chk = await api('/api/parts/check?' + new URLSearchParams({ name: body.name, part_no: body.part_no, id: p ? p.id : '' }));
    if (chk.same_name.length) {
      const n = $('#pfName', m); n.style.borderColor = 'var(--red)'; n.addEventListener('input', () => { n.style.borderColor = ''; }, { once: true });
      n.scrollIntoView({ block: 'center' }); n.focus(); return toast(`The name ${chk.same_name[0].name} is already in the inventory. Please use another name.`, 'err');
    }
    if (chk.same_no.length) {
      const ok = await new Promise(r => sheet([['ok', '', p ? 'Save anyway' : 'Add anyway', 'pri']], () => r(true), { warn: true, title: 'This part number is already used', no: () => r(false),
        text: `<b class="mono">${esc(body.part_no.trim())}</b><br>${chk.same_no.map(x => x.no_name ? 'No name' : esc(x.name)).join('<br>')}` }));
      if (!ok) return $('#pfNo', m).focus();
      body.same_no_ok = true;
    }
    const savePics = async btn => { // each one is ticked off when done, so pressing Save again after an error does nothing twice
      const id = S.part.part.id;
      const up = async (pic, extra) => { S.part = await uploadFiles(`/api/parts/${id}/photos`, [pic.file], btn, { ...extra, ...(pic.keep ? { keep_bg: '1' } : pic.mask ? { mask: pic.mask } : {}) }); };
      let bad = null;
      for (const pic of [...pics]) try {
        if (pic.done) continue;
        if (!pic.id) await up(pic);
        else if (pic.turned) await up(pic, { replaces: pic.id });
        else if (!pic.keep && pic.painted) {
          const fd = new FormData(); fd.append('worker', S.worker); fd.append('mask', pic.mask, 'mask.png');
          const r = await fetch(`/api/partphotos/${pic.id}/mask`, { method: 'POST', body: fd }), j = await r.json(); if (!r.ok) { toast(j.error, 'err'); throw new Error(j.error); } S.part = j;
        } else if (pic.keep && pic.wasCut) S.part = await api(`/api/partphotos/${pic.id}/original`, { method: 'POST', body: {} });
        pic.done = true;
      } catch (e) { bad = e; } // the other photos are still saved
      if (bad) throw bad;
      while (gone.length) { S.part = await api('/api/partphotos/' + gone[0], { method: 'DELETE', body: {} }); gone.shift(); }
    };
    for (const u of use) if (u.fresh) { // made first, so a problem with the name shows before the part is saved
      const b = await api('/api/bomgroups', { method: 'POST', body: { name: clean(u.name) } }); u.product = b.product; u.fresh = false; prods = [...prods, b]; S.bomAll = prods; drawUses();
    }
    if (p) { S.part = await api('/api/parts/' + p.id, { method: 'PATCH', body }); await saveUses(); await savePics(this); toast('Part saved'); }
    else {
      S.part = await api('/api/parts', { method: 'POST', body: { ...body, qty: $('#pfQty', m).value } });
      let missed = false;
      try { await saveUses(); } catch (e) { missed = true; } // before the photos: they take longer
      try { await savePics(this); } catch (e) { }
      if (missed) toast('The part is saved, but not the product it is used in. Press Edit to add it.', 'err');
      toast(`${S.part.part.name} added`);
    }
    partDetail(); partsChanged();
  });
}

// ------------------------------------------------------------------ log
const LOG_PAGE = 50;
async function showLog() {
  const q = S.logQ;
  view().innerHTML = `
    <div class="page-h"><div><h1>Activity Log</h1><p class="ph-hide">Every action is recorded with worker name and time. This also goes into the Excel file.</p></div></div>
    <div class="card"><div class="toolbar ${q.product || q.date ? 'f-open' : ''}">
      <label class="lg-f"><span>Product</span><select class="inp" id="lgP"><option value="">All products</option>${S.meta.products.map(p => `<option value="${p.code}">${esc(p.name)}</option>`).join('')}</select></label>
      <label class="lg-f"><span>Date</span><input class="inp" id="lgD" type="date" value="${q.date}"></label>
      <div class="search">${IC.search}<input class="inp" id="lgQ" aria-label="Search the log" placeholder="Serial, action, detail…" value="${esc(q.q)}"></div><button class="btn ph-filt" type="button" data-act="phFilt" aria-label="Filter and sort"><svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 6h16M7 12h10M10 18h4"/></svg></button>
      <span class="grow"></span>${q.product || q.date || q.q ? '<button class="btn sm ghost" id="lgClear">Clear filters</button>' : ''}</div>
      <div class="tbl-wrap" id="logTable"></div></div>`;
  $('#lgP').value = q.product;
  const load = async () => {
    const n = S.logN = S.logN || LOG_PAGE; // the newest ones first; "Show more" adds the next 50
    const my = S.logSeq = (S.logSeq || 0) + 1, got = await api('/api/log?' + new URLSearchParams({ ...q, limit: n + 1 })), rowsL = got.slice(0, n);
    if (my !== S.logSeq || !$('#logTable')) return; // a newer search is on its way, or the page was left
    let day = '';
    const cards = rowsL.map(l => {
      const d = (l.ts || '').slice(0, 10), head = d !== day ? `<div class="lg-day">${esc(dayName(d))}</div>` : '';
      day = d;
      return `${head}<div class="lg-card" ${l.serial ? `data-act="openSerial" data-serial="${esc(l.serial)}"` : ''}>${avatar(l.worker)}
        <div class="grow"><div class="lg-top"><b>${esc(l.worker)}</b><span class="lg-t">${esc((l.ts || '').slice(11, 16))}</span></div>
          <div class="lg-act">${esc(l.action)}${l.product ? ` <span class="lg-p">${esc(prodName(l.product))}</span>` : ''}</div>
          ${l.serial ? `<div class="lg-sn mono">${serTail(l.serial)}</div>` : ''}
          ${l.detail ? `<div class="lg-d">${logHtml(l)}</div>` : ''}${logBatch(l)}</div></div>`;
    }).join('');
    $('#logTable').innerHTML = rowsL.length ? `<div class="lg-cards">${cards}</div><table class="t lg-tbl"><thead><tr><th>Time</th><th>Worker</th><th>Batch</th><th>Product</th><th>Serial</th><th>Action</th><th>Detail</th></tr></thead><tbody>
      ${rowsL.map(l => `<tr ${l.serial ? `data-act="openSerial" data-serial="${esc(l.serial)}"` : ''}><td class="small" style="white-space:nowrap">${esc(l.ts)}</td><td><div class="row">${avatar(l.worker).replace('class="avatar"', 'class="avatar" style="width:26px;height:26px;font-size:10px;background:hsl(' + hue(l.worker) + ' 60% 33%)"')}${esc(l.worker)}</div></td>
        <td>${logBatch(l)}</td><td>${esc(prodName(l.product))}</td><td class="ser">${esc(l.serial)}</td><td><b>${esc(l.action)}</b></td><td class="muted feed-d">${logHtml(l)}</td></tr>`).join('')}</tbody></table>
      ${got.length > n ? `<div class="lg-more"><span class="small muted">Showing the latest ${n}</span><button class="btn" id="lgMore">Show more</button></div>` : ''}` : '<div class="empty">No matching activity</div>';
    if ($('#lgMore')) $('#lgMore').onclick = e => { e.target.disabled = true; S.logN = n + LOG_PAGE; load().catch(() => { S.logN = n; e.target.disabled = false; }); };
  };
  $('#lgP').onchange = e => { q.product = e.target.value; S.logN = 0; showLog(); };
  $('#lgD').onchange = e => { q.date = e.target.value; S.logN = 0; showLog(); };
  let tm; $('#lgQ').oninput = e => { clearTimeout(tm); tm = setTimeout(() => { q.q = e.target.value; S.logN = 0; load(); }, 250); };
  if ($('#lgClear')) $('#lgClear').onclick = () => { S.logQ = { product: '', q: '', date: '' }; S.logN = 0; showLog(); };
  load();
}

// ------------------------------------------------------------------ settings
async function showSettings() {
  const seq = S.navSeq;
  await loadMeta();
  if (seq !== S.navSeq) return;
  const st = S.meta.excel;
  view().innerHTML = `
    <div class="page-h"><div><h1>Workers & Excel</h1><p class="ph-hide">Manage who can record work, and the Excel record file.</p></div><span class="grow"></span><button class="btn" data-act="logout">Log out this device</button></div>
    <div class="dash-cols two-cols">
      <div class="card"><div class="card-h"><h3>Workers</h3></div><div class="card-b">
        <div class="row" style="margin-bottom:14px"><input class="inp" id="swName" placeholder="New worker name"><button class="btn pri" data-act="addWorker">${IC.plus}Add</button></div>
        ${S.meta.workers.map(w => `<div class="row" style="padding:9px 0;border-bottom:1px solid var(--line2);${w.active ? '' : 'opacity:.5'}">${avatar(w.name)}<b class="grow">${esc(w.name)}</b>
          <button class="btn sm ghost" data-act="toggleWorker" data-id="${w.id}" data-on="${w.active ? 0 : 1}">${w.active ? 'Deactivate' : 'Activate'}</button></div>`).join('') || '<div class="muted">No workers yet.</div>'}
      </div></div>
      <div class="card"><div class="card-h"><h3>Excel record file</h3></div><div class="card-b">
        <div class="banner ${st.ok ? 'green' : st.ok === false ? 'amber' : 'gray'}">${st.ok ? IC.check : IC.alert}<span>${esc(st.message)}${st.last_export ? ' · last update ' + esc(st.last_export) : ''}</span></div>
        <details class="hlp" ${isPhone() ? '' : 'open'}><summary>Details</summary><label class="f">File location</label><div class="mono small" style="background:var(--bg);padding:10px 12px;border-radius:10px;word-break:break-all">${esc(S.meta.excel_path)}</div>
        <p class="small muted">The Excel file is rewritten automatically a moment after every change. It contains a Summary sheet, one sheet per product (one row per unit, one column per step), a Test Details sheet for pivot tables, the process sequences and the full activity log.<br><br><b>Tip:</b> If someone has the file open in Excel it cannot be updated - the app keeps retrying and catches up as soon as it is closed. To view it while working, use “Download copy”.</p></details>
        <div class="row" style="flex-wrap:wrap"><button class="btn pri" data-act="exportNow">${IC.xl}Update Excel now</button><a class="btn" href="/download/excel">Download copy</a></div>
      </div></div>
    </div>`;
  $('#swName').onkeydown = e => { if (e.key === 'Enter') $('[data-act=addWorker]').click(); };
}

// ------------------------------------------------------------------ click actions
const isPhone = () => matchMedia('(max-width:700px)').matches;
const ACT = {
  // phone: the filters of a list, and the less used buttons of a page, wait behind one button
  phFilt: el => el.closest('.toolbar').classList.toggle('f-open'),
  biOpen: () => { S.biOpen = !S.biOpen; const b = $('#biList'); if (b.querySelector('.bi-chev')) b.classList.toggle('shut', !S.biOpen); },
  stepOpen: el => { if (isPhone()) el.closest('.step').classList.toggle('open'); },
  prodMore: el => sheet([['proc', IC.seq, 'Edit process'], ...(coreProd(el.dataset.p) ? [] : [['edit', IC.edit, 'Edit product']])], k => { if (k === 'edit') prodForm(el.dataset.p); else location.hash = '#/sequences/' + el.dataset.p; }),
  newProd: () => prodForm(), editProd: el => prodForm(el.dataset.p),
  setMore: () => sheet([['setRemark', IC.edit, 'Remark'], ['renameSet', IC.edit, 'Rename this set'], ...(S.set.status === 'Packing' ? [['deleteSet', IC.x, 'Delete set', 'p2-rm']] : [])], k => $(`.page-h [data-act=${k}]`).click()),
  unitMore: () => sheet([['editUnit', IC.edit, 'Edit details'], ...($('.dr-actions .dr-scrap') ? [['scrap', IC.x, 'Scrap', 'p2-rm']] : [])], k => $(k === 'scrap' ? '.dr-actions .dr-scrap' : '.dr-actions [data-act=editUnit]').click()),
  seqMore: el => { const a = el.closest('.acts'), t = $('[data-act=toggleStep]', a); sheet([['stepForm', IC.edit, 'Edit'], ['toggleStep', t.dataset.on === '1' ? IC.check : IC.x, t.textContent]], k => $(`[data-act=${k}]`, a).click()); },
  camScan: () => cameraScan({ onCode: t => { showUnitLoading(t); scan(t).catch(() => closeDrawer()); } }),
  camFill: el => { const inp = el.parentElement.querySelector('input[name=value]'); cameraScan({ onCode: t => { inp.value = t; inp.focus(); } }); },
  pickWorker, closeDrawer, editUnit, moreMenu,
  refresh: el => { el.classList.add('spin'); location.reload(); },
  setWorker: el => { S.worker = el.dataset.name; localStorage.setItem('seakuda.worker', S.worker); renderWorker(); closeModal(); toast(`Hello, ${S.worker}!`); },
  addWorkerQuick: async () => {
    const n = $('#newWorker').value.trim(); if (!n) return;
    await api('/api/workers', { method: 'POST', body: { name: n, worker: n } });
    await loadMeta(); S.worker = n; localStorage.setItem('seakuda.worker', n); renderWorker(); closeModal(); toast(`Welcome, ${n}!`);
  },
  addWorker: async () => { const n = $('#swName').value.trim(); if (!n) return; await api('/api/workers', { method: 'POST', body: { name: n, worker: S.worker || n } }); toast('Worker added'); showSettings(); },
  toggleWorker: async el => { await api('/api/workers/' + el.dataset.id, { method: 'PATCH', body: { active: el.dataset.on === '1' } }); showSettings(); },
  logout: async () => {
    if (!await ask({ title: 'Log out this device?', message: 'You will need the company password to open Seakuda again here.', okText: 'Log out' })) return;
    await api('/api/logout', { method: 'POST' }); location.href = '/login';
  },
  dischargeTick: async () => {
    if (!requireWorker()) return;
    const soc = dischargeSoc(); if (soc === null) return;
    await api(`/api/sets/${S.set.id}/discharge`, { method: 'POST', body: { soc } });
    toast('Discharge check ticked', 'ok'); showSet(S.set.id);
  },
  dischargeScan: () => {
    if (!requireWorker()) return;
    const soc = dischargeSoc(); if (soc === null) return;
    const sid = S.set.id;
    cameraScan({ title: 'Scan the battery\'s QR code', onCode: async t => {
      try { await api(`/api/sets/${sid}/discharge`, { method: 'POST', body: { soc, serial: t } }); toast('Battery confirmed · discharge check ticked', 'ok'); } catch (e) { }
      if (S.set && S.set.id === sid) showSet(sid);
    } });
  },
  dischargeUnit: async () => {
    if (!requireWorker()) return;
    const u = S.unit.unit || S.unit, uset = (S.unit.set || u.set);
    const v = $('#drSoc')?.value.trim();
    if (!v) { toast('Enter the battery % you measured first', 'err'); $('#drSoc')?.focus(); return; }
    await api(`/api/sets/${uset.id}/discharge`, { method: 'POST', body: { soc: v, serial: S.scannedId === u.id ? u.serial : '' } });
    toast('Discharge check ticked', 'ok');
    showUnit(await api('/api/units/' + u.id), true);
  },
  dischargeUndo: async () => {
    if (!requireWorker()) return;
    const r = await ask({ title: 'Un-tick the discharge check?', input: { label: 'Reason (optional)', placeholder: 'e.g. wrong %' }, okText: 'Un-tick', danger: true });
    if (r === null) return;
    await api(`/api/sets/${S.set.id}/discharge`, { method: 'DELETE', body: { reason: r } });
    showSet(S.set.id);
  },
  serialChecked: async () => {
    if (!requireWorker()) return;
    const ok = await ask({ title: 'Mark as checked?', message: 'The serial number mismatch warning turns grey for this set. Your name and the time are saved in the history. If the test files or packed units change, the warning comes back.', okText: 'Mark as checked' });
    if (!ok) return;
    S.set = await api(`/api/sets/${S.set.id}/serial-checked`, { method: 'POST', body: {} });
    toast('Marked as checked', 'ok'); route();
  },
  exportNow: async () => { const st = await api('/api/export', { method: 'POST' }); renderExcel(st); toast(st.ok ? 'Excel updated' : st.message, st.ok ? 'ok' : 'err'); showSettings(); },
  newUnits: el => newUnits(el.dataset.p),
  attachFile: el => {
    if (!requireWorker()) return;
    const sid = +el.dataset.id, uid = S.unitId;
    pickFiles(list => {
      const big = list.find(f => f.size > 50 * 1048576);
      if (big) return toast(`${big.name} is larger than 50 MB`, 'err');
      const fd = new FormData(); fd.append('worker', S.worker); list.forEach(f => fd.append('files', f, f.name));
      el.disabled = true; const label = el.innerHTML;
      const x = new XMLHttpRequest(); x.open('POST', `/api/units/${uid}/steps/${sid}/files`);
      x.upload.onprogress = e => { if (e.lengthComputable) el.innerHTML = `${IC.clip}Uploading ${Math.round(100 * e.loaded / e.total)}%`; };
      x.onload = () => {
        let d = {}; try { d = JSON.parse(x.responseText); } catch (e) { }
        if (x.status === 401) { location.href = '/login'; return; }
        if (x.status !== 200) { el.disabled = false; el.innerHTML = label; return toast(d.error || 'Upload failed', 'err'); }
        if (S.unitId === uid) { S.unit = d; renderDrawer(); }
        toast(list.length === 1 ? `${list[0].name} attached` : `${list.length} files attached`);
      };
      x.onerror = () => { el.disabled = false; el.innerHTML = label; toast('Upload failed - check the connection', 'err'); };
      x.send(fd);
    }, { any: true });
  },
  delFile: async el => {
    if (!requireWorker()) return;
    const f = S.unit.steps.flatMap(s => s.files || []).find(x => x.id === +el.dataset.id);
    if (!f || !await ask({ title: 'Remove this file?', message: `“${esc(f.name)}” will be deleted. This is written in the history.`, okText: 'Remove', danger: true })) return;
    S.unit = await api('/api/files/' + f.id, { method: 'DELETE', body: {} }); renderDrawer(); toast('File removed');
  },
  queueFailed: async (el, e) => {
    e && e.stopPropagation();
    if (el.dataset.stepid) { // the red "N fail" tag on a process step: units with a FAIL result on that step
      const units = await api('/api/units?' + new URLSearchParams({ product: el.dataset.p, failed_at: el.dataset.stepid, sort: 'updated', batch: viewBatchId() || '' }));
      if (!units.length) return toast(`No unit has a fail at “${el.dataset.step}” now.`);
      return openQueue(`${prodName(el.dataset.p)} · Failed at ${el.dataset.step}`, units);
    }
    const codes = el.dataset.p ? [el.dataset.p] : (S.meta?.products || []).map(p => p.code);
    const states = el.dataset.s ? [el.dataset.s] : ['Failed', 'On Hold'];
    const all = await api('/api/units?' + new URLSearchParams({ ...(el.dataset.p ? { product: el.dataset.p } : {}), status: states.join(','), sort: 'updated', batch: viewBatchId() || '', limit: 5000 }));
    let units = states.flatMap(st => codes.flatMap(code => all.filter(u => u.status === st && u.product === code)));
    if (el.dataset.step) units = units.filter(u => u.fail_step === el.dataset.step);
    const what = el.dataset.step ? `Failed at ${el.dataset.step}` : states.length > 1 ? 'Failed / on hold' : states[0];
    if (!units.length) return toast(el.dataset.step ? `No unit is failed at “${el.dataset.step}” now (the fails were retested).` : `No ${what.toLowerCase()} units now`);
    openQueue((el.dataset.p ? prodName(el.dataset.p) + ' · ' : '') + what, units);
  },
  queueNext: () => queueStep(1),
  queuePrev: () => queueStep(-1),
  newSet: async () => {
    if (!requireWorker()) return;
    const name = await ask({ title: 'New set', input: { label: 'Set name (optional)', placeholder: 'Leave empty for an automatic number, e.g. SET-' + new Date().toISOString().slice(2, 10).replace(/-/g, '') + '-01' }, okText: 'Create set' });
    if (name === null) return;
    const set = await api('/api/sets', { method: 'POST', body: { name } });
    toast(`Set ${set.set_no} created`); location.hash = '#/shipping/' + set.id;
  },
  setAddTyped: async () => { const i = $('#setIn'); const v = i.value.trim(); if (!v) return; i.value = ''; try { await setAdd({ serial: v }); } catch (e) { } },
  setPick: el => setPick(el.dataset.p, +el.dataset.r || 0),
  setPickUnit: async el => {
    if (el.dataset.f && !await ask({ title: 'This unit failed', message: `<b class="ser">${esc(el.dataset.sn)}</b> failed at <b>${esc(el.dataset.f)}</b>.<br>Pack it anyway? It shows as Failed in the set until it passes a retest or is replaced.`, okText: 'Pack anyway' })) return;
    closeModal(); try { await setAdd({ unit_id: +el.dataset.id, ...(+el.dataset.r ? { replace: +el.dataset.r } : {}) }); } catch (e) { } },
  setCam: () => {
    if (!requireWorker()) return;
    cameraScan({ title: `Scan each product's QR (${setProducts().map(p => p.name).join(', ')})`, continuous: true, onCode: t => setAdd({ serial: t }).then(() => {
      if (S.set.units.length === setProducts().length) { stopCamera(); toast('All products packed — ready'); }
    }) });
  },
  setCamOne: el => {
    if (!requireWorker()) return;
    const r = +el.dataset.r || 0, old = r && S.set.units.find(x => x.id === r);
    cameraScan({ title: old ? `Scan the new ${prodName(el.dataset.p)} to replace ${serTailText(old.serial)}` : 'Scan the ' + prodName(el.dataset.p) + ' QR', onCode: t => setAdd({ serial: t, product: el.dataset.p, ...(r ? { replace: r } : {}) }).catch(() => { }) });
  },
  setRemove: async el => {
    const u = S.set.units.find(x => x.id === +el.dataset.id);
    if (!requireWorker() || !await ask({ title: `Remove ${esc(u.serial)} from this set?`, message: 'The unit goes back to “Ready”.', okText: 'Remove' })) return;
    await api(`/api/sets/${S.set.id}/units/${u.id}`, { method: 'DELETE', body: {} }); showSet(S.set.id);
  },
  renameSet: async () => {
    if (!requireWorker()) return;
    const r = await ask({ title: 'Rename set', input: { label: 'Set name', value: S.set.set_no }, okText: 'Save', required: true });
    if (r === null || !r.trim() || r.trim() === S.set.set_no) return;
    await api('/api/sets/' + S.set.id, { method: 'PATCH', body: { name: r } }); toast('Set renamed'); showSet(S.set.id);
  },
  setAttach: el => {
    if (!requireWorker()) return;
    const sid = S.set.id;
    pickFiles(async list => {
      try { await uploadFiles(`/api/sets/${sid}/files`, list, el); } catch (e) { return; }
      toast(list.length === 1 ? `${list[0].name} attached` : `${list.length} files attached`);
      if (S.set && S.set.id === sid) showSet(sid);
    }, { any: true });
  },
  setDelFile: async el => {
    if (!requireWorker()) return;
    const f = S.set.files.find(x => x.id === +el.dataset.id);
    if (!f || !await ask({ title: 'Remove this file?', message: `“${esc(f.name)}” will be deleted. This is written in the history.`, okText: 'Remove', danger: true })) return;
    await api('/api/setfiles/' + f.id, { method: 'DELETE', body: {} }); toast('File removed'); showSet(S.set.id);
  },
  socChart: () => socChart(),
  setSerialType: async () => {
    if (!requireWorker()) return;
    const r = await ask({ title: 'Set serial no.', input: { label: 'Serial number of this set (leave empty to remove it)', value: S.set.serial || '', placeholder: 'Scan or type' }, okText: 'Save' });
    if (r === null) return;
    await api('/api/sets/' + S.set.id, { method: 'PATCH', body: { serial: r } }); toast(r.trim() ? 'Set serial no. saved' : 'Set serial no. removed'); showSet(S.set.id);
  },
  setSerialCam: () => {
    if (!requireWorker()) return;
    const sid = S.set.id;
    cameraScan({ title: 'Scan the set\'s QR code', onCode: async t => {
      try { await api('/api/sets/' + sid, { method: 'PATCH', body: { serial: t } }); toast('Set serial no. saved: ' + t); } catch (e) { }
      if (S.set && S.set.id === sid) showSet(sid);
    } });
  },
  setRemark: async () => {
    if (!requireWorker()) return;
    const r = await ask({ title: 'Remark', input: { label: 'Remark (customer, box no., etc.)', value: S.set.remark || '' }, okText: 'Save' });
    if (r === null) return;
    await api('/api/sets/' + S.set.id, { method: 'PATCH', body: { remark: r } }); showSet(S.set.id);
  },
  deleteSet: async () => {
    if (!requireWorker() || !await ask({ title: `Delete ${esc(S.set.set_no)}?`, message: 'Its units go back to “Ready”. Nothing else is deleted.', okText: 'Delete set', danger: true })) return;
    await api('/api/sets/' + S.set.id, { method: 'DELETE', body: {} }); toast('Set deleted'); location.hash = '#/shipping';
  },
  goSets: () => { location.hash = '#/shipping'; },
  partNew: () => partForm(null),
  // phone: the camera button takes the photo first, then opens Add part with it (background removed, editable there)
  partNewPhoto: () => {
    if (!requireWorker()) return;
    photoReady();
    const inp = fileInput(); inp.type = 'file'; inp.accept = 'image/*'; inp.setAttribute('capture', 'environment');
    inp.onchange = async () => { const f = inp.files[0]; if (f) partForm(null, await smallPhoto(f, 1600), null, true); }; // smaller: the background comes off faster
    inp.click();
  },
  invProd: el => { S.inv.product = el.dataset.v; loadParts(); },
  // phone: with a photo first (it also warns when the part is already there), or straight to the form
  partAddAsk: () => {
    if (!requireWorker()) return;
    sheet([['cam', IC.cam, 'Take a photo of the part', 'pri'], ['size', IC.ruler, 'Measure it on the card'], ['form', IC.edit, 'Fill in without a photo']], k => k === 'cam' ? ACT.partNewPhoto() : k === 'size' ? ACT.partMeasure() : partForm(null));
  },
  invMenu: () => modal({
    title: 'Inventory', body: `<div class="mm">
      <a class="mm-row" href="/download/inventory" onclick="closeModal()"><i class="mi">${IC.xl}</i><span><b>Export Excel</b><small>Parts, parts lists and stock history</small></span></a>
      <button class="mm-row" data-act="labelsList"><i class="mi">${IC.file}</i><span><b>Print QR labels</b><small>Choose the parts to print</small></span></button>
      <a class="mm-row" href="/measure-card" target="_blank" rel="noopener" onclick="closeModal()"><i class="mi">${IC.ruler}</i><span><b>Measuring card</b><small>Print once, to measure screws and small parts</small></span></a>
      <button class="mm-row" data-act="invView" data-v="bom"><i class="mi">${IC.layers}</i><span><b>Parts per product</b><small>What each product is made of</small></span></button></div>`,
    foot: '<button class="btn" onclick="closeModal()">Close</button>' }),
  invView: el => { closeModal(); S.invView = el.dataset.v; showInventory(); },
  bomOpen: el => bomOpen(el.dataset.p),
  bomEdit: el => bomEdit(el.dataset.p),
  bomNew: () => bomNew(),
  bomUse: el => bomUse(el.dataset.p),
  partUsedIn: () => partUsedIn(S.part.part.id, partDetail),
  labelsList: () => labelsPick(),
  goLowStock: () => {
    S.inv = { q: '', category: '', location: '', sort: 'low', ...(S.inv || {}), low: '1' };
    if (location.hash === '#/inventory') showInventory(); else location.hash = '#/inventory';
  },
  partPhotoFind: () => partLiveScan(),
  partMeasure: () => { S.measureFor = S.measureInto = null; measurePart(); },
  partMeasureThis: () => { S.measureInto = null; S.measureFor = S.part && S.part.part.id; measurePart(); },
  partMeasureNow: () => { closeModal(); measurePart(true); },
  fpPick: el => { const id = +el.dataset.id; if ($('#fpLearn')?.checked) learnPhoto(id, S.findPhoto); openPart(id); },
  partCam: () => cameraScan({ title: 'Scan a part number label', onCode: async t => {
    const d = await api('/api/lookup?serial=' + encodeURIComponent(t));
    if (d && d.part_id) return openPart(d.part_id);
    if (d && d.which_part) return pickPart(d.which_part, d.part_no);
    if (d && d.bom) { S.invView = 'bom'; showInventory(); return setTimeout(() => bomOpen(d.bom), 600); }
    S.inv.q = t; if ($('#invQ')) $('#invQ').value = t; loadParts(); toast(`No part number “${t}” - searching for it instead`, 'err');
  } }),
  partOpen: el => openPart(+el.dataset.id),
  partEdit: () => partForm(S.part.part),
  partMove: el => partMove(el.dataset.k),
  partRemove: async () => {
    if (!requireWorker()) return;
    const p = S.part.part;
    const r = await ask({ title: `Remove ${esc(p.name)} from the inventory?`, message: `It disappears from the list (${fmtQ(p.qty)} ${esc(p.unit || '')} in stock now). Its history stays in the Activity Log.`, input: { label: 'Reason (optional)', placeholder: 'e.g. no longer used' }, okText: 'Remove', danger: true });
    if (r === null) return partDetail();
    await api('/api/parts/' + p.id, { method: 'DELETE', body: { reason: r } }); closeModal(); toast(`${p.name} removed`); partsChanged();
  },
  partPhotoAdd: el => {
    if (!requireWorker()) return;
    pickFiles(async list => { try { S.part = await uploadFiles(`/api/parts/${S.part.part.id}/photos`, list, el); toast('Photo added'); partDetail(); partsChanged(); } catch (e) { } });
  },
  listMore: () => { S.listLimit = (S.listLimit || 500) + 500; loadUnits(S.lastProduct); },
  ssView: el => { S.ssView = el.dataset.v; showShipping(); },
  pickBatch, newWo: () => woForm(), addWo: el => woForm(el.dataset.k),
  queueIds: el => openQueue(el.dataset.title, el.dataset.ids.split(',').map(id => ({ id: +id }))),
  setTarget: async (el, e) => { e && e.stopPropagation(); if (!requireWorker()) return; S.meta.batches = await api('/api/batches'); const b = S.meta.batches.find(x => x.id === viewBatchId()); if (b) batchForm(b); },
  stepUnits: (el, e) => { e && e.stopPropagation(); stepUnits(+el.dataset.id, el.dataset.t || 'now'); },
  useBatch: async el => { closeModal(); await useBatch(+el.dataset.id); goBatch(); },
  viewBatch: el => {
    S.batch = +el.dataset.id || null; S.summary = null; closeModal(); goBatch();
    if (S.batch) toast(`Showing ${(viewBatch().name || 'batch')}. New work still goes into the current batch.`);
  },
  viewBatchSets: (el, e) => { e && e.preventDefault(); S.batch = +el.dataset.id === curBatchId() ? null : +el.dataset.id; S.summary = null; location.hash = '#/shipping'; },
  goHref: el => { location.hash = el.dataset.go; },
  newBatch: async () => { if (!requireWorker()) return; S.meta.batches = await api('/api/batches'); batchForm(null); },
  editBatch: el => batchForm((S.meta.batches || []).find(b => b.id === +el.dataset.id), el.dataset.f),
  closeBatch: async el => {
    const b = S.meta.batches.find(x => x.id === +el.dataset.id), cur = S.meta.batches.find(x => x.current), left = b.leftovers || {};
    if (!requireWorker()) return;
    const n = (left.sets || 0) + (left.units || 0);
    if (!await ask({ title: `Close ${esc(b.name)}?`, message: `It becomes read-only, but everything in it can still be viewed.${n ? ` Its unfinished work (${left.sets} set(s) not finished, ${left.units} unit(s) not in a finished set) will be moved into ${esc(cur.name)}. Finished sets stay in ${esc(b.name)}.` : ''}`, okText: 'Close batch' })) return;
    await api(`/api/batches/${b.id}/close`, { method: 'POST', body: { move_leftovers: true } }); toast(`${b.name} closed`); await loadMeta(); showBatches();
  },
  reopenBatch: async el => {
    const b = S.meta.batches.find(x => x.id === +el.dataset.id);
    if (!requireWorker()) return;
    const r = await ask({ title: `Reopen ${esc(b.name)}?`, message: 'Its records can then be changed again. Close it again when you are done.', input: { label: 'Reason (optional)', placeholder: 'e.g. fix a typing mistake' }, okText: 'Reopen' });
    if (r === null) return;
    await api(`/api/batches/${b.id}/reopen`, { method: 'POST', body: { reason: r } }); toast(`${b.name} reopened`); await loadMeta(); showBatches();
  },
  currentBatch: async el => {
    const b = S.meta.batches.find(x => x.id === +el.dataset.id);
    if (!await ask({ title: `Make ${esc(b.name)} your current batch?`, message: 'On your device, new units and new sets will go into it. Other devices keep their own batch.', okText: 'Make current' })) return;
    await useBatch(b.id); showBatches();
  },
  moveUnitBatch: async () => {
    if (!requireWorker()) return;
    const u = S.unit.unit, from = S.unit.batch, to = moveTo(from);
    const go = async b => {
      if (!await ask({ title: `Move ${esc(u.serial)} to ${esc(b.name)}?`, message: `<p>${esc(b.name)} will count it, and ${esc(from.name)} will not.</p><p>Its tests, photos and history stay with it.</p>`, okText: 'Move' })) return;
      const d = await api(`/api/units/${u.id}/batch`, { method: 'POST', body: { batch_id: b.id } }); toast(`Moved to ${b.name}`); S.summary = null;
      if (S.unit && S.unit.unit.id === u.id) { S.unit = d; renderDrawer(); }
      const code = (location.hash.match(/^#\/product\/(\w+)/) || [])[1]; if (code) showProduct(code); // the lists and counts behind
    };
    if (to.length === 1) return go(to[0]);
    sheet(to.map(b => [String(b.id), IC.layers, esc(b.name)]), k => go(to.find(b => String(b.id) === k)), { title: 'Move to which batch?', text: '' });
  },
  disF: el => { S.disF = el.dataset.v; showShipping(); },
  anDays: el => { S.anDays = el.dataset.d; showAnalysis(); },
  anStep: el => anStep(+el.dataset.id),
  anOpen: el => { closeModal(); const q = S.anQueue; S.queue = { title: q.title, ids: q.ids, i: Math.max(0, q.ids.indexOf(+el.dataset.id)) }; openUnit(+el.dataset.id, true); },
  anQueue: () => { closeModal(); openQueue(S.anQueue.title, S.anQueue.ids.map(id => ({ id }))); },
  openSet: el => { S.queue = null; S.unitId = null; $('#drawerWrap').classList.remove('open'); location.hash = '#/shipping/' + el.dataset.id; },
  openUnit: el => openUnit(+el.dataset.id),
  openSerial: el => scan(el.dataset.serial),
  goStatus: el => goList(el.dataset.p, { status: el.dataset.s, step: '' }),
  goStep: el => goList(el.dataset.p, { step: el.dataset.step, status: '' }),
  clearStep: () => { S.list.step = ''; route(); },
  filterStatus: el => { S.list.status = el.dataset.s; route(); },
  pipeAll: el => { // phone: show or hide the steps where nothing is happening
    S.pipeAll = S.pipeAll || new Set();
    const c = el.dataset.p, on = !S.pipeAll.has(c);
    S.pipeAll[on ? 'add' : 'delete'](c);
    document.querySelector(`.pipe[data-p="${c}"]`).classList.toggle('all', on);
    el.textContent = pipeMoreText(on, el.dataset.n);
  },
  drTab: el => { S.drawerTab = el.dataset.t; renderDrawer(); },
  setState: el => setState(el.dataset.state),
  biPick: el => biPick(el.dataset.p),
  biCam: () => cameraScan({ onCode: t => { const i = $('#biScan'); if (i) { i.value = t; $('#biForm').requestSubmit(); } } }),
  goBurnIn: async el => {
    location.hash = '#/product/' + el.dataset.p;
    for (let i = 0; i < 30; i++) {  // wait for the product page, then bring the Burn In list into view
      await new Promise(r => setTimeout(r, 100));
      const c = $('#biList');
      if (c && c.children.length) { c.scrollIntoView({ behavior: 'smooth', block: 'start' }); c.classList.add('flash'); setTimeout(() => c.classList.remove('flash'), 1200); break; }
    }
  },
  burnOff: async (el, e) => {
    e && e.stopPropagation();
    if (!requireWorker()) return;
    if (!await ask({ title: 'Take off the Burn In list?', message: 'Burn In is not recorded. Use this if the unit was scanned by mistake.', okText: 'Take off' })) return;
    await api('/api/burnin/' + el.dataset.id, { method: 'DELETE', body: {} });
    toast('Taken off the Burn In list'); S.summary = null; route();
  },
  burnStart: async () => {
    if (!requireWorker()) return;
    await api('/api/burnin', { method: 'POST', body: { serial: S.unit.unit.serial } });
    S.unit = await api('/api/units/' + S.unitId); renderDrawer(); toast('Added to the Burn In list', 'ok');
  },
  burnDone: async (el, e) => {
    e && e.stopPropagation();
    if (!requireWorker()) return;
    const step = S.summary?.products.flatMap(p => p.steps).find(s => s.id === +el.dataset.s);
    const meta = await api('/api/steps?product=' + encodeURIComponent(S.lastProduct));
    const st = meta.find(x => x.id === +el.dataset.s);
    if (st && st.kind !== 'check') { openUnit(+el.dataset.id); return; }  // needs a value or PASS/FAIL: record it on the unit page
    el.disabled = true;
    const d = await api(`/api/units/${el.dataset.id}/steps/${el.dataset.s}`, { method: 'POST', body: { done: true, value: '', remark: '' } });
    toast(`${d.unit.serial} · ${step ? step.name : 'Burn In'} done`, 'ok');
    S.summary = null; route();
  },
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
  retest: el => { S.editing.add(+el.dataset.id); renderDrawer(); const k = $(`.step[data-step="${el.dataset.id}"]`); k && k.scrollIntoView({ block: 'center' }); const f = $(`.step-form[data-id="${el.dataset.id}"] input`); f && f.focus(); },
  cancelEdit: el => { S.editing.delete(+el.dataset.id); renderDrawer(); },
  undoStep: async el => {
    if (!requireWorker()) return;
    const s = S.unit.steps.find(x => x.step_id === +el.dataset.id);
    const r = await ask({ title: `Un-tick “${esc(s.name)}”?`, message: 'The record is removed (it stays in the history log).', input: { label: 'Reason (optional)', placeholder: 'e.g. ticked by mistake' }, okText: 'Un-tick', danger: true });
    if (r === null) return; // cancelled; an empty reason is fine
    S.unit = await api(`/api/units/${S.unitId}/steps/${s.step_id}`, { method: 'POST', body: { done: false, remark: r } });
    renderDrawer(); toast('Step un-ticked');
  },
  stepForm: el => stepForm(el.dataset.id), stepPick: () => stepPick(),
  moveStep: el => moveStep(el.dataset.id, +el.dataset.d),
  toggleStep: async el => {
    if (!requireWorker()) return;
    const on = el.dataset.on === '1', st = (S.seqSteps || []).find(x => x.id === +el.dataset.id);
    if (!on && !await ask({ title: `Disable “${esc(st ? st.name : 'this step')}”?`, message: 'Units still in production will no longer need this step. Records already made are kept, and you can enable it again later.', okText: 'Disable', danger: true })) return;
    const r = await api('/api/steps/' + el.dataset.id, { method: 'PATCH', body: { active: on } });
    unpairedNote(r); S.summary = null; showSequences(S.seqProduct);
  },
};
document.addEventListener('click', e => {
  const el = e.target.closest('[data-act]');
  if (el && ACT[el.dataset.act]) {
    e.preventDefault();
    if (el.dataset.busy) return; // still working on the last tap
    const r = ACT[el.dataset.act](el, e);
    if (r && r.then) {
      el.dataset.busy = 1; el.classList.add('busy');
      const done = () => { delete el.dataset.busy; el.classList.remove('busy'); };
      r.then(done, err => { done(); console.error(err); });
    }
  }
});
// Phone Back button / gesture: closes the open unit panel, pop-up or camera instead of leaving the page.
// When one opens, an extra history entry with the same address is added. Back from it closes the top-most thing.
// Closing with X leaves the entry; a later Back simply steps over it.
const OV = { cur: !!(history.state && history.state.ov), href: location.href };
const overlayOpen = () => !!$('#camWrap') || $('#modalWrap').classList.contains('open') || $('#drawerWrap').classList.contains('open');
function overlayOpened() {
  if (!overlayOpen()) return;
  if (!(history.state && history.state.ov)) history.pushState({ ov: 1 }, '');
  OV.cur = true; OV.href = location.href;
}
window.addEventListener('popstate', () => {
  const leftOv = OV.cur, same = location.href === OV.href;
  OV.cur = !!(history.state && history.state.ov); OV.href = location.href;
  if (!leftOv || !same) return; // a change of page: the page code takes care of it
  if (overlayOpen()) { // Back pressed while something is open: close the top-most thing
    if ($('#camWrap')) stopCamera(); else if ($('#modalWrap').classList.contains('open')) closeModal(); else closeDrawer();
    overlayOpened(); // something is still open under it: keep an entry for it
  } else history.back(); // the entry of a panel that was already closed: step over it
});
window.addEventListener('hashchange', () => { OV.cur = !!(history.state && history.state.ov); OV.href = location.href; });
{
  const ob = new MutationObserver(overlayOpened);
  ob.observe($('#modalWrap'), { attributes: true, attributeFilter: ['class'] });
  ob.observe($('#drawerWrap'), { attributes: true, attributeFilter: ['class'] });
  ob.observe(document.body, { childList: true }); // the camera
}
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
      const m = await api('/api/meta'); renderExcel(m.excel); S.meta.workers = m.workers; S.meta.batches = m.batches; S.meta.current_batch = m.current_batch;
      if (keepBatch()) { S.batch = null; S.summary = null; if (!S.unitId && !$('#modalWrap').classList.contains('open')) route(); }
      if (m.parts_low !== S.meta.parts_low) { S.meta.parts_low = m.parts_low; renderNav(); }
      if (S.worker && !m.workers.some(w => w.name === S.worker && w.active)) { S.worker = ''; localStorage.removeItem('seakuda.worker'); renderWorker(); pickWorker(); }
      if ((location.hash || '#/dashboard').startsWith('#/dashboard') && !S.unitId && !$('#modalWrap').classList.contains('open')) showDashboard();
    } catch (e) { /* toast already shown */ }
  }, 20000);
})();
