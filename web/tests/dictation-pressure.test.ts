import { test } from 'node:test';
import assert from 'node:assert/strict';
import { DictationSession } from '../src/dictation';
test('听写旧6秒积压不截断，受60秒产品音频上限约束；断云后保全原音，取消清理', async (t) => {
  t.mock.property(globalThis, 'WebSocket', { OPEN: 1 });
  const value: any = new DictationSession(() => {});
  value.upstreamReady = true;
  value.state = { ...value.state, phase: 'listening' };
  let buffered = 500000;
  const received: ArrayBuffer[] = [];
  value.socket = {
    readyState: 1,
    get bufferedAmount() {
      return buffered;
    },
    send(packet: ArrayBuffer) {
      received.push(packet);
    },
    close() {},
  };
  value.packets = Array.from({ length: 100 }, () => new ArrayBuffer(4800));
  value.pump();
  assert.equal(value.state.phase, 'listening');
  assert.equal(value.state.asrState, 'delayed');
  assert.equal(value.packets.length, 100);
  assert.equal(received.length, 0);
  buffered = 0;
  value.pump();
  assert.equal(received.length, 100);
  assert.equal(value.packets.length, 0);
  value.original = [Int16Array.from([1, 2, 3])];
  value.interrupt('synthetic cloud closed');
  assert.equal(value.state.phase, 'listening');
  assert.equal(value.state.asrState, 'interrupted');
  value.mic = {
    async stop() {
      value.original.push(Int16Array.from([4, 5]));
    },
  };
  await value.finish();
  assert.equal(value.state.phase, 'error');
  assert.equal(value.state.audio.size, 54);
  assert.match(value.state.error, /暂稿/);
  value.cancel();
  assert.equal(value.state.audio, undefined);
  assert.equal(value.original.length, 0);
});
