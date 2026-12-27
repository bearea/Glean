import { isScopeV2 } from './scopeTypes';
import type { KnowledgeScope, ScopeV2, LegacyKnowledgeScope } from './scopeTypes';
import type { ScopeFolder, ScopeRecording, ScopeAction } from './scopeApi';
import type { FolderData } from './Folders';
export function initialScopeDraft(scope: KnowledgeScope): ScopeV2 {
  if (isScopeV2(scope)) return structuredClone(scope);
  if (scope.recording_ids?.length)
    return {
      type: 'global',
      selector_version: 2,
      mode: 'manual',
      folder_ids: [],
      recording_ids: [...scope.recording_ids],
      exclude_recording_ids: [],
    };
  return {
    type: 'global',
    selector_version: 2,
    mode: 'range',
    folder_ids: [...(scope.folder_ids || [])],
    date_from: scope.date_from || null,
    date_to: scope.date_to || null,
  };
}
export function needsLegacyIntersection(scope: KnowledgeScope): scope is LegacyKnowledgeScope {
  return (
    !isScopeV2(scope) &&
    !!scope.recording_ids?.length &&
    !!(scope.folder_ids?.length || scope.date_from || scope.date_to)
  );
}
export function orderScopeFolders(directory: ScopeFolder[], folders: FolderData | null) {
  const rank = new Map((folders?.items || []).map((item, index) => [item.id, index]));
  return [...directory].sort((a, b) => {
    if (a.id === b.id) return 0;
    if (a.id === 'unfiled') return -1;
    if (b.id === 'unfiled') return 1;
    const aRank = rank.get(a.id),
      bRank = rank.get(b.id);
    if (aRank !== undefined || bRank !== undefined)
      return (aRank ?? Infinity) - (bRank ?? Infinity);
    return a.created_at - b.created_at || a.id.localeCompare(b.id);
  });
}

/** Canonical action responses already include exact total count; only the affected folder changes. */
export function applySelectionAction(
  directory: ScopeFolder[],
  previous: ScopeV2,
  next: ScopeV2,
  action: ScopeAction,
  records: ScopeRecording[],
) {
  if (previous.mode !== 'manual' || next.mode !== 'manual') return directory;
  if (action.type === 'toggle_folder')
    return directory.map((folder) =>
      folder.id === (action.folder_id || 'unfiled')
        ? {
            ...folder,
            selected_count: action.selected ? folder.total_count : 0,
            matched_selected_count: action.selected ? folder.matched_count : 0,
          }
        : folder,
    );
  const record = records.find((item) => item.id === action.recording_id);
  if (!record) return directory;
  const fid = record.folder_id || 'unfiled',
    selected = (scope: typeof previous) =>
      !scope.exclude_recording_ids.includes(record.id) &&
      (scope.recording_ids.includes(record.id) || scope.folder_ids.includes(fid));
  const delta = Number(selected(next)) - Number(selected(previous));
  return delta
    ? directory.map((folder) =>
        folder.id === fid
          ? {
              ...folder,
              selected_count: folder.selected_count + delta,
              matched_selected_count: folder.matched_selected_count + delta,
            }
          : folder,
      )
    : directory;
}

/** UI projection only. Folder membership comes from the displayed record, never from a partial page enumeration. */
export function draftRecordSelected(
  scope: ScopeV2,
  actions: ScopeAction[],
  record: Pick<ScopeRecording, 'id' | 'folder_id'>,
) {
  if (scope.mode !== 'manual') return false;
  const folder = record.folder_id || 'unfiled';
  let selected =
    !scope.exclude_recording_ids.includes(record.id) &&
    (scope.recording_ids.includes(record.id) || scope.folder_ids.includes(folder));
  for (const action of actions) {
    if (action.type === 'toggle_folder' && (action.folder_id || 'unfiled') === folder)
      selected = action.selected;
    else if (action.type === 'select_record' && action.recording_id === record.id)
      selected = action.selected;
  }
  return selected;
}
export function draftFolderSelection(
  scope: ScopeV2,
  actions: ScopeAction[],
  folder: ScopeFolder,
  records: ScopeRecording[],
) {
  if (scope.mode !== 'manual') return { whole: false, mixed: false, count: 0 };
  let whole = scope.folder_ids.includes(folder.id),
    count = folder.selected_count;
  const known = new Map(
    records
      .filter((record) => (record.folder_id || 'unfiled') === folder.id)
      .map((record) => [record.id, record]),
  );
  const selected = new Map(
    [...known].map(([id, record]) => [id, draftRecordSelected(scope, [], record)]),
  );
  for (const action of actions) {
    if (action.type === 'toggle_folder' && (action.folder_id || 'unfiled') === folder.id) {
      whole = action.selected;
      count = action.selected ? folder.total_count : 0;
      for (const id of selected.keys()) selected.set(id, action.selected);
    } else if (action.type === 'select_record') {
      const record = known.get(action.recording_id);
      if (record) {
        count += Number(action.selected) - Number(selected.get(record.id));
        selected.set(record.id, action.selected);
      }
    }
  }
  return { whole, mixed: whole ? count < folder.total_count : count > 0, count };
}
