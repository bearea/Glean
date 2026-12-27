import test from 'node:test';
import assert from 'node:assert/strict';
import { acquireCapture, setCaptureSourceMuted } from '../src/captureSources';
import { RecordingSession } from '../src/session';

function stream() {
  const audio = {
    readyState: 'live',
    enabled: true,
    stop() {
      this.readyState = 'ended';
    },
  };
  const video = {
    readyState: 'live',
    enabled: true,
    getSettings: () => ({ displaySurface: 'browser' }),
    stop() {
      this.readyState = 'ended';
    },
  };
  return {
    getAudioTracks: () => [audio],
    getVideoTracks: () => [video],
    getTracks: () => [audio, video],
  } as unknown as MediaStream;
}
test('混合音源独立静音/恢复，不结束共享、不改动另一音源或视频轨', async () => {
  const display = stream(),
    mic = stream();
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true,
    value: {
      userAgent: 'Chrome/141',
      maxTouchPoints: 0,
      mediaDevices: { getDisplayMedia: async () => display, getUserMedia: async () => mic },
    },
  });
  const sources = await acquireCapture('mix');
  assert.equal(setCaptureSourceMuted(sources, 1, true), true);
  assert.equal(mic.getAudioTracks()[0].enabled, false);
  assert.equal(display.getAudioTracks()[0].enabled, true);
  assert.equal(setCaptureSourceMuted(sources, 0, true), true);
  assert.equal(display.getAudioTracks()[0].enabled, false);
  assert.equal(setCaptureSourceMuted(sources, 1, false), true);
  assert.equal(mic.getAudioTracks()[0].enabled, true);
  assert.equal(display.getAudioTracks()[0].enabled, false);
  assert.equal(display.getVideoTracks()[0].enabled, false);
  assert.ok([...display.getTracks(), ...mic.getTracks()].every((t) => t.readyState === 'live'));
  assert.equal(setCaptureSourceMuted(sources, 2, true), false);
  sources.stop();
  assert.equal(setCaptureSourceMuted(sources, 0, false), false);
});
test('暂停/继续保留闭麦状态，收尾后与不支持模式拒绝切换', async () => {
  Object.defineProperty(globalThis, 'WebSocket', { configurable: true, value: { OPEN: 1 } });
  const display = stream(),
    mic = stream();
  const value: any = new RecordingSession('source mute', 'test', () => {});
  value.sources = { mode: 'mix', streams: [display, mic] };
  value.state = { ...value.state, phase: 'recording', mode: 'mix' };
  value.context = { state: 'running', resume: async () => {} };
  value.socket = { readyState: 1 };
  value.mic = { pause: async () => {}, resume: async () => {} };
  value.toggleSourceMute(1);
  assert.deepEqual(value.state.sourceMuted, [false, true]);
  await value.togglePause();
  assert.equal(value.state.phase, 'paused');
  value.toggleSourceMute(0);
  await value.togglePause();
  assert.equal(value.state.phase, 'recording');
  assert.deepEqual(value.state.sourceMuted, [true, true]);
  assert.ok([display, mic].every((s) => s.getAudioTracks()[0].enabled === false));
  value.stopped = true;
  value.toggleSourceMute(1);
  assert.deepEqual(value.state.sourceMuted, [true, true]);
  assert.equal(
    setCaptureSourceMuted({ mode: 'mic', streams: [mic], stop() {}, surface: '' }, 0, false),
    false,
  );
});
