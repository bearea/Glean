export type LegacyKnowledgeScope = {
  type: 'global';
  selector_version?: 1;
  folder_ids?: string[];
  date_from?: string;
  date_to?: string;
  recording_ids?: string[];
};
export type RangeKnowledgeScope = {
  type: 'global';
  selector_version: 2;
  mode: 'range';
  folder_ids: string[];
  date_from: string | null;
  date_to: string | null;
};
export type ManualKnowledgeScope = {
  type: 'global';
  selector_version: 2;
  mode: 'manual';
  folder_ids: string[];
  recording_ids: string[];
  exclude_recording_ids: string[];
};
export type KnowledgeScope = LegacyKnowledgeScope | RangeKnowledgeScope | ManualKnowledgeScope;
export type ScopeV2 = RangeKnowledgeScope | ManualKnowledgeScope;
export function isScopeV2(scope: KnowledgeScope): scope is ScopeV2 {
  return scope.selector_version === 2;
}
export function scopeKey(scope: KnowledgeScope) {
  const base = { type: 'global', folder_ids: [...(scope.folder_ids || [])].sort() };
  if (isScopeV2(scope))
    return JSON.stringify(
      scope.mode === 'range'
        ? {
            ...base,
            selector_version: 2,
            mode: 'range',
            date_from: scope.date_from || null,
            date_to: scope.date_to || null,
          }
        : {
            ...base,
            selector_version: 2,
            mode: 'manual',
            recording_ids: [...scope.recording_ids].sort(),
            exclude_recording_ids: [...scope.exclude_recording_ids].sort(),
          },
    );
  return JSON.stringify({
    ...base,
    recording_ids: [...(scope.recording_ids || [])].sort(),
    date_from: scope.date_from || null,
    date_to: scope.date_to || null,
  });
}
