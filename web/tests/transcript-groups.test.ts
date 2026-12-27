import test from 'node:test';
import assert from 'node:assert/strict';
import { groupTranscriptRows, timelineBands } from '../src/transcriptGroups';
import type { DisplayUtterance } from '../src/transcriptRender';
function row(index: number, speaker: string | null, start = index * 1000): DisplayUtterance {
  return {
    key: String(index),
    sourceIndex: index,
    u: {
      speaker_id: speaker,
      text: '原始分段' + index,
      start_ms: start,
      end_ms: start + 800,
      definite: true,
      words: [],
    },
  };
}
test('adjacent identities group visually, unknown and detached rows break groups without changing originals', () => {
  const input = [
    row(0, 'a'),
    row(1, 'a'),
    row(2, 'b'),
    row(3, null),
    row(4, null),
    { ...row(5, 'b'), sourceIndex: null },
    row(6, 'b'),
  ];
  const original = structuredClone(input);
  assert.deepEqual(
    groupTranscriptRows(input, new Map()).map((r) => r.continuation),
    [false, true, false, false, false, false, false],
  );
  assert.deepEqual(input, original);
});
test('effective assignment overrides vendor identity, including explicit unknown', () => {
  const input = [row(0, 'a'), row(1, 'a'), row(2, 'a')];
  assert.deepEqual(
    groupTranscriptRows(
      input,
      new Map([
        [1, 'b'],
        [2, 'b'],
      ]),
    ).map((r) => r.continuation),
    [false, false, true],
  );
  assert.deepEqual(
    groupTranscriptRows(input, new Map([[1, null]])).map((r) => r.continuation),
    [false, false, false],
  );
});
test('timeline uses audio time, combines same-identity pauses and never merges across missing-time new identities', () => {
  const input = [
    row(0, 'a'),
    row(1, 'a'),
    { ...row(2, 'b'), u: { ...row(2, 'b').u, start_ms: null, end_ms: null } },
    row(3, 'b'),
  ];
  assert.deepEqual(timelineBands(groupTranscriptRows(input, new Map()), 5000), [
    { start: 0, end: 1800, tone: 0 },
    { start: 3000, end: 3800, tone: 2 },
  ]);
  assert.deepEqual(timelineBands(groupTranscriptRows(input, new Map()), 0), []);
});
test('timeline preserves every speaker boundary even during rapid back-and-forth', () => {
  const input = Array.from({ length: 550 }, (_, i) => row(i, String(i % 4))),
    grouped = groupTranscriptRows(input, new Map());
  assert.equal(grouped.length, 550);
  assert.equal(timelineBands(grouped, 550000).length, 550);
});

test('axis tone follows the visible group header rather than each continuation', () => {
  const grouped = groupTranscriptRows([row(0, 'a'), row(1, 'a'), row(2, 'b')], new Map());
  assert.deepEqual(
    timelineBands(grouped, 3000).map((b) => b.tone),
    [0, 2],
  );
});
