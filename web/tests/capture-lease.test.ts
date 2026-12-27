import test from 'node:test';
import assert from 'node:assert/strict';
import { captureOwner, claimCapture } from '../src/captureLease';
test('麦克风用途互斥，旧release不能释放新的采集', () => {
  const old = claimCapture('recording');
  assert.equal(captureOwner(), 'recording');
  assert.throws(() => claimCapture('dictation'));
  old();
  const next = claimCapture('dictation');
  old();
  assert.equal(captureOwner(), 'dictation');
  next();
  assert.equal(captureOwner(), null);
});
