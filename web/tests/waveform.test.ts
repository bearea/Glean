import test from 'node:test';
import assert from 'node:assert/strict';
import { WaveEnvelope } from '../src/waveform';
test('声轨按真实短窗能量右入左移，静音保持零且块边界不改变结果', () => {
  const wave = new WaveEnvelope(150, 4, 15);
  wave.push(new Float32Array(10).fill(0.05));
  const low = wave.history.at(-1)!;
  wave.push(new Float32Array(10).fill(0.2));
  const high = wave.history.at(-1)!;
  assert.ok(high > low);
  wave.push(new Float32Array(10));
  assert.deepEqual(wave.history, [0, low, high, 0]);
  const split = new WaveEnvelope(150, 4, 15);
  split.push(new Float32Array(3).fill(0.05));
  split.push(new Float32Array(7).fill(0.05));
  assert.equal(split.history.at(-1), low);
  wave.push(new Float32Array(10));
  assert.deepEqual(wave.history, [low, high, 0, 0]);
});
