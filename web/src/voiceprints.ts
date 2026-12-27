import { t as tr } from './i18n';
import { request } from './api';
export type Voiceprint = {
  is_self?: boolean | number;
  id: string;
  display_name: string;
  state: 'active' | 'pending' | 'uncertain' | 'deleted';
  enabled: boolean | number;
  version: number;
  updated_at: number;
  provider_id: string | null;
  error: string | null;
};
const base = '/api/asr/voiceprints';
export const voiceprints = {
  self: (voiceprint_id: string | null, signal?: AbortSignal) =>
    request<{ items: Voiceprint[]; limit: number; stream_mode?: 'disabled' }>(base + '/self', {
      method: 'PUT',
      body: JSON.stringify({ voiceprint_id }),
      signal,
    }),
  list: (signal?: AbortSignal) =>
    request<{ items: Voiceprint[]; limit: number; stream_mode?: 'disabled' }>(base, { signal }),
  upload: (audio: Blob, signal?: AbortSignal) =>
    request<{ sample_id: string; duration: number }>(base + '/samples', {
      method: 'POST',
      headers: { 'Content-Type': audio.type || 'application/octet-stream' },
      body: audio,
      signal,
    }),
  enroll: (
    body: { display_name: string; sample_id: string; consent: boolean; client_request_id: string },
    id?: string,
    signal?: AbortSignal,
  ) =>
    request<Voiceprint>(id ? `${base}/${id}/sample` : base, {
      method: 'POST',
      body: JSON.stringify(body),
      signal,
    }),
  rename: (id: string, display_name: string, signal?: AbortSignal) =>
    request<Voiceprint>(`${base}/${id}/name`, {
      method: 'PATCH',
      body: JSON.stringify({ display_name }),
      signal,
    }),
  enable: (id: string, enabled: boolean, signal?: AbortSignal) =>
    request<Voiceprint>(`${base}/${id}/enabled`, {
      method: 'PATCH',
      body: JSON.stringify({ enabled }),
      signal,
    }),
  remove: (id: string, signal?: AbortSignal) =>
    request<Voiceprint>(`${base}/${id}`, { method: 'DELETE', signal }),
  reconcile: (id: string, signal?: AbortSignal) =>
    request<Voiceprint>(`${base}/${id}/reconcile`, { method: 'POST', signal }),
};
export function voiceprintStatus(p: Voiceprint) {
  return p.state === 'active'
    ? p.enabled
      ? tr('可用 · 自动匹配')
      : tr('已停用')
    : p.state === 'pending'
      ? tr('正在确认')
      : tr('结果待核对');
}
