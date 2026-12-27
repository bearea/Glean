import { t as tr } from './i18n';
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { ArrowDown, ArrowUp, ImagePlus, LoaderCircle, Replace, Trash2 } from 'lucide-react';
import MobileSheet from './MobileSheet';
import { request } from './api';
import { documentPath, uploadImage, type RichDocumentData } from './illustratedDocument';
import './RichImportSheet.css';
import { imageMarker, editableDocument, expandImageMarkers } from './richEditing';
export default function RichEditor({
  id,
  title,
  initial,
  close,
  saved,
}: {
  id: string;
  title: string;
  initial: RichDocumentData;
  close: () => void;
  saved: () => void;
}) {
  const first = useRef(editableDocument(initial));
  const [text, setText] = useState(first.current.text),
    [images, setImages] = useState(first.current.images),
    [titleDraft, setTitle] = useState(title),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(''),
    [tab, setTab] = useState<'title' | 'text'>('text');
  const textarea = useRef<HTMLTextAreaElement>(null),
    file = useRef<HTMLInputElement>(null),
    controller = useRef<AbortController | null>(null),
    alive = useRef(true),
    replaceTarget = useRef<number | null>(null),
    receipt = useRef<{ payload: string; id: string } | null>(null),
    dialog = useRef<HTMLElement>(null),
    busyRef = useRef(false);
  busyRef.current = busy;
  const bodyChanged =
      text !== first.current.text ||
      JSON.stringify(images) !== JSON.stringify(first.current.images),
    changed = bodyChanged || titleDraft !== title;
  useEffect(() => {
    alive.current = true;
    const previous = document.activeElement as HTMLElement | null,
      overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    dialog.current?.querySelector<HTMLElement>('button')?.focus();
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        if (!busyRef.current) close();
      }
      if (event.key === 'Tab') {
        const items = Array.from(
          dialog.current?.querySelectorAll<HTMLElement>(
            'button:not(:disabled),input:not([hidden]):not(:disabled),textarea:not(:disabled)',
          ) || [],
        ).filter((el) => el.getClientRects().length);
        if (event.shiftKey && document.activeElement === items[0]) {
          event.preventDefault();
          items.at(-1)?.focus();
        } else if (!event.shiftKey && document.activeElement === items.at(-1)) {
          event.preventDefault();
          items[0]?.focus();
        }
      }
    };
    document.addEventListener('keydown', key);
    return () => {
      document.removeEventListener('keydown', key);
      alive.current = false;
      controller.current?.abort();
      document.body.style.overflow = overflow;
      previous?.focus({ preventScroll: true });
    };
  }, []);
  async function insert(selected: File) {
    if (busy) return;
    setBusy(true);
    setError('');
    const abort = (controller.current = new AbortController());
    try {
      const asset = await uploadImage(selected, abort.signal);
      if (!alive.current) return;
      const target = replaceTarget.current;
      if (target !== null) {
        setImages((items) =>
          items.map((i) =>
            i.number === target
              ? { ...i, reference: 'asset:' + asset.id, url: asset.preview_url || asset.url }
              : i,
          ),
        );
      } else {
        const number = Math.max(0, ...images.map((i) => i.number)) + 1;
        setImages((items) => [
          ...items,
          {
            number,
            reference: 'asset:' + asset.id,
            caption: '',
            alt: selected.name,
            url: asset.preview_url || asset.url,
          },
        ]);
        const position = textarea.current?.selectionStart ?? text.length;
        setText(
          (current) =>
            current.slice(0, position) +
            '\n\n' +
            imageMarker(number) +
            '\n\n' +
            current.slice(position),
        );
      }
    } catch (e) {
      if (!abort.signal.aborted && alive.current)
        setError(e instanceof Error ? e.message : tr('图片插入失败'));
    } finally {
      replaceTarget.current = null;
      if (alive.current) setBusy(false);
    }
  }
  function move(number: number, direction: number) {
    const marker = imageMarker(number),
      parts = text.split(/(\n\s*\n)/),
      at = parts.findIndex((part) => part.includes(marker));
    if (at < 0) return;
    let target = at + direction * 2;
    while (target >= 0 && target < parts.length && !parts[target].trim()) target += direction * 2;
    if (target < 0 || target >= parts.length) return;
    parts[at] = parts[at].replace(marker, '');
    parts[target] =
      direction < 0 ? marker + '\n\n' + parts[target] : parts[target] + '\n\n' + marker;
    setText(parts.join(''));
  }
  async function save() {
    if (busy || !changed) return;
    setBusy(true);
    setError('');
    const abort = (controller.current = new AbortController());
    try {
      if (bodyChanged) {
        const markdown = expandImageMarkers(text, images);
        const payload = JSON.stringify({ markdown, expected_revision: initial.revision });
        if (receipt.current?.payload !== payload)
          receipt.current = { payload, id: crypto.randomUUID() };
        await request<RichDocumentData>(documentPath(id), {
          method: 'PATCH',
          body: JSON.stringify({ ...JSON.parse(payload), client_request_id: receipt.current.id }),
          signal: abort.signal,
        });
      }
      if (titleDraft !== title)
        await request(`/api/asr/recordings/${encodeURIComponent(id)}`, {
          method: 'PATCH',
          body: JSON.stringify({ title: titleDraft.trim() }),
          signal: abort.signal,
        });
      if (alive.current) saved();
    } catch (e) {
      if (!abort.signal.aborted && alive.current)
        setError(e instanceof Error ? e.message : tr('编辑保存失败'));
    } finally {
      if (alive.current) setBusy(false);
    }
  }
  const visibleImages = images
    .filter((image) => text.includes(imageMarker(image.number)))
    .sort((a, b) => text.indexOf(imageMarker(a.number)) - text.indexOf(imageMarker(b.number)));
  return createPortal(
    <div className="sheet-backdrop rich-import-backdrop">
      <MobileSheet dismiss={close} blocked={busy} dirty={changed}>
        <section
          ref={dialog}
          className="native-sheet rich-import-sheet rich-editor-sheet"
          role="dialog"
          aria-modal="true"
          aria-label={tr('编辑图文文稿')}
        >
          <header>
            <button className="text-button" disabled={busy} onClick={close}>
              {tr('取消')}
            </button>
            <h2>{tr('编辑图文文稿')}</h2>
            <button
              className="text-button"
              disabled={busy || !changed || !titleDraft.trim() || !text.trim()}
              onClick={() => void save()}
            >
              {busy ? <LoaderCircle className="spin" size={17} /> : tr('保存')}
            </button>
          </header>
          <div className="rich-import-content">
            <div className="rich-import-modes" role="tablist" aria-label={tr('编辑图文内容')}>
              <button role="tab" aria-selected={tab === 'title'} onClick={() => setTab('title')}>
                {tr('标题')}
              </button>
              <button role="tab" aria-selected={tab === 'text'} onClick={() => setTab('text')}>
                {tr('图文正文')}
              </button>
            </div>
            {tab === 'title' ? (
              <label className="rich-field-label">
                {tr('文稿标题')}
                <input
                  value={titleDraft}
                  disabled={busy}
                  aria-label={tr('图文文稿标题')}
                  maxLength={256}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </label>
            ) : (
              <>
                <p className="rich-editor-source-warning">
                  {tr(
                    '原始稿与原图会保留。正文中的「图片」标记对应下方配图，可移动标记调整位置；编辑后需更新 AI 报告。',
                  )}
                </p>
                <div className="rich-editor-actions">
                  <button
                    disabled={busy}
                    onClick={() => {
                      replaceTarget.current = null;
                      file.current?.click();
                    }}
                  >
                    <ImagePlus size={15} /> {tr('插入图片')}
                  </button>
                  <span className="rich-import-hint">{tr('插入到当前光标位置')}</span>
                </div>
                <input
                  ref={file}
                  hidden
                  type="file"
                  accept="image/png,image/jpeg,image/webp,image/gif"
                  aria-label={tr('插入或替换文稿图片')}
                  onChange={(e) => {
                    const selected = e.target.files?.[0];
                    e.target.value = '';
                    if (selected) void insert(selected);
                  }}
                />
                <label className="rich-field-label">
                  {tr('正文')}
                  <textarea
                    ref={textarea}
                    value={text}
                    disabled={busy}
                    aria-label={tr('编辑图文文稿内容')}
                    onChange={(e) => setText(e.target.value)}
                  />
                </label>
                <div className="rich-editor-images">
                  {visibleImages.map((image) => (
                    <section className="rich-editor-image" key={image.number}>
                      <div className="rich-editor-image-heading">
                        <strong>
                          {tr('图片')} {image.number}
                        </strong>
                        <div>
                          <button
                            className="icon"
                            disabled={
                              busy || !text.slice(0, text.indexOf(imageMarker(image.number))).trim()
                            }
                            aria-label={tr('上移图片{0}', image.number)}
                            onClick={() => move(image.number, -1)}
                          >
                            <ArrowUp size={16} />
                          </button>
                          <button
                            className="icon"
                            disabled={
                              busy ||
                              !text
                                .slice(
                                  text.indexOf(imageMarker(image.number)) +
                                    imageMarker(image.number).length,
                                )
                                .trim()
                            }
                            aria-label={tr('下移图片{0}', image.number)}
                            onClick={() => move(image.number, 1)}
                          >
                            <ArrowDown size={16} />
                          </button>
                          <button
                            className="icon"
                            disabled={busy}
                            aria-label={tr('替换图片{0}', image.number)}
                            onClick={() => {
                              replaceTarget.current = image.number;
                              file.current?.click();
                            }}
                          >
                            <Replace size={16} />
                          </button>
                          <button
                            className="icon"
                            disabled={busy}
                            aria-label={tr('移除图片{0}', image.number)}
                            onClick={() =>
                              setText((value) => value.replace(imageMarker(image.number), ''))
                            }
                          >
                            <Trash2 size={16} />
                          </button>
                        </div>
                      </div>
                      {image.url && (
                        <img
                          src={image.url}
                          alt={image.alt || tr('图片 {0}', image.number)}
                          loading="lazy"
                        />
                      )}
                      <label className="rich-field-label">
                        {tr('图注')}
                        <input
                          aria-label={tr('图片{0}图注', image.number)}
                          value={image.caption}
                          disabled={busy}
                          maxLength={1000}
                          onChange={(e) =>
                            setImages((items) =>
                              items.map((item) =>
                                item.number === image.number
                                  ? { ...item, caption: e.target.value }
                                  : item,
                              ),
                            )
                          }
                        />
                      </label>
                    </section>
                  ))}
                </div>
              </>
            )}
            {error && (
              <div className="alert" role="alert">
                {error}
              </div>
            )}
          </div>
        </section>
      </MobileSheet>
    </div>,
    document.body,
  );
}
