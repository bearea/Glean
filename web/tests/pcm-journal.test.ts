import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { RecordingSession } from '../src/session';
import { PcmJournal, journalSegments } from '../src/pcmJournal';
import { recovery } from '../src/recovery';
import { api } from '../src/api';
function fakeIDB() {
  const databases = new Map<string, Map<string, unknown>>();
  let writes = 0;
  const control = { failAt: Infinity, delay: 0, hangWritesAt: Infinity, hangReads: false };
  return {
    control,
    open(name: string) {
      const rows = databases.get(name) || new Map<string, unknown>();
      databases.set(name, rows);
      const r: any = {};
      queueMicrotask(() => {
        r.result = {
          close() {},
          transaction() {
            const tx: any = {
              objectStore: () => ({
                get(key: string) {
                  const req: any = {};
                  queueMicrotask(() => {
                    req.result = rows.get(key);
                    req.onsuccess?.();
                    tx.oncomplete?.();
                  });
                  return req;
                },
                getAll() {
                  const req: any = {};
                  queueMicrotask(() => {
                    if (control.hangReads) return;
                    req.result = [...rows.values()];
                    tx.oncomplete?.();
                  });
                  return req;
                },
                put(value: any) {
                  const req: any = {};
                  setTimeout(() => {
                    if (++writes >= control.hangWritesAt) return;
                    if (writes >= control.failAt) {
                      tx.error = new DOMException('synthetic full', 'QuotaExceededError');
                      tx.onerror?.();
                    } else {
                      rows.set(value.key, structuredClone(value));
                      req.result = value.key;
                      tx.oncomplete?.();
                    }
                  }, control.delay);
                  return req;
                },
                delete(key: string) {
                  const req = {};
                  queueMicrotask(() => {
                    rows.delete(key);
                    tx.oncomplete?.();
                  });
                  return req;
                },
              }),
            };
            return tx;
          },
        };
        r.onsuccess?.();
      });
      return r;
    },
  };
}
const spin = async (predicate: () => boolean) => {
  const until = Date.now() + 10000;
  while (!predicate()) {
    assert.ok(Date.now() < until, 'bounded test wait');
    await new Promise((r) => setTimeout(r, 5));
  }
};
test('457秒原PCM与60秒发送积压：继续采集、持久化、有界浏览器缓存、单连接游标无重放', async (t) => {
  const db = fakeIDB();
  Object.defineProperty(globalThis, 'indexedDB', { configurable: true, writable: true, value: db });
  t.after(() => delete (globalThis as any).indexedDB);
  t.mock.property(globalThis, 'WebSocket', { OPEN: 1 });
  const value: any = new RecordingSession('synthetic', 'owner-A', () => {});
  value.state = { ...value.state, id: 'long', phase: 'recording' };
  let buffered = 500000,
    sends = 0;
  const received: ArrayBuffer[] = [];
  const socket = {
    readyState: 1,
    get bufferedAmount() {
      return buffered;
    },
    send(data: ArrayBuffer | string) {
      if (typeof data !== 'string') {
        received.push(data);
        sends++;
      }
    },
    close() {},
  };
  value.socket = socket;
  const expected = createHash('sha256');
  for (let i = 0; i < 3048; i++) {
    const pcm = Int16Array.from({ length: 2400 }, (_, j) => (i + j) % 32767);
    expected.update(new Uint8Array(pcm.buffer));
    value.accept(pcm);
    if (i % 100 === 99) await value.journal.settled();
  }
  const tail = Int16Array.from([3, 4, 5]);
  expected.update(new Uint8Array(tail.buffer));
  value.accept(tail);
  value.packetizer.flush();
  await value.journal.settled();
  await value.pump();
  assert.equal(value.state.phase, 'recording');
  assert.equal(value.state.asrState, 'delayed');
  assert.equal(sends, 0);
  assert.equal(value.chunks.length, 0);
  assert.equal((await journalSegments('owner-A', 'long')).length, 3049);
  assert.equal((await recovery.list('owner-B')).length, 0);
  const recovered = await recovery.list('owner-A');
  assert.equal(recovered.length, 1);
  assert.equal(recovered[0].audio.size, 3048 * 4800 + 6 + 44);
  buffered = 0;
  await value.pump();
  await spin(() => sends === 3049);
  const actual = createHash('sha256');
  for (const packet of received) actual.update(new Uint8Array(packet));
  assert.equal(actual.digest('hex'), expected.digest('hex'));
  assert.equal(value.sendCursor, 3050);
  assert.equal(value.socket, socket);
  assert.equal(value.state.asrState, 'live');
  value.cancel();
  t.diagnostic(
    JSON.stringify({
      synthetic: true,
      seconds: (3048 * 2400 + 3) / 16000,
      packets: sends,
      hashExact: true,
      oldThresholdExceeded: true,
      automaticReconnects: 0,
    }),
  );
});
test('配额错误保留已提交和未提交PCM；明确失败后用户可下载，没有伪final', async (t) => {
  const db = fakeIDB();
  db.control.failAt = 2;
  Object.defineProperty(globalThis, 'indexedDB', { configurable: true, writable: true, value: db });
  t.after(() => delete (globalThis as any).indexedDB);
  t.mock.property(globalThis, 'WebSocket', { OPEN: 1 });
  t.mock.method(api, 'upload', async () => {
    throw new Error('synthetic offline');
  });
  const value: any = new RecordingSession('quota', 'owner-A', () => {});
  value.state = { ...value.state, id: 'quota', phase: 'recording' };
  value.socket = { readyState: 1, bufferedAmount: 500000, send() {}, close() {} };
  value.mic = {
    async stop() {
      value.accept(Int16Array.from([8, 9]));
    },
  };
  value.accept(new Int16Array(2400).fill(1));
  value.accept(new Int16Array(2400).fill(2));
  await spin(() => value.storageFailed);
  await value.failurePreservation;
  assert.equal(value.state.phase, 'error');
  assert.match(value.state.error, /本地原音保存失败/);
  assert.equal(value.state.synced, false);
  assert.equal(value.state.snapshot, null);
  const audio = await value.journal.audio();
  assert.equal(audio.size, 44 + 9600 + 4);
  const bytes = new DataView(await audio.arrayBuffer());
  assert.equal(bytes.getInt16(audio.size - 2, true), 9);
  value.cancel();
});
test('持久分块定档后保留原音；按owner隔离', async (t) => {
  Object.defineProperty(globalThis, 'indexedDB', {
    configurable: true,
    writable: true,
    value: fakeIDB(),
  });
  t.after(() => delete (globalThis as any).indexedDB);
  const a = new PcmJournal('A', 'same', 'a'),
    b = new PcmJournal('B', 'same', 'b');
  a.append(Int16Array.from([1]).buffer);
  b.append(Int16Array.from([2]).buffer);
  await Promise.all([a.settled(), b.settled()]);
  assert.equal((await recovery.list('A')).length, 1);
  await recovery.markSynced('A', 'same');
  assert.equal((await recovery.list('A')).length, 0);
  assert.equal((await recovery.list('B')).length, 1);
  assert.equal((await recovery.list('A', true)).length, 1);
  assert.equal((await journalSegments('A', 'same')).length, 1);
});

test('finish积压等待中cancel会结束drain，不发送finish、不无限循环', async (t) => {
  const db = fakeIDB();
  Object.defineProperty(globalThis, 'indexedDB', { configurable: true, writable: true, value: db });
  t.after(() => delete (globalThis as any).indexedDB);
  t.mock.property(globalThis, 'WebSocket', { OPEN: 1 });
  const value: any = new RecordingSession('cancel', 'owner-A', () => {});
  value.state = { ...value.state, id: 'cancel', phase: 'recording' };
  const controls: string[] = [];
  value.socket = {
    readyState: 1,
    bufferedAmount: 500000,
    send(data: unknown) {
      if (typeof data === 'string') controls.push(data);
    },
    close() {},
  };
  value.accept(new Int16Array(2400));
  await value.journal.settled();
  const finishing = value.finish();
  await new Promise((r) => setTimeout(r, 20));
  value.cancel();
  await Promise.race([
    finishing,
    new Promise((_, reject) => setTimeout(() => reject(new Error('drain did not cancel')), 500)),
  ]);
  assert.ok(!controls.includes('{"type":"finish"}'));
});
test('IDB写与读真正挂起：内存有界停采、仅可用尾片段可下载、禁止冒充完整上传', async (t) => {
  const db = fakeIDB();
  Object.defineProperty(globalThis, 'indexedDB', { configurable: true, writable: true, value: db });
  t.after(() => delete (globalThis as any).indexedDB);
  t.mock.property(globalThis, 'WebSocket', { OPEN: 1 });
  let uploads = 0;
  t.mock.method(api, 'upload', async () => {
    uploads++;
    return {} as any;
  });
  const value: any = new RecordingSession('hung', 'owner-A', () => {});
  value.state = { ...value.state, id: 'hung', phase: 'recording' };
  value.socket = { readyState: 1, bufferedAmount: 500000, send() {}, close() {} };
  value.accept(new Int16Array(2400).fill(1));
  await value.journal.settled();
  value.journal.pendingLimit = 4800;
  db.control.hangWritesAt = 2;
  db.control.hangReads = true;
  value.accept(new Int16Array(2400).fill(2));
  value.accept(new Int16Array(2400).fill(3));
  await spin(() => value.storageFailed);
  await value.failurePreservation;
  assert.equal(value.state.phase, 'error');
  assert.equal(value.state.audioComplete, false);
  assert.equal(value.state.audio.size, 44 + 9600);
  assert.match(value.state.error, /片段/);
  assert.equal(uploads, 0);
  assert.equal(value.state.synced, false);
  value.cancel();
});

test('finish与native final并发进入IDB音频读取时只保存/上传一次', async (t) => {
  const db = fakeIDB();
  Object.defineProperty(globalThis, 'indexedDB', { configurable: true, writable: true, value: db });
  t.after(() => delete (globalThis as any).indexedDB);
  t.mock.property(globalThis, 'WebSocket', { OPEN: 1 });
  let uploads = 0;
  t.mock.method(api, 'upload', async () => {
    uploads++;
    return {} as any;
  });
  const value: any = new RecordingSession('once', 'owner-A', () => {});
  value.state = { ...value.state, id: 'once', phase: 'finishing' };
  value.socket = { readyState: 1, bufferedAmount: 0, send() {}, close() {} };
  value.accept(new Int16Array(2400));
  await value.journal.settled();
  let release!: () => void;
  const barrier = new Promise<void>((r) => (release = r)),
    read = value.localAudio.bind(value);
  value.localAudio = async () => {
    await barrier;
    return read();
  };
  const first = value.syncAudio(),
    second = value.syncAudio();
  release();
  await Promise.all([first, second]);
  assert.equal(uploads, 1);
  assert.equal(value.state.synced, true);
  assert.equal((await recovery.list('owner-A')).length, 0);
  value.cancel();
});

test('重载恢复分块存在序号缺口时标为片段，禁止冒充完整原音', async (t) => {
  const db = fakeIDB();
  Object.defineProperty(globalThis, 'indexedDB', { configurable: true, writable: true, value: db });
  t.after(() => delete (globalThis as any).indexedDB);
  const journal = new PcmJournal('A', 'gap', 'gap');
  for (let i = 0; i < 3; i++) journal.append(new Int16Array(2400).buffer);
  await journal.settled();
  await new Promise<void>((resolve) => {
    const r = db.open('glean-pcm-journal') as any;
    r.onsuccess = () => {
      const tx = r.result.transaction('segments', 'readwrite');
      tx.objectStore('segments').delete(JSON.stringify(['A', 'gap', 2]));
      tx.oncomplete = resolve;
    };
  });
  const [backup] = await recovery.list('A');
  assert.equal(backup.incomplete, true);
  assert.equal(backup.audio.size, 44 + 9600);
});

test('本机写入阻塞时，实时音频仍按顺序发送，随后完整写入本机备份', async (t) => {
  const db = fakeIDB();
  db.control.delay = 300;
  Object.defineProperty(globalThis, 'indexedDB', { configurable: true, writable: true, value: db });
  t.after(() => delete (globalThis as any).indexedDB);
  t.mock.property(globalThis, 'WebSocket', { OPEN: 1 });
  const session: any = new RecordingSession('synthetic', 'owner-A', () => {});
  session.state = { ...session.state, id: 'slow-backup', phase: 'recording' };
  const sent: number[] = [];
  const controls: string[] = [];
  t.mock.method(session, 'syncAudio', async () => {});
  session.socket = {
    readyState: 1,
    bufferedAmount: 0,
    send(data: ArrayBuffer | string) {
      if (typeof data === 'string') controls.push(data);
      else sent.push(new DataView(data).getInt16(0, true));
    },
    close() {},
  };

  try {
    session.accept(new Int16Array(2400).fill(10));
    session.accept(new Int16Array(2400).fill(20));
    await new Promise((resolve) => setTimeout(resolve, 80));
    assert.deepEqual(sent, [10, 20]);
    await session.finish();
    assert.deepEqual(controls, ['{"type":"finish"}']);
    assert.deepEqual(await journalSegments('owner-A', 'slow-backup'), []);
    await session.journal.settled();
    assert.equal((await journalSegments('owner-A', 'slow-backup')).length, 2);
    assert.deepEqual(sent, [10, 20]);
  } finally {
    session.cancel();
    await session.journal.settled();
  }
});
