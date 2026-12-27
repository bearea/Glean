import { useEffect, useMemo, useRef } from 'react';
import Markdown from './Markdown';
export default function PlainTextTranscript({
  title,
  text,
  query,
  next,
  revision,
}: {
  title?: string;
  text: string;
  query: string;
  next: number;
  revision: string;
}) {
  const root = useRef<HTMLDivElement>(null);
  const body = useMemo(() => <Markdown text={text} articleTitle={title} />, [text, title]);
  useEffect(() => {
    const container = root.current;
    if (!container) return;
    container
      .querySelectorAll('.search-match')
      .forEach((node) => node.classList.remove('search-match'));
    if (!query) return;
    // Search displayed text so Markdown punctuation does not break formatted phrases.
    const candidates = Array.from(
      container.querySelectorAll<HTMLElement>('h1,h2,h3,h4,h5,h6,p,li,pre,th,td,blockquote'),
    ).filter((node) => node.textContent?.toLocaleLowerCase().includes(query.toLocaleLowerCase()));
    const matches: HTMLElement[] = [];
    for (const node of candidates.reverse())
      if (!node.querySelector('.search-match')) {
        node.classList.add('search-match');
        matches.push(node);
      }
    matches.reverse();
    if (matches.length)
      matches[next % matches.length]?.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }, [title, text, query, next, revision]);
  return (
    <div
      className="transcript-body plain-text-transcript markdown-transcript"
      ref={root}
      data-kind="text"
    >
      {body}
    </div>
  );
}
