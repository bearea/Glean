import { t as tr } from './i18n';
import { useEffect, useRef, useState } from 'react';
import { LoaderCircle } from 'lucide-react';
import { ApiError, request } from './api';
import type { Recording } from './api';
type Job = {
  id: string;
  state: 'queued' | 'downloading' | 'saving' | 'submitting' | 'dispatched' | 'failed';
  downloaded: number;
  total: number;
  error?: { message: string };
  recording: Recording | null;
};
const labels: Record<Job['state'], string> = {
  queued: tr('等待下载'),
  downloading: tr('正在下载音频'),
  saving: tr('正在校验并保存音频'),
  submitting: tr('正在提交识别'),
  dispatched: tr('已提交识别'),
  failed: tr('导入失败'),
};
export default function LinkImportForm({
  folderId,
  imported,
  onError,
  busyChanged,
}: {
  folderId?: string;
  imported: (record: Recording) => void;
  onError: (e: unknown) => void;
  busyChanged: (value: boolean) => void;
}) {
  const [url, setUrl] = useState(''),
    [title, setTitle] = useState(''),
    [busy, setBusy] = useState(false),
    [job, setJob] = useState<Job | null>(null),
    [error, setError] = useState('');
  const controller = useRef<AbortController | null>(null),
    alive = useRef(true),
    submission = useRef<{ payload: string; id: string } | null>(null),
    lock = useRef(false);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      controller.current?.abort();
    };
  }, []);
  const valid = (() => {
    try {
      const p = new URL(url.trim());
      return ['http:', 'https:'].includes(p.protocol) && !p.username && !p.password;
    } catch {
      return false;
    }
  })();
  async function submit() {
    if (lock.current || !valid) return;
    lock.current = true;
    setBusy(true);
    busyChanged(true);
    setError('');
    setJob(null);
    const payload = JSON.stringify({
      url: url.trim(),
      title: title.trim(),
      ...(folderId ? { folder_id: folderId } : {}),
    });
    if (submission.current?.payload !== payload)
      submission.current = { payload, id: crypto.randomUUID() };
    const abort = (controller.current = new AbortController());
    try {
      let value = await request<Job>('/api/asr/link-imports', {
        method: 'POST',
        body: JSON.stringify({ ...JSON.parse(payload), client_import_id: submission.current.id }),
        signal: AbortSignal.any([abort.signal, AbortSignal.timeout(20000)]),
      });
      for (;;) {
        if (!alive.current || abort.signal.aborted) return;
        setJob(value);
        if (value.state === 'failed')
          throw new Error(value.error?.message || tr('下载失败，请检查链接后重试'));
        if (value.state === 'dispatched' && value.recording) {
          imported(value.recording);
          return;
        }
        await new Promise<void>((resolve, reject) => {
          const timer = setTimeout(done, 1500);
          function done() {
            abort.signal.removeEventListener('abort', cancel);
            resolve();
          }
          function cancel() {
            clearTimeout(timer);
            reject(new DOMException(tr('已取消'), 'AbortError'));
          }
          abort.signal.addEventListener('abort', cancel, { once: true });
        });
        value = await request<Job>('/api/asr/link-imports/' + encodeURIComponent(value.id), {
          signal: AbortSignal.any([abort.signal, AbortSignal.timeout(20000)]),
        });
      }
    } catch (e) {
      if (alive.current && !abort.signal.aborted) {
        setError(e instanceof Error ? e.message : tr('导入失败，请稍后重试'));
        if (e instanceof ApiError && e.status === 401) onError(e);
      }
    } finally {
      lock.current = false;
      if (alive.current) {
        setBusy(false);
        busyChanged(false);
      }
    }
  }
  return (
    <div className="manuscript-import-form link-import-form">
      <label>
        {tr('链接')}
        <input
          type="url"
          inputMode="url"
          autoCapitalize="none"
          autoCorrect="off"
          aria-label={tr('导入链接')}
          value={url}
          disabled={busy}
          placeholder={tr('粘贴链接')}
          onChange={(e) => setUrl(e.target.value)}
        />
      </label>
      <label>
        {tr('标题（选填）')}
        <input
          aria-label={tr('链接导入标题')}
          value={title}
          disabled={busy}
          maxLength={256}
          placeholder={tr('自动整理标题')}
          onChange={(e) => setTitle(e.target.value)}
        />
      </label>
      <p className="import-capability-note">{tr('下载音频后自动转写并生成纪要')}</p>
      <div className="link-import-progress" role="status" aria-live="polite">
        {busy && job ? (
          <>
            <span>{labels[job.state]}</span>
            {job.state === 'downloading' && job.total > 0 && (
              <progress max={job.total} value={job.downloaded} />
            )}
          </>
        ) : busy ? (
          tr('正在提交…')
        ) : (
          '\u00a0'
        )}
      </div>
      <div className="import-error" role="alert">
        {error || '\u00a0'}
      </div>
      <button
        className="button import-submit"
        disabled={!valid || busy}
        onClick={() => void submit()}
      >
        {busy ? (
          <>
            <LoaderCircle className="spin" size={17} />
            {tr('正在处理…')}
          </>
        ) : (
          tr('导入')
        )}
      </button>
    </div>
  );
}
