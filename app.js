/* 고정비용 가계부 — 개인용 · localStorage 전용 */
'use strict';

const VERSION = 1;
const KEY = 'fixedcost.v1';
const DAY_LAST = 0;
const MAX_PARTS = 12;

const DEFAULT_PARTS = [
  { id: 'loan', name: '이자·대출', color: '#3182F6' },
  { id: 'insurance', name: '보험', color: '#0FA47A' },
  { id: 'comm', name: '통신·구독', color: '#6B4EFF' },
  { id: 'rent', name: '렌탈·할부', color: '#F26B1D' },
  { id: 'living', name: '생활·관리', color: '#00B2C9' },
  { id: 'etc', name: '기타', color: '#8B95A1' }
];

const CUSTOM_COLORS = ['#E85D9E', '#4B7BEC', '#6BCB77', '#FFB020', '#00A6A6', '#7A5AF8', '#F04452', '#8B6B4A'];

const QUICK_NAMES = ['콜레오스 할부', 'KT 인터넷', '실손보험', '주택담보대출 이자', '정수기 렌탈', '넷플릭스', '휴대폰 요금', '자동차 보험'];

const GROUP_MAX = 20;
const GROUP_SEP = ' · ';
/* 카드·은행 이름은 ‘어디서 빠져나가는지’라서 묶음 이름으로 쓰지 않는다 */
const PAY_LIKE = /(카드|은행|뱅크|체크|페이|캐피탈|증권)$/;

const els = {};
let state = { parts: [], items: [], ui: { tab: 'all', sort: 'day', collapsed: false, expandedGroups: {} } };
let editingId = null;
let dayMode = 'none';
let confirmAction = null;
let toastTimer = null;
let lockedY = null;

/* ── 작은 도구 ───────────────────────── */
const $ = (sel, root) => (root || document).querySelector(sel);

function esc(value) {
  return String(value === null || value === undefined ? '' : value).replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

function group(n) {
  return String(Math.round(Math.abs(n) || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
}

function won(n) {
  return group(n) + '원';
}

function compact(n) {
  if (!n) return '0원';
  if (n >= 100000000) {
    const v = Math.round((n / 100000000) * 10) / 10;
    return (Number.isInteger(v) ? v : v.toFixed(1)) + '억원';
  }
  if (n >= 10000) {
    const v = n / 10000;
    return (v >= 10 ? Math.round(v) : Math.round(v * 10) / 10) + '만원';
  }
  return won(n);
}

function pct(x) {
  const v = Math.round(x * 10) / 10;
  return (Number.isInteger(v) ? v : v.toFixed(1)) + '%';
}

/* ── 날짜 ───────────────────────── */
function startOfToday() {
  const d = new Date();
  d.setHours(0, 0, 0, 0);
  return d;
}

function ymd(d) {
  return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
}

function parseYmd(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(s || ''));
  if (!m) return null;
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  d.setHours(0, 0, 0, 0);
  if (d.getFullYear() !== Number(m[1]) || d.getMonth() !== Number(m[2]) - 1 || d.getDate() !== Number(m[3])) return null;
  return d;
}

function daysInMonth(y, m) {
  return new Date(y, m + 1, 0).getDate();
}

function addMonths(d, n) {
  const y = d.getFullYear() + Math.floor((d.getMonth() + n) / 12);
  const m = ((d.getMonth() + n) % 12 + 12) % 12;
  const last = daysInMonth(y, m);
  const out = new Date(y, m, Math.min(d.getDate(), last));
  out.setHours(0, 0, 0, 0);
  return out;
}

function daysBetween(a, b) {
  return Math.round((b.getTime() - a.getTime()) / 86400000);
}

function fullDate(d) {
  return d.getFullYear() + '년 ' + (d.getMonth() + 1) + '월 ' + d.getDate() + '일';
}

/* ── 결제일 · 만기 계산 ───────────────────────── */
function payDayOf(item, ref) {
  const base = ref || startOfToday();
  if (item.day === null || item.day === undefined) return null;
  const last = daysInMonth(base.getFullYear(), base.getMonth());
  if (item.day === DAY_LAST) return last;
  return Math.min(item.day, last);
}

function payStatus(item, ref) {
  const base = ref || startOfToday();
  const day = payDayOf(item, base);
  if (day === null) return 'none';
  const today = base.getDate();
  if (day < today) return 'past';
  if (day === today) return 'today';
  return 'left';
}

const STATUS_TEXT = { past: '지나감', today: '오늘', left: '남음', none: '날짜 미정' };

function maturityInfo(item, ref) {
  const base = ref || startOfToday();
  const date = parseYmd(item.maturity);
  if (!date) return null;
  let months = (date.getFullYear() - base.getFullYear()) * 12 + (date.getMonth() - base.getMonth());
  if (date.getDate() < base.getDate()) months -= 1;
  return { date, days: daysBetween(base, date), months };
}

function maturityBadge(item, ref) {
  const info = maturityInfo(item, ref);
  if (!info) return null;
  if (info.days < 0) return { text: '만기 ' + Math.abs(info.days) + '일 지남', cls: 'over' };
  if (info.days === 0) return { text: '오늘 만기', cls: 'soon' };
  if (info.days <= 60) return { text: 'D-' + info.days, cls: 'soon' };
  if (info.months <= 0) return { text: '만기 ' + info.days + '일 남음', cls: 'soon' };
  return { text: '만기 ' + info.months + '개월 남음', cls: '' };
}

/* ── 묶음(그룹) ─────────────────────────
 *  항목마다 group 문자열을 따로 적을 수 있고, 비워 두면 메모 앞부분
 *  (예: ‘가전구독 · 카드사’ → ‘가전구독’)이 같은 항목끼리 자동으로 묶인다.
 *  카드·은행 이름처럼 결제 수단을 적은 앞부분은 묶음 이름으로 쓰지 않는다.
 */
function groupClean(value) {
  return String(value === null || value === undefined ? '' : value)
    .replace(/\s+/g, ' ').trim().slice(0, GROUP_MAX);
}

function isPayLikeName(name) {
  const s = String(name || '').trim();
  if (!s) return false;
  if (PAY_LIKE.test(s)) return true;
  return s.indexOf('카드') >= 0;
}

function autoGroupName(item) {
  const memo = String((item && item.memo) || '');
  const cut = memo.indexOf(GROUP_SEP);
  if (cut <= 0) return '';
  const head = memo.slice(0, cut).trim();
  if (!head || isPayLikeName(head)) return '';
  return groupClean(head);
}

function groupNameOf(item) {
  if (!item) return '';
  const own = groupClean(item.group);
  return own || autoGroupName(item);
}

function isGroupExpanded(key) {
  const map = state.ui.expandedGroups;
  return !!(map && typeof map === 'object' && map[key]);
}

function setGroupExpanded(key, on) {
  if (!state.ui.expandedGroups || typeof state.ui.expandedGroups !== 'object') state.ui.expandedGroups = {};
  if (on) state.ui.expandedGroups[key] = true;
  else delete state.ui.expandedGroups[key];
}

function readExpandedGroups(raw) {
  const out = {};
  if (Array.isArray(raw)) {
    raw.forEach((k) => { const key = groupClean(k); if (key) out[key] = true; });
  } else if (raw && typeof raw === 'object') {
    Object.keys(raw).forEach((k) => { const key = groupClean(k); if (key && raw[k]) out[key] = true; });
  }
  return out;
}

/* ── 저장 ───────────────────────── */
function normalizePart(p) {
  if (!p || typeof p !== 'object') return null;
  const id = String(p.id || '').trim();
  const name = String(p.name || '').trim().slice(0, 12);
  if (!id || !name) return null;
  return { id, name, color: /^#[0-9a-fA-F]{6}$/.test(String(p.color)) ? p.color : '#8B95A1' };
}

function normalizeItem(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const name = String(raw.name || '').trim().slice(0, 60);
  const amount = Math.max(0, Math.round(Number(raw.amount) || 0));
  if (!name) return null;
  let day = raw.day === null || raw.day === undefined || raw.day === '' ? null : Math.round(Number(raw.day));
  if (day !== null) {
    if (day === DAY_LAST) day = DAY_LAST;
    else if (!(day >= 1 && day <= 31)) day = null;
  }
  const maturity = parseYmd(raw.maturity) ? ymd(parseYmd(raw.maturity)) : '';
  return {
    id: String(raw.id || 'it' + Math.random().toString(36).slice(2, 9)),
    name,
    partId: String(raw.partId || ''),
    amount,
    day,
    pay: String(raw.pay || '').trim().slice(0, 40),
    maturity,
    memo: String(raw.memo || '').trim().slice(0, 300),
    group: groupClean(raw.group),
    createdAt: Number(raw.createdAt) > 946684800000 ? Number(raw.createdAt) : Date.now(),
    updatedAt: Number(raw.updatedAt) > 946684800000 ? Number(raw.updatedAt) : Date.now()
  };
}

function partById(id) {
  return state.parts.find((p) => p.id === id) || null;
}

function partOf(item) {
  return partById(item.partId) || state.parts[state.parts.length - 1] || DEFAULT_PARTS[DEFAULT_PARTS.length - 1];
}

/* ── 추가 코드(#add=) · 한 번에 담기 ─────────────────────────
 *  링크 하나로 여러 항목을 담을 때 쓴다. 코드에는 항목명·금액·메모만 있고
 *  카드번호·계약번호 같은 식별번호는 넣지 않는다.
 */
const ADD_LIMIT = 60;
let pendingBulk = [];
let pendingRestore = null;

function decodeB64Url(code) {
  let s = String(code || '').trim().replace(/-/g, '+').replace(/_/g, '/');
  while (s.length % 4) s += '=';
  const bin = atob(s);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
  return new TextDecoder('utf-8').decode(bytes);
}

/* 전체 주소 · ‘add=…’ · 코드만 — 어느 쪽으로 붙여넣어도 읽는다 */
function readAddCode(text) {
  const raw = String(text || '').trim();
  if (!raw || raw.length > 6000) return null;
  let code = '';
  const hit = /(?:^|[#?&])add=([A-Za-z0-9\-_+/=]+)/.exec(raw);
  if (hit) code = hit[1];
  else if (/^[A-Za-z0-9\-_+/=]+$/.test(raw)) code = raw;
  if (!code || code.length < 8) return null;
  let data;
  try {
    data = JSON.parse(decodeB64Url(code));
  } catch (err) {
    return null;
  }
  const rawItems = Array.isArray(data) ? data : (data && Array.isArray(data.items) ? data.items : null);
  if (!rawItems || !rawItems.length) return null;
  const items = incomingItems(rawItems);
  if (!items.length) return null;
  return { items, rawCount: rawItems.length };
}

function resolvePartId(raw) {
  const id = String((raw && raw.partId) || '').trim();
  if (id && partById(id)) return id;
  const name = String((raw && (raw.part || raw.partName)) || '').trim();
  if (name) {
    const byName = state.parts.find((p) => p.name === name);
    if (byName) return byName.id;
    const preset = DEFAULT_PARTS.find((p) => p.name === name);
    if (preset) return preset.id;
  }
  const etc = state.parts.find((p) => p.id === 'etc');
  return etc ? etc.id : (state.parts[0] ? state.parts[0].id : 'etc');
}

function incomingItems(rawItems, opts) {
  const list = Array.isArray(rawItems) ? rawItems.slice(0, ADD_LIMIT) : [];
  const out = [];
  list.forEach((raw) => {
    const it = normalizeItem(raw);
    if (!it || !it.name) return;
    if (!(opts && opts.allowZero) && !(it.amount > 0)) return;
    it.partId = resolvePartId(raw);
    out.push(it);
  });
  return out;
}

/* 같은 이름·금액·출금일이면 같은 항목으로 본다 */
function itemKey(it) {
  return String(it.name) + '\u0000' + Math.round(Number(it.amount) || 0) + '\u0000'
    + (it.day === null || it.day === undefined ? 'x' : String(it.day));
}

function addItems(items, opts) {
  const now = Date.now();
  let added = 0;
  let skipped = 0;
  items.forEach((raw, i) => {
    const it = normalizeItem(raw);
    if (!it || !it.name || (!(opts && opts.allowZero) && !(it.amount > 0))) { skipped += 1; return; }
    it.partId = resolvePartId(raw);
    if (state.items.some((e) => itemKey(e) === itemKey(it))) { skipped += 1; return; }
    it.id = 'it' + (now + i).toString(36) + Math.random().toString(36).slice(2, 6);
    it.createdAt = now;
    it.updatedAt = now;
    state.items.push(it);
    added += 1;
  });
  return { added, skipped };
}

function bulkRowsHtml(items) {
  return items.map((it) => {
    const part = partOf(it);
    const day = it.day === null || it.day === undefined
      ? '출금일 미정'
      : (it.day === DAY_LAST ? '매월 말일' : '매월 ' + it.day + '일');
    return '<li class="bulk-row">'
      + '<span class="bulk-main"><b>' + esc(it.name) + '</b><small>' + esc(part.name) + ' · ' + esc(day) + '</small></span>'
      + '<span class="bulk-amt">' + won(it.amount) + '</span>'
      + '</li>';
  }).join('');
}

function openBulk(items, rawCount) {
  pendingBulk = items.slice();
  const total = items.reduce((s, it) => s + it.amount, 0);
  els.bulkSummary.textContent = items.length + '건 · 월 ' + won(total);
  els.bulkList.innerHTML = bulkRowsHtml(items.slice(0, 30));
  const rest = items.length - 30;
  els.bulkMore.textContent = rest > 0 ? '외 ' + rest + '건 더 있어요' : '';
  els.bulkMore.hidden = !(rest > 0);
  const lines = ['지금 적어 둔 ' + state.items.length + '건은 그대로 두고 새 항목만 더해요.'];
  if (rawCount && rawCount > items.length) lines.push('읽지 못한 ' + (rawCount - items.length) + '건은 빼고 담아요.');
  els.bulkNote.textContent = lines.join(' ');
  closeOverlay(els.moreWrap);
  openOverlay(els.bulkWrap);
}

function applyBulk() {
  const items = pendingBulk.slice();
  pendingBulk = [];
  if (!items.length) { closeOverlay(els.bulkWrap); toast('담을 항목이 없어요'); return; }
  const res = addItems(items);
  if (res.added) save();
  closeOverlay(els.bulkWrap);
  renderAll();
  clearAddHash();
  if (res.added && res.skipped) toast(res.added + '건을 더했어요 · ' + res.skipped + '건은 이미 있어서 건너뛰었어요');
  else if (res.added) toast(res.added + '건을 더했어요');
  else toast('이미 있는 항목이라 새로 더하지 않았어요');
  return res;
}

function clearAddHash() {
  if (!/^#add=/.test(String(location.hash || ''))) return;
  try {
    history.replaceState(null, '', location.pathname + location.search);
  } catch (err) {
    location.hash = '';
  }
}

function consumeAddHash() {
  const hash = String(location.hash || '');
  if (hash.indexOf('#add=') !== 0) return;
  const parsed = readAddCode(hash.slice(1));
  clearAddHash();
  if (!parsed) { toast('추가 코드를 읽지 못했어요'); return; }
  openBulk(parsed.items, parsed.rawCount);
}

function load() {
  state = {
    parts: DEFAULT_PARTS.map((p) => ({ ...p })),
    items: [],
    ui: { tab: 'all', sort: 'day', collapsed: false, expandedGroups: {} }
  };
  let data = null;
  try {
    const raw = localStorage.getItem(KEY);
    if (raw) data = JSON.parse(raw);
  } catch (err) {
    console.warn('저장된 내용을 읽지 못했어요', err);
  }
  if (!data || typeof data !== 'object') return;

  if (Array.isArray(data.parts)) {
    const parts = data.parts.map(normalizePart).filter(Boolean);
    if (parts.length) {
      // id 중복 제거, 이름 중복 제거
      const seen = new Set();
      state.parts = parts.filter((p) => {
        if (seen.has(p.id)) return false;
        seen.add(p.id);
        return true;
      });
    }
  }
  if (Array.isArray(data.items)) {
    state.items = data.items.map(normalizeItem).filter(Boolean).map((it) => {
      if (!partById(it.partId)) it.partId = (state.parts.find((p) => p.id === 'etc') || state.parts[0]).id;
      return it;
    });
  }
  if (data.ui && typeof data.ui === 'object') {
    state.ui.tab = typeof data.ui.tab === 'string' ? data.ui.tab : 'all';
    state.ui.sort = ['day', 'amount', 'maturity', 'name'].indexOf(data.ui.sort) >= 0 ? data.ui.sort : 'day';
    state.ui.collapsed = !!data.ui.collapsed;
    state.ui.expandedGroups = readExpandedGroups(data.ui.expandedGroups);
  }
  if (state.ui.tab !== 'all' && !partById(state.ui.tab)) state.ui.tab = 'all';
}

function save() {
  try {
    localStorage.setItem(KEY, JSON.stringify({
      version: VERSION,
      parts: state.parts,
      items: state.items,
      ui: state.ui,
      savedAt: new Date().toISOString()
    }));
  } catch (err) {
    toast('저장 공간이 부족해 저장하지 못했어요');
    console.warn(err);
  }
}

/* ── 집계 ───────────────────────── */
function statsOf(items, ref) {
  const base = ref || startOfToday();
  let total = 0;
  let paid = 0;
  let left = 0;
  let undated = 0;
  items.forEach((it) => {
    total += it.amount;
    const st = payStatus(it, base);
    if (st === 'past') {
      paid += it.amount;
    } else {
      left += it.amount;
      if (st === 'none') undated += it.amount;
    }
  });
  return { total, paid, left, undated, count: items.length };
}

function tabItems() {
  if (state.ui.tab === 'all') return state.items;
  return state.items.filter((it) => it.partId === state.ui.tab);
}

function sortItems(items) {
  const ref = startOfToday();
  const arr = items.slice();
  const dayKey = (it) => {
    const d = payDayOf(it, ref);
    return d === null ? 999 : d;
  };
  switch (state.ui.sort) {
    case 'amount':
      arr.sort((a, b) => b.amount - a.amount || a.name.localeCompare(b.name, 'ko'));
      break;
    case 'maturity':
      arr.sort((a, b) => {
        const am = parseYmd(a.maturity);
        const bm = parseYmd(b.maturity);
        if (am && bm) return am - bm || b.amount - a.amount;
        if (am) return -1;
        if (bm) return 1;
        return b.amount - a.amount;
      });
      break;
    case 'name':
      arr.sort((a, b) => a.name.localeCompare(b.name, 'ko'));
      break;
    case 'day':
    default:
      arr.sort((a, b) => dayKey(a) - dayKey(b) || b.amount - a.amount || a.name.localeCompare(b.name, 'ko'));
  }
  return arr;
}

/* ── 묶음 행 만들기 · 정렬 ───────────────────────── */
function groupRow(row, ref) {
  const base = ref || startOfToday();
  const items = sortItems(row.items);
  const total = items.reduce((s, it) => s + it.amount, 0);
  const partIds = [];
  items.forEach((it) => { const id = partOf(it).id; if (partIds.indexOf(id) < 0) partIds.push(id); });

  const dayKeys = items.map((it) => (it.day === null || it.day === undefined ? 'x' : String(it.day)));
  const sameDay = dayKeys.every((k) => k === dayKeys[0]);
  let dayLabel = '';
  if (sameDay) {
    if (dayKeys[0] === 'x') dayLabel = '날짜 미정';
    else dayLabel = dayKeys[0] === String(DAY_LAST) ? '말일' : dayKeys[0] + '일';
  } else {
    dayLabel = '여러 날';
  }

  const dayNumbers = items.map((it) => payDayOf(it, base)).filter((d) => d !== null);
  const mats = items.map((it) => parseYmd(it.maturity)).filter(Boolean).sort((a, b) => a - b);

  return {
    type: 'group',
    key: row.name,
    name: row.name,
    items,
    total,
    partIds,
    dayLabel,
    daySort: dayNumbers.length ? Math.min.apply(null, dayNumbers) : 999,
    maturity: mats.length ? mats[0] : null
  };
}

function buildRows(items, ref) {
  const rows = [];
  const byName = new Map();
  items.forEach((it) => {
    const name = groupNameOf(it);
    if (!name) { rows.push({ type: 'item', item: it }); return; }
    let row = byName.get(name);
    if (!row) {
      row = { type: 'group', name, items: [] };
      byName.set(name, row);
      rows.push(row);
    }
    row.items.push(it);
  });
  return rows.map((row) => {
    if (row.type !== 'group') return row;
    if (row.items.length < 2) return { type: 'item', item: row.items[0] };
    return groupRow(row, ref);
  });
}

function sortRows(rows) {
  const ref = startOfToday();
  const arr = rows.slice();
  const dayOf = (r) => (r.type === 'group'
    ? r.daySort
    : (payDayOf(r.item, ref) === null ? 999 : payDayOf(r.item, ref)));
  const amountOf = (r) => (r.type === 'group' ? r.total : r.item.amount);
  const nameOf = (r) => (r.type === 'group' ? r.name : r.item.name);
  const matOf = (r) => (r.type === 'group' ? r.maturity : parseYmd(r.item.maturity));
  switch (state.ui.sort) {
    case 'amount':
      arr.sort((a, b) => amountOf(b) - amountOf(a) || nameOf(a).localeCompare(nameOf(b), 'ko'));
      break;
    case 'maturity':
      arr.sort((a, b) => {
        const am = matOf(a);
        const bm = matOf(b);
        if (am && bm) return am - bm || amountOf(b) - amountOf(a);
        if (am) return -1;
        if (bm) return 1;
        return amountOf(b) - amountOf(a);
      });
      break;
    case 'name':
      arr.sort((a, b) => nameOf(a).localeCompare(nameOf(b), 'ko'));
      break;
    case 'day':
    default:
      arr.sort((a, b) => dayOf(a) - dayOf(b) || amountOf(b) - amountOf(a)
        || nameOf(a).localeCompare(nameOf(b), 'ko'));
  }
  return arr;
}

/* ── 렌더: 요약 ───────────────────────── */
function renderSummary() {
  const ref = startOfToday();
  const all = statsOf(state.items, ref);
  const scope = state.ui.tab === 'all' ? all : statsOf(state.items.filter((it) => it.partId === state.ui.tab), ref);
  const part = state.ui.tab === 'all' ? null : partById(state.ui.tab);
  const share = all.total > 0 ? (scope.total / all.total) * 100 : 0;

  els.summaryCard.classList.toggle('is-collapsed', state.ui.collapsed);
  els.summaryCard.classList.toggle('is-empty', state.items.length === 0);
  els.summaryToggle.setAttribute('aria-expanded', state.ui.collapsed ? 'false' : 'true');

  els.sumLabel.textContent = part ? part.name : '이번 달 고정비';
  els.sumCaption.textContent = part
    ? scope.count + '건 · 전체의 ' + pct(share)
    : '전체 · ' + scope.count + '건';
  els.sumBrief.textContent = won(scope.total);

  els.sumTotal.textContent = group(scope.total);
  els.sumYear.textContent = won(scope.total * 12);
  els.sumShare.textContent = all.total > 0 ? pct(share) : '—';

  els.splitNote.textContent = '오늘 ' + (ref.getMonth() + 1) + '월 ' + ref.getDate() + '일 기준';
  els.sumPaid.textContent = won(scope.paid);
  els.sumLeft.textContent = won(scope.left);
  const paidPct = scope.total > 0 ? (scope.paid / scope.total) * 100 : 0;
  els.splitPaid.style.width = paidPct + '%';
  els.splitLeft.style.width = (scope.total > 0 ? 100 - paidPct : 0) + '%';
  els.splitPaid.parentElement.setAttribute('aria-label',
    '이미 나간 돈 ' + won(scope.paid) + ', 남은 돈 ' + won(scope.left));

  // 파트별 비중 (항상 전체 기준)
  const totals = state.parts.map((p) => ({
    part: p,
    total: state.items.filter((it) => it.partId === p.id).reduce((s, it) => s + it.amount, 0)
  })).filter((r) => r.total > 0).sort((a, b) => b.total - a.total);

  els.ratioBar.innerHTML = totals.map((r) => (
    '<i style="background:' + r.part.color + ';width:' + (all.total > 0 ? (r.total / all.total) * 100 : 0) + '%"></i>'
  )).join('');

  if (!totals.length) {
    els.ratioList.innerHTML = '<li class="ratio-empty">아직 담긴 고정비가 없어요</li>';
  } else {
    els.ratioList.innerHTML = totals.map((r) => {
      const on = state.ui.tab === r.part.id ? ' on' : '';
      return '<li class="ratio-item' + on + '" data-ratio="' + r.part.id + '">'
        + '<i class="dot" style="background:' + r.part.color + '"></i>'
        + '<span class="nm">' + esc(r.part.name) + '</span>'
        + '<span class="pc">' + pct((r.total / all.total) * 100) + '</span>'
        + '<span class="am">' + won(r.total) + '</span>'
        + '</li>';
    }).join('');
  }
}

/* ── 렌더: 탭 ───────────────────────── */
function renderTabs() {
  const ref = startOfToday();
  const total = statsOf(state.items, ref).total;
  const tabs = [{ id: 'all', name: '전체', total }].concat(state.parts.map((p) => ({
    id: p.id,
    name: p.name,
    total: state.items.filter((it) => it.partId === p.id).reduce((s, it) => s + it.amount, 0)
  })));

  els.partTabs.innerHTML = tabs.map((t) => (
    '<button type="button" class="ptab" role="tab" data-part="' + t.id + '"'
    + ' aria-selected="' + (state.ui.tab === t.id ? 'true' : 'false') + '">'
    + '<span class="ptab-name">' + esc(t.name) + '</span>'
    + '<span class="ptab-amt">' + compact(t.total) + '</span>'
    + '</button>'
  )).join('');
}

/* ── 렌더: 목록 ───────────────────────── */
function dayBadgeHtml(item, ref) {
  const day = payDayOf(item, ref);
  const st = payStatus(item, ref);
  if (day === null) {
    return '<span class="day-badge none"><b>–</b><small>미정</small></span>';
  }
  const top = item.day === DAY_LAST ? '말' : String(day);
  const cls = st === 'past' ? 'past' : st === 'today' ? 'today' : '';
  return '<span class="day-badge ' + cls + '"><b>' + top + '</b><small>일</small></span>';
}

function itemCardHtml(item) {
  const ref = startOfToday();
  const part = partOf(item);
  const st = payStatus(item, ref);
  const badge = maturityBadge(item, ref);
  const meta = esc(part.name) + (item.pay ? ' · ' + esc(item.pay) : '');

  return '<li class="item" data-id="' + esc(item.id) + '">'
    + '<button type="button" class="item-head" data-open="' + esc(item.id) + '" aria-label="' + esc(item.name) + ' 상세 보기">'
    + dayBadgeHtml(item, ref)
    + '<span class="item-body">'
    + '<span class="item-name">' + esc(item.name) + '</span>'
    + '<span class="item-meta"><i style="background:' + part.color + '"></i>' + meta + '</span>'
    + '</span>'
    + '<span class="item-amt">' + won(item.amount) + '</span>'
    + '</button>'
    + '<div class="item-foot">'
    + (badge ? '<span class="badge maturity ' + badge.cls + '">' + badge.text + '</span>' : '')
    + '<span class="badge status-' + st + '">' + STATUS_TEXT[st] + '</span>'
    + '<span class="foot-spacer"></span>'
    + '<button type="button" class="mini item-edit" data-edit="' + esc(item.id) + '" aria-label="' + esc(item.name) + ' 수정">수정</button>'
    + '<button type="button" class="mini danger item-del" data-del="' + esc(item.id) + '" aria-label="' + esc(item.name) + ' 삭제">삭제</button>'
    + '</div>'
    + '</li>';
}

function groupCardHtml(row, idx) {
  const open = isGroupExpanded(row.key);
  const bodyId = 'gbody' + idx;
  let partDot = '#8B95A1';
  let partName = '여러 파트';
  if (row.partIds.length === 1) {
    const part = partById(row.partIds[0]);
    if (part) { partDot = part.color; partName = part.name; }
  }
  return '<li class="item-group' + (open ? ' is-open' : '') + '" data-group="' + esc(row.key) + '">'
    + '<button type="button" class="group-head" data-gtoggle="' + esc(row.key) + '"'
    + ' aria-expanded="' + (open ? 'true' : 'false') + '" aria-controls="' + bodyId + '"'
    + ' aria-label="' + esc(row.name) + ' 묶음 ' + row.items.length + '건 ' + (open ? '접기' : '펼치기') + '">'
    + '<span class="group-top">'
    + '<span class="group-name">' + esc(row.name) + '</span>'
    + '<span class="group-count">' + row.items.length + '건</span>'
    + '<span class="group-toggle">' + (open ? '접기 ▴' : '펼치기 ▾') + '</span>'
    + '</span>'
    + '<span class="group-meta"><i style="background:' + partDot + '"></i>' + esc(partName)
    + ' · ' + esc(row.dayLabel) + '</span>'
    + '<span class="group-sum">' + won(row.total) + '</span>'
    + '</button>'
    + '<ul class="group-body" id="' + bodyId + '"' + (open ? '' : ' hidden')
    + ' aria-label="' + esc(row.name) + ' 묶음 항목">'
    + row.items.map(itemCardHtml).join('')
    + '</ul>'
    + '</li>';
}

function toggleGroupRow(btn) {
  const wrap = btn.closest('.item-group');
  if (!wrap) return;
  const key = btn.getAttribute('data-gtoggle') || '';
  const body = $('.group-body', wrap);
  const open = !wrap.classList.contains('is-open');
  wrap.classList.toggle('is-open', open);
  if (body) {
    body.hidden = !open;
    body.classList.remove('is-fresh');
    if (open) {
      void body.offsetWidth;
      body.classList.add('is-fresh');
    }
  }
  btn.setAttribute('aria-expanded', open ? 'true' : 'false');
  const label = $('.group-toggle', btn);
  if (label) label.textContent = open ? '접기 ▴' : '펼치기 ▾';
  setGroupExpanded(key, open);
  save();
}

function renderList() {
  const scoped = tabItems();
  const rows = sortRows(buildRows(scoped));
  const part = state.ui.tab === 'all' ? null : partById(state.ui.tab);

  els.itemList.innerHTML = rows.map((row, i) => (
    row.type === 'group' ? groupCardHtml(row, i) : itemCardHtml(row.item)
  )).join('');
  els.listCount.textContent = (part ? part.name : '전체') + ' ' + scoped.length + '건';
  els.emptyState.hidden = scoped.length > 0;
  els.itemList.hidden = scoped.length === 0;

  if (scoped.length === 0) {
    const emptyAndNoItems = state.items.length === 0;
    els.emptyTitle.textContent = emptyAndNoItems ? '아직 적은 고정비가 없어요' : '이 파트에는 아직 고정비가 없어요';
    els.emptyDesc.innerHTML = emptyAndNoItems
      ? '이자·보험·통신비·렌탈처럼<br>매달 숨만 쉬어도 나가는 돈을 담아 보세요.'
      : '다른 파트를 눌러 보거나<br>아래 버튼으로 이 파트에 고정비를 적어 보세요.';
  }

  els.addBtn.hidden = scoped.length === 0;

  els.sortSelect.value = state.ui.sort;
}

function renderAll() {
  renderSummary();
  renderTabs();
  renderList();
}

/* ── 시트 열고 닫기 ───────────────────────── */
const OVERLAYS = () => Array.from(document.querySelectorAll('.overlay'));

function syncBodyLock() {
  const open = OVERLAYS().some((o) => !o.hidden);
  if (open) {
    if (!document.body.classList.contains('modal-open')) {
      lockedY = window.pageYOffset || document.documentElement.scrollTop || 0;
      document.body.style.top = '-' + lockedY + 'px';
      document.body.classList.add('modal-open');
    }
  } else if (document.body.classList.contains('modal-open')) {
    document.body.classList.remove('modal-open');
    document.body.style.top = '';
    const back = lockedY || 0;
    lockedY = null;
    window.scrollTo(0, back);
  }
}

function openOverlay(wrap, opts) {
  if (!opts || !opts.stack) {
    OVERLAYS().forEach((o) => {
      if (o !== wrap) o.hidden = true;
    });
  }
  wrap.hidden = false;
  syncBodyLock();
  const body = $('.sheet-body', wrap);
  if (body) body.scrollTop = 0;
}

function closeOverlay(wrap) {
  wrap.hidden = true;
  syncBodyLock();
}

function showConfirm(title, desc, okLabel, action) {
  els.confirmTitle.textContent = title;
  els.confirmDesc.textContent = desc;
  els.confirmOk.textContent = okLabel || '확인';
  confirmAction = action;
  openOverlay(els.confirmWrap, { stack: true });
}

function toast(msg) {
  els.toast.textContent = msg;
  els.toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { els.toast.hidden = true; }, 2200);
}

/* ── 추가·수정 폼 ───────────────────────── */
function resetForm() {
  editingId = null;
  dayMode = 'unset';
  els.fName.value = '';
  els.fAmount.value = '';
  els.fDay.value = '';
  els.fPay.value = '';
  els.fMaturity.value = '';
  els.fMemo.value = '';
  els.fGroup.value = '';
  els.fNewPart.value = '';
  els.partInline.hidden = true;
  els.addTitle.textContent = '항목 추가';
  els.maturityCalc.textContent = '';
  updateDayButtons();
}

function fillForm(item) {
  editingId = item.id;
  els.addTitle.textContent = '항목 수정';
  els.fName.value = item.name;
  els.fAmount.value = item.amount ? group(item.amount) : '';
  els.fPay.value = item.pay;
  els.fMaturity.value = item.maturity || '';
  els.fMemo.value = item.memo;
  els.fGroup.value = groupClean(item.group);
  if (item.day === DAY_LAST) {
    dayMode = 'last';
    els.fDay.value = '';
  } else if (item.day === null) {
    dayMode = 'none';
    els.fDay.value = '';
  } else {
    dayMode = 'num';
    els.fDay.value = String(item.day);
  }
  updateDayButtons();
  updateMaturityCalc();
}

function updateDayButtons() {
  els.dayLast.setAttribute('aria-pressed', dayMode === 'last' ? 'true' : 'false');
  els.dayClear.setAttribute('aria-pressed', dayMode === 'none' ? 'true' : 'false');
}
function updateMaturityCalc() {
  const date = parseYmd(els.fMaturity.value);
  if (!date) {
    els.maturityCalc.textContent = '';
    els.maturityCalc.className = 'calc';
    return;
  }
  const info = maturityInfo({ maturity: els.fMaturity.value }, startOfToday());
  const badge = maturityBadge({ maturity: els.fMaturity.value }, startOfToday());
  const parts = [fullDate(date) + ' 만기'];
  if (info) {
    if (info.days >= 0) parts.push('D-' + info.days);
    else parts.push('D+' + Math.abs(info.days));
    if (badge) parts.push(badge.text);
  }
  els.maturityCalc.textContent = parts.join(' · ');
  els.maturityCalc.className = 'calc' + (info && info.days >= 0 && info.days <= 60 ? ' warn' : '');
}

function renderPartChips(selected) {
  els.partChips.innerHTML = state.parts.map((p) => (
    '<button type="button" class="chip" role="tab" data-partchip="' + esc(p.id) + '"'
    + ' aria-selected="' + (p.id === selected ? 'true' : 'false') + '">'
    + esc(p.name) + '</button>'
  )).join('');
}

function selectedPartChip() {
  const on = $('[data-partchip][aria-selected="true"]', els.partChips);
  return on ? on.getAttribute('data-partchip') : (state.parts[0] && state.parts[0].id);
}

function renderQuickNames() {
  const recent = [];
  state.items.slice().sort((a, b) => b.updatedAt - a.updatedAt).forEach((it) => {
    if (recent.indexOf(it.name) < 0 && recent.length < 4) recent.push(it.name);
  });
  const names = recent.concat(QUICK_NAMES.filter((n) => recent.indexOf(n) < 0)).slice(0, 8);
  els.quickNames.innerHTML = names.map((n) => (
    '<button type="button" class="chip quick-chip" data-quick="' + esc(n) + '">' + esc(n) + '</button>'
  )).join('');
}

function openAdd(id) {
  const item = id ? state.items.find((it) => it.id === id) : null;
  resetForm();
  if (item) fillForm(item);
  else {
    const partId = state.ui.tab !== 'all' ? state.ui.tab : (state.parts[0] && state.parts[0].id);
    renderPartChips(partId);
  }
  if (item) renderPartChips(item.partId);
  renderQuickNames();
  renderMaturityChips();
  openOverlay(els.addWrap);
  setTimeout(() => { try { els.fName.focus({ preventScroll: true }); } catch (e) {} }, 120);
}

function renderMaturityChips() {
  const opts = [
    { m: 6, label: '6개월 뒤' },
    { m: 12, label: '1년 뒤' },
    { m: 24, label: '2년 뒤' },
    { m: 36, label: '3년 뒤' }
  ];
  els.maturityChips.innerHTML = opts.map((o) => (
    '<button type="button" class="chip" data-months="' + o.m + '">' + o.label + '</button>'
  )).join('') + '<button type="button" class="chip" data-months="clear">지우기</button>';
}

function saveForm() {
  const name = els.fName.value.trim();
  if (!name) {
    toast('항목명을 적어 주세요');
    els.fName.focus();
    return;
  }
  const amount = parseInt(els.fAmount.value.replace(/[^\d]/g, ''), 10) || 0;
  if (amount <= 0) {
    toast('월 금액을 적어 주세요');
    els.fAmount.focus();
    return;
  }
  let day = null;
  if (dayMode === 'last') day = DAY_LAST;
  else if (dayMode === 'num') {
    const typed = String(els.fDay.value).trim();
    const n = parseInt(typed, 10);
    if (!typed || !(n >= 1 && n <= 31)) {
      toast('자동이체일은 1~31일 사이로 적어 주세요');
      els.fDay.focus();
      return;
    }
    day = n;
  }
  const partId = selectedPartChip() || (state.parts[0] && state.parts[0].id);
  const pay = els.fPay.value.trim();
  const maturity = parseYmd(els.fMaturity.value) ? els.fMaturity.value : '';
  const memo = els.fMemo.value.trim();
  const group = groupClean(els.fGroup.value);

  const now = Date.now();
  if (editingId) {
    const item = state.items.find((it) => it.id === editingId);
    if (!item) { toast('항목을 찾지 못했어요'); return; }
    Object.assign(item, { name, partId, amount, day, pay, maturity, memo, group, updatedAt: now });
    save();
    toast('수정했어요');
  } else {
    state.items.push({
      id: 'it' + now.toString(36) + Math.random().toString(36).slice(2, 6),
      name, partId, amount, day, pay, maturity, memo, group,
      createdAt: now, updatedAt: now
    });
    save();
    toast('저장했어요');
  }
  closeOverlay(els.addWrap);
  renderAll();
}

/* ── 상세 ───────────────────────── */
function detailBadges(item) {
  const ref = startOfToday();
  const st = payStatus(item, ref);
  const badge = maturityBadge(item, ref);
  let html = '<span class="badge status-' + st + '">' + STATUS_TEXT[st] + '</span>';
  if (badge) html = '<span class="badge maturity ' + badge.cls + '">' + badge.text + '</span>' + html;
  return html;
}

function openDetail(id) {
  const item = state.items.find((it) => it.id === id);
  if (!item) return;
  const ref = startOfToday();
  const part = partOf(item);
  const day = payDayOf(item, ref);
  const st = payStatus(item, ref);
  const info = maturityInfo(item, ref);
  const badge = maturityBadge(item, ref);

  let dayText = '날짜 미정';
  if (day !== null) dayText = (item.day === DAY_LAST ? '매월 말일' : '매월 ' + day + '일') + ' 결제';
  const stText = st === 'past' ? '이번 달은 이미 나갔어요' : st === 'today' ? '오늘이 결제일이에요' : st === 'left' ? '이번 달에 아직 나가지 않았어요' : '결제일을 적으면 나간 돈·남은 돈을 나눠 드려요';

  let maturityText = '—';
  if (info) {
    maturityText = fullDate(info.date)
      + '<sub>' + (badge ? badge.text : '') + (info.days >= 0 ? ' · D-' + info.days : ' · D+' + Math.abs(info.days)) + '</sub>';
  }

  els.detailName.textContent = item.name;
  els.detailBody.innerHTML =
    '<div class="detail-top">'
    + '<p class="detail-part"><i style="background:' + part.color + '"></i>' + esc(part.name) + '</p>'
    + '<p class="detail-amount">' + group(item.amount) + '<small>원</small></p>'
    + '<p class="detail-sub">매달 나가는 고정비</p>'
    + '<div class="detail-badges">' + detailBadges(item) + '</div>'
    + '</div>'
    + '<div class="detail-rows">'
    + (groupNameOf(item)
      ? '<div class="detail-row"><span class="k">묶음</span><span class="v">' + esc(groupNameOf(item))
        + '<sub>' + (groupClean(item.group) ? '직접 묶음' : '메모 앞부분으로 묶임') + '</sub></span></div>'
      : '')
    + '<div class="detail-row"><span class="k">자동이체일</span><span class="v">' + esc(dayText) + '<sub>' + esc(stText) + '</sub></span></div>'
    + '<div class="detail-row"><span class="k">결제 수단</span><span class="v">' + (item.pay ? esc(item.pay) : '—') + '</span></div>'
    + '<div class="detail-row"><span class="k">만기일</span><span class="v">' + maturityText + '</span></div>'
    + '<div class="detail-row"><span class="k">1년 환산</span><span class="v">' + won(item.amount * 12) + '</span></div>'
    + '</div>'
    + (item.memo ? '<div class="detail-memo"><p>메모</p><p>' + esc(item.memo) + '</p></div>' : '')
    + '<p class="detail-stamp">' + fullDate(new Date(item.updatedAt)) + '에 마지막으로 고쳤어요</p>';

  els.detailBody.dataset.id = item.id;
  openOverlay(els.detailWrap);
}

/* ── 삭제 ───────────────────────── */
function askDelete(id) {
  const item = state.items.find((it) => it.id === id);
  if (!item) return;
  showConfirm('고정비를 지울까요?', '‘' + item.name + '’ ' + won(item.amount) + '짜리 항목을 지워요. 되돌릴 수 없어요.', '삭제', () => {
    state.items = state.items.filter((it) => it.id !== id);
    save();
    renderAll();
    toast('지웠어요');
  });
}

/* ── 백업·복원 ───────────────────────── */
function backup() {
  const payload = {
    app: 'fixed-cost',
    version: VERSION,
    exportedAt: new Date().toISOString(),
    parts: state.parts,
    items: state.items
  };
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = '고정비용_가계부_' + ymd(startOfToday()).replace(/-/g, '') + '.json';
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 3000);
  toast('백업 파일을 내려받았어요');
}

function applyRestore(text) {
  let data;
  try {
    data = JSON.parse(text);
  } catch (err) {
    toast('백업 파일을 읽지 못했어요');
    return;
  }
  const rawItems = Array.isArray(data) ? data : (data && Array.isArray(data.items) ? data.items : null);
  if (!rawItems) {
    toast('고정비 가계부 백업 파일이 아니에요');
    return;
  }
  const rawParts = data && Array.isArray(data.parts) ? data.parts.map(normalizePart).filter(Boolean) : [];
  const items = incomingItems(rawItems, { allowZero: true });
  if (!items.length && !rawParts.length) {
    toast('복원할 내용이 없어요');
    return;
  }
  pendingRestore = { items, parts: rawParts, rawCount: rawItems.length };
  const head = '지금 적어 둔 ' + state.items.length + '건 · 백업에 ' + items.length + '건';
  els.restoreDesc.textContent = head + '. 합치면 기존 내역은 그대로 두고 새 항목만 더해요.';
  els.restoreMerge.disabled = !items.length;
  openOverlay(els.restoreWrap);
}

function mergeRestore() {
  const data = pendingRestore || { items: [], parts: [] };
  pendingRestore = null;
  mergeParts(data.parts);
  const res = addItems(data.items, { allowZero: true });
  if (res.added || data.parts.length) save();
  if (state.ui.tab !== 'all' && !partById(state.ui.tab)) state.ui.tab = 'all';
  renderAll();
  closeOverlay(els.restoreWrap);
  renderParts();
  if (res.added && res.skipped) toast(res.added + '건을 합쳤어요 · ' + res.skipped + '건은 이미 있어요');
  else if (res.added) toast(res.added + '건을 합쳤어요');
  else toast('이미 있는 항목이라 새로 합칠 게 없어요');
}

function overwriteRestore() {
  const data = pendingRestore || { items: [], parts: [] };
  pendingRestore = null;
  if (data.parts.length) {
    const seen = new Set();
    state.parts = data.parts.filter((p) => (seen.has(p.id) ? false : (seen.add(p.id), true)));
  }
  state.items = data.items.map((it) => {
    it.partId = resolvePartId(it);
    return it;
  });
  if (state.ui.tab !== 'all' && !partById(state.ui.tab)) state.ui.tab = 'all';
  save();
  renderAll();
  closeOverlay(els.restoreWrap);
  renderParts();
  toast(state.items.length + '건으로 덮어썼어요');
}

function mergeParts(parts) {
  if (!Array.isArray(parts)) return;
  parts.forEach((p) => {
    if (!p || !p.id || !p.name) return;
    if (state.parts.some((x) => x.id === p.id)) return;
    if (state.parts.some((x) => x.name === p.name)) return;
    if (state.parts.length >= MAX_PARTS) return;
    state.parts.push({ id: p.id, name: p.name, color: p.color });
  });
}

/* ── 파트 관리 ───────────────────────── */
function renderParts() {
  els.partRows.innerHTML = state.parts.map((p) => {
    const count = state.items.filter((it) => it.partId === p.id).length;
    const disabled = count > 0 || state.parts.length <= 1;
    return '<li class="part-row" data-part="' + esc(p.id) + '">'
      + '<i class="dot" style="background:' + p.color + '"></i>'
      + '<input class="part-name" data-part-input="' + esc(p.id) + '" value="' + esc(p.name) + '"'
      + ' maxlength="12" aria-label="' + esc(p.name) + ' 이름 바꾸기">'
      + '<span class="cnt">' + count + '건</span>'
      + '<button type="button" class="del" data-part-del="' + esc(p.id) + '"'
      + (disabled ? ' disabled' : '') + ' aria-label="' + esc(p.name) + ' 파트 삭제">삭제</button>'
      + '</li>';
  }).join('');
}

function addPart(name) {
  const clean = String(name || '').trim().slice(0, 12);
  if (!clean) { toast('파트 이름을 적어 주세요'); return null; }
  if (state.parts.some((p) => p.name === clean)) { toast('같은 이름의 파트가 있어요'); return null; }
  if (state.parts.length >= MAX_PARTS) { toast('파트는 ' + MAX_PARTS + '개까지 만들 수 있어요'); return null; }
  const used = state.parts.map((p) => p.color);
  const color = CUSTOM_COLORS.find((c) => used.indexOf(c) < 0) || CUSTOM_COLORS[state.parts.length % CUSTOM_COLORS.length];
  const part = { id: 'p' + Date.now().toString(36) + Math.random().toString(36).slice(2, 4), name: clean, color };
  state.parts.push(part);
  save();
  renderAll();
  return part;
}

/* ── 이벤트 ───────────────────────── */
function bind() {
  els.summaryToggle.addEventListener('click', () => {
    state.ui.collapsed = !state.ui.collapsed;
    save();
    renderSummary();
  });

  els.partTabs.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-part]');
    if (!btn) return;
    const id = btn.getAttribute('data-part');
    if (id === state.ui.tab) return;
    state.ui.tab = id;
    save();
    renderAll();
    $('.main').scrollIntoView({ block: 'nearest' });
  });

  els.sortSelect.addEventListener('change', () => {
    state.ui.sort = els.sortSelect.value;
    save();
    renderList();
  });

  els.itemList.addEventListener('click', (e) => {
    const gt = e.target.closest('[data-gtoggle]');
    if (gt) { toggleGroupRow(gt); return; }
    const edit = e.target.closest('[data-edit]');
    if (edit) { openAdd(edit.getAttribute('data-edit')); return; }
    const del = e.target.closest('[data-del]');
    if (del) { askDelete(del.getAttribute('data-del')); return; }
    const open = e.target.closest('[data-open]');
    if (open) { openDetail(open.getAttribute('data-open')); }
  });

  els.addBtn.addEventListener('click', () => openAdd(null));
  els.emptyAdd.addEventListener('click', () => openAdd(null));
  els.addClose.addEventListener('click', () => closeOverlay(els.addWrap));
  els.addSave.addEventListener('click', saveForm);

  // 금액 자릿수 콤마
  els.fAmount.addEventListener('input', () => {
    const digits = els.fAmount.value.replace(/[^\d]/g, '').slice(0, 12);
    els.fAmount.value = digits ? group(parseInt(digits, 10)) : '';
  });

  els.fName.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); els.fAmount.focus(); }
  });

  els.quickNames.addEventListener('click', (e) => {
    const chip = e.target.closest('[data-quick]');
    if (!chip) return;
    els.fName.value = chip.getAttribute('data-quick');
    els.fName.focus();
  });

  els.partChips.addEventListener('click', (e) => {
    const chip = e.target.closest('[data-partchip]');
    if (!chip) return;
    Array.from(els.partChips.querySelectorAll('[data-partchip]')).forEach((b) => {
      b.setAttribute('aria-selected', b === chip ? 'true' : 'false');
    });
  });

  els.partAddBtn.addEventListener('click', () => {
    els.partInline.hidden = !els.partInline.hidden;
    if (!els.partInline.hidden) els.fNewPart.focus();
  });

  const addPartFromForm = () => {
    const part = addPart(els.fNewPart.value);
    if (!part) return;
    els.fNewPart.value = '';
    els.partInline.hidden = true;
    renderPartChips(part.id);
    renderParts();
    toast('‘' + part.name + '’ 파트를 만들었어요');
  };
  els.fNewPartAdd.addEventListener('click', addPartFromForm);
  els.fNewPart.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); addPartFromForm(); }
  });

  els.fDay.addEventListener('input', () => {
    const v = String(els.fDay.value).replace(/[^\d]/g, '').slice(0, 2);
    if (v !== els.fDay.value) els.fDay.value = v;
    dayMode = v ? 'num' : 'none';
    if (v && Number(v) > 31) els.fDay.value = '31';
    updateDayButtons();
  });
  els.dayLast.addEventListener('click', () => {
    dayMode = 'last';
    els.fDay.value = '';
    updateDayButtons();
    toast('매월 말일에 결제하는 걸로 할게요');
  });
  els.dayClear.addEventListener('click', () => {
    dayMode = 'none';
    els.fDay.value = '';
    updateDayButtons();
  });

  els.fMaturity.addEventListener('change', updateMaturityCalc);
  els.fMaturity.addEventListener('input', updateMaturityCalc);
  els.maturityChips.addEventListener('click', (e) => {
    const chip = e.target.closest('[data-months]');
    if (!chip) return;
    const v = chip.getAttribute('data-months');
    if (v === 'clear') els.fMaturity.value = '';
    else els.fMaturity.value = ymd(addMonths(startOfToday(), Number(v)));
    updateMaturityCalc();
  });

  els.detailClose.addEventListener('click', () => closeOverlay(els.detailWrap));
  els.detailEdit.addEventListener('click', () => {
    const id = els.detailBody.dataset.id;
    closeOverlay(els.detailWrap);
    openAdd(id);
  });
  els.detailDelete.addEventListener('click', () => {
    const id = els.detailBody.dataset.id;
    closeOverlay(els.detailWrap);
    askDelete(id);
  });

  els.moreBtn.addEventListener('click', () => {
    renderParts();
    els.moreInfo.innerHTML = '<p><span>적어 둔 고정비</span><strong>' + state.items.length + '건</strong></p>'
      + '<p><span>월 고정비 합계</span><strong>' + won(statsOf(state.items).total) + '</strong></p>'
      + '<p><span>파트</span><strong>' + state.parts.length + '개</strong></p>';
    openOverlay(els.moreWrap);
  });
  els.moreClose.addEventListener('click', () => closeOverlay(els.moreWrap));
  els.backupBtn.addEventListener('click', backup);
  els.restoreBtn.addEventListener('click', () => els.restoreInput.click());
  els.restoreInput.addEventListener('change', () => {
    const file = els.restoreInput.files && els.restoreInput.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => { applyRestore(String(reader.result || '')); };
    reader.onerror = () => toast('파일을 읽지 못했어요');
    reader.readAsText(file);
    els.restoreInput.value = '';
  });

  // 추가 코드 붙여넣기 (iOS 홈 화면 앱도 링크 대신 코드로 담을 수 있게)
  const loadCode = () => {
    const text = els.codeInput.value;
    if (!String(text || '').trim()) { toast('추가 코드를 붙여넣어 주세요'); els.codeInput.focus(); return; }
    const parsed = readAddCode(text);
    if (!parsed) { toast('추가 코드를 읽지 못했어요'); return; }
    els.codeInput.value = '';
    openBulk(parsed.items, parsed.rawCount);
  };
  els.codeLoad.addEventListener('click', loadCode);
  els.codeInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); loadCode(); }
  });

  els.bulkAdd.addEventListener('click', applyBulk);
  els.bulkCancel.addEventListener('click', () => {
    pendingBulk = [];
    closeOverlay(els.bulkWrap);
  });
  els.restoreCancel.addEventListener('click', () => {
    pendingRestore = null;
    closeOverlay(els.restoreWrap);
  });
  els.restoreMerge.addEventListener('click', mergeRestore);
  els.restoreOverwrite.addEventListener('click', overwriteRestore);

  els.partManageBtn.addEventListener('click', () => {
    renderParts();
    openOverlay(els.partWrap);
    els.newPartName.value = '';
  });
  els.partClose.addEventListener('click', () => { closeOverlay(els.partWrap); renderAll(); });

  els.partRows.addEventListener('change', (e) => {
    const input = e.target.closest('[data-part-input]');
    if (!input) return;
    const id = input.getAttribute('data-part-input');
    const part = partById(id);
    if (!part) return;
    const next = input.value.trim().slice(0, 12);
    if (!next) { input.value = part.name; toast('파트 이름을 비울 수 없어요'); return; }
    if (state.parts.some((p) => p.id !== id && p.name === next)) {
      input.value = part.name;
      toast('같은 이름의 파트가 있어요');
      return;
    }
    if (next === part.name) return;
    part.name = next;
    save();
    renderAll();
    renderParts();
    toast('이름을 바꿨어요');
  });
  els.partRows.addEventListener('input', (e) => {
    const input = e.target.closest('[data-part-input]');
    if (input) input.dataset.dirty = '1';
  });
  els.partRows.addEventListener('keydown', (e) => {
    const input = e.target.closest('[data-part-input]');
    if (input && e.key === 'Enter') { e.preventDefault(); input.blur(); }
  });
  els.partRows.addEventListener('click', (e) => {
    const del = e.target.closest('[data-part-del]');
    if (!del) return;
    const id = del.getAttribute('data-part-del');
    const part = partById(id);
    if (!part) return;
    const count = state.items.filter((it) => it.partId === id).length;
    if (count > 0) { toast('항목이 있는 파트는 지울 수 없어요'); return; }
    showConfirm('파트를 지울까요?', '‘' + part.name + '’ 파트를 지워요.', '삭제', () => {
      state.parts = state.parts.filter((p) => p.id !== id);
      if (state.ui.tab === id) state.ui.tab = 'all';
      save();
      renderAll();
      renderParts();
      toast('파트를 지웠어요');
    });
  });

  const addPartFromSheet = () => {
    const part = addPart(els.newPartName.value);
    if (!part) return;
    els.newPartName.value = '';
    renderParts();
    toast('‘' + part.name + '’ 파트를 만들었어요');
  };
  els.newPartAdd.addEventListener('click', addPartFromSheet);
  els.newPartName.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); addPartFromSheet(); }
  });

  els.clearAllBtn.addEventListener('click', () => {
    if (!state.items.length) { toast('지울 항목이 없어요'); return; }
    showConfirm('전부 지울까요?', '적어 둔 고정비 ' + state.items.length + '건을 모두 지워요. 되돌릴 수 없어요.', '전체 비우기', () => {
      state.items = [];
      save();
      renderAll();
      closeOverlay(els.moreWrap);
      toast('모두 지웠어요');
    });
  });

  els.confirmCancel.addEventListener('click', () => {
    confirmAction = null;
    closeOverlay(els.confirmWrap);
  });
  els.confirmOk.addEventListener('click', () => {
    const action = confirmAction;
    confirmAction = null;
    closeOverlay(els.confirmWrap);
    if (typeof action === 'function') action();
  });

  // 바깥을 누르면 닫기
  OVERLAYS().forEach((wrap) => {
    wrap.addEventListener('click', (e) => {
      if (e.target !== wrap) return;
      if (wrap === els.confirmWrap) confirmAction = null;
      closeOverlay(wrap);
      if (wrap === els.partWrap) renderAll();
    });
  });

  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    const open = OVERLAYS().filter((o) => !o.hidden);
    if (!open.length) return;
    const top = open[open.length - 1];
    if (top === els.confirmWrap) confirmAction = null;
    closeOverlay(top);
    if (top === els.partWrap) renderAll();
  });
}

/* ── 시작 ───────────────────────── */
function init() {
  els.summaryCard = $('#summaryCard');
  els.summaryToggle = $('#summaryToggle');
  els.summaryBody = $('#summaryBody');
  els.sumLabel = $('#sumLabel');
  els.sumCaption = $('#sumCaption');
  els.sumBrief = $('#sumBrief');
  els.sumTotal = $('#sumTotal');
  els.sumYear = $('#sumYear');
  els.sumShare = $('#sumShare');
  els.sumShareLabel = $('#sumShareLabel');
  els.splitNote = $('#splitNote');
  els.splitPaid = $('#splitPaid');
  els.splitLeft = $('#splitLeft');
  els.sumPaid = $('#sumPaid');
  els.sumLeft = $('#sumLeft');
  els.ratioBar = $('#ratioBar');
  els.ratioList = $('#ratioList');
  els.partTabs = $('#partTabs');
  els.sortSelect = $('#sortSelect');
  els.listCount = $('#listCount');
  els.itemList = $('#itemList');
  els.emptyState = $('#emptyState');
  els.emptyTitle = $('#emptyTitle');
  els.emptyDesc = $('#emptyDesc');
  els.emptyAdd = $('#emptyAdd');
  els.addBtn = $('#addBtn');
  els.moreBtn = $('#moreBtn');
  els.toast = $('#toast');

  els.addWrap = $('#addWrap');
  els.addTitle = $('#addTitle');
  els.addClose = $('#addClose');
  els.addSave = $('#addSave');
  els.addBody = $('#addBody');
  els.fName = $('#fName');
  els.fAmount = $('#fAmount');
  els.fDay = $('#fDay');
  els.fPay = $('#fPay');
  els.fMaturity = $('#fMaturity');
  els.fMemo = $('#fMemo');
  els.fGroup = $('#fGroup');
  els.dayLast = $('#dayLast');
  els.dayClear = $('#dayClear');
  els.quickNames = $('#quickNames');
  els.partChips = $('#partChips');
  els.partInline = $('#partInline');
  els.fNewPart = $('#fNewPart');
  els.fNewPartAdd = $('#fNewPartAdd');
  els.partAddBtn = $('#partAddBtn');
  els.maturityChips = $('#maturityChips');
  els.maturityCalc = $('#maturityCalc');

  els.detailWrap = $('#detailWrap');
  els.detailName = $('#detailName');
  els.detailBody = $('#detailBody');
  els.detailClose = $('#detailClose');
  els.detailEdit = $('#detailEdit');
  els.detailDelete = $('#detailDelete');

  els.moreWrap = $('#moreWrap');
  els.moreClose = $('#moreClose');
  els.moreInfo = $('#moreInfo');
  els.backupBtn = $('#backupBtn');
  els.restoreBtn = $('#restoreBtn');
  els.restoreInput = $('#restoreInput');
  els.codeInput = $('#codeInput');
  els.codeLoad = $('#codeLoad');
  els.restoreWrap = $('#restoreWrap');
  els.restoreDesc = $('#restoreDesc');
  els.restoreCancel = $('#restoreCancel');
  els.restoreMerge = $('#restoreMerge');
  els.restoreOverwrite = $('#restoreOverwrite');
  els.bulkWrap = $('#bulkWrap');
  els.bulkSummary = $('#bulkSummary');
  els.bulkNote = $('#bulkNote');
  els.bulkList = $('#bulkList');
  els.bulkMore = $('#bulkMore');
  els.bulkAdd = $('#bulkAdd');
  els.bulkCancel = $('#bulkCancel');
  els.partManageBtn = $('#partManageBtn');
  els.clearAllBtn = $('#clearAllBtn');

  els.partWrap = $('#partWrap');
  els.partClose = $('#partClose');
  els.partRows = $('#partRows');
  els.newPartName = $('#newPartName');
  els.newPartAdd = $('#newPartAdd');

  els.confirmWrap = $('#confirmWrap');
  els.confirmTitle = $('#confirmTitle');
  els.confirmDesc = $('#confirmDesc');
  els.confirmOk = $('#confirmOk');
  els.confirmCancel = $('#confirmCancel');

  load();
  bind();
  renderAll();
  renderParts();

  // 링크(#add=)로 열었으면 확인 창부터 띄운다
  consumeAddHash();
  window.addEventListener('hashchange', () => {
    if (/^#add=/.test(String(location.hash || ''))) consumeAddHash();
  });

  if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => {
      navigator.serviceWorker.register('./sw.js').catch(() => {});
    });
  }

  // 날짜가 바뀐 뒤 다시 열었을 때 '오늘' 기준을 새로 계산한다
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) renderAll();
  });

  document.documentElement.dataset.ready = '1';
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
else init();
