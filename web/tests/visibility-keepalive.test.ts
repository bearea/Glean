import test from 'node:test';
import assert from 'node:assert/strict';
import { RecordingSession } from '../src/session';
import { api } from '../src/api';
function set(t: any, key: string, value: unknown) {
  const old = Object.getOwnPropertyDescriptor(globalThis, key);
  Object.defineProperty(globalThis, key, { configurable: true, value });
  t.after(() => {
    if (old) Object.defineProperty(globalThis, key, old);
    else delete (globalThis as any)[key];
  });
}
for (const userAgent of ['Windows NT', 'iPhone']) {
  test(`preparing while hidden still starts actual capture: ${userAgent}`, async (t) => {
    set(t, 'document', { hidden: true });
    set(t, 'location', {
      origin: 'https://example.test',
      protocol: 'https:',
      host: 'example.test',
    });
    set(t, 'navigator', {
      userAgent,
      mediaDevices: {
        getUserMedia: async () => {
          const track = {
            readyState: 'live',
            stop() {
              this.readyState = 'ended';
            },
          };
          return { getTracks: () => [track], getAudioTracks: () => [track] };
        },
      },
    });
    set(
      t,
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
      t,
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
    t.mock.method(api, 'create', async () => ({ recording_id: 'r', stream_url: '/stream' }) as any);
    const s: any = new RecordingSession('hidden', 'owner', () => {});
    let opened = 0;
    s.openMicrophone = async () => {
      opened++;
      s.mic = { pause: async () => {}, resume: async () => {}, stop: async () => {} };
    };
    await s.start();
    assert.equal(s.state.phase, 'recording');
    assert.equal(opened, 1);
    s.cancel();
  });
  test(`hidden capture resume keeps healthy transport, including reacquiring microphone: ${userAgent}`, async (t) => {
    set(t, 'document', { hidden: true });
    set(t, 'WebSocket', { OPEN: 1 });
    let acquired = 0,
      opened = 0,
      renewed = 0;
    set(t, 'navigator', {
      userAgent,
      mediaDevices: {
        getUserMedia: async () => {
          acquired++;
          const track = {
            readyState: 'live',
            stop() {
              this.readyState = 'ended';
            },
          };
          return { getTracks: () => [track], getAudioTracks: () => [track] };
        },
      },
    });
    const s: any = new RecordingSession('hidden', 'owner', () => {});
    s.state = { ...s.state, id: 'r', phase: 'paused', pauseReason: 'capture' };
    s.paused = true;
    s.captureUnavailable = true;
    s.socket = { readyState: 1, send() {}, close() {} };
    s.context = { state: 'running', resume: async () => {}, close: async () => {} };
    s.openMicrophone = async () => {
      opened++;
      s.mic = { pause: async () => {}, resume: async () => {}, stop: async () => {} };
    };
    s.reconnectRealtime = () => {
      renewed++;
    };
    await s.togglePause();
    assert.equal(s.state.phase, 'recording');
    assert.equal(acquired, 1);
    assert.equal(opened, 1);
    assert.equal(renewed, 0);
    s.cancel();
  });
}
