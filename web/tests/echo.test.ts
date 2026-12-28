import { test } from 'node:test';
import { libraryDay } from '../src/libraryTime';
import assert from 'node:assert/strict';
import {
  acknowledgeDay,
  echoApi,
  echoPollDelay,
  normalizeSettings,
  unreadDay,
  updateEchoCard,
} from '../src/echo/echoApi';
import type { EchoDay, EchoSettings } from '../src/echo/echoTypes';
const day = {
  id: '2026-10-17',
  local_date: '2026-10-17',
  state: 'ready',
  body: null,
  current_revision: 2,
  read_revision: 1,
  coverage: null,
} as EchoDay;
test('北京时间昨日跨午夜与月末正确，不使用本地时区', () => {
  assert.equal(libraryDay(Date.parse('2026-10-17T16:00:00Z')), '2026-10-18');
  assert.equal(libraryDay(Date.parse('2026-10-17T16:00:00Z'), -1), '2026-10-17');
  assert.equal(libraryDay(Date.parse('2026-11-01T00:00:00+08:00'), -1), '2026-10-31');
});
test('默认scope空对象兼容旧/首次账号，未读独立于运行态', () => {
  const value = normalizeSettings({
    enabled: false,
    scope: {},
    settings_version: 1,
  } as EchoSettings);
  assert.deepEqual(value.scope, {
    source_kinds: ['recording', 'document'],
    folder_ids: [],
    excluded_source_ids: [],
  });
  assert.equal(value.enabled, false);
  assert.equal(unreadDay(day), true);
  assert.equal(unreadDay({ ...day, read_revision: 2 }), false);
  assert.equal(unreadDay({ ...day, read_revision: 2, has_update: true }), true);
});
test('ready停止轮询，等待来源30秒，旧安全正文更新中5秒', () => {
  assert.equal(echoPollDelay(day), null);
  assert.equal(echoPollDelay({ ...day, state: 'waiting_sources' }), 30000);
  assert.equal(echoPollDelay({ ...day, job: { state: 'leased' } }), 5000);
  assert.equal(echoPollDelay({ ...day, tracking_job: { state: 'queued' } }), 5000);
});
test('a finished review updates its card without restoring stale sources or copying prose', () => {
  const queued = { ...day, current_revision: null, state: 'queued', job: { state: 'queued' } };
  const ready = {
    ...day,
    body: { headline: 'Released', overview: 'Detail', items: [] },
    updated_at: 10,
  };
  const card = updateEchoCard(queued, ready);
  assert.equal(card.headline, 'Released');
  assert.equal(card.body, null);
  assert.equal(echoPollDelay(card), null);
  assert.equal(card.current_revision, 2);
  const newer = { ...day, state: 'revoked', updated_at: 11 };
  assert.equal(updateEchoCard(newer, ready), newer);
  assert.equal(updateEchoCard(card, newer).headline, undefined);
  assert.equal(updateEchoCard({ ...card, read_revision: 2 }, ready).unread, false);
});
test('普通读取全部GET，设置只写白名单，关闭状态单次生成不改设置', async () => {
  const previous = globalThis.fetch;
  const calls: { path: string; method: string; body?: Record<string, unknown> }[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({
      path: String(input),
      method: init?.method || 'GET',
      body: typeof init?.body === 'string' ? JSON.parse(init.body) : undefined,
    });
    return new Response(JSON.stringify({ enabled: false, scope: {}, items: [], count: 0 }), {
      status: 200,
    });
  }) as typeof fetch;
  try {
    await echoApi.list();
    await echoApi.day(day.id);
    await echoApi.settings();
    await echoApi.unread();
    assert.ok(calls.every((call) => call.method === 'GET'));
    const value = normalizeSettings({
      enabled: false,
      generate_time: '01:30',
      include_suggestions: true,
      settings_version: 4,
      timezone: 'Asia/Shanghai',
      enabled_from_day: null,
      scope: {},
    } as EchoSettings);
    const saved = await echoApi.saveSettings(value, 'setting-1');
    assert.deepEqual(saved.scope, value.scope);
    assert.deepEqual(Object.keys(calls.at(-1)!.body!).sort(), [
      'enabled',
      'expected_settings_version',
      'generate_time',
      'include_suggestions',
      'request_id',
      'scope',
      'tracking_enabled',
    ]);
    await echoApi.yesterday('manual-1');
    assert.equal(calls.at(-1)?.path, '/api/echo/yesterday');
    assert.deepEqual(calls.at(-1)?.body, { request_id: 'manual-1' });
    assert.equal(calls.filter((call) => call.method === 'PATCH').length, 1);
  } finally {
    globalThis.fetch = previous;
  }
});

test('已读当前版本清补充提示，待补入dirty标记保留，旧read不回退', () => {
  assert.equal(acknowledgeDay({ ...day, has_update: true }, 2).has_update, false);
  assert.equal(acknowledgeDay({ ...day, has_update: true, dirty_at: 123 }, 2).has_update, true);
  assert.equal(acknowledgeDay({ ...day, read_revision: 2 }, 1).read_revision, 2);
});

test('服务端未读标志优先，确认change_seq不清除补充状态且不吞后续变化', () => {
  const dirty = {
    ...day,
    current_revision: 2,
    read_revision: 0,
    dirty_at: 1,
    change_seq: 4,
    read_change_seq: 0,
    has_update: true,
    unread: true,
  };
  const read = acknowledgeDay(dirty, 2, 4);
  assert.equal(unreadDay(read), false);
  assert.equal(read.has_update, true);
  assert.equal(unreadDay(acknowledgeDay({ ...read, change_seq: 5 }, 2, 4)), true);
  assert.equal(unreadDay(acknowledgeDay(read, 1, 1)), false);
});

test('全部已读与软删除使用独立写接口，单条已读携带快照版本', async () => {
  const previous = globalThis.fetch,
    calls: { path: string; body: unknown }[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    assert.equal(init?.method, 'POST');
    calls.push({ path: String(input), body: JSON.parse(String(init?.body)) });
    return new Response(
      JSON.stringify({ count: 30, ids: [day.id], read_revision: 2, read_change_seq: 4 }),
    );
  }) as typeof fetch;
  try {
    await echoApi.readAll('all');
    await echoApi.trash([day.id], 'trash');
    await echoApi.read({ ...day, change_seq: 4 });
    assert.deepEqual(calls, [
      { path: '/api/echo/read-all', body: { request_id: 'all' } },
      { path: '/api/echo/batch/trash', body: { ids: [day.id], request_id: 'trash' } },
      {
        path: '/api/echo/days/' + day.id + '/read',
        body: { revision: day.current_revision, change_seq: 4 },
      },
    ]);
  } finally {
    globalThis.fetch = previous;
  }
});

test('跟进事件独立change_seq驱动未读，不要求dirty或新报告版本', () => {
  const value = {
    ...day,
    current_revision: 2,
    read_revision: 2,
    change_seq: 5,
    read_change_seq: 4,
    dirty_at: null,
  };
  assert.equal(acknowledgeDay(value, 2, 4).unread, true);
  assert.equal(acknowledgeDay(value, 2, 5).unread, false);
});

test('筛选与回响日期倒序分页由服务端执行，批量未读使用幂等写接口', async () => {
  const previous = globalThis.fetch;
  const calls: { path: string; method: string }[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ path: String(input), method: init?.method || 'GET' });
    return new Response(JSON.stringify({ items: [], next_cursor: null }));
  }) as typeof fetch;
  try {
    await echoApi.list('opaque', undefined, 'unread');
    assert.match(calls[0].path, /order=date&read_state=unread&cursor=opaque/);
    await echoApi.markUnread(day);
    assert.equal(calls[1].path, '/api/echo/days/' + day.id + '/unread');
    assert.equal(calls[1].method, 'POST');
  } finally {
    globalThis.fetch = previous;
  }
});
