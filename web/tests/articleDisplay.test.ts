import assert from 'node:assert/strict';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import Markdown from '../src/Markdown';

test('article titles and unlabeled URLs are compacted without changing link destinations', () => {
  const source = 'https://example.com/articles/long-path?lang=zh';
  const figure = 'https://example.com/images/long-path.png?format=png';
  const markup = renderToStaticMarkup(
    createElement(Markdown, {
      text: `# 文稿标题\n\n原文地址：<${source}>\n\n## 章节\n\n原图来源：<${figure}>\n\n### 小节\n\n[自定义标题](${source})`,
      articleTitle: '文稿标题',
    }),
  );
  assert.doesNotMatch(markup, /<h1>|文稿标题/);
  assert.match(markup, /<h2>章节<\/h2>/);
  assert.match(markup, /<h3>小节<\/h3>/);
  assert.ok(markup.includes(`href="${source}"`));
  assert.ok(markup.includes(`href="${figure}"`));
  assert.match(markup, />查看原文<\/a>/);
  assert.match(markup, />打开原图<\/a>/);
  assert.match(markup, />自定义标题<\/a>/);
  assert.doesNotMatch(markup, />https:\/\//);
});
