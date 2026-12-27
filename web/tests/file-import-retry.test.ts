import { test } from 'node:test';
import assert from 'node:assert/strict';
import { FileImport } from '../src/import';
import { api } from '../src/api';
import { recovery } from '../src/recovery';
import { audioFilename } from '../src/audioDownload';
test('audio names preserve title, format and recording identity even for generic titles', () => {
  const a = audioFilename('recording', 'id-A', 0, 'audio/mpeg'),
    b = audioFilename('recording', 'id-B', 0, 'audio/mpeg');
  assert.notEqual(a, b);
  assert.match(a, /^录音_.*id-A\.mp3$/);
  assert.match(audioFilename('会议/讨论.wav', 'id', 0), /^会议_讨论_.*\.wav$/);
});
test('recovering a stored file skips local blob rewrite and never repeats completed transcription', async (t) => {
  let saves = 0,
    done = 0;
  t.mock.method(recovery, 'save', async () => {
    saves++;
    throw Error('must not rewrite');
  });
  t.mock.method(recovery, 'markSynced', async () => {});
  t.mock.method(api, 'get', async () => ({
    recording_id: 'id',
    title: 'title',
    created_at: 0,
    status: 'completed',
    latest_result: null,
    audio_stored: true,
  }));
  t.mock.method(globalThis, 'fetch', async () => {
    throw Error('must not resubmit');
  });
  const value = new FileImport(
    new Blob(['data']),
    'recording',
    'owner',
    () => {},
    () => done++,
    () => {},
    'id',
  );
  await value.start();
  assert.equal(done, 1);
  assert.equal(saves, 0);
  assert.equal(value.state.phase, 'completed');
});
test('file recovery upload makes real progress, times out on stalls and retains retry id', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  t.mock.method(recovery, 'save', async () => {
    throw Error('must not rewrite');
  });
  t.mock.method(api, 'get', async () => ({
    recording_id: 'id',
    title: 'title',
    created_at: 0,
    status: 'created',
    latest_result: null,
  }));
  const prior = Object.getOwnPropertyDescriptor(globalThis, 'XMLHttpRequest');
  let xhr: any;
  Object.defineProperty(globalThis, 'XMLHttpRequest', {
    configurable: true,
    value: class {
      upload: any = {};
      constructor() {
        xhr = this;
      }
      open() {}
      setRequestHeader() {}
      send() {}
      abort() {
        (this as any).onabort?.();
      }
    },
  });
  t.after(() => {
    if (prior) Object.defineProperty(globalThis, 'XMLHttpRequest', prior);
    else delete (globalThis as any).XMLHttpRequest;
  });
  const value = new FileImport(
    new Blob(['data']),
    'recording',
    'owner',
    () => {},
    () => {},
    () => {},
    'id',
  );
  const starting = value.start();
  for (let i = 0; i < 8 && !xhr; i++) await Promise.resolve();
  assert.ok(xhr);
  assert.equal(value.state.phase, 'uploading');
  xhr.upload.onprogress({ lengthComputable: true, loaded: 2, total: 4 });
  assert.equal(value.state.progress, 0.5);
  t.mock.timers.tick(60001);
  await starting;
  assert.equal(value.state.phase, 'failed');
  assert.match(value.state.error, /长时间没有响应/);
  assert.equal(value.state.recordingId, 'id');
  assert.equal(value.state.file.size, 4);
});
test('a stalled local save fails explicitly before starting any network upload', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  t.mock.method(api, 'create', async () => ({
    recording_id: 'new-id',
    stream_url: '',
    result_url: '',
  }));
  t.mock.method(recovery, 'save', () => new Promise(() => {}));
  let reads = 0;
  t.mock.method(api, 'get', async () => {
    reads++;
    throw Error('must not start');
  });
  const value = new FileImport(
    new Blob(['data']),
    'title',
    'owner',
    () => {},
    () => {},
    () => {},
  );
  const starting = value.start();
  for (let i = 0; i < 5; i++) await Promise.resolve();
  assert.equal(value.state.phase, 'preparing');
  t.mock.timers.tick(15001);
  await starting;
  assert.equal(value.state.phase, 'failed');
  assert.match(value.state.error, /本机原音保存未响应/);
  assert.equal(reads, 0);
  assert.equal(value.state.file.size, 4);
});
