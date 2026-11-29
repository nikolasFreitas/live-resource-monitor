'use strict';
// Checks the dashboard page's layout code against the real vendored GridStack library.
//
// The layout section of the page (from its pure part to the load-time call at the end of the page script) is read
// from the page source and run here unchanged, with the vendored gridstack-all.js. Only the browser's DOM and window
// are stubbed, with what the layout code and GridStack touch; GridStack runs its own code, including save() and
// makeWidget(). Called by tests/test_layout_script.py.
//
// Usage: node layout_script_check.js <index.html> <gridstack-all.js>
// Prints one line per check and exits with 1 when a check fails.

const fs = require('fs');
const vm = require('vm');

const pagePath = process.argv[2];
const libPath = process.argv[3];
if (!pagePath || !libPath) {
  console.log('usage: node layout_script_check.js <index.html> <gridstack-all.js>');
  process.exit(2);
}
const page = fs.readFileSync(pagePath, 'utf8');
const lib = fs.readFileSync(libPath, 'utf8');

// The layout section, and the single-line helpers it uses (element lookup and storage), as the page has them.
function pageSection(from, to) {
  const start = page.indexOf(from);
  const end = start < 0 ? -1 : page.indexOf(to, start + from.length);
  if (start < 0 || end < 0) throw new Error('section not found in the page: ' + from);
  return page.slice(start, end);
}
function pageLine(prefix) {
  const line = page.split('\n').find((text) => text.startsWith(prefix));
  if (!line) throw new Error('helper not found in the page: ' + prefix);
  return line;
}
const layoutCode = pageSection('// BEGIN layout pure', "if (document.readyState === 'loading')");
const helperCode = [
  pageLine('function $(id)'),
  pageLine('function loadLS(key)'),
  pageLine('function saveLS(key, value)'),
].join('\n');

// ------------------------------------------------------------------ DOM stub: what the layout code and GridStack use

function matchesPart(el, part) {
  if (part === '') return false;
  const m = /^([A-Za-z][A-Za-z0-9]*)?((?:\.[A-Za-z0-9_-]+)*)$/.exec(part);
  if (!m) return false;
  if (m[1] && el.localName !== m[1].toLowerCase()) return false;
  const names = m[2] ? m[2].split('.').slice(1) : [];
  return names.every((name) => el.classList.contains(name));
}
function matchesSelector(el, selector) {
  return selector.split(',').some((part) => matchesPart(el, part.trim()));
}
function findAll(root, selector) {
  const out = [];
  (function walk(node) {
    for (const child of node.children) {
      if (matchesSelector(child, selector)) out.push(child);
      walk(child);
    }
  })(root);
  return out;
}
function findById(root, id) {
  let found = null;
  (function walk(node) {
    for (const child of node.children) {
      if (found) return;
      if (child.id === id) { found = child; return; }
      walk(child);
    }
  })(root);
  return found;
}

class StubStyle {
  setProperty(name, value) { this[name] = String(value); }
  removeProperty(name) { delete this[name]; }
}
class StubClassList {
  constructor() { this.names = new Set(); }
  add(...names) { names.forEach((name) => this.names.add(name)); }
  remove(...names) { names.forEach((name) => this.names.delete(name)); }
  contains(name) { return this.names.has(name); }
  toggle(name, force) {
    const on = force === undefined ? !this.names.has(name) : Boolean(force);
    if (on) this.names.add(name); else this.names.delete(name);
    return on;
  }
}
class StubElement {
  constructor(tag, ownerDocument) {
    this.localName = String(tag).toLowerCase();
    this.ownerDocument = ownerDocument;
    this.children = [];
    this.parentNode = null;
    this.attributes = new Map();
    this.classList = new StubClassList();
    this.style = new StubStyle();
    this.listeners = new Map();
    this.hidden = false;
    this.id = '';
    this.textContent = '';
  }
  get parentElement() { return this.parentNode; }
  get className() { return Array.from(this.classList.names).join(' '); }
  set className(value) { this.classList.names = new Set(String(value).split(/\s+/).filter(Boolean)); }
  get tabIndex() { return this.attributes.has('tabindex') ? Number(this.attributes.get('tabindex')) : -1; }
  set tabIndex(value) { this.attributes.set('tabindex', String(value)); }
  setAttribute(name, value) {
    const text = String(value);
    this.attributes.set(name, text);
    if (name === 'id') this.id = text;
    if (name === 'class') this.className = text;
  }
  getAttribute(name) { return this.attributes.has(name) ? this.attributes.get(name) : null; }
  hasAttribute(name) { return this.attributes.has(name); }
  removeAttribute(name) {
    this.attributes.delete(name);
    if (name === 'id') this.id = '';
  }
  appendChild(child) {
    if (child.parentNode) child.parentNode.removeChild(child);
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  insertBefore(child, ref) {
    if (child.parentNode) child.parentNode.removeChild(child);
    child.parentNode = this;
    const at = ref ? this.children.indexOf(ref) : -1;
    if (at < 0) this.children.push(child); else this.children.splice(at, 0, child);
    return child;
  }
  removeChild(child) {
    const at = this.children.indexOf(child);
    if (at < 0) throw new Error('removeChild: not a child of this element');
    this.children.splice(at, 1);
    child.parentNode = null;
    return child;
  }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  removeEventListener(type, fn) {
    const list = this.listeners.get(type) || [];
    const at = list.indexOf(fn);
    if (at >= 0) list.splice(at, 1);
  }
  dispatchEvent(event) {
    if (!event.target) event.target = this;
    (this.listeners.get(event.type) || []).slice().forEach((fn) => fn.call(this, event));
    return true;
  }
  getBoundingClientRect() { return { x: 0, y: 0, top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 }; }
  get clientWidth() { return 0; }
  get clientHeight() { return 0; }
  get offsetWidth() { return 0; }
  get offsetHeight() { return 0; }
  get offsetTop() { return 0; }
  get offsetLeft() { return 0; }
  get children_() { return this.children; }
  querySelector(selector) { return findAll(this, selector)[0] || null; }
  querySelectorAll(selector) { return findAll(this, selector); }
  closest(selector) {
    let node = this;
    while (node && node.localName) {
      if (matchesSelector(node, selector)) return node;
      node = node.parentNode;
    }
    return null;
  }
  matches(selector) { return matchesSelector(this, selector); }
  getRootNode() {
    let node = this;
    while (node.parentNode) node = node.parentNode;
    return node;
  }
  focus() {}
  blur() {}
}
class StubDocument extends StubElement {
  constructor() {
    super('html', null);
    this.ownerDocument = this;
    this.body = new StubElement('body', this);
    this.appendChild(this.body);
    this.documentElement = this;
    this.readyState = 'complete';
    this.visibilityState = 'visible';
    this.activeElement = null;
  }
  createElement(tag) { return new StubElement(tag, this); }
  getElementById(id) { return findById(this, id); }
  addEventListener() {}
  removeEventListener() {}
}

// ------------------------------------------------------------------ the browser's window, with the storage the page uses

const storageData = new Map();
const storageWrites = [];
const storage = { refuse: false };   // true: the browser refuses writes, as a full or blocked store does
const sandbox = {
  console,
  HTMLElement: StubElement,
  Element: StubElement,
  Node: StubElement,
  ShadowRoot: class ShadowRootStub {},
  setTimeout,
  clearTimeout,
  requestAnimationFrame: () => 0,
  cancelAnimationFrame: () => {},
  navigator: { maxTouchPoints: 0 },
  innerWidth: 1920,
  innerHeight: 950,
  localStorage: {
    getItem: (key) => (storageData.has(key) ? storageData.get(key) : null),
    setItem: (key, value) => {
      if (storage.refuse) throw new Error('storage refused');
      storageWrites.push([key, String(value)]);
      storageData.set(key, String(value));
    },
    removeItem: (key) => { storageData.delete(key); },
  },
  ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
  Event: class { constructor(type, init) { this.type = type; this.detail = init && init.detail; } },
  CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init && init.detail; } },
  addEventListener() {},
  removeEventListener() {},
  getComputedStyle: (el) => ({
    position: el && el.classList && el.classList.contains('grid-stack') ? 'relative' : 'static',
    height: '0px',
    minHeight: '0px',
    width: '0px',
  }),
};
sandbox.window = sandbox;
sandbox.self = sandbox;
sandbox.document = new StubDocument();
sandbox.matchMedia = (query) => {
  const m = /\((min|max)-(width|height):\s*(\d+)px\)/.exec(query);
  let on = false;
  if (m) {
    const size = m[2] === 'width' ? sandbox.innerWidth : sandbox.innerHeight;
    on = m[1] === 'min' ? size >= Number(m[3]) : size <= Number(m[3]);
  }
  return { matches: on, media: query, addEventListener() {}, addListener() {} };
};
vm.createContext(sandbox);
vm.runInContext(lib, sandbox, { filename: 'gridstack-all.js' });
if (!sandbox.GridStack || typeof sandbox.GridStack.init !== 'function') {
  console.log('FAIL the vendored library did not load');
  process.exit(1);
}

// ------------------------------------------------------------------ the page's layout code, as the page has it

// A new copy of the page's layout code, with its own state, on the same window. Each copy is one page load.
function startLayoutCode() {
  return vm.runInContext(
    '(function () {\n' + helperCode + '\n' +
    'var S = { dirty: false, paused: false };\nvar CHARTS = [];\n' +
    'function infoOpen() { return false; }\nfunction closeInfo() {}\n' +
    layoutCode + '\n' +
    'return { LAY: LAY, layInit: layInit, laySync: laySync, laySetEditing: laySetEditing, layReset: layReset, ' +
    'layNote: layNote, layRead: layRead, layHook: layHook, layCheck: layCheck, layDefaults: layDefaults, ' +
    'layKey: layKey, layJson: layJson, layKeyDown: layKeyDown };\n})()',
    sandbox,
    { filename: 'page-layout.js' });
}
let api = startLayoutCode();

// ------------------------------------------------------------------ the page's markup for the layout (ids and classes)

const doc = sandbox.document;
const main = doc.createElement('main');
main.className = 'content';
doc.body.appendChild(main);
const statsSec = doc.createElement('section');
statsSec.id = 'statsSec';
statsSec.className = 'stats';
main.appendChild(statsSec);
const TILES = ['tRouter', 'tCf', 'tGoog', 'tGame', 'tBw', 'tWifi', 'tPkt', 'tGpu', 'tGtemp', 'tVram', 'tCpu', 'tRam'];
for (const id of TILES) {
  const tile = doc.createElement('div');
  tile.id = id;
  tile.className = 'stat';
  const row = doc.createElement('div');
  row.className = 'nrow';
  const name = doc.createElement('span');
  name.className = 'nm';
  row.appendChild(name);
  tile.appendChild(row);
  statsSec.appendChild(tile);
}
const panelsSec = doc.createElement('section');
panelsSec.id = 'panelsSec';
panelsSec.className = 'panels';
main.appendChild(panelsSec);
const PANELS = [
  ['p-lat', 'latH'], ['p-lag', 'lagH'], ['p-ev', 'evH'], ['p-bw', 'bwH'], ['p-gpu', 'gpuH'],
  ['p-cpu', 'cpuH'], ['p-thr', 'thrH'], ['p-gtemp', 'gtempH'], ['p-gpow', 'gpowH'],
];
for (const [cls, heading] of PANELS) {
  const panel = doc.createElement('section');
  panel.className = 'panel ' + cls;
  panel.setAttribute('aria-labelledby', heading);
  panelsSec.appendChild(panel);
}
const tblBox = doc.createElement('section');
tblBox.id = 'tblBox';
tblBox.className = 'tblbox';
main.appendChild(tblBox);
for (const id of ['layoutEdit', 'layoutReset']) {
  const button = doc.createElement('button');
  button.id = id;
  button.hidden = true;
  doc.body.appendChild(button);
}
const help = doc.createElement('span');
help.id = 'layoutHelp';
doc.body.appendChild(help);
if (page.includes('id="layoutNote"')) {   // only when the page's markup has the notice, as the page has it
  const note = doc.createElement('span');
  note.id = 'layoutNote';
  note.className = 'errmsg layout-note';
  doc.body.appendChild(note);
}

// ------------------------------------------------------------------ checks

const results = [];
function check(name, ok, detail) {
  results.push({ name, ok: Boolean(ok), detail: detail || '' });
}
const isInt = (v) => typeof v === 'number' && Number.isInteger(v);
const allInts = (items) => Array.isArray(items) && items.length === 21 &&
  items.every((it) => isInt(it.x) && isInt(it.y) && isInt(it.w) && isInt(it.h));
const itemOf = (items, id) => (items || []).find((it) => it.id === id) || null;
const keyOf = (items) => (items || []).map((it) => `${it.id}:${it.x},${it.y},${it.w},${it.h}`).sort().join(';');
const sameLayout = (a, b) => Boolean(a && b && a.length === b.length && keyOf(a) === keyOf(b));
const brief = (items) => JSON.stringify((items || []).slice(0, 3));
const blockEl = (id) => doc.getElementById(id);
function press(el, key, shiftKey) {
  el.dispatchEvent({
    type: 'keydown', key, shiftKey: Boolean(shiftKey), ctrlKey: false, altKey: false, metaKey: false,
    target: el, preventDefault() {},
  });
}
function storedText() {
  return storageData.has('live-resource-monitor.layout') ? storageData.get('live-resource-monitor.layout') : null;
}
function blockOf(id) {
  return api.LAY.blocks.find((b) => b.id === id) || null;
}
const LAY_NOTE_TEXT = 'Layout not saved';
const COLUMNS = 12;
const ROWS_MAX = 800;        // the grid's rows (maxRow)
const BLOCK_ROWS_MAX = 200;  // a block's largest height (maxH)
function noteText() {
  const element = doc.getElementById('layoutNote');
  return element ? element.textContent : null;
}
function insideLimits(items) {
  return Array.isArray(items) && items.length === 21 && items.every((it) =>
    isInt(it.x) && isInt(it.y) && isInt(it.w) && isInt(it.h) &&
    it.x >= 0 && it.y >= 0 && it.x + it.w <= COLUMNS && it.y + it.h <= ROWS_MAX &&
    it.w >= 1 && it.w <= COLUMNS && it.h >= 1 && it.h <= BLOCK_ROWS_MAX);
}
function overlapping(items) {
  for (let a = 0; a < items.length; a++) {
    for (let b = a + 1; b < items.length; b++) {
      const p = items[a];
      const q = items[b];
      if (p.x < q.x + q.w && q.x < p.x + p.w && p.y < q.y + q.h && q.y < p.y + p.h) return true;
    }
  }
  return false;
}
function storedItems() {
  const text = storedText();
  if (text === null) return null;
  try { return api.layCheck(JSON.parse(text)); } catch (error) { return null; }
}
function savedMatchesScreen() {
  const stored = storedItems();
  return stored !== null && sameLayout(stored, api.layRead());
}
function change(block, mutate) {
  mutate(api.LAY.grid);   // what GridStack does for a drag, a resize or a move of the block
  api.layNote();          // then the page stores the layout, as it does after a finished drag
}

try {
  // 1. Load at 1920 x 950: the grid is in use, every block at its default (tiles at one column) reads back complete.
  sandbox.innerWidth = 1920;
  sandbox.innerHeight = 950;
  api.layInit();
  check('library and stylesheet are in use', api.layHook().available === true);
  check('grid is in use at 1920 px wide', api.layHook().active === true);
  const mounted = api.layRead();
  const missing = (mounted || []).filter((it) => !isInt(it.x) || !isInt(it.y) || !isInt(it.w) || !isInt(it.h))
    .map((it) => it.id);
  check('every block reads x, y, w and h as integers at the default size (1920 x 950)', allInts(mounted),
    missing.length ? 'incomplete: ' + missing.join(', ') : 'count ' + (mounted ? mounted.length : 'null'));
  check('the mounted layout is the default layout (1920 x 950)', sameLayout(mounted, api.layDefaults(true, true)),
    brief(mounted));
  check('nothing is stored on load', storageWrites.length === 0, storageWrites.length + ' write(s)');

  // 2. A change that leaves the layout as it was stores nothing.
  api.layNote();
  check('a change that leaves the layout as it was stores nothing', storageWrites.length === 0,
    storageWrites.length + ' write(s)');

  // 3. Keyboard at minimum size: Shift+ArrowRight widens a tile at one column, then an arrow moves it.
  api.laySetEditing(true);
  const tCf = blockEl('tCf');
  press(tCf, 'ArrowRight', true);
  const widened = itemOf(api.layRead(), 'tCf');
  check('Shift+ArrowRight widens a tile at its minimum width', widened !== null && widened.w === 2,
    JSON.stringify(widened));
  press(tCf, 'ArrowRight', false);
  const moved = itemOf(api.layRead(), 'tCf');
  check('an arrow key moves a tile one column', moved !== null && widened !== null && moved.x === widened.x + 1,
    JSON.stringify(moved));
  const text = storedText();
  check('the stored layout passes the page check', text !== null && api.layCheck(JSON.parse(text)) !== null,
    text === null ? 'nothing stored' : text.slice(0, 120));
  check('the stored layout holds the keyboard changes',
    text !== null && itemOf(api.layCheck(JSON.parse(text)), 'tCf') !== null &&
    itemOf(api.layCheck(JSON.parse(text)), 'tCf').x === moved.x &&
    itemOf(api.layCheck(JSON.parse(text)), 'tCf').w === 2);

  // 3b. A side panel shrunk to its minimum height (24 rows) reads complete, and the stored layout still passes the check.
  //     The lag check starts at 35 rows here (tall window), so 12 presses reach the minimum and one more does nothing.
  const lag = blockOf('p-lag').el;   // while the grid is in use the panels sit in the grid, not in their section
  for (let step = 0; step < 12; step++) press(lag, 'ArrowUp', true);
  const shrunk = api.layRead();
  const lagItem = itemOf(shrunk, 'p-lag');
  check('a panel shrunk to its minimum height reads complete', allInts(shrunk) && lagItem !== null && lagItem.h === 24,
    JSON.stringify(lagItem));
  const shrunkText = storedText();
  check('the stored layout after a panel reaches its minimum passes the page check',
    shrunkText !== null && api.layCheck(JSON.parse(shrunkText)) !== null,
    shrunkText === null ? 'nothing stored' : shrunkText.slice(0, 120));

  // 3c. Limits: a very tall resize, moves far down and far right, keyboard steps past the limits and a push of every
  // panel to the bottom. Every block stays inside the limits, and every change is stored.
  const tall = blockOf('p-thr');
  change(tall, (grid) => grid.update(tall.wrap, { h: 1000 }));
  const afterTall = api.layRead();
  check('a very tall resize keeps every block inside the limits', insideLimits(afterTall),
    JSON.stringify(itemOf(afterTall, 'p-thr')));
  check('a very tall resize is saved', savedMatchesScreen(), 'stored: ' + String(storedText()).slice(0, 90));

  const far = blockOf('p-gpow');
  change(far, (grid) => grid.update(far.wrap, { y: 5000 }));
  check('a move far down keeps every block inside the limits', insideLimits(api.layRead()),
    JSON.stringify(itemOf(api.layRead(), 'p-gpow')));
  check('a move far down is saved', savedMatchesScreen());

  const side = blockOf('p-bw');
  change(side, (grid) => grid.update(side.wrap, { x: 40 }));
  check('a move far to the right keeps every block inside the columns', insideLimits(api.layRead()),
    JSON.stringify(itemOf(api.layRead(), 'p-bw')));
  check('a move far to the right is saved', savedMatchesScreen());

  const combined = blockOf('p-gpu');
  change(combined, (grid) => grid.update(combined.wrap, { x: 2, h: 1000 }));   // a move and a very tall resize in one step
  check('a move and a very tall resize in one step keep every block inside the limits', insideLimits(api.layRead()),
    JSON.stringify(itemOf(api.layRead(), 'p-gpu')));
  check('a move and a very tall resize in one step are saved', savedMatchesScreen(), String(storedText()).slice(0, 60));

  const rowBefore = itemOf(api.layRead(), 'tGame').y;
  press(blockOf('tGame').el, 'ArrowDown', false);
  const rowAfter = itemOf(api.layRead(), 'tGame').y;
  check('a later change to another block is saved too',
    rowAfter === rowBefore + 1 && savedMatchesScreen() && (itemOf(storedItems(), 'tGame') || {}).y === rowAfter,
    'row ' + rowBefore + ' to ' + rowAfter);

  for (let k = 0; k < 300; k++) press(side.el, 'ArrowDown', true);
  for (let k = 0; k < 900; k++) press(blockOf('tRam').el, 'ArrowDown', false);
  check('keyboard steps keep every block inside the limits', insideLimits(api.layRead()));
  check('keyboard steps up to the limits are saved', savedMatchesScreen());

  for (const [cls] of PANELS) {
    const block = blockOf(cls);
    change(block, (grid) => grid.update(block.wrap, { y: 10000 }));
  }
  check('every panel pushed far down keeps every block inside the limits', insideLimits(api.layRead()));
  check('every panel pushed far down is saved', savedMatchesScreen());

  // 3d. A layout the page cannot store shows "Layout not saved"; the notice clears when the layout is stored again.
  const forced = blockOf('p-bw');
  const forcedNode = forced.wrap.gridstackNode;
  const keptH = forcedNode.h;
  forcedNode.h = 300;   // past the grid's own limit: a layout the page's check rejects
  api.layNote();
  check('a layout the page cannot store shows "Layout not saved"', noteText() === LAY_NOTE_TEXT, String(noteText()));
  forcedNode.h = keptH;
  api.layNote();
  check('the notice clears when the layout on screen is stored again', noteText() === '', String(noteText()));

  api.layReset();   // the default layout: the block below has room to move down
  const probe = blockOf('tCpu');
  const beforeRefused = keyOf(api.layRead());
  storage.refuse = true;
  press(probe.el, 'ArrowDown', false);
  check('a change the browser refuses to store shows "Layout not saved"',
    noteText() === LAY_NOTE_TEXT && keyOf(api.layRead()) !== beforeRefused,
    String(noteText()) + ' (moved: ' + (keyOf(api.layRead()) !== beforeRefused) + ')');
  storage.refuse = false;
  press(probe.el, 'ArrowDown', false);
  check('the next change that is stored clears the notice and stores the layout',
    noteText() === '' && savedMatchesScreen(), String(noteText()));
  storage.refuse = true;
  press(probe.el, 'ArrowDown', false);
  storage.refuse = false;
  check('the notice is showing before Reset', noteText() === LAY_NOTE_TEXT, String(noteText()));
  api.layReset();
  check('Reset clears the notice', noteText() === '', String(noteText()));

  // 3e. The page's own check at the limits: the tallest block and the lowest row pass, one row more does not.
  const plain = api.layDefaults(true, false);
  const withOne = (id, patch) => plain.map((it) => (it.id === id ? Object.assign({}, it, patch) : it));
  check('the page check accepts a block 200 rows high that ends at row 800',
    api.layCheck({ v: 2, items: withOne('p-lat', { y: 600, h: 200 }) }) !== null);
  check('the page check rejects a block 201 rows high',
    api.layCheck({ v: 2, items: withOne('p-lat', { y: 0, h: 201 }) }) === null);
  check('the page check rejects a block that ends past row 800',
    api.layCheck({ v: 2, items: withOne('p-lat', { y: 601, h: 200 }) }) === null);

  // 4. A trip below 1200 px and back returns to the starting width (1920 px) with the same layout.
  const beforeTrip = api.layRead();
  sandbox.innerWidth = 1000;
  api.laySync();
  check('no grid below 1200 px', api.layHook().active === false);
  sandbox.innerWidth = 1920;
  api.laySync();
  const afterTrip = api.layRead();
  check('a trip below 1200 px and back to 1920 px keeps the layout', sameLayout(beforeTrip, afterTrip),
    'before ' + brief(beforeTrip) + ' after ' + brief(afterTrip));

  // 5. A read that cannot be checked stores nothing: a block whose x is not a whole number.
  const block = blockOf('tGame');
  const node = block.wrap.gridstackNode;
  const writesBefore = storageWrites.length;
  const storedBefore = storedText();
  const keptX = node.x;
  node.x = 1.5;
  api.layNote();
  node.x = keptX;
  check('a layout that fails the page check is not stored', storageWrites.length === writesBefore &&
    storedText() === storedBefore, storageWrites.length - writesBefore + ' new write(s)');

  // 6. Reset removes the stored value and shows the default at once; at 1280 px six tiles per row, all complete.
  api.layReset();
  check('Reset removes the stored value', !storageData.has('live-resource-monitor.layout'));
  sandbox.innerWidth = 1280;
  api.laySync();
  const at1280 = api.layRead();
  check('six tiles per row at 1280 px (height 950): every block complete and equal to the default',
    allInts(at1280) && sameLayout(at1280, api.layDefaults(false, true)), brief(at1280));

  // 6b. At 1536 x 760 the grid shows the default for six tiles per row and the shorter panels.
  api.layReset();
  sandbox.innerWidth = 1536;
  sandbox.innerHeight = 760;
  api.laySync();
  check('at 1536 x 760 the grid shows layDefaults(false, false)',
    api.layHook().active === true && sameLayout(api.layRead(), api.layDefaults(false, false)), brief(api.layRead()));
  sandbox.innerHeight = 950;

  // 7. Every value the page ever stored passes the page check.
  const badWrites = storageWrites.filter(([, value]) => api.layCheck(JSON.parse(value)) === null).length;
  check('every stored value passes the page check', badWrites === 0 && storageWrites.length > 0,
    storageWrites.length + ' write(s), ' + badWrites + ' rejected by the check');

  // 8. The four defaults (wide tiles or not, tall or not): 21 blocks, none overlapping, inside 12 columns and 800 rows,
  //    and each accepted by the check when stored as version 2.
  for (const wideTiles of [true, false]) {
    for (const tall of [true, false]) {
      const label = 'wide tiles ' + wideTiles + ', tall ' + tall;
      const defaults = api.layDefaults(wideTiles, tall);
      check('defaults (' + label + '): 21 blocks, none overlapping, inside 12 columns and 800 rows',
        defaults.length === 21 && !overlapping(defaults) && insideLimits(defaults),
        defaults.length + ' block(s)');
      check('defaults (' + label + ') pass the page check as version 2',
        api.layCheck({ v: 2, items: defaults }) !== null);
    }
  }

  // 9. A stored version 1 value (made for the old sizes) is ignored on load and stays stored unchanged; the next user
  //    change stores version 2. The first page copy is taken down first, so its blocks go back to their CSS places.
  const v1 = JSON.stringify({ v: 1, items: api.layDefaults(true, false) });
  check('a version 1 value is rejected by the page check', api.layCheck(JSON.parse(v1)) === null);
  sandbox.innerWidth = 1000;
  api.laySync();
  storageData.set('live-resource-monitor.layout', v1);
  const writesBeforeV1 = storageWrites.length;
  sandbox.innerWidth = 1920;
  sandbox.innerHeight = 950;
  api = startLayoutCode();
  api.layInit();
  check('a version 1 value is ignored on load: the default shows (1920 x 950)',
    api.layHook().active === true && sameLayout(api.layRead(), api.layDefaults(true, true)), brief(api.layRead()));
  check('a version 1 value stays stored unchanged after load',
    storedText() === v1 && storageWrites.length === writesBeforeV1, String(storedText()).slice(0, 60));
  api.laySetEditing(true);
  press(blockOf('tCpu').el, 'ArrowDown', false);
  const afterV1 = storedText();
  check('the next user change stores version 2',
    afterV1 !== null && afterV1 !== v1 && JSON.parse(afterV1).v === 2 && api.layCheck(JSON.parse(afterV1)) !== null,
    String(afterV1).slice(0, 60));
  check('the stored version 2 value holds the change',
    savedMatchesScreen(), 'stored: ' + String(afterV1).slice(0, 60));

  // 10. A wide layout (saved at 1920 px, one column per tile) shown below 1800 px: the tiles take their default places for
  //     six per row, every saved panel keeps its size and moves down by the rows the tiles grow by (15), nothing is
  //     stored, and at 1920 px the saved layout shows again.
  const sameRect = (a, b) => Boolean(a && b && a.x === b.x && a.y === b.y && a.w === b.w && a.h === b.h);
  sandbox.innerWidth = 1920;
  sandbox.innerHeight = 950;
  api.layReset();
  const lowest = blockOf('p-gpow');
  change(lowest, (grid) => grid.update(lowest.wrap, { y: lowest.wrap.gridstackNode.y + 1 }));
  const savedWide = storedItems();
  check('the layout saved at 1920 px moves the lowest panel one row down',
    savedWide !== null && itemOf(savedWide, 'p-gpow') !== null && itemOf(savedWide, 'p-gpow').y === 188,
    brief(savedWide));
  const writesWide = storageWrites.length;
  sandbox.innerWidth = 1536;
  sandbox.innerHeight = 949;
  api.laySync();
  const narrowNow = api.layRead();
  const defaultsNarrow = api.layDefaults(false, false);
  const tilesDefault = defaultsNarrow.filter((d) => TILES.includes(d.id)).every((d) => sameRect(itemOf(narrowNow, d.id), d));
  const panelsMoved = (savedWide || []).filter((s) => !TILES.includes(s.id)).every((s) => {
    const m = itemOf(narrowNow, s.id);
    return m !== null && m.x === s.x && m.w === s.w && m.h === s.h && m.y === s.y + 15;
  });
  check('at 1536 x 949 the tiles take their default places, six per row', narrowNow !== null && tilesDefault,
    brief(narrowNow));
  check('at 1536 x 949 each saved panel keeps its x, w and h and moves down 15 rows (saved y + 15)', panelsMoved,
    brief(narrowNow));
  check('at 1536 x 949 no two blocks overlap', narrowNow !== null && narrowNow.length === 21 && !overlapping(narrowNow));
  check('showing the layout at 1536 x 949 stores nothing', storageWrites.length === writesWide,
    storageWrites.length - writesWide + ' new write(s)');
  sandbox.innerWidth = 1920;
  sandbox.innerHeight = 950;
  api.laySync();
  check('back at 1920 px the saved layout shows again', sameLayout(api.layRead(), savedWide), brief(api.layRead()));
  check('back at 1920 px nothing new is stored', storageWrites.length === writesWide);

  // 10b. Panels that all start at row 30 or lower: the tiles take their default places and no panel moves.
  sandbox.innerWidth = 1000;
  api.laySync();
  const lowStart = api.layDefaults(true, true).map((it) => (TILES.includes(it.id) ? it : Object.assign({}, it, { y: it.y + 15 })));
  storageData.set('live-resource-monitor.layout', JSON.stringify({ v: 2, items: lowStart }));
  sandbox.innerWidth = 1536;
  sandbox.innerHeight = 949;
  api = startLayoutCode();
  api.layInit();
  const lowShown = api.layRead();
  const lowTiles = api.layDefaults(false, false).filter((d) => TILES.includes(d.id)).every((d) => sameRect(itemOf(lowShown, d.id), d));
  const lowPanelsKept = lowStart.filter((s) => !TILES.includes(s.id)).every((s) => {
    const m = itemOf(lowShown, s.id);
    return m !== null && m.x === s.x && m.y === s.y && m.w === s.w && m.h === s.h;
  });
  check('a saved layout whose panels all start at row 30 or lower moves no panel', lowPanelsKept && lowTiles,
    brief(lowShown));
  sandbox.innerWidth = 1920;
  sandbox.innerHeight = 950;
  api.laySync();

  // 11. The layout numbers are pinned: the default rectangles as literal numbers (worked out by hand from the layout
  //     notes, not from the page's functions), the grid at 1799 and 1800 px, the CSS heights and the media query text.
  const rowsOf = (list) => list.map((r) => ({ id: r[0], x: r[1], y: r[2], w: r[3], h: r[4] }));
  const PINNED_WIDE_TALL = rowsOf([
    ['tRouter', 0, 0, 1, 15], ['tCf', 1, 0, 1, 15], ['tGoog', 2, 0, 1, 15], ['tGame', 3, 0, 1, 15],
    ['tBw', 4, 0, 1, 15], ['tWifi', 5, 0, 1, 15], ['tPkt', 6, 0, 1, 15], ['tGpu', 7, 0, 1, 15],
    ['tGtemp', 8, 0, 1, 15], ['tVram', 9, 0, 1, 15], ['tCpu', 10, 0, 1, 15], ['tRam', 11, 0, 1, 15],
    ['p-lat', 0, 15, 8, 70], ['p-lag', 8, 15, 4, 35], ['p-ev', 8, 50, 4, 35],
    ['p-bw', 0, 85, 6, 51], ['p-gpu', 6, 85, 6, 51], ['p-cpu', 0, 136, 6, 51], ['p-thr', 6, 136, 6, 51],
    ['p-gtemp', 0, 187, 6, 51], ['p-gpow', 6, 187, 6, 51],
  ]);
  const PINNED_NARROW_SHORT = rowsOf([
    ['tRouter', 0, 0, 2, 15], ['tCf', 2, 0, 2, 15], ['tGoog', 4, 0, 2, 15], ['tGame', 6, 0, 2, 15],
    ['tBw', 8, 0, 2, 15], ['tWifi', 10, 0, 2, 15], ['tPkt', 0, 15, 2, 15], ['tGpu', 2, 15, 2, 15],
    ['tGtemp', 4, 15, 2, 15], ['tVram', 6, 15, 2, 15], ['tCpu', 8, 15, 2, 15], ['tRam', 10, 15, 2, 15],
    ['p-lat', 0, 30, 8, 58], ['p-lag', 8, 30, 4, 29], ['p-ev', 8, 59, 4, 29],
    ['p-bw', 0, 88, 6, 43], ['p-gpu', 6, 88, 6, 43], ['p-cpu', 0, 131, 6, 43], ['p-thr', 6, 131, 6, 43],
    ['p-gtemp', 0, 174, 6, 43], ['p-gpow', 6, 174, 6, 43],
  ]);
  sandbox.innerWidth = 1920;
  sandbox.innerHeight = 950;
  api.layReset();
  check('the default at 1920 x 950 has the pinned rectangles (one-column tiles, tall)',
    sameLayout(api.layDefaults(true, true), PINNED_WIDE_TALL), brief(api.layDefaults(true, true)));
  check('the default at 1536 x 760 has the pinned rectangles (two-column tiles, short)',
    sameLayout(api.layDefaults(false, false), PINNED_NARROW_SHORT), brief(api.layDefaults(false, false)));

  sandbox.innerWidth = 1799;
  api.laySync();
  check('the grid at 1799 px wide shows two-column tiles',
    api.layHook().active === true && sameLayout(api.layRead(), api.layDefaults(false, true)) &&
    itemOf(api.layRead(), 'tCf').w === 2, brief(api.layRead()));
  sandbox.innerWidth = 1800;
  api.laySync();
  check('the grid at 1800 px wide shows one-column tiles',
    sameLayout(api.layRead(), api.layDefaults(true, true)) && itemOf(api.layRead(), 'tCf').w === 1, brief(api.layRead()));

  const css = page.slice(page.indexOf('<style>'), page.indexOf('</style>'));
  const numberVar = (name) => Number(new RegExp('var ' + name + ' = (\\d+);').exec(page)[1]);
  const heightsDefault = /\.panels \{[^}]*--h-side: (\d+)px; --h-chart: (\d+)px;/.exec(css);
  const heightsTall = /@media \(min-height: 950px\) \{ \.panels \{ --h-side: (\d+)px; --h-chart: (\d+)px; \} \}/.exec(css);
  const tileColumns = /@media \(max-width: (\d+)px\) \{ \.stats \{ grid-template-columns: repeat\(6,/.exec(css);
  check('the CSS heights by default are LAY_SIDE_ROWS and LAY_CHART_ROWS rows x 8 - 8',
    heightsDefault !== null && Number(heightsDefault[1]) === numberVar('LAY_SIDE_ROWS') * 8 - 8 &&
    Number(heightsDefault[2]) === numberVar('LAY_CHART_ROWS') * 8 - 8, heightsDefault ? heightsDefault[0] : 'no rule');
  check('the CSS heights at min-height 950 px are LAY_SIDE_ROWS_TALL and LAY_CHART_ROWS_TALL rows x 8 - 8',
    heightsTall !== null && Number(heightsTall[1]) === numberVar('LAY_SIDE_ROWS_TALL') * 8 - 8 &&
    Number(heightsTall[2]) === numberVar('LAY_CHART_ROWS_TALL') * 8 - 8, heightsTall ? heightsTall[0] : 'no rule');
  check("the page's media query list has '(min-width: LAY_TILE_WIDE_PX px)' as text",
    page.includes("'(min-width: " + numberVar('LAY_TILE_WIDE_PX') + "px)'"));
  check('the CSS has the six-column tile rule at max-width LAY_TILE_WIDE_PX - 1',
    tileColumns !== null && Number(tileColumns[1]) === numberVar('LAY_TILE_WIDE_PX') - 1,
    tileColumns ? tileColumns[0] : 'no rule');
  sandbox.innerWidth = 1920;
  sandbox.innerHeight = 950;
  api.laySync();

  // 12. Fix round 2. Each rule of the narrow layout is pinned on a saved layout of its own: a wide layout shown as saved,
  //     a panel at row 0, the highest panel not listed first, tiles of mixed widths; a tile 14 rows high is refused; a
  //     layout that the shift would push past the last row shows the default and stores nothing; a change at 1536 px
  //     shows exactly as stored at 1920 px.
  const showSaved = (items, width, height) => {
    sandbox.innerWidth = 1000;
    api.laySync();                       // take down the grid of the current copy of the page code
    storageData.set('live-resource-monitor.layout', JSON.stringify({ v: 2, items: items }));
    sandbox.innerWidth = width;
    sandbox.innerHeight = height;
    api = startLayoutCode();
    api.layInit();
    return api.layRead();
  };
  const wideBase = () => api.layDefaults(true, true).map((it) => Object.assign({}, it));
  const itemIn = (items, id) => items.find((it) => it.id === id);
  const panelsMovedBy = (saved, shown, dy) => saved.filter((s) => !TILES.includes(s.id)).every((s) => {
    const m = itemOf(shown, s.id);
    return m !== null && m.x === s.x && m.w === s.w && m.h === s.h && m.y === s.y + dy;
  });
  const tilesAtDefault = (shown, tall) => api.layDefaults(false, tall).filter((d) => TILES.includes(d.id))
    .every((d) => sameRect(itemOf(shown, d.id), d));

  // a wide saved layout with two tiles swapped: shown exactly at 1920, and again after a visit to 1536
  const swapped = wideBase();
  const swapA = itemIn(swapped, 'tRouter');
  const swapB = itemIn(swapped, 'tCf');
  const swapX = swapA.x;
  swapA.x = swapB.x;
  swapB.x = swapX;
  const shownSwapped = showSaved(swapped, 1920, 950);
  check('a wide saved layout with two tiles swapped shows exactly as saved at 1920 x 950',
    sameLayout(shownSwapped, swapped), brief(shownSwapped));
  const writesSwapped = storageWrites.length;
  sandbox.innerWidth = 1536;
  sandbox.innerHeight = 949;
  api.laySync();
  sandbox.innerWidth = 1920;
  sandbox.innerHeight = 950;
  api.laySync();
  check('after a visit to 1536 x 949 the 1920 px layout is the saved one again',
    sameLayout(api.layRead(), swapped), brief(api.layRead()));
  check('the visit to 1536 x 949 stores nothing', storageWrites.length === writesSwapped);

  // one change at 1536 px is stored, and at 1920 px the layout shown is exactly what was stored
  sandbox.innerWidth = 1536;
  sandbox.innerHeight = 949;
  api.laySync();
  api.laySetEditing(true);
  press(blockOf('tCpu').el, 'ArrowDown', false);
  const storedAfterChange = storedItems();
  check('one change at 1536 x 949 is stored', storageWrites.length === writesSwapped + 1 && storedAfterChange !== null,
    String(storageWrites.length - writesSwapped) + ' write(s)');
  sandbox.innerWidth = 1920;
  sandbox.innerHeight = 950;
  api.laySync();
  check('at 1920 px after that change the shown layout is exactly the stored one',
    storedAfterChange !== null && sameLayout(api.layRead(), storedAfterChange), brief(api.layRead()));

  // a saved panel at row 0 (p-lag, not the first listed): the panels move down 30 rows, the tiles to row 30
  const topZero = wideBase();
  topZero.forEach((it) => { if (TILES.includes(it.id)) it.y = 300; });
  itemIn(topZero, 'p-lag').y = 0;
  const shownTop = showSaved(topZero, 1536, 949);
  check('a saved panel at row 0 moves every panel down 30 rows at 1536 x 949, tiles at their default places',
    tilesAtDefault(shownTop, false) && panelsMovedBy(topZero, shownTop, 30), brief(shownTop));

  // tiles of mixed widths: tRam two wide and the others one wide is still a narrow saved layout
  const mixed = wideBase();
  mixed.forEach((it) => { if (TILES.includes(it.id)) it.y = 300; });
  const mixedRam = itemIn(mixed, 'tRam');
  mixedRam.x = 10;
  mixedRam.w = 2;
  mixedRam.y = 315;
  const shownMixed = showSaved(mixed, 1536, 949);
  check('tiles of mixed widths count as a narrow saved layout: defaults for tiles, panels move down 15 rows',
    tilesAtDefault(shownMixed, false) && panelsMovedBy(mixed, shownMixed, 15), brief(shownMixed));

  // the page check refuses a tile 14 rows high (tiles are 15 rows high at least)
  const shortTile = wideBase();
  itemIn(shortTile, 'tRouter').h = 14;
  check('the page check refuses a tile 14 rows high', api.layCheck({ v: 2, items: shortTile }) === null);
  check('the page check accepts a tile 15 rows high', api.layCheck({ v: 2, items: wideBase() }) !== null);

  // the shift would push p-gpow past the last row (800): the default shows, and nothing is stored
  const lowPanels = wideBase();
  itemIn(lowPanels, 'p-gtemp').x = 6;
  itemIn(lowPanels, 'p-gtemp').y = 698;
  itemIn(lowPanels, 'p-gpow').y = 749;
  const shownLow = showSaved(lowPanels, 1536, 949);
  const lowText = storedText();
  const writesLow = storageWrites.length;
  check('a saved layout that the shift would push past the last row shows the default at 1536 x 949',
    sameLayout(shownLow, api.layDefaults(false, false)), brief(shownLow));
  check('the default shown for that layout has no two blocks overlapping',
    shownLow !== null && shownLow.length === 21 && !overlapping(shownLow));
  check('showing that layout stores nothing and the stored value is unchanged',
    storedText() === lowText && storageWrites.length === writesLow);
  sandbox.innerWidth = 1920;
  sandbox.innerHeight = 950;
  api.laySync();

  // Information only: what GridStack's save() leaves out at the current layout (not a check).
  const saved = api.LAY.grid.save(false, false);
  const omitted = saved.filter((n) => n.w === undefined || n.h === undefined).length;
  console.log('info: GridStack save() leaves out w or h for ' + omitted + ' of ' + saved.length + ' blocks');
} catch (error) {
  check('the layout code runs without an error', false, String(error && error.stack ? error.stack : error));
}

let failed = 0;
for (const r of results) {
  if (!r.ok) failed++;
  console.log((r.ok ? 'PASS ' : 'FAIL ') + r.name + (r.ok || !r.detail ? '' : ' | ' + r.detail));
}
console.log((results.length - failed) + ' of ' + results.length + ' checks passed');
process.exit(failed ? 1 : 0);
