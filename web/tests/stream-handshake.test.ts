import test from 'node:test';
import assert from 'node:assert/strict';
import { RecordingSession } from '../src/session';
import { api } from '../src/api';
import { STREAM_AUDIO_PROTOCOL } from '../src/streamAudio';

test('durable stream open starts capture without a voiceprint identity', async (t) => {
  const set = (name: string, value: unknown) => {
    const old = Object.getOwnPropertyDescriptor(globalThis, name);
    Object.defineProperty(globalThis, name, { configurable: true, value });
    t.after(() => {
      if (old) Object.defineProperty(globalThis, name, old);
      else delete (globalThis as any)[name];
    });
  };
  set('document', Object.assign(new EventTarget(), { visibilityState: 'visible' }));
  set('window', new EventTarget());
  set('location', { origin: 'https://example.test', protocol: 'https:', host: 'example.test' });
  set('navigator', {
    mediaDevices: {
      getUserMedia: async () => {
        const track = { readyState: 'live', stop() {} };
        return { getTracks: () => [track], getAudioTracks: () => [track] };
      },
    },
  });
  set(
    'AudioContext',
    class {
      state = 'running';
      async resume() {}
      async close() {}
    },
  );
  set('fetch', async () => ({
    ok: true,
    json: async () => ({ stream_audio_protocols: [STREAM_AUDIO_PROTOCOL] }),
  }));
  set(
    'WebSocket',
    class {
      static OPEN = 1;
      readyState = 1;
      onopen?: () => void;
      onmessage?: (event: { data: string }) => void;
      constructor() {
        setTimeout(() => {
          this.onopen?.();
          this.onmessage?.({
            data: JSON.stringify({
              type: 'open',
              recording_id: 'r',
              audio_protocol: STREAM_AUDIO_PROTOCOL,
            }),
          });
        }, 0);
      }
      send() {}
      close() {}
    },
  );
  t.mock.method(api, 'create', async () => ({ recording_id: 'r', stream_url: '/stream' }) as any);
  let opened = 0;
  const session: any = new RecordingSession('synthetic handshake', 'owner', () => {});
  session.openMicrophone = async () => {
    opened++;
  };
  try {
    await session.start();
    assert.equal(session.state.phase, 'recording');
    assert.equal(session.streamArchive, true);
    assert.equal(opened, 1);
    assert.equal(session.state.error, '');
  } finally {
    session.cancel();
  }
});
