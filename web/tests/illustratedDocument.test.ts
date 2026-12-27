import test from 'node:test';
import assert from 'node:assert/strict';
import { plainRichText, type RichDocumentData } from '../src/illustratedDocument';
import { editableDocument, expandImageMarkers } from '../src/richEditing';
import { transcriptCopyText } from '../src/transcriptCopy';
import type { Snapshot } from '../src/api';
const id = 'a'.repeat(32);
const document = {
  schema_version: 1,
  revision: 2,
  analysis_revision: 3,
  blocks: [],
  images: [
    {
      type: 'image',
      id,
      number: 1,
      asset: null,
      alt: '趋势]图',
      caption: '数据说明',
      state: 'failed',
    },
  ],
  markdown: `前文\n\n![趋势\\]图](glean-image:${id} "数据说明")\n\n后文`,
  state: 'partial',
  coverage: { total: 1, ready: 0, pending: 0, failed: 1, complete: false },
  warnings: [],
} as RichDocumentData;
test('图文复制和TXT保留图片位置，不暴露内部引用', () => {
  const text = plainRichText(document);
  assert.equal(text, '前文\n\n[图 1 · 数据说明]\n\n后文');
  assert.equal(transcriptCopyText({ rich_document: document } as Snapshot, null, '旧正文'), text);
});
test('图文编辑用可读图片标记，保存能还原转义图注与原图关联', () => {
  const editable = editableDocument(document);
  assert.equal(editable.text, '前文\n\n[[图片 1]]\n\n后文');
  assert.equal(expandImageMarkers(editable.text, editable.images), document.markdown);
});
test('缺失图片标记不能静默丢失或伪造图片', () =>
  assert.throws(() => expandImageMarkers('[[图片 42]]', []), /未找到原图/));
