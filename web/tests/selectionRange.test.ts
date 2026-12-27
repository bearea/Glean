import test from 'node:test';
import assert from 'node:assert/strict';
import { allSelectedInRange, toggleSelectionRange } from '../src/selectionRange.ts';
test('empty and partial ranges select all; full ranges clear only their own selection', () => {
  assert.equal(allSelectedInRange(new Set(), []), false);
  assert.deepEqual([...toggleSelectionRange(new Set(['outside']), [])], ['outside']);
  const selected = toggleSelectionRange(new Set(['outside', 'a']), ['a', 'b']);
  assert.equal(allSelectedInRange(selected, ['a', 'b']), true);
  assert.deepEqual([...toggleSelectionRange(selected, ['a', 'b'])], ['outside']);
});
test('newly loaded rows return to select-all while protected/outside rows stay untouched', () => {
  const selected = new Set(['old-page', 'a', 'protected']);
  assert.equal(allSelectedInRange(selected, ['a', 'new']), false);
  const all = toggleSelectionRange(selected, ['a', 'new']);
  assert.deepEqual([...all], ['old-page', 'a', 'protected', 'new']);
  assert.deepEqual([...toggleSelectionRange(all, ['a', 'new'])], ['old-page', 'protected']);
  assert.deepEqual([...selected], ['old-page', 'a', 'protected']);
});
