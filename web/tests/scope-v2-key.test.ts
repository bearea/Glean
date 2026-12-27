import { test } from 'node:test';
import assert from 'node:assert/strict';
import { scopeKey } from '../src/scopeTypes';
import type { ManualKnowledgeScope, RangeKnowledgeScope } from '../src/scopeTypes';
const manual: ManualKnowledgeScope = {
  type: 'global',
  selector_version: 2,
  mode: 'manual',
  folder_ids: ['work'],
  recording_ids: ['extra'],
  exclude_recording_ids: ['omit'],
};
test('save confirmation cannot mistake legacy intersection for manual union', () => {
  assert.notEqual(
    scopeKey(manual),
    scopeKey({ type: 'global', folder_ids: ['work'], recording_ids: ['extra'] }),
  );
});
test('save confirmation detects missing exclusions while accepting set ordering', () => {
  assert.notEqual(scopeKey(manual), scopeKey({ ...manual, exclude_recording_ids: [] }));
  assert.equal(
    scopeKey({ ...manual, recording_ids: ['b', 'a'] }),
    scopeKey({ ...manual, recording_ids: ['a', 'b'] }),
  );
});
test('range and empty manual are distinct even without explicit IDs', () => {
  const range: RangeKnowledgeScope = {
    type: 'global',
    selector_version: 2,
    mode: 'range',
    folder_ids: [],
    date_from: null,
    date_to: null,
  };
  assert.notEqual(
    scopeKey(range),
    scopeKey({ ...manual, folder_ids: [], recording_ids: [], exclude_recording_ids: [] }),
  );
});
