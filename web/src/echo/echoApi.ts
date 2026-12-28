import { t as tr } from '../i18n';
import { request } from '../api';
import type {
  EchoSubmission,
  EchoDay,
  EchoCalendarDate,
  EchoSettings,
  EchoSource,
  ImportedDocument,
} from './echoTypes';
const dayPath = (id: string) => '/api/echo/days/' + encodeURIComponent(id);
const write = <T>(path: string, body: unknown, method = 'POST', signal?: AbortSignal) =>
  request<T>(path, { method, body: JSON.stringify(body), signal });
export const echoApi = {
  monthCards: async (month: string, signal?: AbortSignal) => {
    const next = new Date(month + '-01T12:00:00Z');
    next.setUTCMonth(next.getUTCMonth() + 1);
    next.setUTCDate(0);
    const end = next.toISOString().slice(0, 10);
    const result = await request<{ items: EchoDay[]; next_cursor: string | null }>(
      '/api/echo/days?limit=50&on_or_before=' + end,
      { signal },
    );
    return { items: result.items.filter((item) => item.local_date.startsWith(month + '-')) };
  },
  calendarIndex: (signal?: AbortSignal) =>
    request<{ items: EchoCalendarDate[]; complete: boolean }>('/api/echo/calendar-index', {
      signal,
    }),
  listAt: (date: string, signal?: AbortSignal) =>
    request<{ items: EchoDay[]; next_cursor: string | null }>(
      '/api/echo/days?limit=20&on_or_before=' + encodeURIComponent(date),
      { signal },
    ),
  list: (cursor?: string, signal?: AbortSignal, readState = 'all') =>
    request<{ items: EchoDay[]; next_cursor: string | null }>(
      '/api/echo/days?limit=20&order=date&read_state=' +
        readState +
        (cursor ? '&cursor=' + encodeURIComponent(cursor) : ''),
      { signal },
    ),
  day: (id: string, signal?: AbortSignal) => request<EchoDay>(dayPath(id), { signal }),
  settings: async (signal?: AbortSignal) =>
    normalizeSettings(await request<EchoSettings>('/api/echo/settings', { signal })),
  saveSettings: (value: EchoSettings, request_id: string, signal?: AbortSignal) =>
    write<EchoSettings>(
      '/api/echo/settings',
      {
        enabled: value.enabled,
        generate_time: value.generate_time,
        include_suggestions: value.include_suggestions,
        tracking_enabled: !!value.tracking_enabled,
        scope: value.scope,
        expected_settings_version: value.settings_version,
        request_id,
      },
      'PATCH',
      signal,
    ).then(normalizeSettings),
  tracking: (id: string, action: string, event_id: string, signal?: AbortSignal) =>
    write(
      '/api/echo/tracking/' + encodeURIComponent(id),
      { action, event_id, request_id: crypto.randomUUID() },
      'PATCH',
      signal,
    ),
  markUnread: (day: EchoDay, signal?: AbortSignal) =>
    write<{ read_revision: number; read_change_seq: number }>(
      dayPath(day.id) + '/unread',
      { request_id: crypto.randomUUID() },
      'POST',
      signal,
    ),
  readAll: (request_id: string, signal?: AbortSignal) =>
    write<{ count: number }>('/api/echo/read-all', { request_id }, 'POST', signal),
  trash: (ids: string[], request_id: string, signal?: AbortSignal) =>
    write<{ ids: string[]; count: number }>(
      '/api/echo/batch/trash',
      { ids, request_id },
      'POST',
      signal,
    ),
  unread: (signal?: AbortSignal) => request<{ count: number }>('/api/echo/unread', { signal }),
  read: (day: EchoDay, signal?: AbortSignal) =>
    write<{ read_revision: number; read_change_seq?: number }>(
      dayPath(day.id) + '/read',
      { revision: day.current_revision, change_seq: day.change_seq },
      'POST',
      signal,
    ),
  refresh: (day: EchoDay, request_id: string, signal?: AbortSignal) =>
    write<EchoSubmission>(
      dayPath(day.id) + '/refresh',
      { expected_revision: day.current_revision, request_id, mode: 'latest' },
      'POST',
      signal,
    ),
  yesterday: (request_id: string, signal?: AbortSignal) =>
    write<EchoSubmission>('/api/echo/yesterday', { request_id }, 'POST', signal),
  sources: (day: EchoDay, cursor?: string, signal?: AbortSignal) =>
    request<{ items: EchoSource[]; next_cursor: string | null }>(
      dayPath(day.id) +
        '/sources?revision=' +
        day.current_revision +
        (cursor ? '&cursor=' + encodeURIComponent(cursor) : ''),
      { signal },
    ),
  source: (day: EchoDay, ref: string, signal?: AbortSignal) =>
    request<EchoSource>(
      dayPath(day.id) + '/sources/' + encodeURIComponent(ref) + '?revision=' + day.current_revision,
      { signal },
    ),
  feedback: (
    day: EchoDay,
    item: string,
    action: string,
    corrected_value: string,
    request_id: string,
    signal?: AbortSignal,
  ) =>
    write<EchoDay>(
      dayPath(day.id) + '/feedback',
      {
        expected_revision: day.current_revision,
        item_id: item,
        action,
        corrected_value,
        request_id,
      },
      'POST',
      signal,
    ),
  scope: (cursor?: string, signal?: AbortSignal) =>
    request<{ items: EchoSource[]; next_cursor: string | null }>(
      '/api/echo/scope?limit=20' + (cursor ? '&cursor=' + encodeURIComponent(cursor) : ''),
      { signal },
    ),
  exclude: (source: EchoSource, excluded: boolean, signal?: AbortSignal) =>
    write(
      '/api/echo/sources/' +
        encodeURIComponent(source.source_kind) +
        '/' +
        encodeURIComponent(source.source_id),
      {
        expected_registry_version: source.registry_version,
        excluded,
        reason: tr('用户调整回响资料范围'),
        request_id: crypto.randomUUID(),
      },
      'PATCH',
      signal,
    ),
  documents: (cursor?: string, signal?: AbortSignal) =>
    request<{ items: ImportedDocument[]; next_cursor: string | null }>(
      '/api/documents?limit=20' + (cursor ? '&cursor=' + encodeURIComponent(cursor) : ''),
      { signal },
    ),
  document: (id: string, signal?: AbortSignal) =>
    request<ImportedDocument>('/api/documents/' + encodeURIComponent(id), { signal }),
  importDocument: (title: string, content: string, request_id: string, signal?: AbortSignal) =>
    write<ImportedDocument>(
      '/api/documents',
      { title, content, content_type: 'text/plain', event_at: null, request_id },
      'POST',
      signal,
    ),
};
export function unreadDay(
  day: Pick<EchoDay, 'current_revision' | 'read_revision' | 'has_update' | 'unread'>,
) {
  if (day.unread !== undefined) return day.unread;
  return !!day.has_update || (day.current_revision || 0) > day.read_revision;
}
// Refresh the card in place when a detail poll completes. Never copy the report or
// evidence into the list, or revive a title hidden by a later source change.
export function updateEchoCard(card: EchoDay, detail: EchoDay): EchoDay {
  if (
    card.id !== detail.id ||
    (card.current_revision ?? 0) > (detail.current_revision ?? 0) ||
    (card.change_seq ?? 0) > (detail.change_seq ?? 0) ||
    Number(card.updated_at || 0) > Number(detail.updated_at || 0)
  )
    return card;
  const revision = Math.max(card.read_revision, detail.read_revision);
  const change = Math.max(card.read_change_seq ?? 0, detail.read_change_seq ?? 0);
  return {
    ...card,
    state: detail.state,
    headline: detail.body?.headline ?? detail.headline,
    current_revision: detail.current_revision,
    read_revision: revision,
    read_change_seq: change,
    change_seq: detail.change_seq,
    unread: (detail.current_revision ?? 0) > revision || (detail.change_seq ?? 0) > change,
    updated_at: detail.updated_at,
    has_update: detail.has_update,
    has_follow_up: detail.has_follow_up,
    dirty_at: detail.dirty_at,
    next_action: detail.next_action,
    coverage: detail.coverage,
    job: detail.job,
  };
}

export function echoPollDelay(day: EchoDay | null) {
  if (!day) return null;
  if (
    [day.job, day.tracking_job].some(
      (job) => job && ['queued', 'leased', 'running', 'retry_wait'].includes(job.state),
    ) ||
    ['queued', 'running'].includes(day.state)
  )
    return 5000;
  if (['waiting', 'waiting_sources', 'scheduled'].includes(day.state)) return 30000;
  return null;
}
export function stateLabel(state: string) {
  return (
    {
      ready: tr('已生成'),
      updated: tr('有补充'),
      partial: tr('部分生成'),
      running: tr('整理中'),
      queued: tr('排队中'),
      leased: tr('整理中'),
      waiting: tr('待就绪'),
      waiting_sources: tr('待就绪'),
      scheduled: tr('等待整理'),
      incomplete: tr('整理未完成'),
      failed: tr('整理失败'),
      empty: tr('无资料'),
      no_material: tr('无资料'),
      not_generated: tr('尚未生成'),
      disabled: tr('未开启'),
      invalidated: tr('资料已变更'),
      revoked: tr('来源已撤回'),
      retry_wait: tr('等待重试'),
      cancelled: tr('已取消'),
      included: tr('已纳入'),
      excluded: tr('已排除'),
      no_content: tr('无有效内容'),
      budget_deferred: tr('待补充'),
      changed: tr('资料有变更'),
    }[state] || tr('等待核对')
  );
}

export function normalizeSettings(value: EchoSettings): EchoSettings {
  return {
    ...value,
    scope: {
      source_kinds: value.scope?.source_kinds || ['recording', 'document'],
      folder_ids: value.scope?.folder_ids || [],
      excluded_source_ids: value.scope?.excluded_source_ids || [],
    },
  };
}

export function acknowledgeDay(
  day: EchoDay,
  read_revision: number,
  read_change_seq?: number,
): EchoDay {
  const revision = Math.max(day.read_revision, read_revision),
    seq = Math.max(day.read_change_seq || 0, read_change_seq || 0);
  return {
    ...day,
    unread: (day.current_revision || 0) > revision || (day.change_seq || 0) > seq,
    read_change_seq: seq,
    read_revision: revision,
    has_update: !!day.dirty_at || day.next_action === 'refresh',
  };
}
