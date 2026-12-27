import { test } from 'node:test';
import assert from 'node:assert/strict';
import { planLiveTurns, LIVE_TURN_ROWS, LIVE_TURN_CHARACTERS } from '../src/liveTranscriptTurns';
import { groupTranscriptRows } from '../src/transcriptGroups';
import { projectTranscript } from '../src/transcriptRender';
const rows = (
  parts: {
    text: string;
    speaker?: string | null;
    definite?: boolean;
    start?: number;
    end?: number;
  }[],
) =>
  groupTranscriptRows(
    projectTranscript({
      utterances: parts.map((p, i) => ({
        id: 'source' + i,
        text: p.text,
        speaker_id: p.speaker === undefined ? '0' : p.speaker,
        definite: p.definite ?? true,
        start_ms: p.start ?? i * 1000,
        end_ms: p.end ?? (i + 1) * 1000,
        words: [],
      })),
    }).rows,
    new Map(),
  );
test('only an observed long gray window joins its confirmed fragments, bounded and source-exact', () => {
  const text = '长暂稿逐句确认。'.repeat(12),
    initial = planLiveTurns(undefined, rows([{ text, definite: false, end: 12000 }]), 'a');
  const after = rows(
    Array.from({ length: 12 }, (_, i) => ({
      text: text.slice(i * 8, i * 8 + 8),
      definite: i !== 11,
    })),
  );
  const plan = planLiveTurns(initial, after, 'a');
  assert.equal(plan.turns.length, 3);
  assert.equal(plan.turns[0].key, initial.turns[0].key);
  assert.equal(plan.turns.map((t) => t.text).join(''), text);
  assert.equal(plan.preserve, true);
  assert.deepEqual(
    plan.turns.flatMap((t) => t.rows.map((r) => r.sourceIndex)),
    Array.from({ length: 12 }, (_, i) => i),
  );
  assert.ok(plan.turns.every((t) => t.rows.length <= 4));
  assert.equal(plan.turns.at(-1)?.rows.at(-1)?.u.definite, false);
  assert.equal(planLiveTurns(plan, after, 'a').turns.length, 3);
});
test('normal meeting short sentences never combine, even for the same speaker', () => {
  const input = rows(Array.from({ length: 50 }, (_, i) => ({ text: '独立短句' + i })));
  assert.equal(planLiveTurns(undefined, input, 'a').turns.length, 50);
});
test('true speaker changes and unknown identities remain separate within a long gray window', () => {
  const initial = planLiveTurns(
    undefined,
    rows([{ text: '暂稿。'.repeat(30), definite: false, end: 6000 }]),
    'a',
  );
  const plan = planLiveTurns(
    initial,
    rows([
      { text: '甲', speaker: '0' },
      { text: '甲续', speaker: '0' },
      { text: '乙', speaker: '1' },
      { text: '甲回', speaker: '0' },
      { text: '未知一', speaker: null },
      { text: '未知二', speaker: null },
    ]),
    'a',
  );
  assert.deepEqual(
    plan.turns.map((t) => t.speaker),
    ['0', '1', '0', null, null],
  );
  assert.deepEqual(
    plan.turns.map((t) => t.text),
    ['甲甲续', '乙', '甲回', '未知一', '未知二'],
  );
});
test('corrections, empty snapshots, new sentences outside window and new sessions do not recover stale draft', () => {
  const before = planLiveTurns(
    undefined,
    rows([{ text: '旧暂稿'.repeat(30), definite: false, end: 3000 }]),
    'a',
  );
  const after = planLiveTurns(
    before,
    rows([{ text: '真正修订' }, { text: '新的一句', start: 4000, end: 5000 }]),
    'a',
  );
  assert.deepEqual(
    after.turns.map((t) => t.text),
    ['真正修订', '新的一句'],
  );
  assert.deepEqual(planLiveTurns(after, [], 'a').turns, []);
  assert.equal(
    planLiveTurns(after, rows([{ text: '独立' }, { text: '短句' }]), 'b').turns.length,
    2,
  );
});
test('no valid time means no inferred origin, long history stays bounded and native long row is not truncated', () => {
  const input = rows(Array.from({ length: 1500 }, () => ({ text: '正常短句。' }))),
    plan = planLiveTurns(undefined, input, 'a');
  assert.equal(plan.turns.length, 1500);
  const large = '长'.repeat(3000);
  assert.equal(
    planLiveTurns(undefined, rows([{ text: large, definite: false }]), 'a').turns[0].text,
    large,
  );
  const pending = rows([{ text: '灰'.repeat(100), definite: false }]);
  pending[0].u.start_ms = null;
  const unknown = planLiveTurns(undefined, pending, 'a');
  assert.equal(unknown.windows.length, 0);
  assert.equal(LIVE_TURN_ROWS, 4);
  assert.equal(LIVE_TURN_CHARACTERS, 160);
});

test('a later long provisional suffix gets its own origin instead of merging independent speech', () => {
  const initial = planLiveTurns(
    undefined,
    rows([{ text: '暂'.repeat(100), definite: false, end: 6000 }]),
    'a',
  );
  const split = planLiveTurns(
    initial,
    rows([
      { text: '已确认', start: 0, end: 4000 },
      { text: '新尾', start: 4000, end: 6500, definite: false },
    ]),
    'a',
  );
  const next = planLiveTurns(
    split,
    rows([
      { text: '已确认', start: 0, end: 4000 },
      { text: '后续'.repeat(50), start: 4000, end: 12000, definite: false },
    ]),
    'a',
  );
  assert.equal(next.windows.length, 2);
  assert.equal(next.windows[0].end, 4000);
  assert.equal(next.turns.length, 2);
});
