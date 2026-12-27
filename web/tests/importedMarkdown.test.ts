import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import PlainTextTranscript from '../src/PlainTextTranscript';
import { transcriptDocumentText } from '../src/transcriptCopy';

const render = (text: string) =>
  renderToStaticMarkup(
    createElement(PlainTextTranscript, { text, query: '', next: 0, revision: 'test' }),
  );
test('导入文本稿默认渲染标题、强调、列表、表格和代码块', () => {
  const html = render(
    '# 项目记录\n\n**重点**与[链接](https://example.com)\n\n- 事项\n\n| 名称 | 状态 |\n| --- | --- |\n| 任务 | 完成 |\n\n```ts\nconst value = 1;\n```',
  );
  for (const tag of [
    '<h1>项目记录</h1>',
    '<strong>重点</strong>',
    '<ul>',
    '<li>事项</li>',
    '<table>',
    '<th>名称</th>',
    '<code class="language-ts">',
  ])
    assert.ok(html.includes(tag), tag);
  assert.match(html, /href="https:\/\/example.com" target="_blank" rel="noopener noreferrer"/);
});
test('普通文本保留单换行，复制导出保留 Markdown 原文', () => {
  const text = '第一行\n第二行\n\n下一段';
  assert.match(render(text), /<p>第一行\n第二行<\/p>\n<p>下一段<\/p>/);
  const markdown = '# 标题\n\n**原始内容**';
  assert.equal(transcriptDocumentText('文稿', null, null, markdown), '文稿\n\n' + markdown);
});
test('导入内容沿用安全渲染，不执行 HTML 或危险链接', () => {
  const html = render(
    '<script>alert(1)</script>\n\n[危险](javascript:alert%281%29)\n\n![图片说明](https://example.com/image.png)',
  );
  assert.doesNotMatch(html, /<script|javascript:|<img/);
  assert.ok(html.includes('图片说明'));
});
