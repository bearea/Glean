import { t as tr, locale as uiLocale } from './i18n';
import type { SourceType, DocumentTime } from './material';
export type RecordingBackground = {
  source_type?: SourceType;
  document_time?: DocumentTime;
  recorded_at: number | null;
  meeting_at: number | null;
  timezone: string;
  time_source: 'recorded' | 'user_confirmed' | 'unknown';
  confirmed: boolean;
  context_metadata_revision: number;
  local_date?: string | null;
  participants?: { speaker_id: string; display_name: string }[];
  summary?: string | null;
};
export function backgroundTimeLabel(value: RecordingBackground | null) {
  if (!value) return tr('背景日期尚未提供');
  const stamp = value.meeting_at ?? value.recorded_at ?? value.document_time?.display_at;
  if (typeof stamp !== 'number' || !Number.isFinite(stamp)) return tr('文稿日期未知');
  return tr(
    '文稿 {0}{1}',
    new Intl.DateTimeFormat(uiLocale, {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
      timeZone: value.timezone,
    }).format(stamp * 1000),
    value.confirmed
      ? tr(' · 已确认')
      : value.document_time?.time_source === 'imported'
        ? tr(' · 导入时间')
        : '',
  );
}
export function shanghaiInput(stamp: number | null) {
  if (stamp === null) return '';
  const parts = new Intl.DateTimeFormat('en-CA', {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
      timeZone: 'Asia/Shanghai',
    }).formatToParts(stamp * 1000),
    p = Object.fromEntries(parts.map((item) => [item.type, item.value]));
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
}
export function parseShanghaiInput(text: string) {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(text)) return null;
  const stamp = Date.parse(text + ':00+08:00') / 1000;
  return Number.isFinite(stamp) && stamp >= 0 && shanghaiInput(stamp) === text ? stamp : null;
}
