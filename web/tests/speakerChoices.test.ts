import test from 'node:test';
import assert from 'node:assert/strict';
import { speakerChoices } from '../src/speakerChoices.ts';
import type { Voiceprint } from '../src/voiceprints.ts';

test('library names supplement recording identities without passing voiceprint IDs as speaker IDs', () => {
  const people = [
    { speaker_id: 'a', display_name: '同名' },
    { speaker_id: 'b', display_name: '同名' },
  ];
  const library = [
    { id: '1', display_name: '同名', state: 'active' },
    { id: '2', display_name: ' 新姓名 ', state: 'active', enabled: false },
    { id: '3', display_name: '新姓名', state: 'pending' },
    { id: '4', display_name: '已删除', state: 'deleted' },
  ] as Voiceprint[];
  const result = speakerChoices(people, library);
  assert.deepEqual(result.slice(0, 2), people);
  assert.equal(result.length, 3);
  assert.equal(result[2].libraryName, '新姓名');
  assert.equal(result[2].speaker_id, 'voiceprint:2');
  assert.equal(result[2].sourceLabel, '声纹库');
});

test('NFC names deduplicate and invalid names never become saveable choices', () => {
  const library = [
    { id: '1', display_name: 'e\u0301', state: 'active' },
    { id: '2', display_name: 'é', state: 'active' },
    ...['', '甲'.repeat(33), '<甲>', '甲\u200b'].map((display_name, i) => ({
      id: String(i + 3),
      display_name,
      state: 'active',
    })),
  ] as Voiceprint[];
  assert.deepEqual(
    speakerChoices([], library).map((p) => p.libraryName),
    ['é'],
  );
});
