import test from 'node:test';
import assert from 'node:assert/strict';
import { RecordingSession } from '../src/session';
function setup(t: any) {
  const sockets: any[] = [];
  class Socket {
    static OPEN = 1;
    readyState = 1;
    bufferedAmount = 0;
    onopen: any;
    onmessage: any;
    onerror: any;
    onclose: any;
    sent: any[] = [];
    constructor(readonly url: string) {
      sockets.push(this);
    }
    send(data: any) {
      this.sent.push(data);
    }
    close() {
      this.readyState = 3;
      this.onclose?.();
    }
    message(data: any) {
      this.onmessage?.({ data: JSON.stringify(data) });
    }
  }
  t.mock.property(globalThis, 'WebSocket', Socket as any);
  const s: any = new RecordingSession('test', 'owner', () => {});
  s.state = { ...s.state, id: 'r', phase: 'recording' };
  s.streamUrl = 'ws://example.test/api/asr/recordings/r/stream?result_view=normalized_v1';
  s.socket = new Socket('old');
  s.attachSocket(s.socket, 0);
  s.syncAudio = async () => s.publish({ synced: true });
  s.context = { state: 'running', resume: async () => {}, close: async () => {} };
  s.mic = { pause: async () => {}, resume: async () => {}, stop: async () => {} };
  const ready = () => {
    const ws = sockets.at(-1),
      u = new URL(ws.url);
    ws.message({ type: 'ready', recording_id: 'r', segment_id: u.searchParams.get('segment_id') });
  };
  return { s, sockets, ready };
}
test('failed transport continuation waits ready and sends only new PCM with actual offset', async (t) => {
  const { s, sockets, ready } = setup(t);
  s.accept(new Int16Array(2400));
  s.packetizer.flush();
  s.pauseForBackground();
  await s.pauseTask;
  s.networkFailed = true;
  await s.togglePause();
  assert.equal(sockets.length, 2);
  assert.equal(s.state.phase, 'recording');
  assert.equal(s.state.asrState, 'connecting');
  assert.equal(new URL(sockets[1].url).searchParams.get('offset_ms'), '150');
  s.accept(new Int16Array(2400));
  assert.equal(sockets[1].sent.length, 0);
  ready();
  await s.reconnectTask;
  assert.equal(sockets[1].sent.length, 1);
  assert.equal(sockets[1].sent[0].byteLength, 4800);
  s.cancel();
});
test('dead socket reconnect accepts global snapshots once; old close/error/result cannot poison new session', async (t) => {
  const { s, sockets, ready } = setup(t);
  const old = sockets[0],
    late = old.onmessage,
    closed = old.onclose,
    error = old.onerror;
  s.networkFailed = true;
  s.retryRealtime();
  ready();
  await s.reconnectTask;
  sockets[1].message({
    type: 'result',
    recording_id: 'r',
    version: 4,
    text: '旧稿加新段',
    utterances: [],
    is_final: false,
  });
  late({
    data: JSON.stringify({
      type: 'result',
      recording_id: 'r',
      version: 99,
      text: '旧socket迟到',
      utterances: [],
      is_final: false,
    }),
  });
  closed();
  error();
  assert.equal(s.state.snapshot.text, '旧稿加新段');
  assert.equal(s.networkFailed, false);
  s.cancel();
});
test('two resumes use distinct segment IDs and monotonic actual PCM offsets; foreground pause keeps original socket', async (t) => {
  const { s, sockets, ready } = setup(t);
  await s.togglePause();
  await s.togglePause();
  assert.equal(sockets.length, 1);
  for (let i = 0; i < 2; i++) {
    s.accept(new Int16Array(2400));
    s.pauseForBackground();
    await s.pauseTask;
    s.networkFailed = true;
    await s.togglePause();
    ready();
    await s.reconnectTask;
  }
  const urls = sockets.slice(1).map((w) => new URL(w.url));
  assert.notEqual(urls[0].searchParams.get('segment_id'), urls[1].searchParams.get('segment_id'));
  assert.deepEqual(
    urls.map((u) => u.searchParams.get('offset_ms')),
    ['150', '300'],
  );
  s.cancel();
});
test('failed ready keeps recording original and explicit retry opens one more connection', async (t) => {
  const { s, sockets, ready } = setup(t);
  s.networkFailed = true;
  s.retryRealtime();
  sockets[1].onerror();
  await s.reconnectTask;
  assert.equal(s.state.phase, 'recording');
  assert.equal(s.networkFailed, true);
  s.accept(new Int16Array(2400));
  s.retryRealtime();
  ready();
  await s.reconnectTask;
  assert.equal(sockets.length, 3);
  assert.equal(s.networkFailed, false);
  s.cancel();
});
test('finish while connecting cancels late ready and makes no file POST; draft stays unfinalized', async (t) => {
  const { s, sockets, ready } = setup(t);
  let calls = 0;
  t.mock.method(globalThis, 'fetch', async () => {
    calls++;
    throw Error('forbidden');
  });
  s.networkFailed = true;
  s.retryRealtime();
  await s.finish();
  ready();
  await s.reconnectTask;
  assert.equal(calls, 0);
  assert.equal(s.state.phase, 'completed');
  assert.equal(s.state.snapshot, null);
  assert.equal(s.state.synced, true);
  s.cancel();
});
test('old journal read completing after epoch switch cannot send old packet or advance new cursor', async (t) => {
  const { s, sockets, ready } = setup(t);
  let release!: (data: ArrayBuffer) => void;
  s.journal = { count: 3, packet: () => new Promise<ArrayBuffer>((r) => (release = r)) };
  void s.pump();
  await new Promise((r) => setImmediate(r));
  s.retryRealtime();
  assert.equal(s.sendCursor, 4);
  release(new ArrayBuffer(4800));
  await new Promise((r) => setImmediate(r));
  ready();
  await s.reconnectTask;
  assert.equal(s.sendCursor, 4);
  assert.equal(sockets[1].sent.length, 0);
  s.cancel();
});
test('capture interruption while manually paused keeps a healthy connection on continue', async (t) => {
  const { s, sockets, ready } = setup(t);
  await s.togglePause();
  s.pauseForBackground();
  assert.equal(s.state.pauseReason, 'capture');
  await s.togglePause();
  assert.equal(sockets.length, 1);
  assert.equal(s.state.phase, 'recording');
  s.cancel();
});
test('resume session expiration preserves the original authentication teardown', async (t) => {
  const { s, sockets } = setup(t);
  let expired = 0;
  s.expired = () => expired++;
  s.networkFailed = true;
  s.retryRealtime();
  sockets[1].message({ type: 'error', code: 'session_expired', message: 'expired' });
  await s.reconnectTask;
  assert.equal(expired, 1);
  assert.equal(s.state.phase, 'error');
  assert.equal(s.stopped, true);
  s.cancel();
});
