import { request } from './api';
import type { ScopeV2, LegacyKnowledgeScope } from './scopeTypes';
export type ScopeFolder = {
  id: string;
  name: string;
  created_at: number;
  total_count: number;
  matched_count: number;
  selected_count: number;
  matched_selected_count: number;
  match_kind: string;
  selection: string;
};
export type ScopeRecording = {
  id: string;
  title: string;
  created_at: number;
  folder_id: string | null;
  selected: boolean;
};
export type ScopePage<T> = { items: T[]; next_cursor: string | null };
export type ScopePreview = { scope: ScopeV2; selected_count: number; can_save: boolean };
export type ScopeAction =
  | { type: 'toggle_folder'; folder_id: string | null; selected: boolean }
  | { type: 'select_record'; recording_id: string; selected: boolean };
function candidates<T>(
  scope: ScopeV2,
  view: 'folders' | 'recordings',
  q: string,
  cursor: string | null | undefined,
  signal?: AbortSignal,
  folder_id?: string,
) {
  return request<ScopePage<T>>('/api/chat/scope/candidates', {
    method: 'POST',
    body: JSON.stringify({
      scope,
      view,
      q,
      limit: 20,
      cursor: cursor || null,
      ...(folder_id ? { folder_id } : {}),
    }),
    signal,
  });
}
export const scopeApi = {
  resolveLegacy: (scope: LegacyKnowledgeScope, signal?: AbortSignal) =>
    request<ScopePreview>('/api/chat/scope/preview', {
      method: 'POST',
      body: JSON.stringify({ scope, resolve_legacy: true }),
      signal,
    }),
  folders: (scope: ScopeV2, q: string, cursor?: string | null, signal?: AbortSignal) =>
    candidates<ScopeFolder>(scope, 'folders', q, cursor, signal),
  recordings: (
    scope: ScopeV2,
    id: string,
    q: string,
    cursor?: string | null,
    signal?: AbortSignal,
  ) => candidates<ScopeRecording>(scope, 'recordings', q, cursor, signal, id),
  preview: (scope: ScopeV2, signal?: AbortSignal, action?: ScopeAction | ScopeAction[]) =>
    request<ScopePreview>('/api/chat/scope/preview', {
      method: 'POST',
      body: JSON.stringify({
        scope,
        ...(Array.isArray(action) ? { actions: action } : action ? { action } : {}),
      }),
      signal,
    }),
};
