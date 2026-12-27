import { t as tr } from './i18n';
import { useEffect, useState } from 'react';
import Markdown from './Markdown';
import BrandMark from './BrandMark';
import RichDocument from './RichDocument';
import type { RichDocumentData } from './illustratedDocument';
import './ArticleShare.css';

type Article = { title: string; text: string | null; document: RichDocumentData | null };
type State = { phase: 'loading' | 'missing' | 'error' } | { phase: 'ready'; article: Article };

export default function SharedArticle({ token }: { token: string }) {
  const [state, setState] = useState<State>({ phase: 'loading' });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch('/api/share/v1/' + encodeURIComponent(token), {
          credentials: 'omit',
          cache: 'no-store',
          referrerPolicy: 'no-referrer',
          signal: controller.signal,
        });
        if (response.status === 404) {
          setState({ phase: 'missing' });
          return;
        }
        if (!response.ok) throw new Error('share_load_failed');
        const article: Article = await response.json();
        if (!controller.signal.aborted) {
          document.title = article.title + tr(' · 拾臻');
          setState({ phase: 'ready', article });
        }
      } catch {
        if (!controller.signal.aborted) setState({ phase: 'error' });
      }
    }
    void load();
    function restore(event: PageTransitionEvent) {
      if (event.persisted) {
        setState({ phase: 'loading' });
        setAttempt((value) => value + 1);
      }
    }
    window.addEventListener('pageshow', restore);
    return () => {
      controller.abort();
      window.removeEventListener('pageshow', restore);
    };
  }, [token, attempt]);

  return (
    <main className="shared-article">
      <header className="shared-brand">
        <BrandMark size={28} />
        <span>{tr('拾臻 Glean')}</span>
      </header>
      {state.phase === 'ready' ? (
        <article aria-labelledby="shared-article-title">
          <h1 id="shared-article-title">{state.article.title}</h1>
          {state.article.document ? (
            <RichDocument
              initial={state.article.document}
              articleTitle={state.article.title}
              shared
            />
          ) : (
            <Markdown text={state.article.text || ''} articleTitle={state.article.title} />
          )}
        </article>
      ) : (
        <div className="shared-article-status" role="status">
          {state.phase === 'loading' ? (
            tr('正在加载文章…')
          ) : state.phase === 'missing' ? (
            tr('此分享链接已失效。')
          ) : (
            <>
              <p>{tr('暂时无法加载文章。')}</p>
              <button
                className="button"
                onClick={() => {
                  setState({ phase: 'loading' });
                  setAttempt((value) => value + 1);
                }}
              >
                {tr('重试')}
              </button>
            </>
          )}
        </div>
      )}
    </main>
  );
}
