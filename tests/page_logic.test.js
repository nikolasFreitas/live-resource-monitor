// Page logic tests: runs the marked pure regions of the page script in a vm context, with Node's built-in test runner.
// A region runs between its markers, `// ---- <name> BEGIN` and `// ---- <name> END`, and the cut keeps both lines.
// Standard library only, no package file. Run from the project root: node --test tests/page_logic.test.js
// Called by tests/test_page_logic.py (PageLogicTest). Node is a development aid; without it that test is skipped.

const test = require('node:test');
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

module.exports = { cutRegion, plain, readPage };
