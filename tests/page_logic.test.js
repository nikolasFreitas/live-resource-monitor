// Page logic tests: runs the marked pure regions of the page script (the six chart, state and helper regions and the limits region) in a vm context, with Node's built-in test runner.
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

// A new vm context holding the six regions, run in file order. nowMs() returns clock.t, which a case sets to move time.
// Nothing else is stubbed: these regions use no DOM, canvas, storage or window.
function loadChartRegions(clock) {
  const page = readPage();
  const beginAt = (name) => page.indexOf(`// ---- ${name} BEGIN`);
  const ordered = CHART_REGIONS.slice().sort((a, b) => beginAt(a) - beginAt(b));
  const code = ordered.map((name) => cutRegion(page, name)).join('\n');
  const context = vm.createContext({ nowMs: () => clock.t });
  vm.runInContext(code, context);
  return context;
}

// The local clock offset of instant t in ms, from the zone in this test. The page's localOffsetMs is the one under test.
function zoneOffsetMs(t) {
  return -new Date(t).getTimezoneOffset() * 60000;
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

module.exports = { cutRegion, plain, readPage };
