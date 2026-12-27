import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { Element, Root } from 'hast';
import {
  articleHeading,
  compactArticleLink,
  headingLevel,
  matchesArticleTitle,
} from './articleDisplay';

function elementText(node: Element | Root): string {
  return node.children
    .map((child) =>
      child.type === 'text' ? child.value : child.type === 'element' ? elementText(child) : '',
    )
    .join('');
}

function structureArticle(title: string) {
  return () => (tree: Root) => {
    const first = tree.children.findIndex((node) => node.type !== 'text' || node.value.trim());
    const heading = tree.children[first];
    if (
      heading?.type === 'element' &&
      headingLevel(heading.tagName) &&
      matchesArticleTitle(elementText(heading), title)
    ) {
      tree.children.splice(first, 1);
    }
    const levels = tree.children.flatMap((node) =>
      node.type === 'element' && headingLevel(node.tagName) ? [headingLevel(node.tagName)] : [],
    );
    const firstLevel = levels.length ? Math.min(...levels) : 2;
    for (const node of tree.children) {
      if (node.type === 'element') node.tagName = articleHeading(node.tagName, firstLevel);
    }
  };
}

// 原始 HTML 不参与渲染，普通链接与经服务端验证的资料来源使用不同组件。
export default function Markdown({ text, articleTitle }: { text: string; articleTitle?: string }) {
  const article = articleTitle !== undefined;
  return (
    <div className={'assistant-markdown' + (article ? ' article-body' : '')}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={article ? [structureArticle(articleTitle)] : []}
        skipHtml
        components={{
          a: ({ href, node, children }) => {
            if (!href || !/^https?:\/\//i.test(href)) return <span>{children}</span>;
            const start = node?.position?.start.offset ?? 0;
            const prefix = text.slice(Math.max(0, start - 120), start).replace(/[*_]/g, '');
            const label =
              article && node ? compactArticleLink(href, elementText(node), prefix) : undefined;
            return (
              <a href={href} target="_blank" rel="noopener noreferrer">
                {label ?? children}
              </a>
            );
          },
          img: ({ alt }) => <span>{alt}</span>,
          table: ({ children }) => (
            <div className="markdown-table-scroll">
              <table>{children}</table>
            </div>
          ),
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
