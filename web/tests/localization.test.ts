import assert from 'node:assert/strict';
import test from 'node:test';
import { resolveLanguage, formatMessage } from '../src/i18n';
import { en } from '../src/locales/en';
import { expandImageMarkers } from '../src/richEditing';

test('a saved choice takes priority over the browser and English is the fallback', () => {
  for (const value of ['zh', 'zh-CN', 'zh-Hant', 'ZH-tw'])
    assert.equal(resolveLanguage(null, value), 'zh');
  for (const value of ['en', 'fr-FR', 'ja', '']) assert.equal(resolveLanguage(null, value), 'en');
  assert.equal(resolveLanguage('zh', 'en'), 'zh');
  assert.equal(resolveLanguage('en', 'zh-CN'), 'en');
  assert.equal(resolveLanguage('invalid', 'en-US'), 'en');
});

test('all English messages retain the numbered placeholders of the source locale', () => {
  const placeholders = (value: string) => (value.match(/\{\d+\}/g) || []).sort();
  for (const [key, value] of Object.entries(en)) {
    assert.deepEqual(placeholders(key), placeholders(value), key);
    assert.doesNotMatch(value, /\p{Script=Han}/u, key);
    assert.notEqual(value, '', key);
  }
});

test('translation interpolates user text literally without changing it or expanding it again', () => {
  const name = '月台 / {1} / $&';
  assert.equal(formatMessage('en', '重命名文件夹 {0}', name), 'Rename folder ' + name);
  assert.equal(formatMessage('zh', '重命名文件夹 {0}', name), '重命名文件夹 ' + name);
  assert.equal(formatMessage('en', '已处理 {0} / {1} 份资料', 0, 9), 'Processed 0 of 9 sources');
});

test('image markers round-trip in either language and across an interface language change', () => {
  const image = { number: 7, reference: 'glean-image:original', caption: '落日', alt: 'sunset' };
  for (const language of ['zh', 'en'] as const) {
    const marker = formatMessage(language, '[[图片 {0}]]', image.number);
    assert.equal(expandImageMarkers(marker, [image]), '![sunset](glean-image:original "落日")');
    assert.throws(() => expandImageMarkers(marker, []));
  }
});
