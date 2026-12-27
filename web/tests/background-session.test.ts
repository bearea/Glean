import test from 'node:test';
import assert from 'node:assert/strict';
import { RecordingSession } from '../src/session';
import { api } from '../src/api';
const socket = () => ({
  readyState: 1,
  bufferedAmount: 0,
  controls: [] as string[],
  send(data: unknown) {
    if (typeof data === 'string') this.controls.push(data);
  },
  close() {},
});
function fixture(t: any) {
  t.mock.property(globalThis, 'WebSocket', { OPEN: 1 });
  const s: any = new RecordingSession('synthetic', 'owner', () => {});
  s.state = { ...s.state, id: 'r', phase: 'recording' };
  s.socket = socket();
  s.syncAudio = async () => s.publish({ synced: true });
  s.context = { state: 'running', resume: async () => {}, close: async () => {} };
  s.mic = { pause: async () => {}, resume: async () => {}, stop: async () => {} };
  return s;
}
test('normal foreground pause/resume/finish preserves real finish and never invokes file recovery', async (t) => {
  const s = fixture(t);
  let recoveries = 0;
  s.completeInterrupted = async () => recoveries++;
  await s.togglePause();
  assert.equal(s.state.phase, 'paused');
  await s.togglePause();
  assert.equal(s.state.phase, 'recording');
  await s.finish();
  assert.equal(s.state.captureDrain, 'confirmed');
  assert.deepEqual(s.socket.controls, ['{"type":"finish"}']);
  assert.equal(recoveries, 0);
  assert.equal(s.state.snapshot, null);
  clearTimeout(s.finalTimer);
});
test('actual capture interruption immediately pauses; late ACK cannot regress finishing; front alone never resumes', async (t) => {
  const s = fixture(t);
  let ack!: () => void,
    resumes = 0;
  s.mic.pause = () => new Promise<void>((r) => (ack = r));
  s.mic.resume = async () => {
    resumes++;
  };
  s.pauseForBackground();
  assert.equal(s.state.phase, 'paused');
  assert.equal(resumes, 0);
  const ending = s.finish();
  ack();
  await ending;
  await s.pauseTask;
  assert.equal(s.state.phase, 'finishing');
  assert.equal(resumes, 0);
  clearTimeout(s.finalTimer);
});
test('manual resume starts context before waiting on pause ACK; dead WS continues original capture only', async (t) => {
  const s = fixture(t);
  const events: string[] = [];
  let ack!: () => void;
  s.mic.pause = () => new Promise<void>((r) => (ack = r));
  s.context.resume = async () => {
    events.push('context');
  };
  s.mic.resume = async () => {
    events.push('worklet');
  };
  s.reconnectRealtime = async () => {};
  s.pauseForBackground();
  s.networkFailed = true;
  const resume = s.togglePause();
  assert.deepEqual(events, ['context']);
  ack();
  await resume;
  assert.equal(s.state.phase, 'recording');
  assert.match(s.state.completionNotice, /原音/);
  assert.deepEqual(events, ['context', 'worklet']);
  assert.deepEqual(s.socket.controls, []);
});
test('failed resume stays paused and permits finish', async (t) => {
  const s = fixture(t);
  s.paused = true;
  s.state.phase = 'paused';
  s.context.resume = async () => {
    throw new Error('interrupted');
  };
  await s.togglePause();
  assert.equal(s.state.phase, 'paused');
  assert.match(s.state.error, /可重试继续或结束/);
  await s.finish();
  assert.equal(s.state.phase, 'finishing');
  clearTimeout(s.finalTimer);
});
test('explicit interrupted finish saves original and draft without automatic file replay', async (t) => {
  const s = fixture(t);
  s.networkFailed = true;
  const calls: string[] = [];
  s.syncAudio = async () => {
    calls.push('upload');
    s.publish({ synced: true });
  };
  t.mock.method(globalThis, 'fetch', async () => {
    throw Error('automatic file transcription forbidden');
  });
  await Promise.all([s.finish(), s.finish()]);
  assert.deepEqual(calls, ['upload']);
  assert.equal(s.state.phase, 'completed');
  assert.equal(s.state.snapshot, null);
  assert.equal(s.state.recoveryState, 'completed');
});
test('upload failure retains draft, does not submit and exposes explicit retry', async (t) => {
  const s = fixture(t);
  s.networkFailed = true;
  s.syncAudio = async () => {};
  let requests = 0;
  t.mock.method(globalThis, 'fetch', async () => {
    requests++;
    throw new Error('must not submit');
  });
  await s.finish();
  assert.equal(requests, 0);
  assert.equal(s.state.phase, 'completed');
  assert.equal(s.state.recoveryState, 'failed');
  assert.equal(s.state.snapshot, null);
});
test('finishing suspended capture with missing ACK stays explicit; cancel wait preserves without forged drain', async (t) => {
  const s = fixture(t);
  let reject!: (e: Error) => void;
  s.mic.stop = () =>
    new Promise<void>((_, no) => {
      reject = no;
      s.inputAbort.signal.addEventListener('abort', () => reject(new Error('capture aborted')));
    });
  s.recoverInterruptedOnce = async () => {
    s.publish({ phase: 'completed', recoveryState: 'failed' });
  };
  const ending = s.finish();
  await new Promise((r) => setImmediate(r));
  assert.equal(s.state.phase, 'finishing');
  s.publish({ captureWarning: 'waiting' });
  await s.cancelCaptureWait();
  await ending;
  assert.equal(s.state.captureDrain, 'unconfirmed');
  assert.equal(s.state.phase, 'completed');
  assert.deepEqual(s.socket.controls, []);
});
test('account teardown suppresses late file completion and never submits after upload', async (t) => {
  const s = fixture(t);
  s.networkFailed = true;
  let release!: () => void,
    requests = 0;
  s.syncAudio = () => new Promise<void>((r) => (release = r));
  t.mock.method(globalThis, 'fetch', async () => {
    requests++;
    throw new Error('must not send');
  });
  const ending = s.finish();
  await new Promise((r) => setImmediate(r));
  s.cancel();
  release();
  await ending;
  assert.equal(requests, 0);
  assert.equal(s.state.snapshot, null);
});
test('visibility becoming hidden while resume is pending does not cancel healthy capture', async (t) => {
  const s = fixture(t);
  const doc = { hidden: false };
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'document');
  Object.defineProperty(globalThis, 'document', { configurable: true, value: doc });
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, 'document', previous);
    else delete (globalThis as any).document;
  });
  s.paused = true;
  s.state.phase = 'paused';
  let ready!: () => void,
    resumes = 0;
  s.context.resume = () => new Promise<void>((r) => (ready = r));
  s.mic.resume = async () => {
    resumes++;
  };
  const pending = s.togglePause();
  doc.hidden = true;
  ready();
  await pending;
  assert.equal(s.state.phase, 'recording');
  assert.equal(resumes, 1);
});
for (const permissionPending of [false, true])
  for (const foregroundBeforeReady of [false, true])
    test(`preparing capture interruption intent survives permission/create/socket; permissionPending=${permissionPending}, foregroundBeforeReady=${foregroundBeforeReady}`, async (t) => {
      const set = (name: string, value: unknown) => {
        const old = Object.getOwnPropertyDescriptor(globalThis, name);
        Object.defineProperty(globalThis, name, { configurable: true, value });
        t.after(() => {
          if (old) Object.defineProperty(globalThis, name, old);
          else delete (globalThis as any)[name];
        });
      };
      const doc = { hidden: false };
      set('document', doc);
      set('location', { origin: 'https://example.test', protocol: 'https:', host: 'example.test' });
      let acquired = 0,
        stopped = 0,
        opened = 0;
      let grant!: () => void;
      const permission = new Promise<void>((r) => (grant = r));
      set('navigator', {
        mediaDevices: {
          getUserMedia: async () => {
            acquired++;
            if (permissionPending) await permission;
            const track = {
              readyState: 'live',
              stop() {
                stopped++;
                this.readyState = 'ended';
              },
            };
            return { getTracks: () => [track], getAudioTracks: () => [track] };
          },
        },
      });
      set(
        'AudioContext',
        class {
          state = 'running';
          sampleRate = 48000;
          async resume() {}
          async close() {
            this.state = 'closed';
          }
        },
      );
      set(
        'WebSocket',
        class {
          static OPEN = 1;
          readyState = 1;
          bufferedAmount = 0;
          onopen?: () => void;
          constructor() {
            setTimeout(() => this.onopen?.(), 0);
          }
          send() {}
          close() {}
        },
      );
      let ready!: (value: any) => void;
      const waiting = new Promise<any>((r) => (ready = r));
      t.mock.method(api, 'create', () => waiting);
      const s: any = new RecordingSession('preparing', 'owner', () => {});
      s.openMicrophone = async () => {
        opened++;
        s.mic = { pause: async () => {}, resume: async () => {}, stop: async () => {} };
      };
      const starting = s.start();
      await new Promise((r) => setImmediate(r));
      assert.equal(acquired, 1);
      assert.equal(s.state.phase, 'preparing');
      doc.hidden = true;
      s.pauseForBackground();
      assert.equal(s.paused, true);
      assert.equal(s.state.phase, 'preparing');
      if (foregroundBeforeReady) doc.hidden = false;
      grant();
      ready({ recording_id: 'r', stream_url: '/stream' });
      await starting;
      assert.equal(opened, 0);
      assert.equal(stopped, 1);
      assert.equal(s.state.phase, 'paused');
      assert.equal(s.captureUnavailable, true);
      doc.hidden = false;
      await new Promise((r) => setImmediate(r));
      assert.equal(opened, 0);
      await s.togglePause();
      assert.equal(acquired, 2);
      assert.equal(opened, 1);
      assert.equal(s.state.phase, 'recording');
      s.dispose();
    });
