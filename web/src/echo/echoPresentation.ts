import { t as tr, locale as uiLocale } from '../i18n';
import type { Coverage, EchoDay, EchoItem } from './echoTypes';
const dateValue = (day: string) => new Date(day + 'T12:00:00Z');
export function shiftDay(day: string, offset: number) {
  const value = dateValue(day);
  value.setUTCDate(value.getUTCDate() + offset);
  return value.toISOString().slice(0, 10);
}
export function weekStart(day: string) {
  const weekday = dateValue(day).getUTCDay();
  return shiftDay(day, -((weekday + 6) % 7));
}
export function weekDays(day: string) {
  const first = weekStart(day);
  return Array.from({ length: 7 }, (_, index) => shiftDay(first, index));
}
export function monthLabel(first: string) {
  if (uiLocale === 'en-US')
    return new Intl.DateTimeFormat(uiLocale, {
      timeZone: 'UTC',
      month: 'long',
      year: 'numeric',
    }).format(dateValue(first));
  const [year, month] = first.split('-').map(Number);
  return tr('{0} 年 {1} 月', year, month);
}
export function dateLabel(day: string, full = false) {
  if (uiLocale === 'en-US')
    return new Intl.DateTimeFormat(uiLocale, {
      timeZone: 'UTC',
      month: 'short',
      day: 'numeric',
      year: full ? 'numeric' : undefined,
    }).format(dateValue(day));
  const [year, month, date] = day.split('-').map(Number);
  return tr('{0}{1} 月 {2} 日', full ? year + tr(' 年 ') : '', month, date);
}
export function relativeDay(day: string, today: string) {
  if (day === today) return tr('今天');
  if (day === shiftDay(today, -1)) return tr('昨天');
  return new Intl.DateTimeFormat(uiLocale, { timeZone: 'UTC', weekday: 'short' }).format(
    dateValue(day),
  );
}
export const echoSections = [
  { kind: 'progress', title: tr('记录中的进展'), caption: tr('有据可查') },
  { kind: 'observation', title: tr('资料中的记录'), caption: tr('原文观察，不代表完成') },
  { kind: 'follow_up', title: tr('值得跟进'), caption: tr('尚未确认完成') },
  { kind: 'suggestion', title: tr('可以试试'), caption: tr('建议，可忽略') },
] as const;
export function groupEchoItems(items: EchoItem[]) {
  return echoSections
    .map((section) => ({ ...section, items: items.filter((item) => item.kind === section.kind) }))
    .filter((section) => section.items.length > 0);
}
export function coverageRatio(value: Coverage | null) {
  if (
    !value ||
    value.enumeration_complete === false ||
    !Number.isFinite(value.eligible) ||
    value.eligible <= 0
  )
    return null;
  return Math.max(0, Math.min(100, (value.included / value.eligible) * 100));
}
type StatusDay = Pick<EchoDay, 'state' | 'has_update'> & Partial<Pick<EchoDay, 'job' | 'coverage'>>;
export function echoJobStatus(day: StatusDay | undefined | null, pending = false) {
  if (pending)
    return { label: tr('正在提交'), detail: tr('正在提交整理请求'), busy: true, error: false };
  const job = day?.job;
  if (job && ['queued', 'leased', 'running', 'retry_wait'].includes(job.state)) {
    const labels: Record<string, string> = {
      enumerate: tr('正在统计资料'),
      extract: tr('正在提取重点'),
      write: tr('正在生成回响'),
      verify: tr('正在核对依据'),
      tracking: tr('正在分析跨日跟进'),
    };
    const label =
      job.state === 'queued'
        ? tr('排队中')
        : job.state === 'retry_wait'
          ? tr('等待重试')
          : labels[job.stage || ''] || tr('正在整理');
    const progress = job.progress;
    return {
      label,
      detail:
        progress?.sources_total != null
          ? tr('已处理 {0} / {1} 份资料', progress.sources_processed ?? 0, progress.sources_total)
          : job.state === 'retry_wait'
            ? tr('服务暂未完成请求，将按任务状态重试')
            : tr('整理完成后会自动显示新版本'),
      busy: true,
      error: false,
    };
  }
  if (job?.state === 'failed')
    return {
      label: tr('整理失败'),
      detail: day?.coverage?.reason_codes?.includes('synthesis_validation_failed')
        ? tr('未形成通过事实校验的正文，可重新整理')
        : job.error?.message || tr('本次整理未完成，可重新提交'),
      busy: false,
      error: true,
    };
  if (day?.coverage?.reason_codes?.includes('synthesis_items_omitted'))
    return {
      label: tr('部分生成'),
      detail: tr('已展示通过核对的内容，部分条目未通过校验，暂未展示'),
      busy: false,
      error: false,
    };
  if (day?.coverage?.mock) return null;
  const reasons = day?.coverage?.reason_codes || [];
  if (reasons.some((code) => ['synthesis_budget_exhausted', 'budget_exhausted'].includes(code)))
    return {
      label: tr('整理未完成'),
      detail: tr('旧版额度中断，请重新整理'),
      busy: false,
      error: true,
    };
  if (reasons.includes('synthesis_validation_failed'))
    return {
      label: tr('整理未完成'),
      detail: tr('未通过校验，请重新整理'),
      busy: false,
      error: true,
    };
  return null;
}
export function displayDayState(day: StatusDay) {
  const status = echoJobStatus(day);
  if (status?.busy) return day.job?.state || 'running';
  if (status?.error) return day.job?.state === 'failed' ? 'failed' : 'incomplete';
  return day.coverage?.reason_codes?.includes('synthesis_items_omitted')
    ? 'partial'
    : ['invalidated', 'revoked'].includes(day.state)
      ? day.state
      : day.has_update
        ? 'updated'
        : day.state;
}
export function mergeCalendarDates(
  index: import('./echoTypes').EchoCalendarDate[] | null,
  items: EchoDay[],
) {
  if (!index) return null;
  const known = new Map(index.map((item) => [item.local_date, item]));
  for (const item of items) {
    if (
      hasGeneratedEcho(item) &&
      (!known.has(item.local_date) ||
        (known.get(item.local_date)?.current_revision || 0) < (item.current_revision || 0))
    )
      known.set(item.local_date, {
        local_date: item.local_date,
        current_revision: item.current_revision!,
        state: item.state,
        has_echo: true,
        unread: item.read_revision < (item.current_revision || 0),
        has_update: !!item.has_update,
      });
  }
  return [...known.values()];
}

export function coverageText(value: Coverage | null) {
  if (value?.enumeration_complete === false) return tr('正在统计资料');
  if (!value) return tr('尚未统计资料');
  return tr('已纳入 {0} / {1} 份资料', value.included, value.eligible);
}

export function hasGeneratedEcho(day: EchoDay) {
  return (
    !!day.current_revision &&
    !['empty', 'no_material', 'not_generated', 'revoked', 'invalidated'].includes(day.state)
  );
}

export function echoHeadline(value: string | undefined) {
  const text = (value || '')
    .trim()
    .replace(/^\d{4}[-年]\s*\d{1,2}[-月]\s*\d{1,2}\s*日?\s*[·・：:]?\s*/, '');
  return !text || /^每日回响$/.test(text) ? tr('拾起这一天，留住点滴回声') : text;
}
export function shortEchoOverview(value: string) {
  const text = value.trim().replace(/\s+/g, ' ');
  return text.length <= 120 ? text : text.slice(0, 119) + '…';
}
export function calendarSelected(
  day: string,
  selected: string,
  today: string,
  available: ReadonlySet<string>,
  loaded = true,
) {
  return loaded && day === selected && day <= today && available.has(day);
}

export function latestEchoDate(
  index: import('./echoTypes').EchoCalendarDate[] | null,
  today: string,
) {
  return (index || []).reduce(
    (latest, item) =>
      item.has_echo && item.local_date <= today && item.local_date > latest
        ? item.local_date
        : latest,
    '',
  );
}

export function echoMarkdown(day: EchoDay | null) {
  if (!day?.body) return '';
  const parts = ['# ' + echoHeadline(day.body.headline || day.headline)];
  if (day.body.overview.trim()) parts.push(tr('## 摘要'), day.body.overview.trim());
  for (const group of groupEchoItems(day.body.items.filter((item) => !item.ignored)).filter(
    (group) => group.kind !== 'observation',
  )) {
    parts.push(
      '## ' + group.title,
      group.items
        .map((item) => '- ' + (item.corrected_value || item.text).trim().replace(/\n/g, '\n  '))
        .join('\n'),
    );
  }
  return parts.join('\n\n');
}
