import test from 'node:test';
import assert from 'node:assert/strict';
import { chatFailure, safeTraceValue } from '../src/chatFailure';
test('问答拒绝按安全code映射而非吞成未完成，trace不接URL/token文本', () => {
  assert.match(chatFailure(409, { error: { code: 'chat_in_progress' } }).message, /已有回答/);
  assert.match(chatFailure(409, { error: { code: 'context_changed_retry' } }).message, /刷新对话/);
  assert.match(chatFailure(500, {}).message, /处理异常/);
  assert.equal(chatFailure(422, { error: 'schema_rejected' }).code, 'schema_rejected');
  assert.equal(safeTraceValue('request-id_123'), 'request-id_123');
  assert.equal(safeTraceValue('https://host/?token=secret'), undefined);
});
