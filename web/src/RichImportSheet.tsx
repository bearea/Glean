import { t as tr } from './i18n';
import { useEffect, useRef, useState, type ClipboardEvent } from 'react';
import { createPortal } from 'react-dom';
import {
  ArrowLeft,
  ArrowRight,
  Check,
  ClipboardPaste,
  FileUp,
  Link as LinkIcon,
  LoaderCircle,
  Upload,
  X,
} from 'lucide-react';
import MobileSheet from './MobileSheet';
import { request, type Recording } from './api';
import RichDocument from './RichDocument';
import { uploadImage, type RichPreview } from './illustratedDocument';
import './RichImportSheet.css';
type Mode = 'paste' | 'file' | 'article';
export default function RichImportSheet({
  close,
  back,
  imported,
  folderId,
  onError,
  initialFile,
}: {
  close: () => void;
  back?: () => void;
  imported: (r: Recording) => void;
  folderId?: string;
  onError: (e: unknown) => void;
  initialFile?: File;
}) {
  const [mode, setMode] = useState<Mode>(initialFile ? 'file' : 'paste'),
    [text, setText] = useState(''),
    [html, setHtml] = useState<string | null>(null),
    [url, setUrl] = useState(''),
    [title, setTitle] = useState(''),
    [file, setFile] = useState<File | undefined>(initialFile),
    [preview, setPreview] = useState<RichPreview | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState('');
  const picker = useRef<HTMLInputElement>(null),
    controller = useRef<AbortController | null>(null),
    alive = useRef(true),
    submission = useRef<{ body: string; id: string } | null>(null),
    previewRequest = useRef<{ body: string; id: string } | null>(null),
    form = useRef<HTMLElement>(null),
    lock = useRef(false);
  useEffect(() => {
    alive.current = true;
    const previous = document.activeElement as HTMLElement | null,
      overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        if (!lock.current) close();
      }
      if (e.key === 'Tab') {
        const items = Array.from(
          form.current?.querySelectorAll<HTMLElement>(
            'button:not(:disabled),input:not([hidden]):not(:disabled),textarea:not(:disabled),a[href]',
          ) || [],
        ).filter((el) => el.getClientRects().length);
        if (e.shiftKey && document.activeElement === items[0]) {
          e.preventDefault();
          items.at(-1)?.focus();
        } else if (!e.shiftKey && document.activeElement === items.at(-1)) {
          e.preventDefault();
          items[0]?.focus();
        }
      }
    };
    document.addEventListener('keydown', key);
    return () => {
      alive.current = false;
      controller.current?.abort();
      document.body.style.overflow = overflow;
      document.removeEventListener('keydown', key);
      previous?.focus({ preventScroll: true });
    };
  }, []);
  async function paste(event: ClipboardEvent<HTMLTextAreaElement>) {
    const sourceHtml = event.clipboardData.getData('text/html'),
      plain = event.clipboardData.getData('text/plain'),
      images = Array.from(event.clipboardData.files).filter((f) => f.type.startsWith('image/'));
    if (!sourceHtml && !images.length) {
      setHtml(null);
      return;
    }
    event.preventDefault();
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError('');
    const abort = (controller.current = new AbortController());
    try {
      const doc = new DOMParser().parseFromString(sourceHtml || '<div></div>', 'text/html');
      if (!sourceHtml && plain) doc.body.textContent = plain;
      const tags = Array.from(doc.querySelectorAll('img'));
      for (let n = 0; n < images.length; n++) {
        const asset = await uploadImage(images[n], abort.signal),
          tag = tags[n] || doc.createElement('img');
        tag.setAttribute('src', 'asset:' + asset.id);
        if (!tags[n]) doc.body.append(tag);
      }
      doc.querySelectorAll('script,style,iframe,object').forEach((n) => n.remove());
      if (alive.current) {
        setHtml(doc.body.innerHTML);
        setText(plain || doc.body.textContent || tr('已粘贴图片'));
      }
    } catch (e) {
      if (!abort.signal.aborted && alive.current) {
        setError(e instanceof Error ? e.message : tr('图片粘贴失败'));
        onError(e);
      }
    } finally {
      lock.current = false;
      if (alive.current) setBusy(false);
    }
  }
  async function loadPreview() {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError('');
    const abort = (controller.current = new AbortController());
    try {
      let result: RichPreview;
      if (mode === 'file') {
        if (!file) throw Error(tr('请选择文稿文件'));
        const signature = file.name + ':' + file.size + ':' + file.lastModified;
        if (previewRequest.current?.body !== signature)
          previewRequest.current = { body: signature, id: crypto.randomUUID() };
        result = await request<RichPreview>(
          '/api/asr/rich-imports/preview?' +
            new URLSearchParams({
              filename: file.name,
              client_preview_id: previewRequest.current.id,
            }),
          { method: 'POST', body: file, signal: abort.signal },
        );
      } else {
        if (mode === 'article') {
          const parsed = new URL(url);
          if (!/^https?:$/.test(parsed.protocol)) throw Error(tr('请填写 HTTP(S) 文章地址'));
        }
        const body = JSON.stringify(
          mode === 'article' ? { url: url.trim() } : { text, ...(html !== null ? { html } : {}) },
        );
        if (previewRequest.current?.body !== body)
          previewRequest.current = { body, id: crypto.randomUUID() };
        result = await request<RichPreview>('/api/asr/rich-imports/preview-content', {
          method: 'POST',
          body: JSON.stringify({
            ...JSON.parse(body),
            client_preview_id: previewRequest.current.id,
          }),
          signal: abort.signal,
        });
      }
      if (alive.current && !abort.signal.aborted) {
        setPreview(result);
        if (!title.trim() && mode === 'file') setTitle(result.filename.replace(/\.[^.]+$/, ''));
      }
    } catch (e) {
      if (!abort.signal.aborted && alive.current) {
        setError(e instanceof Error ? e.message : tr('文稿预览失败'));
        onError(e);
      }
    } finally {
      lock.current = false;
      if (alive.current) setBusy(false);
    }
  }
  async function confirm() {
    if (!preview || lock.current) return;
    lock.current = true;
    setBusy(true);
    setError('');
    const body = JSON.stringify({
      preview_id: preview.preview_id,
      title: title.trim(),
      ...(folderId ? { folder_id: folderId } : {}),
    });
    if (submission.current?.body !== body) submission.current = { body, id: crypto.randomUUID() };
    const abort = (controller.current = new AbortController());
    try {
      const record = await request<Recording>('/api/asr/rich-imports', {
        method: 'POST',
        body: JSON.stringify({ ...JSON.parse(body), client_import_id: submission.current.id }),
        signal: abort.signal,
      });
      if (alive.current && !abort.signal.aborted) imported(record);
    } catch (e) {
      if (!abort.signal.aborted && alive.current) {
        setError(e instanceof Error ? e.message : tr('保存未完成，请重试'));
        onError(e);
      }
    } finally {
      lock.current = false;
      if (alive.current) setBusy(false);
    }
  }
  return createPortal(
    <div className="sheet-backdrop rich-import-backdrop">
      <MobileSheet dismiss={close} blocked={busy}>
        <section
          ref={form}
          className="native-sheet rich-import-sheet"
          role="dialog"
          aria-modal="true"
          aria-label={tr('导入图文文稿')}
        >
          <header>
            <button
              className="icon"
              disabled={busy}
              aria-label={preview ? tr('返回编辑') : tr('返回导入方式')}
              onClick={() => (preview ? setPreview(null) : back ? back() : close())}
            >
              <ArrowLeft size={21} />
            </button>
            <div>
              <h2>{preview ? tr('确认图文与图片位置') : tr('导入图文文稿')}</h2>
              <small>{tr('把文字、图片和上下文一起留下')}</small>
            </div>
            <button
              className="icon"
              disabled={busy}
              aria-label={tr('关闭图文导入')}
              onClick={close}
            >
              <X size={21} />
            </button>
          </header>
          <div className="rich-import-content">
            {!preview && (
              <>
                <div className="rich-import-modes" role="tablist" aria-label={tr('图文导入方式')}>
                  {(
                    [
                      { id: 'paste', label: tr('粘贴图文'), Icon: ClipboardPaste },
                      { id: 'file', label: tr('导入文件'), Icon: FileUp },
                      { id: 'article', label: tr('文章链接'), Icon: LinkIcon },
                    ] as const
                  ).map(({ id, label, Icon }) => (
                    <button
                      key={id}
                      role="tab"
                      aria-selected={mode === id}
                      disabled={busy}
                      onClick={() => {
                        setMode(id);
                        setError('');
                      }}
                    >
                      <Icon size={17} />
                      {label}
                    </button>
                  ))}
                </div>
                <label className="rich-field-label">
                  {tr('标题（选填）')}
                  <input
                    aria-label={tr('图文文稿标题')}
                    value={title}
                    disabled={busy}
                    maxLength={256}
                    placeholder={tr('自动整理文稿标题')}
                    onChange={(e) => setTitle(e.target.value)}
                  />
                </label>
                {mode === 'paste' ? (
                  <>
                    <label className="rich-field-label">
                      {tr('图文内容')}
                      <textarea
                        aria-label={tr('粘贴图文内容')}
                        value={text}
                        disabled={busy}
                        onPaste={(event) => void paste(event)}
                        onChange={(e) => {
                          setText(e.target.value);
                          setHtml(null);
                        }}
                        placeholder={tr('从文章中复制图文，在这里粘贴；也支持 Markdown 图片语法')}
                      />
                    </label>
                    <p className="rich-import-hint">
                      {html !== null
                        ? tr(
                            '已保留粘贴内容中的图片位置。手动修改此文本框会切换为纯文本或 Markdown 编辑。',
                          )
                        : tr('文字与图片将按阅读顺序保存；下一步可核对预览。')}
                    </p>
                  </>
                ) : mode === 'file' ? (
                  <>
                    <button
                      className="rich-file-picker"
                      disabled={busy}
                      onClick={() => picker.current?.click()}
                    >
                      <Upload size={25} />
                      <strong>{file ? file.name : tr('选择图文文稿文件')}</strong>
                      <span>{tr('TXT、Markdown、HTML、Word、图文 ZIP')}</span>
                    </button>
                    <input
                      ref={picker}
                      hidden
                      type="file"
                      aria-label={tr('选择图文文稿文件')}
                      accept=".txt,.md,.markdown,.html,.htm,.docx,.zip"
                      onChange={(e) => {
                        const selected = e.target.files?.[0];
                        e.target.value = '';
                        if (selected) {
                          setFile(selected);
                          setError('');
                        }
                      }}
                    />
                    <p className="rich-import-hint">
                      {tr(
                        'Markdown 的本地图片请与正文一起打包为 ZIP。单篇最多 100 张图片，单图 10MB，文稿 100MB。',
                      )}
                    </p>
                  </>
                ) : (
                  <>
                    <label className="rich-field-label">
                      {tr('文章链接')}
                      <input
                        type="url"
                        aria-label={tr('文章链接')}
                        value={url}
                        disabled={busy}
                        inputMode="url"
                        autoCapitalize="none"
                        autoCorrect="off"
                        onChange={(e) => setUrl(e.target.value)}
                        placeholder="https://…"
                      />
                    </label>
                    <p className="rich-import-hint">
                      {tr('导入可公开读取的文章和图片；登录或受限页面可改用图文粘贴、HTML 文件。')}
                    </p>
                  </>
                )}
              </>
            )}
            {preview && (
              <>
                <div className="rich-preview-heading">
                  <span>
                    <Check size={15} />
                    {tr('正文与')} {preview.document.images.length} {tr('张图片位置已保留')}
                  </span>
                  <span className="rich-state ready">{tr('待确认')}</span>
                </div>
                <div className="rich-preview-paper">
                  <RichDocument key={preview.preview_id} initial={preview.document} />
                </div>
                {preview.document.warnings?.length > 0 && (
                  <div className="rich-document-warning">
                    {preview.document.warnings.map((item) => item.message).join('；')}
                  </div>
                )}
                <p className="rich-import-hint">
                  {tr(
                    '原文与原图先保存；图片理解完成后生成摘要与 AI 纪要。失败图片会单独提示，不计为完整覆盖。',
                  )}
                </p>
              </>
            )}
            {error && (
              <div className="alert" role="alert">
                {error}
              </div>
            )}
          </div>
          <footer>
            <span role="status" aria-live="polite">
              {busy
                ? tr('正在处理，请稍候…')
                : preview
                  ? tr('确认图片位置后保存')
                  : tr('原文与图片私有保存')}
            </span>
            <button
              className="button"
              disabled={
                busy ||
                (!preview &&
                  (mode === 'file'
                    ? !file
                    : mode === 'article'
                      ? !url.trim()
                      : !text.trim() && !html))
              }
              onClick={() => void (preview ? confirm() : loadPreview())}
            >
              {busy ? (
                <LoaderCircle className="spin" size={17} />
              ) : preview ? (
                <Check size={17} />
              ) : (
                <ArrowRight size={17} />
              )}{' '}
              {preview ? tr('保存并生成纪要') : tr('查看导入预览')}
            </button>
          </footer>
        </section>
      </MobileSheet>
    </div>,
    document.body,
  );
}
