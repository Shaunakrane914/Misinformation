'use strict';
const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

async function run() {
  const modPath = pathToFileURL(path.resolve(__dirname, '../../frontend/edition/evidence-field.js')).href;
  const stage = await import(modPath);

  // URL normalization strips query/fragment and rejects unsafe schemes & credentials
  assert.equal(
    stage.normalizeSourceUrl('https://www.apple.com/newsroom/2026/11/q4/?utm_source=chatgpt.com#top'),
    'https://www.apple.com/newsroom/2026/11/q4/',
  );
  assert.equal(stage.normalizeSourceUrl('javascript:alert(1)'), '');
  assert.equal(stage.normalizeSourceUrl('https://user:pass@example.com/a'), '');
  assert.equal(stage.safeExternalUrl('javascript:alert(1)'), '');
  assert.equal(stage.safeExternalUrl('https://example.com/a?b=1'), 'https://example.com/a?b=1');

  const items = [
    { url: 'https://the-decoder.com/openai-ipo/?utm_source=test', title: 'OpenAI IPO' },
    { url: 'https://the-decoder.com/openai-ipo/', title: 'Duplicate URL ignored' },
    { url: 'https://the-decoder.com/codex-cloud/', title: 'Codex Cloud' },
    { url: 'https://openai.com/index/safety/', title: 'Safety update' },
    { url: 'javascript:alert(1)', title: 'Bad scheme' },
  ];

  // Pre-report state keeps every fetched item as 'fetched' (never invents qualification)
  const live = stage.classifySources(items, null);
  assert.equal(live.hasReport, false);
  assert.equal(live.rows.length, 3);
  assert(live.rows.every((r) => r.status === 'fetched'));

  // Post-report state cross-references real observations and retained records
  const report = {
    unified_report: {
      processing_notes: {
        task_answer: {
          observations: [
            { source_url: 'https://the-decoder.com/openai-ipo/', published_at: '2026-12-29T11:00:10Z', passage: 'Revenue focus.' },
            { source_url: 'https://the-decoder.com/openai-ipo/?ref=2', published_at: '2026-12-29T11:00:10Z', passage: 'IPO window.' },
          ],
        },
      },
      evidence: [
        { url: 'https://the-decoder.com/codex-cloud/', title: 'Codex Cloud', published_at: '2026-12-29T09:35:14Z', snippet: 'Browser previews.' },
      ],
    },
  };
  const graded = stage.classifySources(items, report);
  assert.equal(graded.hasReport, true);
  assert.equal(graded.rows.length, 3);
  assert.equal(graded.rows[0].status, 'qualified');
  assert.equal(graded.rows[0].citations, 2);
  assert.equal(graded.rows[0].excerpt, 'Revenue focus.');
  assert.equal(graded.rows[1].status, 'retained');
  assert.equal(graded.rows[2].status, 'filtered');

  // Layout groups by publisher deterministically (count desc, then hostname) and never drops articles
  const layout = stage.computeRadialLayout(graded.rows);
  assert.equal(layout.lanes.length, 2);
  assert.equal(layout.lanes[0].host, 'the-decoder.com');
  assert.equal(layout.lanes[0].count, 2);
  assert.equal(layout.lanes[1].host, 'openai.com');
  assert.equal(layout.nodes.length, 3);
  assert(layout.nodes[0].height > layout.nodes[1].height, 'Qualified bar taller than retained');
  assert(layout.nodes[1].height > layout.nodes[2].height, 'Retained bar taller than filtered');
  assert(layout.nodes.every((n) => Number.isFinite(n.x) && Number.isFinite(n.z)));

  // Overflow beyond MAX_NAMED_LANES groups cleanly into 'other' while keeping every article node
  const manyHosts = Array.from({ length: 20 }, (_, i) => ({
    url: `https://pub${String(i).padStart(2, '0')}.example/story`,
    title: `Story ${i}`,
  }));
  const overflowLayout = stage.computeRadialLayout(stage.classifySources(manyHosts, null).rows);
  assert.equal(overflowLayout.nodes.length, 20);
  assert(overflowLayout.lanes.some((l) => l.host === 'other'));

  // Camera pose navigates smoothly with scroll, focused source, lane, and reader tabs
  const pTop = stage.computeCameraPose({ phase: 'complete', scrollFrac: 0, wide: true });
  const pMid = stage.computeCameraPose({ phase: 'complete', scrollFrac: 0.5, wide: true });
  const pEnd = stage.computeCameraPose({ phase: 'complete', scrollFrac: 1, wide: true });
  assert.notEqual(pTop.yaw, pMid.yaw);
  assert.notEqual(pMid.dist, pEnd.dist);
  assert(pTop.targetX < 0, 'Desktop hero offsets 3D field onto open right half');

  const pFocus = stage.computeCameraPose({ phase: 'harvesting', focusedNode: layout.nodes[0], wide: true });
  assert(pFocus.dist < pTop.dist, 'Focusing a source brings the camera closer to its monolith');

  const pTrace = stage.computeCameraPose({ readerTab: 'Trace', wide: true });
  assert(pTrace.pitch > 1.1, 'Trace tab uses elevated plan view');
  const pMethod = stage.computeCameraPose({ readerTab: 'Method', wide: true });
  assert(pMethod.dist > pTrace.dist, 'Method tab pulls back to perimeter failed/unread ring');

  console.log('test_source_stage.js PASS');
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
