import test from 'node:test';
import assert from 'node:assert/strict';
import { newPasswordError } from '../src/accountPolicy';
test('new passwords require letters, digits, printable ASCII and 8–64 characters', () => {
  for (const value of [
    'short1',
    'lettersOnly',
    '12345678',
    'Hello 123',
    '密码123456',
    'a1' + 'x'.repeat(63),
  ])
    assert.ok(newPasswordError(value, value));
  for (const value of ['Valid123', 'Longer123!', 'A1' + 'x'.repeat(62)])
    assert.equal(newPasswordError(value, value), '');
});
test('confirmation is exact and does not trim secret characters', () => {
  assert.equal(newPasswordError('Valid123', 'Different123'), '两次输入的密码不一致');
  assert.ok(newPasswordError(' Valid123', ' Valid123'));
});
