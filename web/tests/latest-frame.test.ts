import { test } from 'node:test';
import assert from 'node:assert/strict';
import { LatestFrame } from '../src/latestFrame';
test('bursts commit newest; final bypasses scheduled intermediate snapshots', () => {
  const commits: number[] = [],
    tasks = new Map<number, () => void>();
  let id = 0;
  const queue = new LatestFrame<number>(
    (v) => commits.push(v),
    (run) => {
      tasks.set(++id, run);
      return id;
    },
    (key) => tasks.delete(key),
  );
  for (let i = 1; i <= 100; i++) queue.push(i);
  assert.equal(tasks.size, 1);
  assert.equal(queue.pending, 100);
  tasks.get(1)!();
  tasks.delete(1);
  assert.deepEqual(commits, [100]);
  queue.push(101);
  queue.push(102, true);
  assert.equal(tasks.size, 0);
  assert.deepEqual(commits, [100, 102]);
  queue.push(103);
  queue.cancel();
  assert.equal(tasks.size, 0);
  assert.equal(queue.pending, undefined);
});
