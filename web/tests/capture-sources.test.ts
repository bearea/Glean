import test from 'node:test';
import assert from 'node:assert/strict';
import {
  acquireCapture,
  requiresMixedPreparation,
  systemCaptureReason,
  type MixedCapturePreparation,
} from '../src/captureSources';
function stream(audio = true) {
  const tracks = [
    ...(audio
      ? [
          {
            kind: 'audio',
            readyState: 'live',
            enabled: true,
            stop() {
              this.readyState = 'ended';
            },
          },
        ]
      : []),
    {
      kind: 'video',
      readyState: 'live',
      enabled: true,
      getSettings() {
        return { displaySurface: 'browser' };
      },
      stop() {
        this.readyState = 'ended';
      },
    },
  ];
  return {
    getTracks: () => tracks,
    getAudioTracks: () => tracks.filter((t) => t.kind === 'audio'),
    getVideoTracks: () => tracks.filter((t) => t.kind === 'video'),
  } as unknown as MediaStream;
}
function setup(getDisplayMedia: () => Promise<MediaStream>, getUserMedia = async () => stream()) {
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true,
    value: {
      userAgent: 'Chrome/141',
      maxTouchPoints: 0,
      mediaDevices: { getDisplayMedia, getUserMedia },
    },
  });
}
test('system仅请求共享音频，保留禁用视频授权轨直到整体stop', async () => {
  const display = stream();
  let mic = 0;
  setup(
    async () => display,
    async () => {
      mic++;
      return stream();
    },
  );
  const result = await acquireCapture('system');
  assert.equal(mic, 0);
  assert.equal(result.surface, 'browser');
  assert.equal(display.getVideoTracks()[0].enabled, false);
  assert.equal(display.getAudioTracks()[0].readyState, 'live');
  result.stop();
  assert.ok(display.getTracks().every((t) => t.readyState === 'ended'));
});
test('未分享音频与混合mic拒绝都释放先前共享流，不降级', async () => {
  const display = stream(false);
  setup(async () => display);
  await assert.rejects(acquireCapture('system'), /未共享音频/);
  assert.ok(display.getTracks().every((t) => t.readyState === 'ended'));
  const second = stream();
  setup(
    async () => second,
    async () => {
      throw new DOMException('denied', 'NotAllowedError');
    },
  );
  await assert.rejects(acquireCapture('mix'));
  assert.ok(second.getTracks().every((t) => t.readyState === 'ended'));
});
test('picker等待中取消后，晚到流立即stop', async () => {
  let resolve!: (s: MediaStream) => void;
  setup(() => new Promise((r) => (resolve = r)));
  const controller = new AbortController();
  const promise = acquireCapture('system', controller.signal);
  controller.abort();
  const display = stream();
  resolve(display);
  await assert.rejects(promise, /已取消/);
  assert.ok(display.getTracks().every((t) => t.readyState === 'ended'));
});
test('Safari Firefox mobile与缺API明确不可用，不用API存在冒称支持', () => {
  setup(async () => stream());
  const devices = navigator.mediaDevices;
  assert.ok(systemCaptureReason(devices, 'Version/18 Safari/605'));
  assert.ok(systemCaptureReason(devices, 'Firefox/141'));
  assert.ok(systemCaptureReason(devices, 'Android Chrome/141'));
  assert.ok(systemCaptureReason({} as MediaDevices, 'Chrome/141'));
  assert.equal(systemCaptureReason(devices, 'Chrome/141'), '');
});

class Track extends EventTarget {
  readyState = 'live';
  enabled = true;
  stop() {
    this.readyState = 'ended';
  }
  getSettings() {
    return { displaySurface: 'window' };
  }
}
function preparedStream({ audio = true, video = false } = {}) {
  const input = audio ? [new Track()] : [];
  const picture = video ? [new Track()] : [];
  return {
    getTracks: () => [...input, ...picture],
    getAudioTracks: () => input,
    getVideoTracks: () => picture,
  } as unknown as MediaStream;
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}
function mixedPreparation(signal?: AbortSignal) {
  const ready = deferred<() => void>();
  const stages: MixedCapturePreparation['stage'][] = [];
  const result = acquireCapture('mix', signal, (state) => {
    stages.push(state.stage);
    if (state.stage === 'ready') ready.resolve(state.share);
  });
  return { result, ready: ready.promise, stages };
}

test('Electron 混录在第二次点击同步请求共享，只请求一次麦克风并保留音源顺序', async () => {
  const mic = preparedStream();
  const display = preparedStream({ video: true });
  const calls: string[] = [];
  setup(
    async () => {
      calls.push('display');
      return display;
    },
    async () => {
      calls.push('mic');
      return mic;
    },
  );
  const preparation = mixedPreparation();
  const share = await preparation.ready;
  assert.deepEqual(calls, ['mic']);
  assert.deepEqual(preparation.stages, ['microphone', 'ready']);
  assert.equal(mic.getAudioTracks()[0].readyState, 'live');
  share();
  share();
  assert.deepEqual(calls, ['mic', 'display']);
  const result = await preparation.result;
  assert.deepEqual(preparation.stages, ['microphone', 'ready', 'sharing']);
  assert.deepEqual(result.streams, [display, mic]);
  assert.equal(mic.getAudioTracks()[0].enabled, true);
  assert.equal(display.getVideoTracks()[0].enabled, false);
  result.stop();
  assert.ok(
    result.streams
      .flatMap((input) => input.getTracks())
      .every((track) => track.readyState === 'ended'),
  );
  assert.equal(requiresMixedPreparation('Chrome/146 DSH NEXT/2.0 Electron/44.7.0'), true);
  assert.equal(requiresMixedPreparation('Chrome/146.0.0.0'), false);
});

test('混录拒绝麦克风时不打开共享选择器，并给出麦克风阶段提示', async () => {
  let displayRequests = 0;
  setup(
    async () => {
      displayRequests++;
      return preparedStream();
    },
    async () => {
      throw new DOMException('Denied', 'NotAllowedError');
    },
  );
  const preparation = mixedPreparation();
  await assert.rejects(preparation.result, /麦克风接通请求未获允许/);
  assert.deepEqual(preparation.stages, ['microphone']);
  assert.equal(displayRequests, 0);
});

test('混录共享失败或缺少共享音轨时关闭已取得的麦克风及共享轨道', async () => {
  for (const error of [new DOMException('Denied', 'NotAllowedError'), null]) {
    const mic = preparedStream();
    const display = preparedStream({ audio: false, video: true });
    setup(
      async () => {
        if (error) throw error;
        return display;
      },
      async () => mic,
    );
    const preparation = mixedPreparation();
    (await preparation.ready)();
    await assert.rejects(preparation.result, error ? /已取消共享或共享权限未开启/ : /未共享音频/);
    assert.ok(mic.getTracks().every((track) => track.readyState === 'ended'));
    if (!error) assert.ok(display.getTracks().every((track) => track.readyState === 'ended'));
  }
});

test('取消混录会立即释放已有轨道并关闭晚到的麦克风或共享流', async () => {
  for (const stage of ['microphone', 'ready', 'sharing'] as const) {
    const mic = preparedStream();
    const display = preparedStream({ video: true });
    const pending = deferred<MediaStream>();
    let displayRequests = 0;
    setup(
      async () => {
        displayRequests++;
        return pending.promise;
      },
      async () => (stage === 'microphone' ? pending.promise : mic),
    );
    const abort = new AbortController();
    const preparation = mixedPreparation(abort.signal);
    const share = stage === 'microphone' ? undefined : await preparation.ready;
    if (stage === 'sharing') share?.();
    abort.abort();
    share?.();
    await assert.rejects(preparation.result, /已取消录音准备/);
    pending.resolve(stage === 'microphone' ? mic : display);
    await new Promise<void>((resolve) => setImmediate(resolve));
    assert.ok(mic.getTracks().every((track) => track.readyState === 'ended'));
    assert.equal(displayRequests, stage === 'sharing' ? 1 : 0);
    if (stage === 'sharing')
      assert.ok(display.getTracks().every((track) => track.readyState === 'ended'));
  }
});

test('已准备的麦克风断开会结束混录准备，迟到的共享流也会停止', async () => {
  const mic = preparedStream();
  const display = preparedStream({ video: true });
  const pending = deferred<MediaStream>();
  setup(
    () => pending.promise,
    async () => mic,
  );
  const preparation = mixedPreparation();
  (await preparation.ready)();
  mic.getAudioTracks()[0].dispatchEvent(new Event('ended'));
  await assert.rejects(preparation.result, /麦克风已断开/);
  pending.resolve(display);
  await new Promise<void>((resolve) => setImmediate(resolve));
  assert.ok(
    [...mic.getTracks(), ...display.getTracks()].every((track) => track.readyState === 'ended'),
  );
});
