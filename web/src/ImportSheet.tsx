import { t as tr } from './i18n';
import { installation } from './installation';
import CaptionImport from './CaptionImport';
import { Captions } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { ArrowLeft, FileText, Link, LoaderCircle, Type, Upload, X } from 'lucide-react';
import { ApiError, request } from './api';
import type { Recording } from './api';
import MobileSheet from './MobileSheet';
import LinkImportForm from './LinkImportForm';
import RichImportSheet from './RichImportSheet';
import './ImportSheet.css';
type Preview = {
  preview_id: string;
  filename: string;
  text: string;
  text_length: number;
  expires_at: number;
};
type Limits = {
  enabled: boolean;
  formats: string[];
  max_file_bytes: number;
  max_text_bytes: number;
};
export default function ImportSheet({
  folderId,
  close,
  audio,
  imported,
  onError,
}: {
  folderId?: string;
  close: () => void;
  audio: () => void;
  imported: (record: Recording) => void;
  onError: (e: unknown) => void;
}) {
  const [mode, setMode] = useState<'choose' | 'paste' | 'file' | 'link' | 'rich' | 'captions'>(
      'choose',
    ),
    [title, setTitle] = useState(''),
    [text, setText] = useState(''),
    [preview, setPreview] = useState<Preview | null>(null),
    [limits, setLimits] = useState<Limits | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState('');
  const [richFile, setRichFile] = useState<File | undefined>();
  const [linkEnabled, setLinkEnabled] = useState(false),
    [richEnabled, setRichEnabled] = useState(false);
  const picker = useRef<HTMLInputElement>(null),
    controller = useRef<AbortController | null>(null),
    alive = useRef(true),
    submitLock = useRef(false),
    submission = useRef<{ payload: string; id: string } | null>(null),
    previewId = useRef(crypto.randomUUID());
  useEffect(() => {
    alive.current = true;
    const abort = new AbortController();
    request<{
      text_import?: Limits;
      link_import?: { enabled: boolean };
      rich_documents?: { enabled: boolean };
    }>('/api/asr/capabilities', { signal: abort.signal })
      .then((value) => {
        if (alive.current) {
          setLimits(
            value.text_import || {
              enabled: false,
              formats: [],
              max_file_bytes: 0,
              max_text_bytes: 0,
            },
          );
          setLinkEnabled(value.link_import?.enabled === true);
          setRichEnabled(value.rich_documents?.enabled === true);
        }
      })
      .catch((e) => {
        if (!abort.signal.aborted) {
          setError(tr('导入能力读取失败，请关闭后重试'));
          if (e instanceof ApiError && e.status === 401) onError(e);
        }
      });
    return () => {
      alive.current = false;
      abort.abort();
      controller.current?.abort();
    };
  }, []);
  const closeRef = useRef(close),
    busyRef = useRef(busy);
  closeRef.current = close;
  busyRef.current = busy;
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null,
      overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const controls = () =>
      Array.from(
        document.querySelectorAll<HTMLElement>(
          '.manuscript-import-sheet button:not(:disabled),.manuscript-import-sheet input:not([hidden]):not(:disabled),.manuscript-import-sheet textarea:not(:disabled)',
        ),
      ).filter((el) => el.getClientRects().length);
    controls()[0]?.focus({ preventScroll: true });
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        if (!busyRef.current) closeRef.current();
      }
      if (event.key === 'Tab') {
        const items = controls(),
          first = items[0],
          last = items.at(-1);
        if (!items.length) {
          event.preventDefault();
          return;
        }
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last?.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus();
        }
      }
    };
    document.addEventListener('keydown', key);
    return () => {
      document.body.style.overflow = overflow;
      document.removeEventListener('keydown', key);
      previous?.focus({ preventScroll: true });
    };
  }, []);
  const count = preview?.text_length ?? Array.from(text).length,
    bytes = new TextEncoder().encode(text).length;
  const unavailable = !limits?.enabled,
    valid =
      mode === 'paste' ? !!text.trim() && !!limits && bytes <= limits.max_text_bytes : !!preview;
  async function file(file: File) {
    if (
      richEnabled &&
      installation.vision &&
      /\.(md|markdown)$/i.test(file.name) &&
      /!\[|<img\b/i.test(await file.text())
    ) {
      setRichFile(file);
      setMode('rich');
      return;
    }
    if (!limits || busy) return;
    if (file.size > limits.max_file_bytes) {
      setError(tr('请选择 5MB 以内的文本文件'));
      return;
    }
    setBusy(true);
    setError('');
    setPreview(null);
    previewId.current = crypto.randomUUID();
    const abort = (controller.current = new AbortController());
    try {
      const value = await request<Preview>(
        '/api/asr/text-imports/preview?' +
          new URLSearchParams({
            filename: file.name,
            client_preview_id: previewId.current,
          }),
        { method: 'POST', body: file, signal: abort.signal },
      );
      if (alive.current && !abort.signal.aborted) {
        setPreview(value);
        setMode('file');
      }
    } catch (e) {
      if (alive.current && !abort.signal.aborted) {
        setError(e instanceof Error ? e.message : tr('文件解析失败'));
        if (e instanceof ApiError && e.status === 401) onError(e);
      }
    } finally {
      if (alive.current && !abort.signal.aborted) setBusy(false);
    }
  }
  async function submit() {
    if (!valid || submitLock.current) return;
    submitLock.current = true;
    setBusy(true);
    setError('');
    const payload = JSON.stringify({
      title: title.trim(),
      ...(folderId ? { folder_id: folderId } : {}),
      ...(mode === 'paste' ? { text } : { preview_id: preview!.preview_id }),
    });
    if (submission.current?.payload !== payload)
      submission.current = { payload, id: crypto.randomUUID() };
    const abort = (controller.current = new AbortController());
    try {
      const record = await request<Recording>('/api/asr/text-imports', {
        method: 'POST',
        body: JSON.stringify({
          ...JSON.parse(payload),
          client_import_id: submission.current.id,
        }),
        signal: abort.signal,
      });
      if (alive.current && !abort.signal.aborted) imported(record);
    } catch (e) {
      if (alive.current && !abort.signal.aborted) {
        setError(e instanceof Error ? e.message : tr('导入未完成，内容已保留，请重试'));
        if (e instanceof ApiError && e.status === 401) onError(e);
      }
    } finally {
      submitLock.current = false;
      if (alive.current && !abort.signal.aborted) setBusy(false);
    }
  }
  if (mode === 'rich')
    return (
      <RichImportSheet
        initialFile={richFile}
        folderId={folderId}
        close={close}
        back={() => setMode('choose')}
        imported={imported}
        onError={onError}
      />
    );
  return createPortal(
    <div className="sheet-backdrop">
      <MobileSheet dismiss={close} blocked={busy}>
        <section
          className="native-sheet manuscript-import-sheet"
          role="dialog"
          aria-modal="true"
          aria-label={tr('文稿导入')}
        >
          <header>
            {mode === 'choose' ? (
              <span className="import-header-slot" />
            ) : (
              <button
                className="icon"
                aria-label={tr('返回导入方式')}
                disabled={busy}
                onClick={() => {
                  setMode('choose');
                  setError('');
                }}
              >
                <ArrowLeft size={21} />
              </button>
            )}
            <h3>{mode === 'captions' ? tr('音频与可选字幕') : tr('导入资料')}</h3>
            <button
              className="icon"
              disabled={busy}
              aria-label={tr('关闭文稿导入')}
              onClick={close}
            >
              <X size={21} />
            </button>
          </header>
          {mode === 'choose' ? (
            <div className="manuscript-import-choices">
              <button onClick={() => setMode('captions')}>
                <Captions size={22} />
                <span>
                  <strong>{tr('音频与可选字幕')}</strong>
                  <small>{tr('可带 SRT 或 VTT 字幕，无需转写服务')}</small>
                </span>
              </button>
              {installation.file_asr && (
                <button onClick={audio}>
                  <Upload size={22} />
                  <span>
                    <strong>{tr('导入音频')}</strong>
                    <small>{tr('转写后生成文本稿与纪要')}</small>
                  </span>
                </button>
              )}
              {installation.file_asr && (
                <button
                  disabled={!linkEnabled}
                  onClick={() => {
                    setMode('link');
                    setError('');
                  }}
                >
                  <Link size={22} />
                  <span>
                    <strong>{tr('导入链接')}</strong>
                    <small>{tr('下载音频并整理内容')}</small>
                  </span>
                </button>
              )}
              {richEnabled && installation.vision && (
                <button
                  onClick={() => {
                    setRichFile(undefined);
                    setMode('rich');
                    setError('');
                  }}
                >
                  <FileText size={22} />
                  <span>
                    <strong>{tr('导入图文文稿')}</strong>
                    <small>{tr('图片原位保留，参与摘要与问答')}</small>
                  </span>
                </button>
              )}
              <button
                disabled={unavailable}
                onClick={() => {
                  if (richEnabled && installation.vision) {
                    setRichFile(undefined);
                    setMode('rich');
                  } else setMode('paste');
                  setError('');
                }}
              >
                <Type size={22} />
                <span>
                  <strong>{tr('粘贴文本')}</strong>
                  <small>{tr('直接整理已有文字')}</small>
                </span>
              </button>
              <button
                disabled={unavailable}
                onClick={() => {
                  setMode('file');
                  setError('');
                }}
              >
                <FileText size={22} />
                <span>
                  <strong>{tr('导入文本文件')}</strong>
                  <small>{tr('支持 UTF-8 TXT、Markdown')}</small>
                </span>
              </button>
              <p className="import-capability-note">
                {unavailable
                  ? limits
                    ? tr('当前服务暂不支持文本导入')
                    : tr('正在确认服务端文稿导入能力…')
                  : installation.ai
                    ? tr('原文保留，自动生成摘要与 AI 纪要')
                    : tr('保留原文，使用本地摘录与关键词检索')}
              </p>
            </div>
          ) : mode === 'captions' ? (
            <CaptionImport
              folderId={folderId}
              imported={imported}
              busyChanged={setBusy}
              onError={onError}
            />
          ) : mode === 'link' ? (
            <LinkImportForm
              folderId={folderId}
              imported={imported}
              onError={onError}
              busyChanged={setBusy}
            />
          ) : (
            <div className="manuscript-import-form">
              <label>
                {tr('标题（选填）')}
                <input
                  aria-label={tr('文稿标题')}
                  value={title}
                  disabled={busy}
                  maxLength={256}
                  placeholder={preview?.filename || tr('自动整理文稿标题')}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </label>
              {mode === 'file' && (
                <>
                  <button
                    className="button light import-file-picker"
                    disabled={busy || unavailable}
                    onClick={() => picker.current?.click()}
                  >
                    <Upload size={16} />
                    {busy && !preview
                      ? tr('正在读取文件…')
                      : preview
                        ? tr('重新选择文件')
                        : tr('选择文本文件')}
                  </button>
                  <input
                    hidden
                    ref={picker}
                    type="file"
                    accept=".txt,.md,.markdown,text/plain,text/markdown"
                    onChange={(e) => {
                      const value = e.target.files?.[0];
                      e.target.value = '';
                      if (value) void file(value);
                    }}
                  />
                  <small className="import-file-name" title={preview?.filename || ''}>
                    {preview?.filename || '\u00a0'}
                  </small>
                </>
              )}
              <label>
                {mode === 'paste' ? tr('正文') : tr('正文预览')}
                <textarea
                  aria-label={mode === 'paste' ? tr('文稿正文') : tr('文稿正文预览')}
                  value={mode === 'paste' ? text : preview?.text || ''}
                  readOnly={mode === 'file'}
                  disabled={busy}
                  placeholder={
                    mode === 'paste'
                      ? tr('粘贴会议记录、访谈文字或其他文稿')
                      : tr('选择文件后在此预览')
                  }
                  onChange={(e) => setText(e.target.value)}
                />
              </label>
              <div className="import-count">
                {count.toLocaleString()} {tr('字')}
                {mode === 'paste' && limits && bytes > limits.max_text_bytes && (
                  <span> {tr('· 正文超出处理上限，请拆分')}</span>
                )}
              </div>
              <p className="import-capability-note">
                {tr('不识别说话人；文稿时间默认显示导入时间。')}
              </p>
              <div className="import-error" role="status">
                {error || '\u00a0'}
              </div>
              <button
                className="button import-submit"
                disabled={!valid || busy || unavailable}
                onClick={() => void submit()}
              >
                {busy ? (
                  <>
                    <LoaderCircle className="spin" size={17} />
                    {tr('正在处理…')}
                  </>
                ) : (
                  tr('导入并生成纪要')
                )}
              </button>
            </div>
          )}
          {mode === 'choose' && (
            <div className="import-error" role="status">
              {error || '\u00a0'}
            </div>
          )}
        </section>
      </MobileSheet>
    </div>,
    document.body,
  );
}
