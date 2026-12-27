import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { RecordingSession } from '../src/session';
import { Resampler, Packetizer, pcmBytes, wav } from '../src/audio';
import type { LiveState } from '../src/session';

type Probe = {
  accept(pcm: Int16Array, level?: number): void;
  publish(value: Partial<LiveState>): void;
  fail(message: string): void;
  socket: {
    readyState: number;
    bufferedAmount: number;
    send(data: ArrayBuffer | string): void;
    close(): void;
  };
  mic: { stop(): Promise<void> };
  chunks: Int16Array[];
  syncAudio(): Promise<void>;
};

// Exact production resampler/packetizer and RecordingSession; synthetic PCM and
// fake clock/socket only. No account, real microphone, network or paid ASR.
test('457s/48k Worklet-sized blocks reduce meter publications without changing PCM or stop drain', async (t) => {
  let now = 0;
  t.mock.method(performance, 'now', () => now);
  t.mock.property(globalThis, 'WebSocket', { OPEN: 1 });
  const states: LiveState[] = [],
    actual: ArrayBuffer[] = [],
    expected: ArrayBuffer[] = [];
  const session = new RecordingSession('synthetic', 'synthetic', (state) => states.push(state));
  const probe = session as unknown as Probe;
  probe.socket = {
    readyState: 1,
    bufferedAmount: 0,
    send(data) {
      if (typeof data === 'string') assert.equal(data, '{"type":"finish"}');
      else actual.push(data);
    },
    close() {},
  };
  probe.syncAudio = async () => {};
  const resampler = new Resampler(48000),
    referenceResampler = new Resampler(48000);
  const reference = new Packetizer((pcm) => expected.push(pcmBytes(pcm)));
  const blocks = Math.floor((457.365333 * 48000) / 128);
  const block = Float32Array.from({ length: 128 }, (_, i) => Math.sin(i / 7) * 0.4);
  for (let i = 0; i < blocks; i++) {
    now = ((i * 128) / 48000) * 1000;
    probe.accept(resampler.push(block), 0.5);
    reference.push(referenceResampler.push(block));
  }
  const meterPublications = states.length;
  assert.ok(meterPublications <= Math.ceil((now / 1000) * 15) + 1);
  assert.ok(meterPublications < blocks / 20);
  assert.equal(session.state.seconds, Math.floor((blocks * 128) / 3) / 16000);
  // A real worklet stop drains previously posted samples before acknowledging.
  const tail = Float32Array.from({ length: 47 }, (_, i) => i / 100);
  probe.mic = {
    async stop() {
      probe.accept(resampler.push(tail), 0.25);
      reference.push(referenceResampler.push(tail));
    },
  };
  probe.publish({ phase: 'recording' });
  const beforeFinish = states.length;
  await session.finish();
  reference.flush();
  assert.equal(states[beforeFinish].phase, 'finishing');
  assert.equal(actual.length, expected.length);
  assert.deepEqual(
    actual.map((packet) => packet.byteLength),
    expected.map((packet) => packet.byteLength),
  );
  const hash = (packets: ArrayBuffer[]) => {
    const h = createHash('sha256');
    for (const packet of packets) h.update(new Uint8Array(packet));
    return h.digest('hex');
  };
  assert.equal(hash(actual), hash(expected));
  const audio = wav(probe.chunks),
    view = new DataView(await audio.arrayBuffer());
  const samples = actual.reduce((sum, packet) => sum + packet.byteLength / 2, 0);
  assert.equal(view.getUint32(40, true), samples * 2);
  assert.equal(audio.size, samples * 2 + 44);
  probe.publish({
    snapshot: {
      type: 'result',
      recording_id: 'synthetic',
      version: 1,
      text: '即时文字',
      utterances: [],
      is_final: false,
    },
  });
  assert.equal(states.at(-1)?.snapshot?.text, '即时文字');
  probe.fail('synthetic immediate error');
  assert.equal(states.at(-1)?.phase, 'error');
  assert.equal(states.at(-1)?.error, 'synthetic immediate error');
  t.diagnostic(
    JSON.stringify({
      synthetic: true,
      inputBlocks: blocks,
      oldMeterPublishCalls: blocks * 2,
      newMeterPublishCalls: meterPublications,
      pcmPackets: actual.length,
      samples,
      pcmBytes: samples * 2,
      wavBytes: audio.size,
      sha256: hash(actual),
      stopDrainSamples: Math.floor((blocks * 128 + 47) / 3) - Math.floor((blocks * 128) / 3),
      snapshotAndErrorImmediate: true,
    }),
  );
});
