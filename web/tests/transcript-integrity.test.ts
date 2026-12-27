import test from 'node:test';
import assert from 'node:assert/strict';
import { projectTranscript, transcriptBody } from '../src/transcriptRender';
import type { Utterance } from '../src/api';
const u = (
  text: string,
  speaker_id: string | null = null,
  extra: Partial<Utterance> = {},
): Utterance => ({
  text,
  speaker_id,
  start_ms: 8512,
  end_ms: 9000,
  definite: true,
  words: [],
  ...extra,
});
const joined = (value: ReturnType<typeof projectTranscript>) =>
  value.rows.map((row) => row.u.text).join('');
test('empty provider placeholder has no speaker card; source index and raw null remain intact', () => {
  const snapshot = { text: '前文后文', utterances: [u('前文', '0'), u(''), u('后文', null)] },
    before = structuredClone(snapshot);
  const p = projectTranscript(snapshot);
  assert.equal(joined(p), snapshot.text);
  assert.deepEqual(
    p.rows.map((row) => row.sourceIndex),
    [0, 2],
  );
  assert.equal(p.rows[1].u.speaker_id, null);
  assert.equal(p.rows[1].u.start_ms, 8512);
  assert.deepEqual(snapshot, before);
});
test('plain text uses full text only for explicit text input or absent turns', () => {
  for (const snapshot of [
    { text: '纯文本' },
    { text: '纯文本', input_kind: 'text', utterances: [] },
  ]) {
    const p = projectTranscript(snapshot);
    assert.equal(joined(p), '纯文本');
    assert.equal(p.rows[0].sourceIndex, null);
    assert.equal(p.rows[0].u.start_ms, null);
  }
});
test('explicit empty turns and text are authoritative, never restore words or full-text gaps', () => {
  for (const utterances of [
    [],
    [u('')],
    [u('', '0', { words: [{ text: '已撤回', start_ms: 4, end_ms: 8 }] })],
  ]) {
    const snapshot = { text: '旧全文不能补回', utterances },
      before = structuredClone(snapshot);
    assert.equal(projectTranscript(snapshot).rows.length, 0);
    assert.deepEqual(snapshot, before);
  }
  const p = projectTranscript({
    text: '开场甲撤回内容乙尾文',
    utterances: [u('甲', '0'), u('乙', '1')],
  });
  assert.equal(joined(p), '甲乙');
  assert.deepEqual(
    p.rows.map((r) => r.sourceIndex),
    [0, 1],
  );
});
test('missing row text does not turn word metadata into independent body', () => {
  const p = projectTranscript({
    utterances: [{ speaker_id: '0', words: [{ text: '不能恢复', start_ms: 4, end_ms: 8 }] }],
  });
  assert.equal(p.rows.length, 0);
});
test('duplicates align monotonically without collapsing repeated words', () => {
  const p = projectTranscript({ text: '哈，哈，哈。', utterances: [u('哈'), u('哈'), u('哈。')] });
  assert.equal(joined(p), '哈哈哈。');
  assert.equal(p.rows.length, 3);
});
test('different full text never replaces or precedes authoritative turns', () => {
  const p = projectTranscript({ text: '全文甲', utterances: [u('不同分段乙')] });
  assert.equal(p.fullText, '全文甲');
  assert.equal(joined(p), '不同分段乙');
});
test('full snapshot replacement and final revision do not retain superseded text or identity', () => {
  const a = projectTranscript({ text: '旧句', utterances: [u('旧句', null)] }),
    b = projectTranscript({ text: '修订新句', utterances: [u('修订新句', '0')] });
  assert.equal(joined(a), '旧句');
  assert.equal(joined(b), '修订新句');
  assert.equal(b.rows[0].u.speaker_id, '0');
  assert.equal(a.rows[0].key, b.rows[0].key);
});

test('canonical copy/count body does not duplicate conflict rows; omitted text uses literal rows', () => {
  assert.equal(transcriptBody({ text: '全文', utterances: [u('冲突分段')] }), '全文');
  assert.equal(transcriptBody({ text: '', utterances: [u('正文')] }), '');
  assert.equal(transcriptBody({ utterances: [u('正文')] }), '正文');
  const p = projectTranscript({ utterances: [{ text: '缺时间正文', words: [null, {}] }] });
  assert.equal(p.rows[0].u.start_ms, null);
  assert.equal(p.rows[0].u.end_ms, null);
  assert.equal(p.rows[0].u.speaker_id, null);
  assert.equal(joined(p), '缺时间正文');
});

test('punctuation-only full text remains visible; whitespace-only text creates no speaker turn', () => {
  for (const text of ['！？…', ' ！？… ']) {
    const p = projectTranscript({ text, input_kind: 'text', utterances: [] });
    assert.equal(joined(p), text);
    assert.equal(p.rows.length, 1);
    assert.equal(p.rows[0].sourceIndex, null);
  }
  const blank = projectTranscript({ text: ' \t\n', utterances: [] });
  assert.equal(blank.rows.length, 0);
});

test('completed file results are confirmed for display even without streaming definite flags', () => {
  const source = {
    is_final: true,
    text: '已完成',
    utterances: [u('已完成', '0', { definite: false })],
  };
  assert.equal(projectTranscript(source).rows[0].u.definite, true);
  assert.equal(source.utterances[0].definite, false);
  assert.equal(projectTranscript({ ...source, is_final: false }).rows[0].u.definite, false);
});

test('provisional correction clears the row and removal preserves remaining original indexes', () => {
  const first = {
    text: '历史啊错误',
    utterances: [
      u('历史', '0'),
      u('啊错误', '1', { definite: false, words: [{ text: '啊错误', start_ms: 4, end_ms: 8 }] }),
    ],
  };
  assert.equal(joined(projectTranscript(first)), '历史啊错误');
  const cleared = {
    ...first,
    text: '历史',
    utterances: [first.utterances[0], { ...first.utterances[1], text: '' }],
  };
  assert.equal(joined(projectTranscript(cleared)), '历史');
  assert.deepEqual(
    projectTranscript(cleared).rows.map((r) => r.sourceIndex),
    [0],
  );
  const next = {
    text: '历史新句',
    utterances: [first.utterances[0], { ...first.utterances[1], text: '' }, u('新句', '2')],
  };
  assert.deepEqual(
    projectTranscript(next).rows.map((r) => r.sourceIndex),
    [0, 2],
  );
  assert.equal(projectTranscript({ ...next, utterances: [] }).rows.length, 0);
});
