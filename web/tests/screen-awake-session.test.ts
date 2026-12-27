import test from 'node:test';
import assert from 'node:assert/strict';
import { RecordingSession } from '../src/session';
function fixture(t: any) {
  t.mock.property(globalThis, 'WebSocket', { OPEN: 1 });
  const s: any = new RecordingSession('awake session', 'owner', () => {});
  const events: string[] = [];
  s.screenAwake = {
    setRecording: (on: boolean) => events.push(on ? 'on' : 'off'),
    dispose: () => events.push('dispose'),
  };
  s.state = { ...s.state, phase: 'recording' };
  s.socket = { readyState: 1, send() {}, close() {} };
  s.mic = { pause: async () => {}, resume: async () => {}, stop: async () => {} };
  s.context = {
    state: 'running',
    resume: async () => {
      events.push('audio-resume');
    },
    close: async () => {},
  };
  s.syncAudio = async () => {};
  return { s, events };
}
test('pause releases before worklet ACK, resume requests alongside audio activation', async (t) => {
  const { s, events } = fixture(t);
  let ack!: () => void;
  s.mic.pause = () => new Promise<void>((r) => (ack = r));
  const paused = s.togglePause();
  assert.deepEqual(events, ['off']);
  ack();
  await paused;
  events.length = 0;
  const resumed = s.togglePause();
  assert.deepEqual(events, ['audio-resume', 'on']);
  await resumed;
  s.dispose();
});
for (const action of ['capture', 'finish', 'cancel', 'owner', 'dispose', 'error'])
  test(`session ${action} releases enhancement independently`, async (t) => {
    const { s, events } = fixture(t);
    if (action === 'capture') s.pauseForBackground();
    else if (action === 'finish') await s.finish();
    else if (action === 'cancel') s.cancel();
    else if (action === 'owner') await s.preserveAndClose();
    else if (action === 'error') await s.fail('storage error');
    else s.dispose();
    assert.ok(events.includes('off') || events.includes('dispose'), action);
    if (action === 'capture') assert.equal(s.state.phase, 'paused');
    clearTimeout(s.finalTimer);
    s.dispose();
  });
test('a denied wake lock never blocks capture startup or its healthy transport', async (t) => {
  const old = new Map<string, PropertyDescriptor | undefined>();
  const set = (key: string, value: unknown) => {
    old.set(key, Object.getOwnPropertyDescriptor(globalThis, key));
    Object.defineProperty(globalThis, key, { configurable: true, value });
  };
  t.after(() => {
    for (const [key, value] of old) {
      if (value) Object.defineProperty(globalThis, key, value);
      else delete (globalThis as any)[key];
    }
  });
  let requests = 0,
    captured = 0,
    opened = 0;
  const documentTarget = new EventTarget(),
    windowTarget = new EventTarget();
  set('document', Object.assign(documentTarget, { visibilityState: 'visible' }));
  set('window', windowTarget);
  set('location', { origin: 'https://example.test', protocol: 'https:', host: 'example.test' });
  set('navigator', {
    maxTouchPoints: 5,
    wakeLock: {
      request() {
        requests++;
        return Promise.reject(new Error('system power policy'));
      },
    },
    mediaDevices: {
      getUserMedia: async () => {
        captured++;
        const track = { readyState: 'live', stop() {} };
        return { getTracks: () => [track], getAudioTracks: () => [track] };
      },
    },
  });
  set(
    'AudioContext',
    class {
      state = 'running';
      resume() {
        return Promise.resolve();
      }
      close() {
        return Promise.resolve();
      }
    },
  );
  set(
    'WebSocket',
    class {
      static OPEN = 1;
      readyState = 1;
      onopen?: () => void;
      constructor() {
        setTimeout(() => this.onopen?.(), 0);
      }
      send() {}
      close() {}
    },
  );
  const { api } = await import('../src/api');
  t.mock.method(api, 'create', async () => ({ recording_id: 'r', stream_url: '/stream' }) as any);
  const s: any = new RecordingSession('synthetic no audio', 'owner', () => {});
  s.openMicrophone = async () => {
    opened++;
  };
  await s.start();
  assert.equal(s.state.phase, 'recording');
  assert.equal(s.state.screenAwake.status, 'unavailable');
  assert.deepEqual({ requests, captured, opened }, { requests: 1, captured: 1, opened: 1 });
  s.cancel();
});
