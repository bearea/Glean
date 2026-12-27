import { test } from 'node:test';
import assert from 'node:assert/strict';
import { sameLiveUtterance } from '../src/transcriptRender';
import type { Utterance } from '../src/api';
const row: Utterance = {
  id: 'one',
  text: '保留原稿',
  speaker_id: 'speaker',
  start_ms: 0,
  end_ms: 100,
  definite: true,
  words: [{ text: '原稿', start_ms: 0, end_ms: 100 }],
};
test('live row equality accepts complete recreated snapshots, but never freezes corrected definite rows', () => {
  assert.equal(sameLiveUtterance(row, structuredClone(row)), true);
  for (const patch of [
    { id: 'two' },
    { text: '修订原稿' },
    { speaker_id: null },
    { speaker_id: 'other' },
    { start_ms: null },
    { start_ms: 1 },
    { end_ms: 200 },
    { definite: false },
  ])
    assert.equal(sameLiveUtterance(row, { ...row, ...patch }), false, JSON.stringify(patch));
  const correctedWords = { ...row, words: [{ text: '原稿', start_ms: 25, end_ms: 75 }] };
  assert.equal(sameLiveUtterance(row, correctedWords), true);
  assert.equal(correctedWords.words[0].start_ms, 25); // Comparison never mutates/discards final word data.
});
