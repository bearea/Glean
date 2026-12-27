import { test } from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { RecordingSession } from '../src/session';
import { api } from '../src/api';
import { recovery } from '../src/recovery';
import { microphone } from '../src/audio';

test('真实Worklet代码：暂停/停止屏障位于先前PCM之后，恢复再次产音', () => {
  const posted: unknown[] = [];
  let Processor: any;
  vm.runInNewContext(readFileSync('public/capture-worklet.js', 'utf8'), {
    AudioWorkletProcessor: class {
      port = { postMessage: (m: unknown) => posted.push(m), onmessage: null };
    },
    registerProcessor: (_: string, P: any) => {
      Processor = P;
    },
    Float32Array,
    sampleRate: 48000,
  });
  const worklet = new Processor();
  const input = [[Float32Array.from([0.1, 0.2, 0.3])]];
  worklet.process(input);
  worklet.port.onmessage({ data: { type: 'pause', id: 1 } });
  worklet.process(input);
  assert.equal(posted.length, 2);
  assert.ok(posted[0] instanceof ArrayBuffer);
  assert.deepEqual(JSON.parse(JSON.stringify(posted[1])), { type: 'drained', id: 1 });
  worklet.port.onmessage({ data: { type: 'resume', id: 2 } });
  worklet.process(input);
  worklet.port.onmessage({ data: { type: 'stop', id: 3 } });
  worklet.process(input);
  assert.equal(posted.length, 5);
  assert.ok(posted[3] instanceof ArrayBuffer);
  assert.equal((posted[4] as any).id, 3);
});
test('mic stop等待在途PCM与drained后才disconnect/关track', async () => {
  const events: string[] = [];
  let node: any;
  const track = { readyState: 'live', onended: null, stop: () => events.push('track-stop') };
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true,
    value: {
      mediaDevices: {
        getUserMedia: async () => ({ getTracks: () => [track], getAudioTracks: () => [track] }),
      },
    },
  });
  (globalThis as any).AudioWorkletNode = class {
    port: any = {
      onmessage: null,
      postMessage: (command: any) =>
        setTimeout(() => {
          this.port.onmessage({ data: Float32Array.from([0.4, 0.5]).buffer });
          this.port.onmessage({ data: { type: 'drained', id: command.id } });
        }, 5),
    };
    constructor() {
      node = this;
    }
    connect() {}
    disconnect() {
      events.push('disconnect');
    }
  };
  const connection = {
    connect() {},
    disconnect() {
      events.push('source-disconnect');
    },
  };
  const context: any = {
    audioWorklet: { addModule: async () => {} },
    createMediaStreamSource: () => connection,
    createGain: () => ({ ...connection, gain: { value: 1 } }),
    destination: {},
  };
  const mic = await microphone(
    context,
    (pcm) => {
      events.push(`pcm:${pcm.length}`);
    },
    () => {},
  );
  const stopping = mic.stop();
  assert.equal(events.length, 0);
  await stopping;
  assert.equal(events[0], 'pcm:2');
  assert.ok(events.indexOf('disconnect') > 0);
  assert.equal(events.at(-1), 'track-stop');
  assert.equal(node.port.onmessage, null);
});
test('session暂停立即送尾包，finish等异步尾PCM后再发控制帧，close无final立即error', async () => {
  const originalUpload = api.upload,
    originalSave = recovery.save,
    originalRemove = recovery.markSynced;
  api.upload = async () => ({ audio_url: '/audio' });
  recovery.save = async () => '' as any;
  recovery.markSynced = async () => undefined;
  try {
    const updates: string[] = [],
      sent: unknown[] = [];
    const session: any = new RecordingSession('test', 'owner-A', (state) =>
      updates.push(state.phase),
    );
    session.socket = {
      readyState: 1,
      bufferedAmount: 0,
      send: (value: unknown) => sent.push(value),
      close() {},
    };
    session.state = { ...session.state, phase: 'recording', id: 'r' };
    session.mic = {
      pause: async () => {
        await new Promise((r) => setTimeout(r, 2));
        session.accept(Int16Array.from([3, 4]));
      },
      resume: async () => {},
      stop: async () => {
        await new Promise((r) => setTimeout(r, 2));
        session.accept(Int16Array.from([7, 8, 9]));
      },
    };
    session.accept(Int16Array.from([1, 2]));
    await session.togglePause();
    assert.equal((sent[0] as ArrayBuffer).byteLength, 8);
    assert.equal(session.state.phase, 'paused');
    await session.togglePause();
    session.accept(Int16Array.from([5, 6]));
    await session.finish();
    assert.equal((sent[1] as ArrayBuffer).byteLength, 10);
    assert.deepEqual(JSON.parse(sent[2] as string), { type: 'finish' });
    assert.equal(session.state.seconds, 9 / 16000);
    assert.equal(session.state.phase, 'finishing');
    session.fail('识别连接已结束，尚未收到最终结果');
    assert.equal(session.state.phase, 'error');
    assert.equal(updates.at(-1), 'error');
    session.dispose();
  } finally {
    api.upload = originalUpload;
    recovery.save = originalSave;
    recovery.markSynced = originalRemove;
  }
});
