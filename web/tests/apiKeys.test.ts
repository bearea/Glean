import { test } from 'node:test';
import assert from 'node:assert/strict';
import { api } from '../src/api';
test('普通只读Key沿用既有创建合同，不请求专门回响权限', async () => {
  const original = globalThis.fetch;
  let path = '',
    body: unknown,
    method = '';
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    path = String(input);
    body = JSON.parse(String(init?.body));
    method = init?.method || 'GET';
    return new Response(
      JSON.stringify({ id: 'existing-contract', permissions: ['knowledge:read'] }),
      { status: 200 },
    );
  }) as typeof fetch;
  try {
    const value = await api.createApiKey<{ id: string; permissions: string[] }>('Codex', 0);
    assert.equal(path, '/api/account/api-keys');
    assert.equal(method, 'POST');
    assert.deepEqual(body, { name: 'Codex', expires_in_days: null });
    assert.deepEqual(value.permissions, ['knowledge:read']);
  } finally {
    globalThis.fetch = original;
  }
});
test('导入 Key 只请求用户选定的读取和导入权限', async () => {
  const original = globalThis.fetch;
  let body: unknown;
  globalThis.fetch = (async (_input: RequestInfo | URL, init?: RequestInit) => {
    body = JSON.parse(String(init?.body));
    return new Response(JSON.stringify({ permissions: ['knowledge:read', 'imports:write'] }), {
      status: 201,
    });
  }) as typeof fetch;
  try {
    await api.createApiKey('Glean', 30, ['knowledge:read', 'imports:write']);
    assert.deepEqual(body, {
      name: 'Glean',
      expires_in_days: 30,
      permissions: ['knowledge:read', 'imports:write'],
    });
  } finally {
    globalThis.fetch = original;
  }
});
