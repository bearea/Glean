import { test } from 'node:test';
import assert from 'node:assert/strict';
import { api, ApiError } from '../src/api';

const alice = { id: 'synthetic-alice', username: 'alice' };
const bob = { id: 'synthetic-bob', username: 'bob' };

async function run(
  embedded: boolean,
  responses: { status?: number; body: unknown }[],
  check: (calls: { path: string; init?: RequestInit }[]) => Promise<void>,
) {
  const originalFetch = globalThis.fetch,
    originalWindow = Object.getOwnPropertyDescriptor(globalThis, 'window');
  const calls: { path: string; init?: RequestInit }[] = [];
  const fakeWindow: Record<string, unknown> = {};
  fakeWindow.parent = embedded ? {} : fakeWindow;
  Object.defineProperty(fakeWindow, 'localStorage', {
    get() {
      throw new Error('session tokens must not enter localStorage');
    },
  });
  Object.defineProperty(globalThis, 'window', { configurable: true, value: fakeWindow });
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ path: String(input), init });
    const next = responses.shift();
    assert.ok(next, 'unexpected request');
    return new Response(JSON.stringify(next.body), { status: next.status || 200 });
  }) as typeof fetch;
  try {
    await check(calls);
  } finally {
    globalThis.fetch = originalFetch;
    if (originalWindow) Object.defineProperty(globalThis, 'window', originalWindow);
    else Reflect.deleteProperty(globalThis, 'window');
  }
}

test('普通网页保留默认登录合同，并先读回会话再返回用户', async () => {
  await run(
    false,
    [{ body: { user: alice, access_token: null } }, { body: { user: alice } }],
    async (calls) => {
      assert.deepEqual(await api.login('alice', 'synthetic-password'), { user: alice });
      assert.deepEqual(
        calls.map((call) => call.path),
        ['/api/auth/login', '/api/auth/me'],
      );
      assert.deepEqual(JSON.parse(String(calls[0].init?.body)), {
        username: 'alice',
        password: 'synthetic-password',
      });
      assert.ok(calls.every((call) => call.init?.credentials === 'same-origin'));
    },
  );
});

test('跨站内嵌显式申请 HttpOnly 分区会话，而不使用 Bearer 或本地存储', async () => {
  await run(
    true,
    [{ body: { user: alice, access_token: null } }, { body: { user: alice } }],
    async (calls) => {
      assert.deepEqual(await api.login('alice', 'synthetic-password'), { user: alice });
      assert.deepEqual(JSON.parse(String(calls[0].init?.body)), {
        username: 'alice',
        password: 'synthetic-password',
        client: 'web_embedded',
      });
      for (const call of calls) {
        assert.equal(call.init?.credentials, 'same-origin');
        assert.equal(new Headers(call.init?.headers).has('Authorization'), false);
      }
    },
  );
});

test('密码正确但 Cookie 未保存时不进入应用，也不误报登录过期', async () => {
  await run(
    true,
    [{ body: { user: alice } }, { status: 401, body: { error: { code: 'unauthenticated' } } }],
    async (calls) => {
      await assert.rejects(
        api.login('alice', 'synthetic-password'),
        (error) =>
          error instanceof ApiError &&
          error.code === 'browser_session_unavailable' &&
          !error.message.includes('已过期'),
      );
      assert.equal(calls.length, 2);
    },
  );
});

test('读回旧账号时拒绝将新登录用户与旧会话资料混用', async () => {
  await run(true, [{ body: { user: alice } }, { body: { user: bob } }], async () => {
    await assert.rejects(
      api.login('alice', 'synthetic-password'),
      (error) => error instanceof ApiError && error.code === 'browser_session_mismatch',
    );
  });
});

test('密码错误保持原有错误，且不继续读取会话', async () => {
  await run(
    true,
    [{ status: 401, body: { error: { code: 'invalid_credentials' } } }],
    async (calls) => {
      await assert.rejects(
        api.login('alice', 'wrong'),
        (error) =>
          error instanceof ApiError &&
          error.code === 'invalid_credentials' &&
          error.message === '账户或密码不正确',
      );
      assert.equal(calls.length, 1);
    },
  );
});

test('会话读取的服务错误不会被当成 Cookie 拦截', async () => {
  await run(
    true,
    [
      { body: { user: alice } },
      { status: 503, body: { error: { code: 'service_unavailable', message: '服务暂不可用' } } },
    ],
    async () => {
      await assert.rejects(
        api.login('alice', 'synthetic-password'),
        (error) =>
          error instanceof ApiError && error.status === 503 && error.code === 'service_unavailable',
      );
    },
  );
});
