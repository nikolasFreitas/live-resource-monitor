// Page logic tests: runs the marked pure regions of the page script (the six chart, state and helper regions, the limits region and the throttle chips region) in a vm context, with Node's built-in test runner.
// A region runs between its markers, `// ---- <name> BEGIN` and `// ---- <name> END`, and the cut keeps both lines.
// Standard library only, no package file. Run from the project root: node --test tests/page_logic.test.js
// Called by tests/test_page_logic.py (PageLogicTest). Node is a development aid; without it that test is skipped.

const { test, describe, it } = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');

// ---- helpers ----

// The page text, from the static folder of the project (this file's folder is tests/).
function readPage() {
  return fs.readFileSync(path.join(__dirname, '..', 'live_resource_monitor', 'static', 'index.html'), 'utf8');
}

// The indexes of the lines that start with the marker text.
function markerLines(lines, marker) {
  const found = [];
  lines.forEach((line, i) => {
    if (line.startsWith(marker)) found.push(i);
  });
  return found;
}

// The lines of region `name` from its BEGIN line through its END line, both included, joined with LF. Lines split on
// LF with an optional CR before it. Throws when a marker is missing or repeated, or when END comes before BEGIN. A
// marker is matched by its start, so the words after BEGIN may change.
function cutRegion(page, name) {
  const lines = page.split(/\r?\n/);
  const begin = `// ---- ${name} BEGIN`;
  const end = `// ---- ${name} END`;
  const beginAt = markerLines(lines, begin);
  const endAt = markerLines(lines, end);
  if (beginAt.length === 0) throw new Error(`the marker "${begin}" is missing`);
  if (endAt.length === 0) throw new Error(`the marker "${end}" is missing`);
  if (beginAt.length > 1) throw new Error(`the marker "${begin}" appears ${beginAt.length} times`);
  if (endAt.length > 1) throw new Error(`the marker "${end}" appears ${endAt.length} times`);
  if (endAt[0] < beginAt[0]) throw new Error(`"${end}" comes before "${begin}"`);
  return lines.slice(beginAt[0], endAt[0] + 1).join('\n');
}

// A copy made by a JSON round trip. Objects and arrays made in a vm context carry that context's prototypes, which
// assert.deepStrictEqual rejects against literals of this file. Do not pass undefined, NaN or Infinity through it:
// compare those directly.
function plain(value) {
  return JSON.parse(JSON.stringify(value));
}

// The six chart, state and helper regions, in file order.
const CHART_REGIONS = ['state data', 'number helpers', 'small helpers', 'chart and state', 'sample lookup', 'format interval'];

// The regions named in `names`, cut and run in file order (by the position of their BEGIN marker) in a new vm context
// made from `globals`. Returns the context. Each call gives a fresh context when the caller passes a fresh `globals`.
function loadRegions(names, globals) {
  const page = readPage();
  const beginAt = (name) => page.indexOf(`// ---- ${name} BEGIN`);
  const ordered = names.slice().sort((a, b) => beginAt(a) - beginAt(b));
  const code = ordered.map((name) => cutRegion(page, name)).join('\n');
  const context = vm.createContext(globals);
  vm.runInContext(code, context);
  return context;
}

// A new vm context holding the six regions, run in file order. nowMs() returns clock.t, which a case sets to move time.
// Nothing else is stubbed: these regions use no DOM, canvas, storage or window.
function loadChartRegions(clock) {
  return loadRegions(CHART_REGIONS, { nowMs: () => clock.t });
}

// The local clock offset of instant t in ms, from the zone in this test. The page's localOffsetMs is the one under test.
function zoneOffsetMs(t) {
  return -new Date(t).getTimezoneOffset() * 60000;
}

// The limits region and the throttle chips region run together. Three names come from outside them: isNum (number
// helpers), niceStep and scaleTop (chart and state). hasKey is in the limits region itself. The four regions are joined
// in file order and run in a new empty context. No stub is added: a missing name throws when the code using it runs.
const LIMIT_REGIONS = ['number helpers', 'chart and state', 'limits pure', 'throttle chips'];

// A new empty vm context holding the four regions. Each call gives a fresh context.
function loadLimitRegions() {
  return loadRegions(LIMIT_REGIONS, {});
}

// The limits region with one extra line put just before its END marker. The DOM check self-test uses it.
function limitsRegionWith(extraLine) {
  const lines = cutRegion(readPage(), 'limits pure').split('\n');
  lines.splice(lines.length - 1, 0, extraLine);
  return lines.join('\n');
}

// Names that would reach into the browser, and the $ character. The list may grow, not shrink.
const DOM_TOKENS = ['document', 'window', 'navigator', 'localStorage', 'getElementById', 'querySelector',
  'addEventListener', 'createElement', 'innerHTML', 'textContent', '$'];

// The code with its // line comments removed. The scan tracks quoted text (single, double and back quotes, with
// backslash escapes), so a // inside a string, such as a URL, stays. Block comments are not removed: a token in one
// still counts, which errs on the safe side. Regular expression literals are not handled: a quote or // inside one
// would mislead the scan. Neither region has one today.
function stripLineComments(code) {
  let out = '';
  let quote = null;
  let i = 0;
  while (i < code.length) {
    const ch = code[i];
    if (quote !== null) {
      out += ch;
      if (ch === '\\' && i + 1 < code.length) {
        out += code[i + 1];
        i += 2;
        continue;
      }
      if (ch === quote) quote = null;
      i += 1;
    } else if (ch === '\'' || ch === '"' || ch === '`') {
      quote = ch;
      out += ch;
      i += 1;
    } else if (ch === '/' && code[i + 1] === '/') {
      const eol = code.indexOf('\n', i);
      if (eol < 0) break;
      i = eol;
    } else {
      out += ch;
      i += 1;
    }
  }
  return out;
}

// The DOM tokens found in the code, without its // comments, in DOM_TOKENS order. An empty list when there are none.
function domTokens(code) {
  const bare = stripLineComments(code);
  return DOM_TOKENS.filter((token) => bare.includes(token));
}

// Inputs built from the shapes the page code reads: an event, a limit meta, a row of the limits form, a chart pin.
function makeEv(over) {
  return Object.assign({ id: 1, metric: 'ping_internet', level: 'warn', start: 1000, peak: 5, peak_t: 1000, end: null }, over);
}
const LIMIT_META = { min: 0, max: 100, unit: '%', direction: 'above' };
function makeRow(over) {
  return Object.assign({ warn: 50, crit: null, for_s: 0, clear_margin: 0 }, over);
}
function makePin(x, y, level, ids) {
  return { x: x, y: y, level: level, ids: ids };
}

// ---- cases ----

test('the cut returns the limits region between its markers', () => {
  const region = cutRegion(readPage(), 'limits pure');
  const lines = region.split('\n');
  assert.ok(lines[0].startsWith('// ---- limits pure BEGIN'), lines[0]);
  assert.ok(lines[lines.length - 1].startsWith('// ---- limits pure END'), lines[lines.length - 1]);
  const context = vm.createContext({});
  vm.runInContext(region, context);
  for (const name of ['fmtV', 'limitErrors', 'diffLimits', 'scaleWithLines', 'limitLinesFor']) {
    assert.equal(typeof context[name], 'function', `${name} is a function in the region`);
  }
});

test('the cut throws for a missing, repeated or reversed marker', () => {
  const begin = '// ---- demo BEGIN';
  const end = '// ---- demo END';
  const body = 'var inside = 1;';
  assert.throws(() => cutRegion(`${begin}\n${body}\n`, 'demo'), /is missing/);
  assert.throws(() => cutRegion(`${body}\n${end}\n`, 'demo'), /is missing/);
  assert.throws(() => cutRegion(`${begin}\n${begin}\n${body}\n${end}\n`, 'demo'), /appears 2 times/);
  assert.throws(() => cutRegion(`${begin}\n${body}\n${end}\n${end}\n`, 'demo'), /appears 2 times/);
  assert.throws(() => cutRegion(`${end}\n${body}\n${begin}\n`, 'demo'), /comes before/);
  assert.equal(cutRegion(`x\r\n${begin}\r\n${body}\r\n${end}\r\ny`, 'demo'), `${begin}\n${body}\n${end}`);
});

test('plain makes a vm array equal to a literal', () => {
  const context = vm.createContext({});
  vm.runInContext('var made = [1, 2, 3];', context);
  assert.throws(() => assert.deepStrictEqual(context.made, [1, 2, 3]));
  assert.deepStrictEqual(plain(context.made), [1, 2, 3]);
});

describe('helpers', () => {
  it('isNum is true for finite numbers and false for null, NaN, Infinity and strings', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.isNum(3), true);
    assert.strictEqual(ctx.isNum(0), true);
    assert.strictEqual(ctx.isNum(-1.5), true);
    assert.strictEqual(ctx.isNum(Infinity), false);
    assert.strictEqual(ctx.isNum(-Infinity), false);
    assert.strictEqual(ctx.isNum(NaN), false);
    assert.strictEqual(ctx.isNum(null), false);
    assert.strictEqual(ctx.isNum('3'), false);
  });

  it('numOrNull keeps a finite number and gives null for anything else', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.numOrNull(2.5), 2.5);
    assert.strictEqual(ctx.numOrNull(0), 0);
    assert.strictEqual(ctx.numOrNull(null), null);
    assert.strictEqual(ctx.numOrNull(NaN), null);
    assert.strictEqual(ctx.numOrNull(Infinity), null);
    assert.strictEqual(ctx.numOrNull('5'), null);
  });

  it('fmt gives one decimal by default, the digits asked for, and a dash for a non-number', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.fmt(null), '-');
    assert.strictEqual(ctx.fmt(NaN), '-');
    assert.strictEqual(ctx.fmt(12.34), '12.3');
    assert.strictEqual(ctx.fmt(12.34, 2), '12.34');
  });

  it('fmtN gives the digits asked for, and a dash for a non-number', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.fmtN(NaN), '-');
    assert.strictEqual(ctx.fmtN(null, 2), '-');
    assert.strictEqual(ctx.fmtN(Infinity, 1), '-');
    assert.strictEqual(ctx.fmtN(3, 2), '3.00');
  });

  it('clampNum keeps a value inside the range', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.clampNum(5, 0, 10), 5);
    assert.strictEqual(ctx.clampNum(-1, 0, 10), 0);
    assert.strictEqual(ctx.clampNum(11, 0, 10), 10);
  });

  it('pad2 gives two digits', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.pad2(0), '00');
    assert.strictEqual(ctx.pad2(3), '03');
    assert.strictEqual(ctx.pad2(12), '12');
  });

  it('timeLabel gives the local clock time as hh:mm:ss', () => {
    const ctx = loadChartRegions({ t: 0 });
    for (const t of [Date.UTC(2026, 5, 1, 9, 5, 7), Date.UTC(2026, 11, 13, 23, 59, 58)]) {
      const d = new Date(t);
      const parts = [d.getHours(), d.getMinutes(), d.getSeconds()];
      assert.strictEqual(ctx.timeLabel(t), parts.map((n) => String(n).padStart(2, '0')).join(':'));
    }
  });

  it('tOf gives the t of a sample', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.tOf({ t: 42, v: 1 }), 42);
  });

  it('lowerBound gives the first index whose key is at or after t', () => {
    const ctx = loadChartRegions({ t: 0 });
    const arr = [{ t: 1 }, { t: 3 }, { t: 5 }];
    assert.strictEqual(ctx.lowerBound(arr, 4, ctx.tOf), 2);
    assert.strictEqual(ctx.lowerBound(arr, 6, ctx.tOf), 3);
    assert.strictEqual(ctx.lowerBound(arr, 3, ctx.tOf), 1);
    assert.strictEqual(ctx.lowerBound(arr, 0, ctx.tOf), 0);
    assert.strictEqual(ctx.lowerBound([], 4, ctx.tOf), 0);
  });
});

describe('format interval', () => {
  it('formatInterval gives ms under a second and s from a second', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.formatInterval(500), '500 ms');
    assert.strictEqual(ctx.formatInterval(1000), '1 s');
    assert.strictEqual(ctx.formatInterval(1500), '1.5 s');
  });
});

describe('state', () => {
  it('starts each context from the page values', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.S.ttlS, 3600);
    assert.strictEqual(ctx.S.connected, false);
    assert.deepStrictEqual(plain(ctx.S.samples), []);
  });

  it('ingest returns false and keeps the samples for a sample up to 5000 ms older than the newest', () => {
    const ctx = loadChartRegions({ t: 0 });
    ctx.S.samples = [{ t: 1000, v: 'a' }, { t: 6000, v: 'b' }];
    assert.strictEqual(ctx.ingest({ t: 1000, v: 'late' }), false);
    assert.deepStrictEqual(plain(ctx.S.samples), [{ t: 1000, v: 'a' }, { t: 6000, v: 'b' }]);
  });

  it('ingest drops held samples at or after a sample 5001 ms older, and keeps that sample', () => {
    const clock = { t: 777 };
    const ctx = loadChartRegions(clock);
    ctx.S.samples = [{ t: 1000, v: 'a' }, { t: 4000, v: 'b' }, { t: 4999, v: 'held' }, { t: 10000, v: 'c' }];
    ctx.S.dirty = false;
    assert.strictEqual(ctx.ingest({ t: 4999, v: 'clock' }), true);
    assert.deepStrictEqual(plain(ctx.S.samples), [{ t: 1000, v: 'a' }, { t: 4000, v: 'b' }, { t: 4999, v: 'clock' }]);
    assert.strictEqual(ctx.S.lastSampleAt, 777);
    assert.strictEqual(ctx.S.dirty, true);
  });

  it('ingest replaces the newest sample when the t is the same', () => {
    const ctx = loadChartRegions({ t: 0 });
    ctx.S.samples = [{ t: 1000, v: 1 }, { t: 2000, v: 2 }];
    assert.strictEqual(ctx.ingest({ t: 2000, v: 'new' }), true);
    assert.deepStrictEqual(plain(ctx.S.samples), [{ t: 1000, v: 1 }, { t: 2000, v: 'new' }]);
  });

  it('setHistory replaces the whole buffer', () => {
    const ctx = loadChartRegions({ t: 0 });
    ctx.S.samples = [{ t: 1, v: 'old' }];
    ctx.setHistory([{ t: 10, v: 1 }, { t: 20, v: 2 }]);
    assert.deepStrictEqual(plain(ctx.S.samples), [{ t: 10, v: 1 }, { t: 20, v: 2 }]);
  });

  it('setHistory keeps the later entry when two entries have the same t', () => {
    const ctx = loadChartRegions({ t: 0 });
    ctx.setHistory([{ t: 10, v: 'first' }, { t: 10, v: 'second' }]);
    assert.deepStrictEqual(plain(ctx.S.samples), [{ t: 10, v: 'second' }]);
  });

  it('setHistory gives an empty buffer for a value that is not an array', () => {
    const ctx = loadChartRegions({ t: 0 });
    for (const value of ['nope', null, { t: 5 }]) {
      ctx.setHistory(value);
      assert.deepStrictEqual(plain(ctx.S.samples), []);
    }
  });

  it('setHistory ignores a step back of up to 5000 ms', () => {
    const ctx = loadChartRegions({ t: 0 });
    ctx.setHistory([{ t: 10000, v: 1 }, { t: 5000, v: 2 }]);
    assert.deepStrictEqual(plain(ctx.S.samples), [{ t: 10000, v: 1 }]);
  });

  it('setHistory drops what is at or after a step back of 5001 ms, and keeps the later entry', () => {
    const ctx = loadChartRegions({ t: 0 });
    ctx.setHistory([{ t: 1000, v: 'a' }, { t: 4999, v: 'held' }, { t: 10000, v: 'c' }, { t: 4999, v: 'new' }]);
    assert.deepStrictEqual(plain(ctx.S.samples), [{ t: 1000, v: 'a' }, { t: 4999, v: 'new' }]);
    ctx.setHistory([{ t: 10000, v: 1 }, { t: 4999, v: 2 }]);
    assert.deepStrictEqual(plain(ctx.S.samples), [{ t: 4999, v: 2 }]);
  });

  it('ttlTrim drops samples before the newest t less ttlS, and keeps the sample at that time', () => {
    const ctx = loadChartRegions({ t: 0 });
    ctx.S.ttlS = 10;
    ctx.S.samples = [{ t: 0 }, { t: 5000 }, { t: 10000 }, { t: 20000 }];
    ctx.ttlTrim();
    assert.deepStrictEqual(plain(ctx.S.samples), [{ t: 10000 }, { t: 20000 }]);
  });

  it('latestSample gives the newest sample, and null for an empty history', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.latestSample(), null);
    ctx.S.samples = [{ t: 1, v: 'a' }, { t: 2, v: 'b' }];
    assert.deepStrictEqual(plain(ctx.latestSample()), { t: 2, v: 'b' });
  });

  it('currentStatus is Reconnecting when not connected', () => {
    const ctx = loadChartRegions({ t: 5000 });
    assert.strictEqual(ctx.currentStatus(), 'Reconnecting');
  });

  it('currentStatus is Stalled when the last sample is over 3000 ms old', () => {
    const clock = { t: 3001 };
    const ctx = loadChartRegions(clock);
    ctx.S.connected = true;
    ctx.S.lastSampleAt = 0;
    assert.strictEqual(ctx.currentStatus(), 'Stalled');
  });

  it('currentStatus is Live at exactly 3000 ms', () => {
    const clock = { t: 3000 };
    const ctx = loadChartRegions(clock);
    ctx.S.connected = true;
    ctx.S.lastSampleAt = 0;
    assert.strictEqual(ctx.currentStatus(), 'Live');
  });
});

describe('stop: closed socket and status', () => {
  it('stoppedAfterClose: code 1001 is a stop, 1006 and 1000 are not', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.stoppedAfterClose(false, 1001, false), true);
    assert.strictEqual(ctx.stoppedAfterClose(false, 1006, false), false);
    assert.strictEqual(ctx.stoppedAfterClose(false, 1000, false), false);
  });

  it('stoppedAfterClose: asked for a stop is a stop, also with 1006', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.stoppedAfterClose(false, 1006, true), true);
  });

  it('stoppedAfterClose: an undefined code without a request is not a stop', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.stoppedAfterClose(false, undefined, false), false);
    assert.strictEqual(ctx.stoppedAfterClose(undefined, undefined, false), false);
  });

  it('stoppedAfterClose: a stop stays through a later 1006 close (a failed retry)', () => {
    const ctx = loadChartRegions({ t: 0 });
    let stopped = ctx.stoppedAfterClose(false, 1001, false);
    assert.strictEqual(stopped, true);
    stopped = ctx.stoppedAfterClose(stopped, 1006, false);
    assert.strictEqual(stopped, true);
  });

  it('stoppedAfterClose: a 1006 close without a request and without a stop before is not a stop', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.stoppedAfterClose(false, 1006, false), false);
  });

  it('currentStatus is Stopped when not connected and stopped', () => {
    const ctx = loadChartRegions({ t: 5000 });
    ctx.S.connected = false;
    ctx.S.stopped = true;
    assert.strictEqual(ctx.currentStatus(), 'Stopped');
  });

  it('currentStatus is Reconnecting when not connected and not stopped', () => {
    const ctx = loadChartRegions({ t: 5000 });
    ctx.S.connected = false;
    ctx.S.stopped = false;
    assert.strictEqual(ctx.currentStatus(), 'Reconnecting');
  });

  it('currentStatus is Stalled and Live as before when connected, whatever stopped says', () => {
    const clock = { t: 3001 };
    const ctx = loadChartRegions(clock);
    ctx.S.connected = true;
    ctx.S.stopped = true;
    ctx.S.lastSampleAt = 0;
    assert.strictEqual(ctx.currentStatus(), 'Stalled');
    clock.t = 3000;
    assert.strictEqual(ctx.currentStatus(), 'Live');
  });

  it('stopFailureAction: a failed stop with the socket open shows the error, with it closed the dialog closes', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.stopFailureAction(true), 'error');
    assert.strictEqual(ctx.stopFailureAction(false), 'close');
  });
});

describe('bucketing', () => {
  it('bucketMax keeps the largest value of each bucket and skips nulls', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.deepStrictEqual(plain(ctx.bucketMax([[0, 1], [1, 5], [2, null], [9, 2]], 0, 10, 2)), [5, 2]);
  });

  it('bucketMax gives null for an empty bucket or an all-null bucket', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.deepStrictEqual(plain(ctx.bucketMax([[0, 1]], 0, 10, 2)), [1, null]);
    assert.deepStrictEqual(plain(ctx.bucketMax([[0, null]], 0, 10, 2)), [null, null]);
  });

  it('bucketMax ignores a value that is not finite', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.deepStrictEqual(plain(ctx.bucketMax([[0, Infinity], [1, 2]], 0, 10, 1)), [2]);
  });

  it('bucketCore fills each bucket and flags a bucket that holds an explicit null', () => {
    const ctx = loadChartRegions({ t: 0 });
    const items = [{ t: 0, v: 1 }, { t: 1, v: null }, { t: 5, v: 3 }, { t: 12, v: 9 }];
    const out = new Array(2);
    const nulls = [0, 0];
    const back = ctx.bucketCore(items, 0, items.length, 0, 10, 2, (s) => s.t, (s) => s.v, out, nulls);
    assert.strictEqual(back, out);
    assert.deepStrictEqual(plain(out), [1, 3]);
    assert.deepStrictEqual(plain(nulls), [1, 0]);
  });

  it('bucketCore gives nulls for an empty span', () => {
    const ctx = loadChartRegions({ t: 0 });
    const items = [{ t: 5, v: 3 }];
    const out = ctx.bucketCore(items, 0, items.length, 5, 5, 2, (s) => s.t, (s) => s.v, new Array(2), null);
    assert.deepStrictEqual(plain(out), [null, null]);
  });
});

describe('axes', () => {
  it('niceStep gives 1 for zero and rounds up to 1, 2, 2.5, 5 or 10 times a power of ten', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.niceStep(0), 1);
    assert.strictEqual(ctx.niceStep(-1), 1);
    assert.strictEqual(ctx.niceStep(3), 5);
    assert.strictEqual(ctx.niceStep(7), 10);
    assert.strictEqual(ctx.niceStep(2.2), 2.5);
  });

  it('scaleTop gives a top at least the largest value, and its step', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.deepStrictEqual(plain(ctx.scaleTop(0, 10)), { top: 10, step: 5 });
    assert.deepStrictEqual(plain(ctx.scaleTop(42, 10)), { top: 60, step: 20 });
  });

  it('tickDigits gives the decimals that show multiples of the step exactly', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.tickDigits(2.5), 1);
    assert.strictEqual(ctx.tickDigits(0.25), 2);
    assert.strictEqual(ctx.tickDigits(50), 0);
  });

  it('tickLabel shows the value with the decimals of the step', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.tickLabel(10, 5), '10');
    assert.strictEqual(ctx.tickLabel(2.5, 0.5), '2.5');
  });

  it('spanLabel gives seconds under a minute', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.spanLabel(45000, 3600), '45 s of 60 min');
    assert.strictEqual(ctx.spanLabel(59999, 3600), '59 s of 60 min');
  });

  it('tickStepFor gives 15 s with seconds up to 60 s, then 1 min, 3 min and 10 min by window', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.deepStrictEqual(plain(ctx.tickStepFor(60)), { stepMs: 15000, withSeconds: true });
    assert.deepStrictEqual(plain(ctx.tickStepFor(300)), { stepMs: 60000, withSeconds: false });
    assert.deepStrictEqual(plain(ctx.tickStepFor(900)), { stepMs: 180000, withSeconds: false });
    assert.deepStrictEqual(plain(ctx.tickStepFor(901)), { stepMs: 600000, withSeconds: false });
  });

  it('localOffsetMs is minus the zone offset of the instant, in ms', () => {
    const ctx = loadChartRegions({ t: 0 });
    for (const t of [Date.UTC(2026, 0, 15, 12), Date.UTC(2026, 6, 15, 12)]) {
      assert.strictEqual(ctx.localOffsetMs(t), zoneOffsetMs(t));
    }
  });

  it('axisTicks gives the instants in [t0, t1) whose local clock time is a multiple of the step', () => {
    const ctx = loadChartRegions({ t: 0 });
    const t0 = Date.UTC(2026, 5, 1, 0, 7, 0);
    const t1 = t0 + 3 * 3600000;
    for (const stepMs of [15000, 60000, 180000, 600000]) {
      const ticks = plain(ctx.axisTicks(t0, t1, stepMs));
      assert.ok(ticks.length > 0, `some ticks at ${stepMs} ms`);
      for (const t of ticks) {
        assert.ok(t >= t0 && t < t1, `${t} is in [t0, t1)`);
        assert.strictEqual((t + zoneOffsetMs(t)) % stepMs, 0, `${t} is on a local clock multiple of ${stepMs}`);
      }
      for (let i = 1; i < ticks.length; i++) {
        if (zoneOffsetMs(ticks[i]) === zoneOffsetMs(ticks[i - 1])) {
          assert.strictEqual(ticks[i] - ticks[i - 1], stepMs, `ticks ${i - 1} and ${i} are one step apart`);
        }
      }
      if (zoneOffsetMs(t0) === zoneOffsetMs(t1)) {
        assert.ok(ticks[0] - t0 < stepMs, 'no tick is missed at the start');
        assert.ok(t1 - ticks[ticks.length - 1] <= stepMs, 'no tick is missed at the end');
      }
    }
  });

  it('axisTicks excludes t1 and gives [] for an empty, reversed or zero-step range', () => {
    const ctx = loadChartRegions({ t: 0 });
    const step = 60000;
    const base = Date.UTC(2026, 5, 1, 0, 0, 0);
    const onTick = Math.ceil((base + zoneOffsetMs(base)) / step) * step - zoneOffsetMs(base);
    assert.deepStrictEqual(plain(ctx.axisTicks(onTick, onTick + step, step)), [onTick]);
    assert.deepStrictEqual(plain(ctx.axisTicks(onTick + 1, onTick + step, step)), []);
    assert.deepStrictEqual(plain(ctx.axisTicks(onTick, onTick, step)), []);
    assert.deepStrictEqual(plain(ctx.axisTicks(onTick + step, onTick, step)), []);
    assert.deepStrictEqual(plain(ctx.axisTicks(onTick, onTick + step, 0)), []);
  });
});

describe('line runs', () => {
  const xf = (i) => i * 10;
  const yf = (v) => v * 2;

  it('buildRuns starts a new run after a gap over gapLimit', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.deepStrictEqual(plain(ctx.buildRuns([1, null, null, null, 5], null, 5, 1, 2, xf, yf)), [[0, 2], [40, 10]]);
    assert.deepStrictEqual(plain(ctx.buildRuns([1, null, null, 3], null, 4, 1000, 1500, xf, yf)), [[0, 2], [30, 6]]);
  });

  it('buildRuns starts a new run at a null bucket that nulls flags', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.deepStrictEqual(plain(ctx.buildRuns([1, null, 3], [0, 1, 0], 3, 1, 100, xf, yf)), [[0, 2], [20, 6]]);
  });

  it('buildRuns keeps the run going for a gap of gapLimit or less, and across an unflagged null', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.deepStrictEqual(plain(ctx.buildRuns([1, null, 3], [0, 0, 0], 3, 1, 1, xf, yf)), [[0, 2, 20, 6]]);
    assert.deepStrictEqual(plain(ctx.buildRuns([1, null, null, 3], null, 4, 1000, 2000, xf, yf)), [[0, 2, 30, 6]]);
  });
});

describe('sample lookup', () => {
  const getV = (s) => s.v;

  it('firstAtOrAfter gives the first index whose t is at or after T, and 0 for an empty array', () => {
    const ctx = loadChartRegions({ t: 0 });
    const arr = [{ t: 1 }, { t: 3 }, { t: 5 }];
    assert.strictEqual(ctx.firstAtOrAfter([], 5), 0);
    assert.strictEqual(ctx.firstAtOrAfter(arr, 0), 0);
    assert.strictEqual(ctx.firstAtOrAfter(arr, 3), 1);
    assert.strictEqual(ctx.firstAtOrAfter(arr, 4), 2);
    assert.strictEqual(ctx.firstAtOrAfter(arr, 6), 3);
  });

  it('dataSpacingMs falls back to 1000 ms with no samples, and is never over 2500 ms', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.dataSpacingMs([], undefined), 1000);
    assert.strictEqual(ctx.dataSpacingMs([], 5000), 2500);
  });

  it('dataSpacingMs is the median recent gap, and never over 2500 ms', () => {
    const ctx = loadChartRegions({ t: 0 });
    const spaced = [{ t: 0 }, { t: 1000 }, { t: 2000 }, { t: 3000 }];
    assert.strictEqual(ctx.dataSpacingMs(spaced, 500), 1000);
    const wide = [{ t: 0 }, { t: 10000 }, { t: 20000 }];
    assert.strictEqual(ctx.dataSpacingMs(wide, 500), 2500);
    assert.strictEqual(ctx.dataSpacingMs(wide, 60000), 2500);
  });

  it('valueAtTime returns a numeric bucketVal as it is, and null for an empty array', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.valueAtTime(1000, 7.5, [], getV, 500, 1000), 7.5);
    assert.strictEqual(ctx.valueAtTime(1000, 0, [], getV, 500, 1000), 0);
    assert.strictEqual(ctx.valueAtTime(1000, null, [], getV, 500, 1000), null);
  });

  it('valueAtTime gives the nearest value within the tolerance, and null beyond it', () => {
    const ctx = loadChartRegions({ t: 0 });
    const arr = [{ t: 0, v: 10 }, { t: 1000, v: 20 }];
    assert.strictEqual(ctx.valueAtTime(900, null, arr, getV, 1000, 1000), 20);
    assert.strictEqual(ctx.valueAtTime(5000, null, [{ t: 0, v: 10 }], getV, 1000, 1000), null);
  });

  it('valueAtTime gives null in a real gap, and when an explicit null is nearer than any value', () => {
    const ctx = loadChartRegions({ t: 0 });
    assert.strictEqual(ctx.valueAtTime(5000, null, [{ t: 0, v: 1 }, { t: 10000, v: 2 }], getV, 1000, 1000), null);
    assert.strictEqual(ctx.valueAtTime(1000, null, [{ t: 0, v: 10 }, { t: 1000, v: null }], getV, 1000, 1000), null);
  });
});

describe('limits: text and keys', () => {
  it('fmtV gives a dash for null, a string, NaN and Infinity, and rounds to two decimals', () => {
    const ctx = loadLimitRegions();
    assert.strictEqual(ctx.fmtV(null), '-');
    assert.strictEqual(ctx.fmtV('5'), '-');
    assert.strictEqual(ctx.fmtV(NaN), '-');
    assert.strictEqual(ctx.fmtV(Infinity), '-');
    assert.strictEqual(ctx.fmtV(2), '2');
    assert.strictEqual(ctx.fmtV(1.236), '1.24');
  });

  it('fmtDur gives seconds under a minute, and minutes and seconds from a minute', () => {
    const ctx = loadLimitRegions();
    assert.strictEqual(ctx.fmtDur(0), '0 s');
    assert.strictEqual(ctx.fmtDur(59500), '1 min 0 s');
    assert.strictEqual(ctx.fmtDur(125000), '2 min 5 s');
  });

  it('levelWord and levelIcon give the word and the icon of crit and warn', () => {
    const ctx = loadLimitRegions();
    assert.strictEqual(ctx.levelWord('crit'), 'Critical');
    assert.strictEqual(ctx.levelIcon('crit'), '\u25C6');
    assert.strictEqual(ctx.levelWord('warn'), 'Warning');
    assert.strictEqual(ctx.levelIcon('warn'), '\u25B2');
  });

  it('hasKey is true for an own key whose value is undefined, and false for an inherited key', () => {
    const ctx = loadLimitRegions();
    assert.strictEqual(ctx.hasKey({ own: undefined }, 'own'), true);
    assert.strictEqual(ctx.hasKey(Object.create({ inherited: 1 }), 'inherited'), false);
  });
});

describe('limits: events', () => {
  it('evValid is true for an open event (end null) and for a closed one (end a number)', () => {
    const ctx = loadLimitRegions();
    assert.strictEqual(ctx.evValid(makeEv()), true);
    assert.strictEqual(ctx.evValid(makeEv({ end: 2000 })), true);
  });

  it('evValid is false for level info, a string id, a missing peak, an undefined end, and a null event', () => {
    const ctx = loadLimitRegions();
    const noPeak = makeEv();
    delete noPeak.peak;
    assert.strictEqual(ctx.evValid(makeEv({ level: 'info' })), false);
    assert.strictEqual(ctx.evValid(makeEv({ id: '1' })), false);
    assert.strictEqual(ctx.evValid(noPeak), false);
    assert.strictEqual(ctx.evValid(makeEv({ end: undefined })), false);
    assert.strictEqual(ctx.evValid(null), false);
  });

  it('copyEv copies the own keys and not the inherited keys, and a change to the copy leaves the input unchanged', () => {
    const ctx = loadLimitRegions();
    const input = Object.assign(Object.create({ inherited: 'yes' }), makeEv({ end: 2000 }));
    const copy = ctx.copyEv(input);
    assert.deepStrictEqual(Object.keys(copy).sort(), Object.keys(input).sort());
    assert.deepStrictEqual(plain(copy), makeEv({ end: 2000 }));
    copy.level = 'crit';
    assert.strictEqual(input.level, 'warn');
  });

  it('evOrder puts the earlier start first, and the lower id first for equal starts', () => {
    const ctx = loadLimitRegions();
    const early = makeEv({ id: 9, start: 1000 });
    const late = makeEv({ id: 1, start: 2000 });
    assert.deepStrictEqual([late, early].sort(ctx.evOrder).map((e) => e.id), [9, 1]);
    const high = makeEv({ id: 2, start: 5000 });
    const low = makeEv({ id: 1, start: 5000 });
    assert.deepStrictEqual([high, low].sort(ctx.evOrder).map((e) => e.id), [1, 2]);
  });

  it('evMerge replaces an event with the same id by the incoming one', () => {
    const ctx = loadLimitRegions();
    const old = [makeEv({ id: 1, level: 'warn', start: 1000 }), makeEv({ id: 2, start: 2000 })];
    const incoming = [makeEv({ id: 1, level: 'crit', start: 1000, peak: 9 })];
    assert.deepStrictEqual(plain(ctx.evMerge(old, incoming, false)), [
      makeEv({ id: 1, level: 'crit', start: 1000, peak: 9 }),
      makeEv({ id: 2, start: 2000 }),
    ]);
  });

  it('evMerge skips an invalid incoming event', () => {
    const ctx = loadLimitRegions();
    const old = [makeEv({ id: 1, start: 1000 })];
    const incoming = [null, makeEv({ id: 3, level: 'info' }), makeEv({ id: 4, end: undefined })];
    assert.deepStrictEqual(plain(ctx.evMerge(old, incoming, false)), [makeEv({ id: 1, start: 1000 })]);
  });

  it('evMerge with reset true drops the old list', () => {
    const ctx = loadLimitRegions();
    const old = [makeEv({ id: 1, start: 1000 }), makeEv({ id: 2, start: 2000 })];
    assert.deepStrictEqual(plain(ctx.evMerge(old, [makeEv({ id: 5, start: 500 })], true)), [makeEv({ id: 5, start: 500 })]);
  });

  it('evMerge gives the result sorted by evOrder, and leaves the input unchanged', () => {
    const ctx = loadLimitRegions();
    const old = [makeEv({ id: 2, start: 2000 })];
    const incoming = [makeEv({ id: 7, start: 3000 }), makeEv({ id: 6, start: 1000 })];
    const before = JSON.stringify([old, incoming]);
    assert.deepStrictEqual(plain(ctx.evMerge(old, incoming, false)).map((e) => e.id), [6, 2, 7]);
    assert.strictEqual(JSON.stringify([old, incoming]), before);
  });

  it('evTrim keeps a closed event exactly ttlS * 1000 ms old, drops one 1 ms older, and always keeps an open event', () => {
    const ctx = loadLimitRegions();
    const nowT = 100000;
    const open = makeEv({ id: 1, start: 1000, end: null });
    const atLimit = makeEv({ id: 2, end: nowT - 60 * 1000 });
    const justOver = makeEv({ id: 3, end: nowT - 60 * 1000 - 1 });
    assert.deepStrictEqual(plain(ctx.evTrim([open, atLimit, justOver], nowT, 60)).map((e) => e.id), [1, 2]);
  });

  it('pinBest gives the critical event over a later warning, in either order of ids', () => {
    const ctx = loadLimitRegions();
    const byId = { 1: makeEv({ id: 1, level: 'crit', start: 1000 }), 2: makeEv({ id: 2, level: 'warn', start: 5000 }) };
    assert.strictEqual(ctx.pinBest(byId, [2, 1]), 1);
    assert.strictEqual(ctx.pinBest(byId, [1, 2]), 1);
  });

  it('pinBest gives the later start when the levels are the same', () => {
    const ctx = loadLimitRegions();
    const byId = { 1: makeEv({ id: 1, level: 'warn', start: 1000 }), 2: makeEv({ id: 2, level: 'warn', start: 2000 }) };
    assert.strictEqual(ctx.pinBest(byId, [1, 2]), 2);
    assert.strictEqual(ctx.pinBest(byId, [2, 1]), 2);
  });

  it('pinBest gives the id listed first when the starts are equal', () => {
    const ctx = loadLimitRegions();
    const byId = { 1: makeEv({ id: 1, level: 'warn', start: 1000 }), 2: makeEv({ id: 2, level: 'warn', start: 1000 }) };
    assert.strictEqual(ctx.pinBest(byId, [2, 1]), 2);
    assert.strictEqual(ctx.pinBest(byId, [1, 2]), 1);
  });

  it('pinBest skips missing ids, and gives null when there is no event', () => {
    const ctx = loadLimitRegions();
    assert.strictEqual(ctx.pinBest({ 1: makeEv({ id: 1 }) }, [99, 1]), 1);
    assert.strictEqual(ctx.pinBest({}, [99]), null);
    assert.strictEqual(ctx.pinBest({}, []), null);
  });
});

describe('limits: pins, labels and scale', () => {
  it('clusterPins merges pins 5 px apart, joins their ids, and keeps the first pin x and y', () => {
    const ctx = loadLimitRegions();
    const out = plain(ctx.clusterPins([makePin(100, 50, 'warn', [1]), makePin(103, 54, 'warn', [2])], 10));
    assert.deepStrictEqual(out, [{ x: 100, y: 50, level: 'warn', ids: [1, 2] }]);
  });

  it('clusterPins merges pins exactly 10 px apart in x, and keeps pins 11 px apart', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.clusterPins([makePin(100, 50, 'warn', [1]), makePin(110, 50, 'warn', [2])], 10)),
      [{ x: 100, y: 50, level: 'warn', ids: [1, 2] }]);
    assert.deepStrictEqual(plain(ctx.clusterPins([makePin(100, 50, 'warn', [1]), makePin(111, 50, 'warn', [2])], 10)),
      [{ x: 100, y: 50, level: 'warn', ids: [1] }, { x: 111, y: 50, level: 'warn', ids: [2] }]);
  });

  it('clusterPins makes a cluster critical when one of its pins is critical', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.clusterPins([makePin(100, 50, 'warn', [1]), makePin(103, 50, 'crit', [2])], 10)),
      [{ x: 100, y: 50, level: 'crit', ids: [1, 2] }]);
    assert.deepStrictEqual(plain(ctx.clusterPins([makePin(100, 50, 'crit', [1]), makePin(103, 50, 'warn', [2])], 10)),
      [{ x: 100, y: 50, level: 'crit', ids: [1, 2] }]);
  });

  it('placeLabels puts the label of one line above it', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.placeLabels([{ y: 50 }], 0, 200, 16)), [34]);
  });

  it('placeLabels stacks the labels of two lines at the same y', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.placeLabels([{ y: 50 }, { y: 50 }], 0, 200, 16)), [34, 50]);
  });

  it('placeLabels moves labels up when the lines are near the bottom', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.placeLabels([{ y: 100 }, { y: 105 }], 0, 110, 16)), [78, 94]);
  });

  it('placeLabels gives [] with no lines', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.placeLabels([], 0, 200, 16)), []);
  });

  it('scaleWithLines grows the top to 150 for a line within twice the data', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.scaleWithLines(100, 0, [150])), { top: 150, step: 50, ticks: [0, 50, 100, 150], drawn: [true] });
  });

  it('scaleWithLines keeps the top at 100 for a line over twice the data, and does not draw it', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.scaleWithLines(100, 0, [250])), { top: 100, step: 50, ticks: [0, 50, 100], drawn: [false] });
  });

  it('scaleWithLines gives top 10 and step 5 from minTop when there is no data', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.scaleWithLines(0, 10, [])), { top: 10, step: 5, ticks: [0, 5, 10], drawn: [] });
  });
});

describe('limits: lines, sound and diff', () => {
  it('limitLinesFor gives the warning line, then the critical line, of an enabled metric on cLat', () => {
    const ctx = loadLimitRegions();
    const cfg = { ping_internet: { enabled: true, warn: 50, crit: 100 } };
    assert.deepStrictEqual(plain(ctx.limitLinesFor('cLat', cfg, { game: false })), [
      { mid: 'ping_internet', level: 'warn', value: 50, text: 'internet warn 50' },
      { mid: 'ping_internet', level: 'crit', value: 100, text: 'internet crit 100' },
    ]);
  });

  it('limitLinesFor gives the match line only while the game series is shown', () => {
    const ctx = loadLimitRegions();
    const cfg = { ping_game: { enabled: true, warn: 30, crit: null } };
    assert.deepStrictEqual(plain(ctx.limitLinesFor('cLat', cfg, { game: true })), [
      { mid: 'ping_game', level: 'warn', value: 30, text: 'match warn 30' },
    ]);
    assert.deepStrictEqual(plain(ctx.limitLinesFor('cLat', cfg, { game: false })), []);
  });

  it('limitLinesFor gives [] for a disabled metric', () => {
    const ctx = loadLimitRegions();
    const cfg = { ping_internet: { enabled: false, warn: 50, crit: 100 } };
    assert.deepStrictEqual(plain(ctx.limitLinesFor('cLat', cfg, { game: true })), []);
  });

  it('limitLinesFor gives only the critical line when the warning is null', () => {
    const ctx = loadLimitRegions();
    const cfg = { ping_internet: { enabled: true, warn: null, crit: 100 } };
    assert.deepStrictEqual(plain(ctx.limitLinesFor('cLat', cfg, { game: true })), [
      { mid: 'ping_internet', level: 'crit', value: 100, text: 'internet crit 100' },
    ]);
  });

  it('limitLinesFor gives [] for an unknown canvas id or for null settings', () => {
    const ctx = loadLimitRegions();
    const cfg = { ping_internet: { enabled: true, warn: 50, crit: 100 } };
    assert.deepStrictEqual(plain(ctx.limitLinesFor('cNoSuchChart', cfg, { game: true })), []);
    assert.deepStrictEqual(plain(ctx.limitLinesFor('cLat', null, { game: true })), []);
  });

  it('limitLinesFor gives [] when the warning and the critical are not numbers', () => {
    const ctx = loadLimitRegions();
    const cfg = { ping_internet: { enabled: true, warn: 'bad', crit: 'bad' } };
    assert.deepStrictEqual(plain(ctx.limitLinesFor('cLat', cfg, { game: true })), []);
  });

  it('soundWants is true for warn in all mode, for crit only in crit mode, and never in off mode', () => {
    const ctx = loadLimitRegions();
    assert.strictEqual(ctx.soundWants('all', 'warn'), true);
    assert.strictEqual(ctx.soundWants('crit', 'crit'), true);
    assert.strictEqual(ctx.soundWants('crit', 'warn'), false);
    assert.strictEqual(ctx.soundWants('off', 'crit'), false);
    assert.strictEqual(ctx.soundWants('off', 'warn'), false);
  });

  it('beepAllowed is true for a gap of 5000 ms and false for a gap of 4999 ms', () => {
    const ctx = loadLimitRegions();
    assert.strictEqual(ctx.beepAllowed(5000, 0), true);
    assert.strictEqual(ctx.beepAllowed(4999, 0), false);
  });

  it('diffLimits gives {} for equal settings', () => {
    const ctx = loadLimitRegions();
    const settings = { ping_internet: { enabled: true, warn: 50, crit: 100, for_s: 5, clear_margin: 10 } };
    const fields = { ping_internet: { enabled: true, warn: 50, crit: 100, for_s: 5, clear_margin: 10 } };
    assert.deepStrictEqual(plain(ctx.diffLimits(settings, fields)), {});
  });

  it('diffLimits gives only the changed field of a metric', () => {
    const ctx = loadLimitRegions();
    const settings = { ping_internet: { enabled: true, warn: 50, crit: 100, for_s: 5, clear_margin: 10 } };
    const fields = { ping_internet: { enabled: true, warn: 60, crit: 100, for_s: 5, clear_margin: 10 } };
    assert.deepStrictEqual(plain(ctx.diffLimits(settings, fields)), { ping_internet: { warn: 60 } });
  });

  it('diffLimits gives all the given fields of a metric missing from the settings', () => {
    const ctx = loadLimitRegions();
    const full = { ping_router: { enabled: true, warn: 20, crit: null, for_s: 0, clear_margin: 5 } };
    assert.deepStrictEqual(plain(ctx.diffLimits({}, full)), full);
    const partial = { ping_router: { enabled: true, warn: 20 } };
    assert.deepStrictEqual(plain(ctx.diffLimits({}, partial)), partial);
  });
});

describe('limits: errors', () => {
  it('limitErrors gives [] for a valid row', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.limitErrors(LIMIT_META, makeRow({ warn: 50, crit: 80, for_s: 5, clear_margin: 10 }))), []);
  });

  it('limitErrors says the warning is required when it is null', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.limitErrors(LIMIT_META, makeRow({ warn: null }))), ['Warning is required.']);
  });

  it('limitErrors says the warning must be a number when it is bad', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.limitErrors(LIMIT_META, makeRow({ warn: 'bad' }))), ['Warning must be a number.']);
  });

  it('limitErrors gives the range when the warning is out of range', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.limitErrors(LIMIT_META, makeRow({ warn: 150 }))), ['Warning must be from 0 to 100 %.']);
  });

  it('limitErrors says critical must be greater than warning for an above limit when they are equal', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.limitErrors(LIMIT_META, makeRow({ warn: 50, crit: 50 }))),
      ['For an above limit, critical must be greater than warning, or empty.']);
  });

  it('limitErrors gives the range when the critical is out of range', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.limitErrors(LIMIT_META, makeRow({ warn: 50, crit: 120 }))),
      ['Critical must be from 0 to 100 %, or empty for none.']);
  });

  it('limitErrors says the critical must be a number when it is bad', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.limitErrors(LIMIT_META, makeRow({ warn: 50, crit: 'bad' }))),
      ['Critical must be a number, or empty for none.']);
  });

  it('limitErrors gives the hold range when hold is over 60 seconds', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.limitErrors(LIMIT_META, makeRow({ for_s: 61 }))), ['Hold must be from 0 to 60 seconds.']);
  });

  it('limitErrors gives the clear margin range when the margin is over the span', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.limitErrors(LIMIT_META, makeRow({ clear_margin: 101 }))), ['Clear margin must be from 0 to 100 %.']);
  });

  it('limitErrors says critical must be less than warning for a below limit with critical above warning', () => {
    const ctx = loadLimitRegions();
    const below = Object.assign({}, LIMIT_META, { direction: 'below' });
    assert.deepStrictEqual(plain(ctx.limitErrors(below, makeRow({ warn: 50, crit: 60 }))),
      ['For a below limit, critical must be less than warning, or empty.']);
  });

  it('limitErrors says a drop limit has no critical value', () => {
    const ctx = loadLimitRegions();
    const drop = Object.assign({}, LIMIT_META, { direction: 'drop' });
    assert.deepStrictEqual(plain(ctx.limitErrors(drop, makeRow({ warn: 50, crit: 20 }))),
      ['A drop limit has no critical value. Leave it empty.']);
  });

  it('limitErrors gives the range without a unit when the meta has none', () => {
    const ctx = loadLimitRegions();
    const noUnit = { min: 0, max: 100, direction: 'above' };
    assert.deepStrictEqual(plain(ctx.limitErrors(noUnit, makeRow({ warn: 150 }))), ['Warning must be from 0 to 100.']);
  });
});

describe('limits: region and DOM check', () => {
  it('the loader runs the four regions in one context, with the names from outside them defined', () => {
    const ctx = loadLimitRegions();
    for (const name of ['isNum', 'niceStep', 'scaleTop', 'hasKey', 'fmtV', 'limitErrors', 'throttleChips']) {
      assert.equal(typeof ctx[name], 'function', `${name} is a function in the context`);
    }
  });

  it('the context defines no document, window or navigator, nor any other page name (typeof is undefined)', () => {
    const ctx = loadLimitRegions();
    for (const name of ['document', 'window', 'navigator', 'localStorage', 'nowMs', 'S', 'LIM', 'loadLS', 'saveLS', '$']) {
      assert.strictEqual(vm.runInContext(`typeof ${name}`, ctx), 'undefined', name);
    }
  });

  it('the DOM check finds nothing in the limits region as it is in the page', () => {
    assert.deepStrictEqual(domTokens(cutRegion(readPage(), 'limits pure')), []);
  });

  it('the DOM check finds nothing in the throttle region as it is in the page', () => {
    assert.deepStrictEqual(domTokens(cutRegion(readPage(), 'throttle chips')), []);
  });

  it('the DOM check reports document in a copy of the limits region with var x = document.title added', () => {
    assert.deepStrictEqual(domTokens(limitsRegionWith('var x = document.title;')), ['document']);
  });

  it('the DOM check keeps a // inside a string, removes a // comment, and reports the $ character', () => {
    assert.deepStrictEqual(domTokens("var u = 'http://example.test/'; var d = document;"), ['document']);
    assert.deepStrictEqual(domTokens("var u = 'http://example.test/'; // document"), []);
    assert.deepStrictEqual(domTokens('var y = $(id); // window'), ['$']);
  });
});

describe('throttle chips', () => {
  it('a value that is not an array gives one neutral dash chip', () => {
    const ctx = loadLimitRegions();
    for (const value of ['nope', null, { length: 1 }]) {
      assert.deepStrictEqual(plain(ctx.throttleChips(value, 50)), [{ alert: false, text: '-', title: '' }]);
    }
  });

  it('an empty list gives one neutral None chip', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.throttleChips([], 50)), [{ alert: false, text: 'None', title: '' }]);
  });

  it('idle gives a neutral Idle chip', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.throttleChips(['idle'], 50)), [{ alert: false, text: 'Idle', title: '' }]);
  });

  it('sw_thermal at util 50 and at util 30 is an alert with the text Software thermal', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.throttleChips(['sw_thermal'], 50)), [{ alert: true, text: 'Software thermal', title: '' }]);
    assert.deepStrictEqual(plain(ctx.throttleChips(['sw_thermal'], 30)), [{ alert: true, text: 'Software thermal', title: '' }]);
  });

  it('sw_thermal at util 29.9 is neutral, marked idle, with the idle flag title', () => {
    const ctx = loadLimitRegions();
    const chips = plain(ctx.throttleChips(['sw_thermal'], 29.9));
    assert.deepStrictEqual(chips, [{ alert: false, text: 'Software thermal (idle)', title: ctx.IDLE_FLAG_TITLE }]);
    assert.strictEqual(chips[0].title, ctx.IDLE_FLAG_TITLE);
  });

  it('sw_thermal with util null or x is neutral, marked load unknown', () => {
    const ctx = loadLimitRegions();
    for (const util of [null, 'x']) {
      assert.deepStrictEqual(plain(ctx.throttleChips(['sw_thermal'], util)),
        [{ alert: false, text: 'Software thermal (load unknown)', title: ctx.IDLE_FLAG_TITLE }]);
    }
  });

  it('power_cap is never an alert, at any util', () => {
    const ctx = loadLimitRegions();
    for (const util of [100, 50, 30, 29.9, 0, null, 'x']) {
      assert.deepStrictEqual(plain(ctx.throttleChips(['power_cap'], util)), [{ alert: false, text: 'Power cap', title: '' }]);
    }
  });

  it('hw_thermal, hw_slowdown and power_brake are alerts at util 30, as sw_thermal is', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.throttleChips(['hw_thermal'], 30)), [{ alert: true, text: 'Hardware thermal', title: '' }]);
    assert.deepStrictEqual(plain(ctx.throttleChips(['hw_slowdown'], 30)), [{ alert: true, text: 'Hardware slowdown', title: '' }]);
    assert.deepStrictEqual(plain(ctx.throttleChips(['power_brake'], 30)), [{ alert: true, text: 'Power brake', title: '' }]);
  });

  it('an unknown name is shown as itself, also a name that only an object inherits', () => {
    const ctx = loadLimitRegions();
    assert.deepStrictEqual(plain(ctx.throttleChips(['made_up'], 50)), [{ alert: false, text: 'made_up', title: '' }]);
    assert.deepStrictEqual(plain(ctx.throttleChips(['toString'], 50)), [{ alert: false, text: 'toString', title: '' }]);
  });
});

module.exports = { cutRegion, plain, readPage };
