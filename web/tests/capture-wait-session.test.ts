import test from 'node:test';
import assert from 'node:assert/strict';
import { RecordingSession } from '../src/session';
import { wav } from '../src/audio';
import { recovery } from '../src/recovery';
test('用户取消采集等待：解除finish、保留已交付PCM但不冒称drained/不发送finish', async (t) => {
  t.mock.property(globalThis, 'WebSocket', { OPEN: 1 });
  const value: any = new RecordingSession('cancel waiting', 'owner', () => {});
  value.state = { ...value.state, phase: 'recording' };
  const controls: string[] = [];
  value.socket = {
    readyState: 1,
    bufferedAmount: 0,
    send(data: unknown) {
      if (typeof data === 'string') controls.push(data);
    },
    close() {},
  };
  value.accept(Int16Array.from([1, 2, 3]));
  value.mic = {
    stop: () =>
      new Promise<void>((_, reject) =>
        value.inputAbort.signal.addEventListener(
          'abort',
          () => reject(new DOMException('cancelled', 'AbortError')),
          { once: true },
        ),
      ),
  };
  value.syncAudio = async () => {
    value.publish({ audio: wav(value.chunks) });
  };
  const finishing = value.finish();
  value.publish({ captureWarning: 'capture waiting', error: 'earlier ASR warning' });
  await value.cancelCaptureWait();
  await finishing;
  assert.equal(value.state.captureDrain, 'unconfirmed');
  assert.equal(value.state.phase, 'completed');
  assert.equal(value.state.recoveryState, 'failed');
  assert.equal(value.state.captureDrain, 'unconfirmed');
  assert.equal(value.state.audio.size, 50);
  assert.equal(value.state.captureWarning, '');
  assert.ok(!controls.includes('{"type":"finish"}'));
});

test('owner teardown aborts inaccessible capture waiting and retains delivered PCM with unconfirmed drain', async (t) => {
  t.mock.property(globalThis, 'WebSocket', { OPEN: 1 });
  t.mock.method(recovery, 'save', async () => '' as any);
  const value: any = new RecordingSession('owner expired', 'owner', () => {});
  value.state = { ...value.state, id: 'r', phase: 'recording' };
  value.socket = { readyState: 1, bufferedAmount: 0, send() {}, close() {} };
  value.accept(Int16Array.from([1, 2, 3]));
  let stopped = false;
  value.mic = {
    async stop() {
      assert.equal(value.inputAbort.signal.aborted, true);
      stopped = true;
    },
  };
  await value.preserveAndClose();
  assert.equal(stopped, true);
  assert.equal(value.state.captureDrain, 'unconfirmed');
  assert.equal(value.state.audio.size, 50);
  assert.equal(value.cancelled, true);
});
