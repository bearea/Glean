import test from 'node:test';
import assert from 'node:assert/strict';
import { transcriptScrollAnchors, interpolateTranscriptScroll } from '../src/transcriptPosition';
import { groupTranscriptRows } from '../src/transcriptGroups';
const rows = groupTranscriptRows(
  [
    {
      key: 'a',
      sourceIndex: 0,
      u: { text: '甲', speaker_id: 'a', start_ms: 1000, end_ms: 3000, definite: true, words: [] },
    },
    {
      key: 'b',
      sourceIndex: 1,
      u: { text: '乙', speaker_id: 'b', start_ms: 5000, end_ms: 8000, definite: true, words: [] },
    },
  ],
  new Map(),
);
test('document mapping advances continuously within a long paragraph instead of snapping to its center', () => {
  const anchors = transcriptScrollAnchors(
    rows,
    new Map([
      ['a', { top: 100, height: 400 }],
      ['b', { top: 600, height: 200 }],
    ]),
    50,
  );
  assert.deepEqual(anchors, [
    { time: 1000, offset: 50 },
    { time: 5000, offset: 550 },
    { time: 8000, offset: 750 },
  ]);
  assert.equal(interpolateTranscriptScroll(anchors, 1000), 50);
  assert.equal(interpolateTranscriptScroll(anchors, 2000), 175);
  assert.equal(interpolateTranscriptScroll(anchors, 3000), 300);
  assert.equal(interpolateTranscriptScroll(anchors, 4000), 425);
  assert.equal(interpolateTranscriptScroll(anchors, 6500), 650);
});
test('empty ranges and both time boundaries clamp without overscroll', () => {
  assert.equal(interpolateTranscriptScroll([], 1000), 0);
  const anchors = [
    { time: 1000, offset: 50 },
    { time: 3000, offset: 400 },
  ];
  assert.equal(interpolateTranscriptScroll(anchors, 0), 50);
  assert.equal(interpolateTranscriptScroll(anchors, 9000), 400);
});
test('missing geometry and out-of-order timestamps cannot reverse scrolling', () => {
  const source = [
    ...rows,
    { ...rows[0], key: 'backwards', u: { ...rows[0].u, start_ms: 2000, end_ms: 4000 } },
  ];
  const anchors = transcriptScrollAnchors(
    source,
    new Map([
      ['a', { top: 100, height: 100 }],
      ['b', { top: 300, height: 100 }],
      ['backwards', { top: 500, height: 100 }],
    ]),
    0,
  );
  assert.deepEqual(anchors, [
    { time: 1000, offset: 100 },
    { time: 5000, offset: 300 },
    { time: 8000, offset: 400 },
  ]);
});
