// Run with node tests/frontend/test_signal_form.js
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

async function run() {
  const file = path.join(__dirname, '../../frontend/edition/signal-form.js');
  const { signalForm, topology, segments, sides, viewBasis } = await import(
    'data:text/javascript;base64,' + fs.readFileSync(file).toString('base64')
  );
  const { whole, cords } = topology();
  const width = sides + 1;
  for (const indices of [whole, cords]) {
    assert.equal(indices.length, segments * sides * 6);
    assert.ok(indices.every((n) => n < (segments + 1) * width));
  }
  const strand = (i) => Math.floor((i % width) / 16);
  assert.equal(new Set(cords.map(strand)).size, 6);
  for (let i = 0; i < cords.length; i += 3) {
    assert.equal(strand(cords[i]), strand(cords[i + 1]));
    assert.equal(strand(cords[i]), strand(cords[i + 2]));
  }
  const form = signalForm();
  for (const weights of [
    [1, 0, 0, 0],
    [0, 1, 0, 0],
    [0, 0, 1, 0],
    [0, 0, 0, 1],
    [0.4, 0.6, 0, 0],
    [0, 0, 0.75, 0.25],
  ]) {
    for (const spread of [0, 0.6, 1]) {
      const grid = form.update(12.7, weights, spread);
      assert.ok(grid.every(Number.isFinite));
      if (weights[0] === 1) {
        for (let j = 0; j < width * 4; j++) {
          assert.ok(
            Math.abs(grid[j] - grid[grid.length - width * 4 + j]) < 1e-5,
            'closed loop must meet at its seam',
          );
        }
      }
    }
  }
  const basis = viewBasis(2.8, 0.74, -0.129);
  for (let i = 0; i < 3; i++) {
    for (let j = 0; j < 3; j++) {
      let dot = 0;
      for (let k = 0; k < 3; k++) dot += basis[i * 3 + k] * basis[j * 3 + k];
      assert.ok(Math.abs(dot - Number(i === j)) < 1e-6);
    }
  }
}
run().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
