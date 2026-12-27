import { test } from 'node:test';
import assert from 'node:assert/strict';
import { planLiveLayout } from '../src/liveTranscriptLayout';
import { projectTranscript } from '../src/transcriptRender';
const rows = (parts: string[], speakers: (string | null)[] = []) =>
  projectTranscript({
    text: parts.join(''),
    utterances: parts.map((text, i) => ({
      id: null,
      text,
      speaker_id: speakers[i] ?? null,
      start_ms: null,
      end_ms: null,
      definite: true,
      words: [],
    })),
  }).rows;
test('same content tail split/merge preserves a single display paragraph and genuine speaker changes', () => {
  const initial = planLiveLayout(undefined, rows(['历史', '活动文字']), 'a');
  const split = planLiveLayout(initial, rows(['历史', '活动', '文字']), 'a');
  assert.equal(split.rows.length, 2);
  assert.equal(split.rows[1].u.text, '活动文字');
  assert.equal(split.rows[1].sourceIndex, 1);
  const speaker = planLiveLayout(split, rows(['历史', '活动', '文字'], [null, 'a', 'b']), 'a');
  assert.equal(speaker.rows.length, 3);
  assert.deepEqual(
    speaker.rows.slice(1).map((r) => r.u.speaker_id),
    ['a', 'b'],
  );
});
test('confirmed history stays revisable and canonical corrections are immediate', () => {
  const initial = planLiveLayout(undefined, rows(['历史', '尾部']), 'a');
  const revised = planLiveLayout(initial, rows(['新正文', '实际纠正']), 'a');
  assert.equal(revised.rows.map((r) => r.u.text).join(''), '新正文实际纠正');
  assert.equal(revised.start, 0);
  const empty = planLiveLayout(revised, [], 'a');
  assert.deepEqual(empty.rows, []);
  const other = planLiveLayout(empty, rows(['新会话']), 'b');
  assert.equal(other.start, 0);
});
test('provider id completion does not remount source positions', () => {
  const before = rows(['正文']);
  const after = projectTranscript({
    text: '正文',
    utterances: [{ ...before[0].u, id: 'provider-new-id' }],
  }).rows;
  assert.equal(before[0].key, after[0].key);
  assert.equal(after[0].u.id, 'provider-new-id');
});

test('unrelated canonical replacements and empty recovery retain actual paragraph boundaries', () => {
  const initial = planLiveLayout(undefined, rows(['第一历史', '第二历史', '旧尾']), 'a');
  const short = planLiveLayout(initial, rows(['全新短稿']), 'a');
  const empty = planLiveLayout(short, [], 'a');
  const restored = planLiveLayout(empty, rows(['第一历史', '第二历史', '新尾']), 'a');
  assert.equal(restored.rows.length, 3);
  const stable = planLiveLayout(restored, rows(['第一历史', '第二历史', '新尾']), 'a');
  assert.equal(stable.rows.length, 3);
});
