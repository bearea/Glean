import test from 'node:test';
import assert from 'node:assert/strict';
import { countLabel } from '../src/api';
test('导航数量99封顶显示，不改变原始数量', () => {
  for (const [value, expected] of [
    [0, '0'],
    [1, '1'],
    [99, '99'],
    [100, '99+'],
    [1000, '99+'],
  ] as const)
    assert.equal(countLabel(value), expected);
});
