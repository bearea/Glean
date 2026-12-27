import { t as tr } from './i18n';
import { useEffect, useRef, useState } from 'react';
import { Link2, X } from 'lucide-react';
import { request } from './api';
import CopyTextButton from './CopyTextButton';
import './ArticleShare.css';

type ShareStatus = { path: string | null };

export default function ShareLinkDialog({
  recordingId,
  close,
}: {
  recordingId: string;
  close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [share, setShare] = useState<ShareStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [loadAttempt, setLoadAttempt] = useState(0);
  const endpoint = '/api/asr/recordings/' + encodeURIComponent(recordingId) + '/share-link';
  const url = share?.path ? new URL(share.path, location.origin).href : '';

  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    request<ShareStatus>(endpoint, { signal: controller.signal })
      .then(setShare)
      .catch(() => {
        if (!controller.signal.aborted) setError(tr('链接状态读取失败，请重试。'));
      });
    return () => controller.abort();
  }, [endpoint, loadAttempt]);

  async function change(method: 'POST' | 'DELETE') {
    setBusy(true);
    setError('');
    try {
      if (method === 'DELETE') {
        await request(endpoint, { method });
        setShare((current) => current && { ...current, path: null });
      } else {
        const link = await request<{ path: string }>(endpoint, { method });
        setShare(link);
      }
    } catch {
      setError(method === 'DELETE' ? tr('撤销链接失败，请重试。') : tr('创建链接失败，请重试。'));
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog
      ref={dialog}
      className="article-share-dialog"
      aria-labelledby="article-share-title"
      onClose={close}
      onCancel={(event) => {
        if (busy) event.preventDefault();
      }}
    >
      <header>
        <h2 id="article-share-title">{tr('分享文章')}</h2>
        <button
          className="icon"
          aria-label={tr('关闭分享设置')}
          disabled={busy}
          onClick={() => dialog.current?.close()}
        >
          <X size={20} />
        </button>
      </header>
      <p>{tr('持有链接的人可免登录查看当前正文和图片。链接长期有效，可随时撤销。')}</p>
      <div className="article-share-link-slot">
        {url && (
          <div className="article-share-link">
            <Link2 size={18} aria-hidden="true" />
            <a href={url} target="_blank" rel="noreferrer">
              {tr('打开分享页')}
            </a>
          </div>
        )}
        {!share && !error && <span role="status">{tr('正在读取分享状态…')}</span>}
      </div>
      <div className="article-share-error" role="status">
        {error}
      </div>
      <footer>
        {url ? (
          <>
            <button
              className="text-button share-revoke"
              disabled={busy}
              onClick={() => void change('DELETE')}
            >
              {tr('撤销链接')}
            </button>
            <CopyTextButton text={url} label={tr('复制链接')} disabled={busy} />
          </>
        ) : (
          <>
            {!share && error && (
              <button
                className="text-button"
                onClick={() => {
                  setError('');
                  setLoadAttempt((value) => value + 1);
                }}
              >
                {tr('重试')}
              </button>
            )}
            <button
              className="button"
              disabled={busy || !share}
              onClick={() => void change('POST')}
            >
              {busy ? tr('正在创建…') : tr('创建链接')}
            </button>
          </>
        )}
      </footer>
    </dialog>
  );
}
