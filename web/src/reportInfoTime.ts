import { t as tr, locale as uiLocale } from './i18n';
import type { RecordingBackground } from './recordingTime';
export type ReportDisplayTime = {
  display_at: number | null;
  time_source: 'user_confirmed' | 'recorded' | 'report_generated_fallback' | 'unknown';
  timezone: string;
  confirmed: boolean;
  is_reference: boolean;
  local_date: string | null;
  report_generated_at: number | null;
  report_revision: number | null;
};
export type PublishedReport = {
  revision: number;
  generated_at?: number | null;
  generated_at_basis?: 'published_revision' | 'unknown';
};
export type InfoTime = {
  kind: 'meeting' | 'recorded' | 'report' | 'imported' | 'unknown';
  label: string;
  note: string;
  stamp: number | null;
  timezone: string;
};
const valid = (value: unknown): value is number =>
  typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 253402214400;
function timezone(value?: string) {
  try {
    new Intl.DateTimeFormat(uiLocale, { timeZone: value || 'Asia/Shanghai' }).format(0);
    return value || 'Asia/Shanghai';
  } catch {
    return 'Asia/Shanghai';
  }
}
/** UI projection only: never mutate recording_context or use a report timestamp as an event date. */
export function infoTime(
  background: RecordingBackground | null,
  report?: ReportDisplayTime | null,
  published?: PublishedReport | null,
): InfoTime {
  const zone = timezone(background?.timezone || report?.timezone);
  const doc = background?.document_time;
  if (doc && valid(doc.display_at))
    return {
      kind:
        doc.time_source === 'user_confirmed'
          ? 'meeting'
          : doc.time_source === 'recorded'
            ? 'recorded'
            : doc.time_source === 'imported'
              ? 'imported'
              : 'unknown',
      label: tr('文稿时间'),
      note:
        doc.time_source === 'imported'
          ? tr('导入时间，不代表事件发生时间')
          : doc.time_source === 'user_confirmed'
            ? tr('已确认')
            : tr('录音时间'),
      stamp: doc.display_at,
      timezone: timezone(doc.timezone),
    };
  if (background?.confirmed && valid(background.meeting_at))
    return {
      kind: 'meeting',
      label: tr('文稿时间'),
      note: tr('已确认'),
      stamp: background.meeting_at,
      timezone: zone,
    };
  if (valid(background?.recorded_at))
    return {
      kind: 'recorded',
      label: tr('文稿时间'),
      note: zone,
      stamp: background.recorded_at,
      timezone: zone,
    };
  if (
    report?.time_source === 'report_generated_fallback' &&
    report.is_reference &&
    !report.confirmed &&
    valid(report.display_at) &&
    report.display_at === report.report_generated_at
  )
    return {
      kind: 'report',
      label: tr('文稿时间'),
      note: tr('参考'),
      stamp: report.display_at,
      timezone: timezone(report.timezone),
    };
  if (
    !report &&
    published?.generated_at_basis === 'published_revision' &&
    valid(published.generated_at)
  )
    return {
      kind: 'report',
      label: tr('文稿时间'),
      note: tr('参考'),
      stamp: published.generated_at,
      timezone: zone,
    };
  return {
    kind: 'unknown',
    label: tr('文稿时间'),
    note: tr('来源未提供'),
    stamp: null,
    timezone: zone,
  };
}
export function infoTimeText(value: InfoTime) {
  return value.stamp === null
    ? tr('暂无可靠时间')
    : new Intl.DateTimeFormat(uiLocale, {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hourCycle: 'h23',
        timeZone: value.timezone,
      }).format(value.stamp * 1000);
}
