const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const file = (name) => fs.readFileSync(path.resolve(__dirname, '../../frontend/edition', name), 'utf8');
const uri = (source) => 'data:text/javascript;base64,' + Buffer.from(source).toString('base64');
async function run() {
  global.window = { escapeHtml: String };
  const { alignment } = await import(
    uri(file('snapshots.js').replace('./report.js', uri(file('report.js'))))
  );
  const record = (url, hash) => ({ url, raw: { captured_text_sha256: hash } });
  const left = [
    record('u', 'a'),
    record('v'),
    record('w', 'a'),
    record('x'),
    record('y'),
    record('y'),
    record(''),
  ];
  const right = [record('u', 'a'), record('v'), record('w', 'b'), record('z'), record('y'), record('')];
  const pairs = alignment(left, right);
  assert.deepEqual(
    pairs.map((x) => x.status),
    [
      'Same capture',
      'Shared URL',
      'Different capture',
      'Only in first',
      'Identity uncertain',
      'Identity uncertain',
      'Only in second',
      'Identity uncertain',
    ],
  );
  assert.equal(pairs.flatMap((p) => p.a).length, left.length);
  assert.equal(pairs.flatMap((p) => p.b).length, right.length);
}
run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
