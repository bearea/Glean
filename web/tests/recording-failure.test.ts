import { test } from 'node:test';
import assert from 'node:assert/strict';
import { RecordingSession } from '../src/session';
import { recovery } from '../src/recovery';
import { api } from '../src/api';
import { recordingErrorMeta, RecordingTransportError } from '../src/recordingError';

function fakeIDB() {
  const rows = new Map<string, unknown>();
  return {
    open() {
      const opening: any = {};
      queueMicrotask(() => {
        opening.result = {
          close() {},
          transaction() {
            const tx: any = {
              objectStore: () => ({
                get(key: string) {
                  const req: any = {
                    result: rows.has(key) ? structuredClone(rows.get(key)) : undefined,
                  };
                  queueMicrotask(() => {
                    req.onsuccess?.();
                    tx.oncomplete?.();
                  });
                  return req;
                },
                put(value: any) {
                  rows.set(value.key, structuredClone(value));
                  const req = { result: value.key };
                  queueMicrotask(() => tx.oncomplete?.());
                  return req;
                },
                getAll() {
                  const req = { result: [...rows.values()].map((value) => structuredClone(value)) };
                  queueMicrotask(() => tx.oncomplete?.());
                  return req;
                },
                delete(key: string) {
                  rows.delete(key);
                  const req = { result: undefined };
                  queueMicrotask(() => tx.oncomplete?.());
                  return req;
                },
              }),
            };
            return tx;
          },
        };
        opening.onsuccess?.();
      });
      return opening;
    },
  };
}
function session() {
  const value: any = new RecordingSession('synthetic', 'owner-A', () => {});
  value.state = {
    ...value.state,
    phase: 'recording',
    id: 'r',
    snapshot: {
      type: 'result',
      recording_id: 'r',
      version: 1,
      text: '保留暂稿',
      utterances: [],
      is_final: false,
    },
  };
  return value;
}

test('错误白名单拒绝正文/URL/token字段，pending audio保留错误与owner隔离', async (t) => {
  Object.defineProperty(globalThis, 'indexedDB', {
    configurable: true,
    writable: true,
    value: fakeIDB(),
  });
  t.after(() => {
    delete (globalThis as any).indexedDB;
  });
  const meta = recordingErrorMeta('server', {
    code: 'ASR_CLOUD_ERROR',
    stage: 'receive',
    request_id: 'req-123',
    logid: '123456',
    message: '正文不复制',
    token: 'secret',
    details: {
      cloud_request_id: 'ignored',
      status_code: 45000081,
      sent_samples: 16000,
      exception_type: 'TimeoutError',
      authorization: 'Bearer secret',
      text: '文字不复制',
      url: 'https://private',
    },
  });
  assert.deepEqual(meta, {
    origin: 'server',
    code: 'ASR_CLOUD_ERROR',
    stage: 'receive',
    requestId: 'req-123',
    logId: '123456',
    details: { status_code: 45000081, sent_samples: 16000, exception_type: 'TimeoutError' },
  });
  const unsafe = recordingErrorMeta('server', {
    code: 'https://bad',
    stage: 'unsafe stage',
    request_id: 'Bearer secret',
    logid: 'x'.repeat(129),
    details: { status_code: NaN, sent_samples: -1, exception_type: 'bad/value' },
  });
  assert.equal(unsafe.code, undefined);
  assert.equal(unsafe.requestId, undefined);
  assert.equal(unsafe.logId, undefined);
  assert.equal(unsafe.details?.sent_samples, undefined);
  assert.equal(
    recordingErrorMeta('server', { details: { status_code: -45000081, sent_samples: -1 } }).details
      ?.status_code,
    -45000081,
  );
  await recovery.save('owner-A', 'same', 'title', new Blob(['a']), 'audio', {
    error: '原错误文案',
    errorMeta: meta,
  });
  await recovery.save('owner-B', 'same', 'title', new Blob(['b']), 'audio', { error: 'B错误' });
  const [a] = await recovery.list('owner-A'),
    [b] = await recovery.list('owner-B');
  assert.equal(a.owner, 'owner-A');
  assert.equal(a.error, '原错误文案');
  assert.deepEqual(a.errorMeta, meta);
  assert.equal(await a.audio.text(), 'a');
  assert.equal(b.owner, 'owner-B');
  assert.equal(b.errorMeta, undefined);
  await recovery.markSynced('owner-B', 'same');
  assert.equal((await recovery.list('owner-A')).length, 1);
  assert.equal((await recovery.list('owner-B')).length, 0);
  const [retained] = await recovery.list('owner-B', true);
  assert.equal(retained.synced, true);
  assert.equal(await retained.audio.text(), 'b');
});

test('失败立即error，stop屏障前queued尾音只收集一次，失败WS零发送，WAV/诊断完整保留', async (t) => {
  t.mock.property(globalThis, 'WebSocket', { OPEN: 1 });
  Object.defineProperty(globalThis, 'indexedDB', {
    configurable: true,
    writable: true,
    value: fakeIDB(),
  });
  t.after(() => {
    delete (globalThis as any).indexedDB;
  });
  t.mock.method(api, 'upload', async () => {
    throw new Error('synthetic offline');
  });
  for (const overlap of ['fail', 'finish-fail', 'fail-cancel']) {
    const value = session();
    let stops = 0,
      sends = 0,
      release!: () => void;
    value.socket = {
      readyState: 1,
      bufferedAmount: 0,
      send() {
        sends++;
      },
      close() {},
    };
    value.mic = {
      async stop() {
        stops++;
        await new Promise<void>((resolve) => (release = resolve));
        value.accept(Int16Array.from([4, 5, 6]));
      },
    };
    value.accept(Int16Array.from([1, 2, 3]));
    const finishing = overlap === 'finish-fail' ? value.finish() : Promise.resolve();
    const meta = recordingErrorMeta('server', {
      code: 'ASR_CLOUD_ERROR',
      details: {
        local_stage: 'receive',
        cloud_request_id: 'req-1',
        cloud_logid: '123',
        status_code: 45000081,
      },
    });
    const failing = value.fail('合成等待音频包超时', meta);
    assert.equal(value.state.phase, 'error');
    assert.equal(value.state.snapshot.text, '保留暂稿');
    assert.equal(value.state.audio, null);
    assert.equal(value.fail('重复失败'), failing);
    if (overlap === 'fail-cancel') value.cancel();
    assert.equal(stops, 1);
    release();
    await Promise.all([finishing, failing]);
    assert.equal(stops, 1);
    assert.equal(sends, 0);
    assert.equal(value.state.phase, 'error');
    assert.equal(value.state.snapshot.text, '保留暂稿');
    assert.equal(value.state.seconds, 6 / 16000);
    const [pending] = await recovery.list('owner-A');
    assert.equal(pending.error, '合成等待音频包超时');
    assert.deepEqual(pending.errorMeta, meta);
    const view = new DataView(await pending.audio.arrayBuffer());
    assert.equal(view.getUint32(40, true), 12);
    assert.deepEqual(
      Array.from({ length: 6 }, (_, i) => view.getInt16(44 + i * 2, true)),
      [1, 2, 3, 4, 5, 6],
    );
    assert.equal(pending.audio.size, 56);
    assert.equal(value.state.audio.size, 56);
  }
});

test('socket已关闭仍明确失败，旧384000字节guard不再截断发送', (t) => {
  t.mock.property(globalThis, 'WebSocket', { OPEN: 1 });
  const closed = session();
  closed.socket = {
    readyState: 3,
    bufferedAmount: 0,
    send() {
      throw new Error('must not send');
    },
  };
  assert.throws(
    () => closed.accept(new Int16Array(2400)),
    (error: unknown) =>
      error instanceof RecordingTransportError && error.meta.origin === 'socket_closed',
  );
  const value = session();
  let sends = 0;
  value.socket = {
    readyState: 1,
    bufferedAmount: 384001,
    send() {
      sends++;
    },
  };
  value.accept(new Int16Array(2400));
  assert.equal(sends, 1);
});

test('实际session.start消息处理和microphone适配器：服务端错误屏障保尾，晚final不能复活', async (t) => {
  const globals = [
    'navigator',
    'AudioContext',
    'AudioWorkletNode',
    'WebSocket',
    'location',
    'indexedDB',
  ];
  const originals = new Map(
    globals.map((name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)]),
  );
  t.after(() => {
    for (const name of globals) {
      const descriptor = originals.get(name);
      if (descriptor) Object.defineProperty(globalThis, name, descriptor);
      else delete (globalThis as any)[name];
    }
  });
  const put = (name: string, value: unknown) =>
    Object.defineProperty(globalThis, name, { configurable: true, writable: true, value });
  let node: any,
    socket: any,
    drain!: () => void,
    stopCommands = 0,
    sends = 0;
  const track = { readyState: 'live', onended: null, stop() {} };
  put('navigator', {
    mediaDevices: {
      getUserMedia: async () => ({ getTracks: () => [track], getAudioTracks: () => [track] }),
    },
  });
  put('location', {
    origin: 'https://synthetic.example',
    host: 'synthetic.example',
    protocol: 'https:',
  });
  put('indexedDB', fakeIDB());
  const connection = { connect() {}, disconnect() {} };
  put(
    'AudioContext',
    class {
      sampleRate = 48000;
      destination = {};
      audioWorklet = { async addModule() {} };
      async resume() {}
      async close() {}
      createMediaStreamSource() {
        return connection;
      }
      createGain() {
        return { ...connection, gain: { value: 1 } };
      }
      createAnalyser() {
        return { ...connection, fftSize: 256, getFloatTimeDomainData() {} };
      }
    },
  );
  put(
    'AudioWorkletNode',
    class {
      port: any = {
        onmessage: null,
        postMessage: (command: any) => {
          assert.equal(command.type, 'stop');
          stopCommands++;
          drain = () => {
            this.port.onmessage({ data: new Float32Array(9).fill(0.2).buffer });
            this.port.onmessage({ data: { type: 'drained', id: command.id } });
          };
        },
      };
      constructor() {
        node = this;
      }
      connect() {}
      disconnect() {}
    },
  );
  put(
    'WebSocket',
    class {
      static OPEN = 1;
      readyState = 1;
      bufferedAmount = 0;
      onopen?: () => void;
      onmessage?: Function;
      onclose?: () => void;
      constructor(url: string, protocol: string) {
        socket = this;
        const parsed = new URL(url);
        assert.equal(parsed.protocol, 'wss:');
        assert.equal(parsed.searchParams.get('result_view'), 'normalized_v1');
        assert.equal(parsed.searchParams.get('origin'), 'preserved');
        assert.equal(protocol, 'glean-asr-simple-v1');
        queueMicrotask(() => this.onopen?.());
      }
      send() {
        sends++;
      }
      close() {
        this.readyState = 3;
        this.onclose?.();
      }
    },
  );
  t.mock.method(api, 'create', async () => ({
    recording_id: 'r',
    stream_url: '/api/asr/recordings/r/stream?origin=preserved',
  }));
  t.mock.method(api, 'upload', async () => {
    throw new Error('synthetic offline');
  });
  const value: any = new RecordingSession('test', 'owner-A', () => {});
  await value.start();
  node.port.onmessage({ data: new Float32Array(6).fill(0.1).buffer });
  socket.onmessage({
    data: JSON.stringify({
      type: 'result',
      recording_id: 'r',
      version: 1,
      text: '暂稿',
      utterances: [],
      is_final: false,
    }),
  });
  socket.onmessage({
    data: JSON.stringify({
      type: 'error',
      code: 'ASR_CLOUD_ERROR',
      stage: 'receive',
      message: '等待音频包超时',
      details: {
        status_code: 45000081,
        cloud_request_id: 'req-integration',
        cloud_logid: '12345',
        token: 'secret',
      },
    }),
  });
  assert.equal(value.state.phase, 'recording');
  assert.equal(value.state.asrState, 'interrupted');
  assert.equal(value.state.audio, null);
  assert.equal(stopCommands, 0);
  node.port.onmessage({ data: new Float32Array(6).fill(0.1).buffer });
  socket.onmessage({
    data: JSON.stringify({
      type: 'result',
      recording_id: 'r',
      version: 2,
      text: '迟到final',
      utterances: [],
      is_final: true,
    }),
  });
  const finishing = value.finish();
  drain();
  await finishing;
  await value.failurePreservation;
  const [pending] = await recovery.list('owner-A');
  assert.equal(value.state.phase, 'completed');
  assert.equal(value.state.recoveryState, 'failed');
  assert.equal(value.state.snapshot.text, '暂稿');
  assert.equal(pending.audio.size, 58);
  assert.equal(new DataView(await pending.audio.arrayBuffer()).getUint32(40, true), 14);
  assert.match(pending.error, /暂稿/);
  assert.equal(pending.errorMeta?.requestId, 'req-integration');
  assert.equal(pending.errorMeta?.logId, '12345');
  assert.equal((pending.errorMeta as any).token, undefined);
  assert.equal(stopCommands, 1);
  assert.equal(sends, 0);
  assert.equal(node.port.onmessage, null);
});

test('finish上传在途后server fail，原待同步行补齐诊断，上传失败不丢且不重建音频/重传', async (t) => {
  t.mock.property(globalThis, 'WebSocket', { OPEN: 1 });
  Object.defineProperty(globalThis, 'indexedDB', {
    configurable: true,
    writable: true,
    value: fakeIDB(),
  });
  t.after(() => {
    delete (globalThis as any).indexedDB;
  });
  for (const rejectBeforePreserve of [false, true]) {
    let enterUpload!: () => void, rejectUpload!: (reason: Error) => void;
    const uploaded = new Promise<void>((resolve) => (enterUpload = resolve));
    const uploading = new Promise<never>((_, reject) => (rejectUpload = reject));
    const originalSave = recovery.save;
    const save = t.mock.method(recovery, 'save', (...args: Parameters<typeof recovery.save>) =>
      originalSave(...args),
    );
    const upload = t.mock.method(api, 'upload', async () => {
      enterUpload();
      return await uploading;
    });
    const value = session();
    value.socket = { readyState: 1, bufferedAmount: 0, send() {}, close() {} };
    value.mic = { async stop() {} };
    value.accept(Int16Array.from([1, 2, 3]));
    await value.finish();
    await uploaded;
    const originalAudio = value.state.audio;
    assert.equal((await recovery.list('owner-A'))[0].error, '');
    const meta = recordingErrorMeta('server', {
      code: 'ASR_CLOUD_ERROR',
      stage: 'receive',
      details: { status_code: -45000081, cloud_request_id: 'req-upload', cloud_logid: '12345' },
    });
    const failing = value.fail('合成上传在途时上游报错', meta);
    assert.equal(value.state.phase, 'error');
    if (rejectBeforePreserve) rejectUpload(new Error('synthetic early upload rejection'));
    await failing;
    let [pending] = await recovery.list('owner-A');
    assert.equal(pending.error, '合成上传在途时上游报错');
    assert.deepEqual(pending.errorMeta, meta);
    if (!rejectBeforePreserve) rejectUpload(new Error('synthetic upload rejected'));
    await new Promise<void>((resolve) => setImmediate(resolve));
    [pending] = await recovery.list('owner-A');
    assert.equal(value.state.syncing, false);
    assert.equal(value.state.synced, false);
    assert.equal(value.state.audio, originalAudio);
    assert.equal(pending.audio.size, 50);
    assert.equal(pending.errorMeta?.details?.status_code, -45000081);
    assert.equal(pending.error, '合成上传在途时上游报错');
    assert.equal(save.mock.callCount(), 1);
    assert.equal(upload.mock.callCount(), 1);
    save.mock.restore();
    upload.mock.restore();
  }
});
