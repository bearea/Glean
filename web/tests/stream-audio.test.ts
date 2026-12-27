import test from 'node:test';
import assert from 'node:assert/strict';
import {
  audioPacket,
  matchesReceipt,
  identicalAudio,
  STREAM_AUDIO_PROTOCOL,
} from '../src/streamAudio';
import { RecordingSession } from '../src/session';
import { api } from '../src/api';
import { recovery } from '../src/recovery';
const uploadOriginal = api.upload;
const receipt = (samples = 2400) => ({
  protocol: STREAM_AUDIO_PROTOCOL,
  packets: 1,
  samples,
  bytes: 44 + samples * 2,
  sha256: 'a'.repeat(64),
});
test('wire frame preserves PCM and carries sequence/start samples', () => {
  const pcm = new Int16Array([1, -2, 32767]);
  const frame = audioPacket(pcm.buffer, 9, 19200),
    v = new DataView(frame);
  assert.equal(new TextDecoder().decode(frame.slice(0, 4)), 'SPCM');
  assert.equal(v.getUint32(4), 9);
  assert.equal(v.getUint32(8), 19200);
  assert.deepEqual(new Int16Array(frame.slice(12)), pcm);
});
test('receipt requires exact packets, samples, size and protocol', () => {
  assert.ok(matchesReceipt(receipt(), 1, 2400));
  for (const bad of [
    { ...receipt(), packets: 2 },
    { ...receipt(), samples: 1 },
    { ...receipt(), bytes: 4800 },
    { ...receipt(), protocol: 'old' },
    { ...receipt(), sha256: '' },
  ])
    assert.equal(matchesReceipt(bad, 1, 2400), false);
});
test('same duration cannot authorize recovery deletion', async () => {
  const audio = new Blob(['abc']),
    digest = await crypto.subtle.digest('SHA-256', await audio.arrayBuffer()),
    hash = [...new Uint8Array(digest)].map((x) => x.toString(16).padStart(2, '0')).join('');
  assert.ok(await identicalAudio(audio, { stored: true, bytes: 3, sha256: hash }));
  assert.equal(
    await identicalAudio(new Blob(['xyz']), { stored: true, bytes: 3, sha256: hash }),
    false,
  );
});
function fixture(t: any) {
  t.mock.property(globalThis, 'WebSocket', { OPEN: 1 });
  const s: any = new RecordingSession('fixture', 'owner', () => {});
  s.state = {
    ...s.state,
    id: 'r',
    phase: 'finishing',
    audio: new Blob([new Uint8Array(4844)]),
    audioComplete: true,
  };
  s.samples = 2400;
  s.sentPackets = 1;
  s.finishRequested = true;
  s.streamArchive = true;
  s.journal = {};
  s.socket = { readyState: 3, send() {}, close() {} };
  let uploads = 0,
    cleans = 0,
    saves = 0;
  t.mock.method(api, 'upload', async () => {
    uploads++;
    return {} as any;
  });
  t.mock.method(recovery, 'save', async () => {
    saves++;
  });
  t.mock.method(recovery, 'markSynced', async () => {
    cleans++;
  });
  return { s, counts: () => ({ uploads, cleans, saves }) };
}
test('valid receipt avoids upload and duplicate local WAV', async (t) => {
  const { s, counts } = fixture(t);
  s.archiveReceipt = receipt();
  await Promise.all([s.syncAudio(), s.syncAudio()]);
  assert.equal(s.state.synced, true);
  assert.deepEqual(counts(), { uploads: 0, cleans: 1, saves: 0 });
  s.cancel();
});
test('lost receipt uses status before uploading', async (t) => {
  const { s, counts } = fixture(t);
  t.mock.method(api, 'audioStatus', async () => ({ stored: true, manifest: receipt() }));
  await s.syncAudio();
  assert.equal(s.state.synced, true);
  assert.equal(counts().uploads, 0);
  s.cancel();
});
test('mismatch and failed fallback retain original', async (t) => {
  const { s, counts } = fixture(t);
  t.mock.method(api, 'audioStatus', async () => ({ stored: true, manifest: receipt(1) }));
  t.mock.method(api, 'upload', async () => {
    throw Error('offline');
  });
  await s.syncAudio();
  assert.equal(s.state.synced, false);
  assert.equal(s.state.audioSyncStage, 'failed');
  assert.deepEqual(counts(), { uploads: 0, cleans: 0, saves: 1 });
  s.cancel();
});
test('cleanup failure stays cloud-saved without repeat upload', async (t) => {
  const { s, counts } = fixture(t);
  s.archiveReceipt = receipt();
  t.mock.method(recovery, 'markSynced', async () => {
    throw Error('idb blocked');
  });
  await s.syncAudio();
  await s.syncAudio();
  assert.equal(s.state.synced, true);
  assert.match(s.state.completionNotice, /备份状态更新/);
  assert.equal(counts().uploads, 0);
  s.cancel();
});
test('legacy server uses a single fallback', async (t) => {
  const { s, counts } = fixture(t);
  s.streamArchive = false;
  await Promise.all([s.syncAudio(), s.syncAudio()]);
  assert.deepEqual(counts(), { uploads: 1, cleans: 1, saves: 1 });
  s.cancel();
});
test('account cancellation cannot upload or clean original', async (t) => {
  const { s, counts } = fixture(t);
  let resolve!: (v: any) => void;
  t.mock.method(api, 'audioStatus', () => new Promise<any>((r) => (resolve = r)));
  const sync = s.syncAudio();
  await new Promise((r) => setImmediate(r));
  s.cancel();
  resolve({ stored: true, manifest: receipt() });
  await sync;
  assert.equal(s.state.synced, false);
  assert.deepEqual(counts(), { uploads: 0, cleans: 0, saves: 0 });
});
test('disconnect after finish still queries durable receipt before fallback', async (t) => {
  const { s, counts } = fixture(t);
  s.networkFailed = true;
  s.archiveEligible = false;
  t.mock.method(api, 'audioStatus', async () => ({ stored: true, manifest: receipt() }));
  await s.syncAudio();
  assert.equal(s.state.synced, true);
  assert.equal(counts().uploads, 0);
  s.cancel();
});
test('receipt arrival wakes archive check without waiting for timeout', async (t) => {
  const { s, counts } = fixture(t);
  s.socket.readyState = 1;
  const sync = s.syncAudio();
  await new Promise((r) => setImmediate(r));
  s.archiveReceipt = receipt();
  s.archiveWake();
  await sync;
  assert.equal(s.state.synced, true);
  assert.equal(counts().uploads, 0);
  s.cancel();
});

test('archive receipt tolerates a small tail difference but rejects missing packets and invalid sizes', () => {
  const samples = 16000 * 60;
  const r = { ...receipt(), samples: samples - 1600, bytes: 44 + (samples - 1600) * 2 };
  assert.equal(matchesReceipt(r, 1, samples), true);
  assert.equal(matchesReceipt({ ...r, packets: 0 }, 1, samples), false);
  assert.equal(matchesReceipt({ ...r, bytes: r.bytes + 2 }, 1, samples), false);
  assert.equal(
    matchesReceipt(
      { ...r, samples: samples - 64000, bytes: 44 + (samples - 64000) * 2 },
      1,
      samples,
    ),
    false,
  );
});
test('successful archive is final and subsequent sync does not read cloud status', async (t) => {
  const { s } = fixture(t);
  s.archiveReceipt = receipt();
  let reads = 0;
  t.mock.method(api, 'audioStatus', async () => {
    reads++;
    throw Error('must not read');
  });
  await s.syncAudio();
  await s.syncAudio();
  assert.equal(s.state.synced, true);
  assert.equal(reads, 0);
  s.cancel();
});

test('archive permits second-scale differences but protects short recordings', () => {
  const samples = 16000 * 60;
  const r = { ...receipt(), samples: samples - 32000, bytes: 44 + (samples - 32000) * 2 };
  assert.equal(matchesReceipt(r, 1, samples), true);
  assert.equal(
    matchesReceipt(
      { ...r, samples: samples - 48000, bytes: 44 + (samples - 48000) * 2 },
      1,
      samples,
    ),
    true,
  );
  assert.equal(matchesReceipt({ ...r, samples: 8000, bytes: 16044 }, 1, 16000), false);
});

test('legacy archive accepts durable manifest within tolerance and rejects invalid originals', async () => {
  const { archivedAudio } = await import('../src/streamAudio');
  const { pcmWav } = await import('../src/pcmJournal');
  const local = pcmWav([new Blob([new Uint8Array(16000 * 60 * 2)])]);
  const samples = 16000 * 58,
    manifest = { ...receipt(), samples, bytes: 44 + samples * 2 };
  const status = {
    stored: true,
    samples,
    bytes: manifest.bytes,
    sha256: manifest.sha256,
    manifest,
  };
  assert.equal(await archivedAudio(local, status), true);
  assert.equal(await archivedAudio(local, { ...status, manifest: null }), false);
  assert.equal(await archivedAudio(local, { ...status, sha256: '0'.repeat(64) }), false);
  assert.equal(await archivedAudio(new Blob([new Uint8Array(local.size)]), status), false);
  const short = pcmWav([new Blob([new Uint8Array(16000 * 50 * 2)])]);
  assert.equal(await archivedAudio(short, status), false);
});

test('confirmed cloud archive bypasses unavailable local journal and plays cloud audio', async (t) => {
  const { s, counts } = fixture(t);
  s.state.audio = null;
  s.state.audioComplete = false;
  s.archiveReceipt = receipt();
  s.journal = {
    audio: async () => {
      throw Error('local journal must not be read');
    },
  };
  await s.syncAudio();
  assert.equal(s.state.synced, true);
  assert.equal(s.audioUrl(), '/api/asr/recordings/r/audio');
  assert.deepEqual(counts(), { uploads: 0, cleans: 1, saves: 0 });
  s.cancel();
});
test('retry checks cloud before incomplete local audio and clears only local recovery error', async (t) => {
  const { s } = fixture(t);
  s.state.audio = new Blob([]);
  s.state.audioComplete = false;
  s.state.error =
    '已保存的原音分块暂不可读取；目前仅可下载可用片段，完整原音仍待恢复，请勿关闭页面';
  s.journal = {
    audio: async () => {
      throw Error('must not read');
    },
  };
  t.mock.method(api, 'audioStatus', async () => ({ stored: true, manifest: receipt() }));
  await s.syncAudio();
  assert.equal(s.state.synced, true);
  assert.equal(s.state.error, '');
  s.cancel();
});
test('missing cloud archive and incomplete local audio never upload partial original', async (t) => {
  const { s, counts } = fixture(t);
  s.state.audio = null;
  s.journal = { audioComplete: false, audio: async () => new Blob([]) };
  t.mock.method(api, 'audioStatus', async () => ({ stored: false }));
  await s.syncAudio();
  assert.equal(s.state.synced, false);
  assert.equal(s.state.syncing, false);
  assert.equal(s.state.audioSyncStage, 'failed');
  assert.deepEqual(counts(), { uploads: 0, cleans: 0, saves: 0 });
  assert.match(s.state.error, /分块暂不可读取/);
  s.cancel();
});
test('cloud confirmation preserves unrelated ASR error', async (t) => {
  const { s } = fixture(t);
  s.archiveReceipt = receipt();
  s.state.error = '真实最终结果尚未返回';
  await s.syncAudio();
  assert.equal(s.state.error, '真实最终结果尚未返回');
  s.cancel();
});

test('quota rejection retains the original and explicit retry can sync it', async (t) => {
  const { s, counts } = fixture(t);
  s.archiveFailure = 'audio_quota_exceeded';
  t.mock.method(api, 'audioStatus', async () => ({ stored: false }));
  await s.syncAudio();
  assert.equal(s.state.syncing, false);
  assert.equal(s.state.synced, false);
  assert.match(s.state.audioSyncError, /空间不足/);
  assert.deepEqual(counts(), { uploads: 0, cleans: 0, saves: 1 });
  await s.syncAudio();
  assert.equal(s.state.synced, true);
  assert.equal(s.state.audioSyncError, undefined);
  assert.equal(counts().uploads, 1);
  s.cancel();
});

test('a stalled original upload releases retry and continues only while upload advances', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const prior = Object.getOwnPropertyDescriptor(globalThis, 'XMLHttpRequest');
  let xhr: {
    upload: { onprogress?: () => void; onload?: () => void };
    onabort?: () => void;
    aborted: boolean;
  };
  class StalledUpload {
    upload = {};
    onabort?: () => void;
    aborted = false;
    constructor() {
      xhr = this;
    }
    open() {}
    setRequestHeader() {}
    send() {}
    abort() {
      this.aborted = true;
      this.onabort?.();
    }
  }
  Object.defineProperty(globalThis, 'XMLHttpRequest', { configurable: true, value: StalledUpload });
  t.after(() => {
    if (prior) Object.defineProperty(globalThis, 'XMLHttpRequest', prior);
    else Reflect.deleteProperty(globalThis, 'XMLHttpRequest');
  });

  const upload = uploadOriginal('recording', new Blob(['audio']));
  const failed = assert.rejects(upload, /长时间没有响应/);
  t.mock.timers.tick(59000);
  xhr!.upload.onprogress?.();
  t.mock.timers.tick(59000);
  assert.equal(xhr!.aborted, false);
  xhr!.upload.onload?.();
  t.mock.timers.tick(119000);
  assert.equal(xhr!.aborted, false);
  t.mock.timers.tick(1001);
  await failed;
  assert.equal(xhr!.aborted, true);
});
