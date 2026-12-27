import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  initialScopeDraft,
  needsLegacyIntersection,
  orderScopeFolders,
  applySelectionAction,
  draftRecordSelected,
  draftFolderSelection,
} from '../src/scopeDraft';
import type { ScopeFolder, ScopeRecording } from '../src/scopeApi';
import type { FolderData } from '../src/Folders';
const folder = (id: string, total = 45): ScopeFolder => ({
  id,
  name: id,
  created_at: 1,
  total_count: total,
  matched_count: total,
  selected_count: 0,
  matched_selected_count: 0,
  match_kind: 'folder',
  selection: 'none',
});
test('legacy range and pure IDs seed equivalent directly selectable drafts; mixed uses server resolution', () => {
  assert.deepEqual(
    initialScopeDraft({ type: 'global', folder_ids: ['work'], date_from: '2026-10-01' }),
    {
      type: 'global',
      selector_version: 2,
      mode: 'range',
      folder_ids: ['work'],
      date_from: '2026-10-01',
      date_to: null,
    },
  );
  assert.deepEqual(initialScopeDraft({ type: 'global', recording_ids: ['one'] }), {
    type: 'global',
    selector_version: 2,
    mode: 'manual',
    folder_ids: [],
    recording_ids: ['one'],
    exclude_recording_ids: [],
  });
  assert.equal(
    needsLegacyIntersection({ type: 'global', recording_ids: ['one'], folder_ids: ['work'] }),
    true,
  );
  assert.equal(
    needsLegacyIntersection({ type: 'global', recording_ids: ['one'], date_to: '2026-10-17' }),
    true,
  );
  assert.equal(needsLegacyIntersection({ type: 'global', recording_ids: ['one'] }), false);
});
test('folder ordering follows authoritative home order and always pins unfiled first', () => {
  const folders = { items: [{ id: 'A' }, { id: 'B' }, { id: 'C' }] } as FolderData;
  assert.deepEqual(
    orderScopeFolders([folder('C'), folder('B'), folder('A'), folder('unfiled')], folders).map(
      (f) => f.id,
    ),
    ['unfiled', 'A', 'B', 'C'],
  );
});
test('single-record and whole-folder canonical actions update only affected stats, including exclusions and null folders', () => {
  const before = initialScopeDraft({ type: 'global', recording_ids: ['extra'] });
  assert.equal(before.mode, 'manual');
  if (before.mode !== 'manual') return;
  const records: ScopeRecording[] = [
    { id: 'one', title: 'one', created_at: 1, folder_id: 'work', selected: false },
    { id: 'null', title: 'null', created_at: 1, folder_id: null, selected: false },
  ];
  const directory = [folder('work'), folder('unfiled', 5), folder('other')];
  const next = { ...before, recording_ids: ['extra', 'one'] };
  const selected = applySelectionAction(
    directory,
    before,
    next,
    { type: 'select_record', recording_id: 'one', selected: true },
    records,
  );
  assert.equal(selected[0].selected_count, 1);
  assert.equal(selected[1], directory[1]);
  assert.equal(selected[2], directory[2]);
  const whole = { ...before, folder_ids: ['work'], recording_ids: ['extra'] };
  const all = applySelectionAction(
    directory,
    before,
    whole,
    { type: 'toggle_folder', folder_id: 'work', selected: true },
    records,
  );
  assert.equal(all[0].selected_count, 45);
  const omitted = { ...whole, exclude_recording_ids: ['one'] };
  const excluded = applySelectionAction(
    all,
    whole,
    omitted,
    { type: 'select_record', recording_id: 'one', selected: false },
    records,
  );
  assert.equal(excluded[0].selected_count, 44);
  assert.equal(
    applySelectionAction(
      excluded,
      omitted,
      whole,
      { type: 'toggle_folder', folder_id: 'work', selected: true },
      records,
    )[0].selected_count,
    45,
  );
  const unfiled = applySelectionAction(
    directory,
    before,
    { ...before, recording_ids: ['extra', 'null'] },
    { type: 'select_record', recording_id: 'null', selected: true },
    records,
  );
  assert.equal(unfiled[1].selected_count, 1);
});
test('folder-order fallback matches home ascending creation/id without an authoritative cache', () => {
  const first = { ...folder('B'), created_at: 1 },
    second = { ...folder('A'), created_at: 2 };
  assert.deepEqual(
    orderScopeFolders([second, folder('unfiled'), first], null).map((f) => f.id),
    ['unfiled', 'B', 'A'],
  );
});
test('record selection preserves accurate matching counts during a search', () => {
  const before = {
    type: 'global',
    selector_version: 2,
    mode: 'manual',
    folder_ids: ['work'],
    recording_ids: [],
    exclude_recording_ids: [],
  } as const;
  const full = {
    ...before,
    folder_ids: [...before.folder_ids],
    recording_ids: [] as string[],
    exclude_recording_ids: [] as string[],
  };
  const searched = {
    ...folder('work'),
    selected_count: 45,
    matched_count: 11,
    matched_selected_count: 11,
  };
  const result = applySelectionAction(
    [searched],
    full,
    { ...full, exclude_recording_ids: ['one'] },
    { type: 'select_record', recording_id: 'one', selected: false },
    [{ id: 'one', title: 'matched result', created_at: 1, folder_id: 'work', selected: true }],
  );
  assert.equal(result[0].selected_count, 44);
  assert.equal(result[0].matched_selected_count, 10);
});

test('pending folder actions override hidden explicit IDs by membership without mutating canonical base', () => {
  const base = {
    type: 'global',
    selector_version: 2,
    mode: 'manual',
    folder_ids: [],
    recording_ids: ['hidden'],
    exclude_recording_ids: ['excluded'],
  } as const;
  const scope = structuredClone(base) as unknown as import('../src/scopeTypes').ScopeV2;
  const actions: import('../src/scopeApi').ScopeAction[] = [
    { type: 'toggle_folder', folder_id: 'A', selected: false },
  ];
  assert.equal(draftRecordSelected(scope, actions, { id: 'hidden', folder_id: 'A' }), false);
  assert.equal(draftRecordSelected(scope, actions, { id: 'hidden', folder_id: 'B' }), true);
  actions.push({ type: 'toggle_folder', folder_id: 'A', selected: true });
  assert.equal(draftRecordSelected(scope, actions, { id: 'excluded', folder_id: 'A' }), true);
  actions.push({ type: 'select_record', recording_id: 'excluded', selected: false });
  assert.equal(draftRecordSelected(scope, actions, { id: 'excluded', folder_id: 'A' }), false);
  assert.deepEqual(scope, base);
});
test('pending directory checkbox reflects ordered whole-folder and record actions without an exact count claim', () => {
  const scope = initialScopeDraft({ type: 'global', recording_ids: [] });
  const records = [{ id: 'r', folder_id: 'A' }] as ScopeRecording[];
  const actions: import('../src/scopeApi').ScopeAction[] = [
    { type: 'toggle_folder', folder_id: 'A', selected: true },
    { type: 'select_record', recording_id: 'r', selected: false },
  ];
  const manual = {
    ...scope,
    mode: 'manual',
    recording_ids: [],
    exclude_recording_ids: [],
  } as import('../src/scopeTypes').ScopeV2;
  assert.deepEqual(draftFolderSelection(manual, actions, folder('A'), records), {
    whole: true,
    mixed: true,
    count: 44,
  });
  actions.push({ type: 'toggle_folder', folder_id: 'A', selected: false });
  assert.deepEqual(draftFolderSelection(manual, actions, folder('A'), records), {
    whole: false,
    mixed: false,
    count: 0,
  });
  actions.push({ type: 'select_record', recording_id: 'r', selected: true });
  assert.deepEqual(draftFolderSelection(manual, actions, folder('A'), records), {
    whole: false,
    mixed: true,
    count: 1,
  });
});
