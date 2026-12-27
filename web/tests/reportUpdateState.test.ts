import test from 'node:test';
import assert from 'node:assert/strict';
import { reportUpdateState } from '../src/reportUpdateState.ts';
import type { Intelligence, AIProduct } from '../src/generationState.ts';
const product = (required = false, state = 'ready') =>
  ({
    update_required: required,
    has_published: true,
    stale_reasons: [],
    job: { state },
  }) as AIProduct;
const snapshot = (minutes = product(), title = product()) =>
  ({ ai_products: { minutes_map: minutes, title_summary: title } }) as Intelligence;
test('only both authoritative products current clear the unified update state', () => {
  assert.equal(reportUpdateState(null).current, false);
  assert.equal(reportUpdateState(snapshot()).current, true);
  assert.deepEqual(reportUpdateState(snapshot(product(), product(true))).pending, ['标题与摘要']);
});
test('partial failure identifies only the unfinished product and ignores historical current failure', () => {
  const view = reportUpdateState(snapshot(product(), product(true, 'failed')));
  assert.deepEqual(view.failed, ['标题与摘要']);
  assert.equal(view.current, false);
  assert.match(view.message, /只处理未完成/);
  assert.equal(reportUpdateState(snapshot(product(false, 'failed'))).current, true);
});
test('active generation stays busy and a newer source remains pending after completion', () => {
  assert.equal(reportUpdateState(snapshot(product(true, 'generating'))).running, true);
  const view = reportUpdateState(snapshot(product(true)));
  assert.equal(view.running, false);
  assert.equal(view.required, true);
  assert.equal(view.current, false);
});
