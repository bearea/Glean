import test from 'node:test';
import assert from 'node:assert/strict';
import { advanceTailReveal, planTailReveal, revealedTailRows } from '../src/tailReveal';
import type { TailInput } from '../src/tailReveal';
const input = (text: string, extra: Partial<TailInput> = {}): TailInput => ({
  canonical: text,
  enabled: true,
  scope: 'record',
  rows: text
    ? [
        {
          key: 'tail',
          sourceIndex: 0,
          u: {
            id: 'id',
            text,
            speaker_id: null,
            start_ms: 0,
            end_ms: 100,
            definite: false,
            words: [],
          },
        },
      ]
    : [],
  ...extra,
});
const seed = () => planTailReveal(undefined, input(''), 0);
const visible = (state: ReturnType<typeof planTailReveal>) =>
  revealedTailRows(state)
    .map((r) => r.u.text)
    .join('');
test('only grapheme prefixes are displayed; canonical rows are never changed', () => {
  const text = '甲👨‍👩‍👧‍👦e\u0301🇨🇳乙',
    value = input(text),
    copy = structuredClone(value);
  let state = planTailReveal(seed(), value, 0);
  const parts = Array.from(
    new Intl.Segmenter(undefined, { granularity: 'grapheme' }).segment(text),
    (p) => p.segment,
  );
  const valid = new Set(['', ...parts.map((_, i) => parts.slice(0, i + 1).join(''))]);
  for (let now = 0; now <= 200; now += 24) {
    assert.ok(valid.has(visible(state)));
    state = advanceTailReveal(state, now);
  }
  assert.equal(visible(state), text);
  assert.deepEqual(value, copy);
  assert.equal(state.deadline, 0);
});
test('a burst catches up by 180ms and later input cannot extend that deadline', () => {
  let state = planTailReveal(seed(), input('长'.repeat(200)), 0);
  const deadline = state.deadline;
  state = advanceTailReveal(state, 24);
  state = planTailReveal(state, input('长'.repeat(300)), 50);
  assert.equal(state.deadline, deadline);
  for (let now = 72; now <= 180; now += 24) state = advanceTailReveal(state, now);
  state = advanceTailReveal(state, 180);
  assert.equal(visible(state), '长'.repeat(300));
  assert.equal(state.deadline, 0);
  const expired = planTailReveal(
    planTailReveal(seed(), input('长'.repeat(200)), 0),
    input('长'.repeat(301)),
    181,
  );
  assert.equal(visible(expired), '长'.repeat(301));
  assert.equal(expired.deadline, 0);
});
test('correction, identity/time/resegmentation change and definite flush in the same projection', () => {
  const pending = planTailReveal(seed(), input('原来的错误文字'), 0);
  for (const value of [
    input('纠正后的实际文字'),
    input('原来的错误文字追加', { scope: 'next' }),
    input('原来的错误文字追加', { enabled: false }),
  ])
    assert.equal(visible(planTailReveal(pending, value, 20)), value.canonical);
  for (const patch of [
    { speaker_id: '0' },
    { start_ms: 1 },
    { end_ms: 99 },
    { definite: true },
    { id: 'replacement' },
  ]) {
    const value = input('原来的错误文字追加');
    Object.assign(value.rows[0].u, patch);
    const state = planTailReveal(pending, value, 20);
    assert.equal(state.deadline, 0);
    assert.equal(visible(state), value.canonical);
  }
  const split = input('原来的错误文字追加');
  split.rows = [...split.rows, { ...split.rows[0], key: 'split' }];
  assert.equal(planTailReveal(pending, split, 20).deadline, 0);
});
test('history keeps its object identity; disabling and resuming does not replay', () => {
  const history = {
    ...input('定稿').rows[0],
    key: 'history',
    u: { ...input('定稿').rows[0].u, definite: true },
  };
  const before = input('定稿', { rows: [history] });
  const state = planTailReveal(undefined, before, 0);
  const next = input('定稿新增尾段', {
    rows: [history, { ...input('新增尾段').rows[0], key: 'new', sourceIndex: 1 }],
  });
  const pending = planTailReveal(state, next, 10);
  assert.ok(pending.deadline);
  assert.equal(revealedTailRows(pending)[0], history);
  const full = planTailReveal(pending, { ...next, enabled: false }, 20);
  assert.equal(visible(full), next.canonical);
  const resumed = planTailReveal(full, next, 30);
  assert.equal(resumed.deadline, 0);
  assert.equal(visible(resumed), next.canonical);
});

test('the same provisional time window may extend with every 150ms prefix update', () => {
  let state = planTailReveal(seed(), input('新增临时文字'), 0);
  state = advanceTailReveal(state, 24);
  const value = input('新增临时文字继续追加');
  value.rows[0].u.end_ms = 250;
  const next = planTailReveal(state, value, 150);
  assert.equal(next.deadline, 180);
  assert.notEqual(visible(next), value.canonical);
  assert.equal(visible(planTailReveal(next, value, 181)), value.canonical);
});
