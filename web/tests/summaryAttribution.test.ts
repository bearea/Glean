import test from 'node:test';
import assert from 'node:assert/strict';
import { summaryAttribution } from '../src/summaryAttribution.ts';
test('summary attribution is ordinary display text and never duplicates an existing name prefix', () => {
  const source = '预算9万元，不增加预算。';
  const speakers = [{ display_name: '合成甲' }];
  assert.equal(summaryAttribution(source, speakers), '合成甲：预算9万元，不增加预算。');
  assert.equal(source, '预算9万元，不增加预算。');
  for (const text of ['合成甲：预算不增加。', '合成甲表示预算不增加。', '  合成甲: 原文保留。'])
    assert.equal(summaryAttribution(text, speakers), text);
  assert.equal(
    summaryAttribution('共同讨论。', [
      { display_name: '合成甲' },
      { display_name: '合成乙' },
      { display_name: '合成甲' },
    ]),
    '合成甲、合成乙：共同讨论。',
  );
});
test('native speaker zero is valid without confusing a decimal amount with a name', () => {
  assert.equal(
    summaryAttribution('0.5万元待确认。', [{ display_name: '0' }]),
    '0：0.5万元待确认。',
  );
  assert.equal(
    summaryAttribution('说话人0表示待确认。', [{ display_name: '0' }]),
    '说话人0表示待确认。',
  );
  assert.equal(
    summaryAttribution('Alexis负责。', [{ display_name: 'Alex' }]),
    'Alex：Alexis负责。',
  );
  assert.equal(summaryAttribution('无归属正文。', []), '无归属正文。');
});
