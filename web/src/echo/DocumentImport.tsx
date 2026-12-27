import { t as tr } from '../i18n';
import { useEffect, useRef, useState } from 'react';
import { FileText, Upload } from 'lucide-react';
import EchoDialog from './EchoDialog';
import StableSlot from '../StableSlot';
import { echoApi } from './echoApi';
import type { ImportedDocument } from './echoTypes';
export default function DocumentImport({
  close,
  onError,
}: {
  close: () => void;
  onError: (e: unknown) => void;
}) {
  const [title, setTitle] = useState(''),
    [content, setContent] = useState(''),
    [error, setError] = useState(''),
    [pending, setPending] = useState(false),
    [saved, setSaved] = useState<ImportedDocument | null>(null);
  const requestId = useRef(crypto.randomUUID()),
    abort = useRef(new AbortController()),
    fileInput = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const controller = (abort.current = new AbortController());
    return () => controller.abort();
  }, []);
  async function save() {
    if (pending) return;
    const controller = abort.current;
    if (!title.trim() || !content.trim()) {
      setError(tr('请填写标题和正文'));
      return;
    }
    if (new TextEncoder().encode(content).byteLength > 1048576) {
      setError(tr('正文不能超过 1 MiB'));
      return;
    }
    setPending(true);
    setError('');
    try {
      const value = await echoApi.importDocument(
        title.trim(),
        content,
        requestId.current,
        controller.signal,
      );
      if (!controller.signal.aborted) setSaved(value);
    } catch (e) {
      if (!controller.signal.aborted) {
        setError(e instanceof Error ? e.message : tr('导入失败，正文已保留'));
        onError(e);
      }
    } finally {
      if (!controller.signal.aborted) setPending(false);
    }
  }
  return (
    <EchoDialog title={tr('导入文稿')} close={close}>
      {saved ? (
        <>
          <FileText />
          <h3>{tr('文稿已保存')}</h3>
          <p>
            {saved.title || title} {tr('· 版本')} {saved.revision}
          </p>
          <p>{tr('按服务器收录日期纳入资料，发生日期暂未知。没有音频播放器。')}</p>
          <button className="button" onClick={close}>
            {tr('完成')}
          </button>
        </>
      ) : (
        <>
          <p>{tr('粘贴文本或选择 UTF-8 的 .txt / .md 文件，正文最多 1 MiB。')}</p>
          <button className="text-button" onClick={() => fileInput.current?.click()}>
            <Upload size={18} />
            {tr('读取文本文件')}
          </button>
          <input
            hidden
            ref={fileInput}
            type="file"
            accept=".txt,.md,text/plain,text/markdown"
            onChange={async (e) => {
              const file = e.target.files?.[0];
              e.target.value = '';
              if (!file) return;
              if (!/\.(txt|md)$/i.test(file.name) || file.size > 1048576) {
                setError(tr('请选择不超过 1 MiB 的 .txt 或 .md 文件'));
                return;
              }
              try {
                const bytes = await file.arrayBuffer();
                const text = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
                if (!abort.current.signal.aborted) {
                  setTitle(file.name.replace(/\.(txt|md)$/i, ''));
                  setContent(text);
                  requestId.current = crypto.randomUUID();
                  setError('');
                }
              } catch {
                setError(tr('文件不是有效的 UTF-8 文本'));
              }
            }}
          />
          <label className="echo-field">
            {tr('标题')}
            <input
              value={title}
              maxLength={200}
              onChange={(e) => {
                setTitle(e.target.value);
                requestId.current = crypto.randomUUID();
              }}
            />
          </label>
          <label className="echo-field">
            {tr('正文')}
            <textarea
              value={content}
              onChange={(e) => {
                setContent(e.target.value);
                requestId.current = crypto.randomUUID();
              }}
              rows={10}
            />
          </label>
          <StableSlot height={48} error={error} />
          <button
            className="button"
            disabled={pending || !title.trim() || !content.trim()}
            onClick={() => void save()}
          >
            {pending ? tr('正在保存') : tr('保存文稿')}
          </button>
        </>
      )}
    </EchoDialog>
  );
}
