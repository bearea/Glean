import test from 'node:test';
import assert from 'node:assert/strict';
import { shortChatTitle } from '../src/chatTitle';
test('Chat显示最多8个grapheme加省略，姓名原值不改，不切emoji家庭或组合音符', () => {
  assert.equal(shortChatTitle(''), '新对话');
  assert.equal(shortChatTitle('12345678'), '12345678');
  assert.equal(shortChatTitle('123456789'), '12345678…');
  assert.equal(shortChatTitle('讨论需求和后续计划以及风险'), '讨论需求和后续计…');
  const family = '👨‍👩‍👧‍👦';
  assert.equal(shortChatTitle(family.repeat(9)), family.repeat(8) + '…');
  assert.equal(shortChatTitle('e\u0301'.repeat(9)), 'e\u0301'.repeat(8) + '…');
});
