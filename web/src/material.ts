import { t as tr } from './i18n';
import type { Recording } from './api';
export type SourceType =
  | 'live_recording'
  | 'audio_import'
  | 'text_paste'
  | 'document_import'
  | 'unknown';
export type DocumentTime = {
  display_at: number | null;
  time_source: 'user_confirmed' | 'recorded' | 'imported' | 'unknown';
  is_event_time: boolean;
  timezone: string;
};
export const isTextMaterial = (value?: { source_type?: SourceType } | null) =>
  value?.source_type === 'text_paste' || value?.source_type === 'document_import';
export function sourceLabel(source?: SourceType) {
  return (
    {
      live_recording: tr('录音'),
      audio_import: tr('音频导入'),
      text_paste: tr('文本导入'),
      document_import: tr('文件导入'),
      unknown: tr('历史资料'),
    } as Record<SourceType, string>
  )[source || 'unknown'];
}
export function materialLength(record: Recording) {
  return isTextMaterial(record)
    ? tr('{0} 字', record.text_length ?? Array.from(record.latest_result?.text || '').length)
    : null;
}
