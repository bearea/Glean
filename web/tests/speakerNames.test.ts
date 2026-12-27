import test from 'node:test';
import assert from 'node:assert/strict';
import { resolveSpeakerName, visibleSpeakerName } from '../src/speakerNames.ts';
const people = [
  { speaker_id: '0', display_name: '合成甲' },
  { speaker_id: 'local_secret', display_name: '合成乙' },
  { speaker_id: 'local_duplicate', display_name: '合成乙' },
  { speaker_id: 'combining', display_name: 'é' },
];
test('trim and NFC match exactly; unrelated names do not guess or fuzzy merge', () => {
  assert.equal(resolveSpeakerName(' 合成甲 ', people).target?.speaker_id, '0');
  assert.equal(resolveSpeakerName('e\u0301', people).target?.speaker_id, 'combining');
  assert.equal(resolveSpeakerName('合成', people).target, undefined);
  assert.equal(resolveSpeakerName('E', people).target, undefined);
  assert.equal(resolveSpeakerName('新姓名', people).valid, true);
});
test('duplicate names need explicit choice; chosen identity must still match input', () => {
  assert.equal(resolveSpeakerName('合成乙', people).ambiguous, true);
  assert.equal(
    resolveSpeakerName('合成乙', people, 'local_duplicate').target?.speaker_id,
    'local_duplicate',
  );
  assert.equal(resolveSpeakerName('新姓名', people, 'local_secret').target, undefined);
});
test('visible names never expose raw identities; invalid controls and excessive names rejected', () => {
  assert.equal(
    visibleSpeakerName({ speaker_id: 'local_secret', display_name: 'local_secret' }),
    '说话人1',
  );
  assert.equal(visibleSpeakerName({ speaker_id: '0', display_name: '0' }), '说话人0');
  for (const name of ['', '甲\u200b', '<甲>', '甲'.repeat(33)])
    assert.equal(resolveSpeakerName(name, people).valid, false);
});

test('anonymous live numeric IDs stay distinct before speaker metadata loads', () => {
  assert.deepEqual(
    ['0', '1', '2'].map((speaker_id) => visibleSpeakerName({ speaker_id, display_name: '' })),
    ['说话人0', '说话人1', '说话人2'],
  );
});
