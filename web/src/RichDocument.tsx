import { t as tr } from './i18n';
import { createElement, useEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import {
  Check,
  ChevronLeft,
  ChevronRight,
  Download,
  Image as ImageIcon,
  LoaderCircle,
  LocateFixed,
  Maximize2,
  MessageCircle,
  Minus,
  Plus,
  RefreshCw,
  ScanEye,
  X,
} from 'lucide-react';
import { request } from './api';
import {
  documentPath,
  type RichDocumentData,
  type RichImage,
  type RichNode,
} from './illustratedDocument';
import {
  articleHeading,
  compactArticleLink,
  headingLevel,
  matchesArticleTitle,
} from './articleDisplay';
import './RichDocument.css';
export function RichImageViewer({
  images,
  initial = 0,
  close,
  onAsk,
  onLocate,
  onCorrect,
  versionLabel,
}: {
  images: RichImage[];
  initial?: number;
  close: () => void;
  onAsk?: (image: RichImage) => void;
  onLocate?: (image: RichImage) => void;
  onCorrect?: (image: RichImage) => void;
  versionLabel?: string;
}) {
  const [index, setIndex] = useState(initial),
    [zoom, setZoom] = useState(1),
    [pan, setPan] = useState({ x: 0, y: 0 }),
    [failed, setFailed] = useState(false),
    [version, setVersion] = useState(0);
  const image = images[index],
    root = useRef<HTMLDivElement>(null),
    pointers = useRef(new Map<number, { x: number; y: number }>()),
    gesture = useRef<{
      distance: number;
      zoom: number;
      point: { x: number; y: number };
      pan: { x: number; y: number };
    } | null>(null);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null,
      overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    root.current
      ?.querySelector<HTMLButtonElement>(tr('[aria-label="关闭图片"]'))
      ?.focus({ preventScroll: true });
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopImmediatePropagation();
        close();
      }
      if (e.key === 'Tab') {
        const controls = Array.from(
          root.current?.querySelectorAll<HTMLElement>(
            'button:not(:disabled),a[href],input,textarea',
          ) || [],
        ).filter((n) => n.getClientRects().length);
        if (e.shiftKey && document.activeElement === controls[0]) {
          e.preventDefault();
          controls.at(-1)?.focus();
        } else if (!e.shiftKey && document.activeElement === controls.at(-1)) {
          e.preventDefault();
          controls[0]?.focus();
        }
      }
    };
    document.addEventListener('keydown', key, true);
    return () => {
      document.removeEventListener('keydown', key, true);
      document.body.style.overflow = overflow;
      previous?.focus({ preventScroll: true });
    };
  }, []);
  useEffect(() => {
    setZoom(1);
    setPan({ x: 0, y: 0 });
    setFailed(false);
  }, [index]);
  function changeZoom(value: number) {
    setZoom(Math.min(5, Math.max(1, value)));
    if (value <= 1) setPan({ x: 0, y: 0 });
  }
  function startGesture() {
    const points = [...pointers.current.values()];
    gesture.current = {
      distance:
        points.length > 1 ? Math.hypot(points[1].x - points[0].x, points[1].y - points[0].y) : 0,
      zoom,
      point: points[0],
      pan,
    };
  }
  return createPortal(
    <div
      className="rich-viewer-backdrop"
      onClick={(event) => {
        if (event.target === event.currentTarget) close();
      }}
    >
      <section
        ref={root}
        className="rich-image-dialog"
        role="dialog"
        aria-modal="true"
        aria-label={tr('查看文稿图片')}
      >
        <header>
          <div>
            <h2>
              {tr('图')} {image.number || index + 1} ·{' '}
              {image.caption || image.alt || tr('文稿图片')}
            </h2>
            <small>
              {versionLabel || tr('文稿原图')} · {index + 1} / {images.length}
            </small>
          </div>
          <button className="icon" aria-label={tr('关闭图片')} onClick={close}>
            <X size={21} />
          </button>
        </header>
        <div
          className="rich-viewer-canvas"
          onPointerDown={(e) => {
            if (!image.asset || (e.target as HTMLElement).closest('button')) return;
            e.currentTarget.setPointerCapture(e.pointerId);
            pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
            startGesture();
          }}
          onPointerMove={(e) => {
            if (!pointers.current.has(e.pointerId) || !gesture.current) return;
            pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
            const points = [...pointers.current.values()],
              g = gesture.current;
            if (points.length > 1 && g.distance)
              changeZoom(
                (g.zoom * Math.hypot(points[1].x - points[0].x, points[1].y - points[0].y)) /
                  g.distance,
              );
            else if (zoom > 1)
              setPan({
                x: g.pan.x + points[0].x - g.point.x,
                y: g.pan.y + points[0].y - g.point.y,
              });
          }}
          onPointerUp={(e) => {
            pointers.current.delete(e.pointerId);
            if (pointers.current.size) startGesture();
            else gesture.current = null;
          }}
          onPointerCancel={() => {
            pointers.current.clear();
            gesture.current = null;
          }}
        >
          {image.asset && !failed ? (
            <img
              key={image.asset.id + ':' + version}
              src={image.asset.url + (version ? '?retry=' + version : '')}
              alt={image.alt || image.caption || tr('图 {0}', index + 1)}
              draggable={false}
              style={{ transform: `translate(${pan.x}px,${pan.y}px) scale(${zoom})` }}
              onError={() => setFailed(true)}
            />
          ) : (
            <div className="rich-image-empty">
              <ImageIcon size={28} />
              <p>{image.asset ? tr('图片暂时加载失败') : tr('原图未取得，原位置已保留')}</p>
              {image.asset && (
                <button
                  className="text-button"
                  onClick={() => {
                    setVersion((v) => v + 1);
                    setFailed(false);
                  }}
                >
                  {tr('重新加载图片')}
                </button>
              )}
            </div>
          )}
        </div>
        <div className="rich-viewer-tools">
          <button
            className="icon"
            disabled={index === 0}
            onClick={() => setIndex(index - 1)}
            aria-label={tr('上一张图片')}
          >
            <ChevronLeft size={20} />
          </button>
          <button
            className="icon"
            disabled={zoom === 1}
            onClick={() => changeZoom(zoom - 0.25)}
            aria-label={tr('缩小图片')}
          >
            <Minus size={18} />
          </button>
          <span>{Math.round(zoom * 100)}%</span>
          <button
            className="icon"
            disabled={zoom === 5 || !image.asset}
            onClick={() => changeZoom(zoom + 0.25)}
            aria-label={tr('放大图片')}
          >
            <Plus size={18} />
          </button>
          <button className="text-button" onClick={() => changeZoom(1)}>
            {tr('适应窗口')}
          </button>
          <button
            className="icon"
            disabled={index === images.length - 1}
            onClick={() => setIndex(index + 1)}
            aria-label={tr('下一张图片')}
          >
            <ChevronRight size={20} />
          </button>
        </div>
        <div className="rich-viewer-info">
          <div className="rich-image-info-heading">
            <h3>{tr('图片中的信息')}</h3>
            <span className={'rich-state ' + (image.state === 'ready' ? 'ready' : 'warning')}>
              {image.state === 'ready'
                ? tr('已理解')
                : image.state === 'failed'
                  ? tr('待重试')
                  : tr('理解中')}
            </span>
            {image.analysis && onCorrect && (
              <button className="text-button" onClick={() => onCorrect(image)}>
                {tr('修订识别')}
              </button>
            )}
          </div>
          {image.analysis ? (
            <>
              <p>{image.analysis.description}</p>
              {image.analysis.ocr_text && (
                <details>
                  <summary>{tr('查看识别文字')}</summary>
                  <pre>{image.analysis.ocr_text}</pre>
                </details>
              )}
              {image.analysis.uncertainties?.length > 0 && (
                <p className="rich-uncertainties">
                  {tr('待核对：')}
                  {image.analysis.uncertainties.join('；')}
                </p>
              )}
            </>
          ) : (
            <p>
              {image.asset
                ? tr('原图已保存，图片理解尚未完成。你可以先查看原图，稍后再重试。')
                : tr('图片来源暂不可读取，可以在编辑文稿时补入原图。')}
            </p>
          )}
        </div>
        <footer>
          {onLocate && (
            <button className="button light" onClick={() => onLocate(image)}>
              <LocateFixed size={16} />
              {tr('回到正文位置')}
            </button>
          )}
          {onAsk && (
            <button className="button" onClick={() => onAsk(image)}>
              <MessageCircle size={16} />
              {tr('问这张图')}
            </button>
          )}
        </footer>
      </section>
    </div>,
    document.body,
  );
}
function nodeText(node: RichNode): string {
  return node.text ?? node.children?.map(nodeText).join('') ?? '';
}

export default function RichDocument({
  id,
  initial,
  articleTitle,
  query = '',
  next = 0,
  shared = false,
  onAsk,
  onError,
}: {
  id?: string;
  shared?: boolean;
  articleTitle?: string;
  initial: RichDocumentData;
  query?: string;
  next?: number;
  onAsk?: (image: RichImage) => void;
  onError?: (error: unknown) => void;
}) {
  const [data, setData] = useState(initial),
    [viewer, setViewer] = useState<number | null>(null),
    [viewerData, setViewerData] = useState<RichDocumentData | null>(null),
    [error, setError] = useState(''),
    [retrying, setRetrying] = useState(false),
    [oldVersion, setOldVersion] = useState(false),
    [correction, setCorrection] = useState<RichImage | null>(null),
    root = useRef<HTMLDivElement>(null),
    epoch = useRef(0);
  useEffect(() => {
    setData(initial);
    setOldVersion(false);
    epoch.current++;
  }, [id, initial.revision, initial.analysis_revision]);
  useEffect(() => {
    if (!id || oldVersion || !data.coverage?.pending) return;
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const value = await request<RichDocumentData>(documentPath(id!), { signal: abort.signal });
        if (!abort.signal.aborted) {
          setData(value);
          window.dispatchEvent(new CustomEvent('glean:document-changed', { detail: id }));
          if (value.coverage.pending) timer = setTimeout(poll, 2000);
        }
      } catch (e) {
        if (!abort.signal.aborted) {
          setError(e instanceof Error ? e.message : tr('图片状态读取失败'));
          onError?.(e);
        }
      }
    }
    timer = setTimeout(poll, 1500);
    return () => {
      abort.abort();
      clearTimeout(timer);
    };
  }, [id, data.revision, data.coverage?.pending, oldVersion]);
  useEffect(() => {
    const open = (event: Event) => {
      const detail = (event as CustomEvent).detail;
      if (detail.recordingId && detail.recordingId !== id) return;
      const show = (document: RichDocumentData) => {
        const index = document.images.findIndex((image) =>
          detail.occurrence_id ? image.id === detail.occurrence_id : image.number === detail.number,
        );
        if (index >= 0) {
          setViewerData(document);
          setViewer(index);
        }
      };
      if (id && detail.revision) {
        const params = new URLSearchParams({ revision: String(detail.revision) });
        request<RichDocumentData>(
          detail.analysisIds ? documentPath(id) + '/snapshot' : documentPath(id) + '?' + params,
          detail.analysisIds
            ? {
                method: 'POST',
                body: JSON.stringify({
                  revision: detail.revision,
                  analysis_ids: detail.analysisIds,
                }),
              }
            : undefined,
        )
          .then(show)
          .catch((e) => onError?.(e));
      } else show(data);
    };
    window.addEventListener('glean:open-image', open);
    return () => window.removeEventListener('glean:open-image', open);
  }, [id, data, initial.revision]);
  useEffect(() => {
    const container = root.current;
    if (!container) return;
    container
      .querySelectorAll('.search-match')
      .forEach((node) => node.classList.remove('search-match'));
    if (!query) return;
    const matches = Array.from(
      container.querySelectorAll<HTMLElement>('p,h1,h2,h3,li,td,th,figcaption'),
    )
      .filter((node) => node.textContent?.toLocaleLowerCase().includes(query.toLocaleLowerCase()))
      .reverse();
    const found: HTMLElement[] = [];
    for (const n of matches)
      if (!n.querySelector('.search-match')) {
        n.classList.add('search-match');
        found.push(n);
      }
    found.reverse();
    found[next % found.length]?.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }, [query, next, data.revision]);
  async function retry() {
    if (!id || retrying) return;
    setRetrying(true);
    setError('');
    try {
      setData(
        await request<RichDocumentData>(
          `/api/asr/recordings/${encodeURIComponent(id)}/images/retry`,
          { method: 'POST', body: JSON.stringify({ expected_revision: data.revision }) },
        ),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : tr('重试失败'));
      onError?.(e);
    } finally {
      setRetrying(false);
    }
  }
  function imageNode(node: RichNode) {
    const index = data.images.findIndex((i) => i.id === node.id),
      image = data.images[index];
    if (!image) return null;
    return (
      <span className="rich-figure" data-rich-image={image.id} key={node.id}>
        <button
          className="rich-figure-image"
          type="button"
          aria-label={tr('放大图{0}：{1}', index + 1, image.caption || image.alt || tr('文稿图片'))}
          style={{
            aspectRatio: image.asset ? `${image.asset.width}/${image.asset.height}` : '16/9',
          }}
          onClick={() => {
            setViewerData(null);
            setViewer(index);
          }}
        >
          {image.asset ? (
            <img
              src={image.asset.preview_url || image.asset.url}
              alt={image.alt || image.caption || tr('图 {0}', index + 1)}
              loading="lazy"
              width={image.asset.width}
              height={image.asset.height}
              onError={(e) => {
                e.currentTarget.hidden = true;
                e.currentTarget.parentElement?.classList.add('rich-load-error');
              }}
            />
          ) : (
            <span className="rich-image-empty">
              <ImageIcon size={25} />
              <span>{tr('图片未取得 · 原位置已保留')}</span>
            </span>
          )}
          <span className="rich-figure-zoom">
            <Maximize2 size={13} />
            {tr('查看原图')}
          </span>
          <span className="rich-load-error-label">{tr('图片暂未加载，点击重试查看')}</span>
        </button>
        <span className="rich-figure-caption">
          <span>
            {tr('图')} {index + 1} · {image.caption || image.alt || tr('文稿配图')}
          </span>
          {onAsk && !oldVersion && (
            <button type="button" className="text-button" onClick={() => onAsk(image)}>
              <MessageCircle size={14} />
              {tr('问这张图')}
            </button>
          )}
        </span>
      </span>
    );
  }
  const historicalViewer =
    !!viewerData &&
    (viewerData.revision !== data.revision ||
      viewerData.images.some(
        (image) =>
          image.analysis_id !== data.images.find((current) => current.id === image.id)?.analysis_id,
      ));
  const allowed = new Set([
    'p',
    'h1',
    'h2',
    'h3',
    'h4',
    'h5',
    'h6',
    'ul',
    'ol',
    'li',
    'blockquote',
    'pre',
    'code',
    'strong',
    'em',
    's',
    'a',
    'br',
    'hr',
    'table',
    'thead',
    'tbody',
    'tr',
    'th',
    'td',
    'figure',
    'figcaption',
    'span',
    'div',
    'sup',
    'sub',
  ]);
  const [firstBlock] = data.blocks;
  const blocks =
    articleTitle !== undefined &&
    firstBlock &&
    headingLevel(firstBlock.tag || '') &&
    matchesArticleTitle(nodeText(firstBlock), articleTitle)
      ? data.blocks.slice(1)
      : data.blocks;
  const levels = blocks.map((node) => headingLevel(node.tag || '')).filter(Boolean);
  const firstLevel = levels.length ? Math.min(...levels) : 2;
  function render(node: RichNode, index: number, siblings: RichNode[]): ReactNode {
    if (node.type === 'text') return node.text;
    if (node.type === 'image') return imageNode(node);
    const sourceTag = allowed.has(node.tag || '') ? node.tag! : 'div';
    const tag = articleTitle === undefined ? sourceTag : articleHeading(sourceTag, firstLevel);
    let children: ReactNode[] | undefined = node.children?.map(render);
    const props: Record<string, unknown> = { key: node.id || index };
    if (tag === 'a' && node.href && /^https?:\/\//i.test(node.href)) {
      Object.assign(props, { href: node.href, target: '_blank', rel: 'noopener noreferrer' });
      const prefix = siblings
        .slice(Math.max(0, index - 3), index)
        .map(nodeText)
        .join('')
        .slice(-120);
      const label = compactArticleLink(node.href, nodeText(node), prefix);
      if (label) children = [label];
    }
    if (tag === 'td' || tag === 'th')
      Object.assign(props, { colSpan: node.colspan, rowSpan: node.rowspan });
    if (tag === 'ol' && node.start) props.start = node.start;
    if (tag === 'table')
      return (
        <div className="markdown-table-scroll" key={node.id || index}>
          {createElement(tag, props, children)}
        </div>
      );
    return createElement(tag, props, ...(tag === 'br' || tag === 'hr' ? [] : [children]));
  }
  async function showVersion(original: boolean) {
    if (!id) return;
    const ticket = ++epoch.current;
    try {
      const value = await request<RichDocumentData>(
        documentPath(id) + (original ? '?revision=1' : ''),
      );
      if (ticket !== epoch.current) return;
      setData(value);
      setOldVersion(original);
    } catch (e) {
      onError?.(e);
    }
  }
  return (
    <div className="rich-document" ref={root}>
      {!shared && (
        <div className="rich-document-tools">
          <span className={'rich-coverage ' + (data.coverage?.complete ? '' : 'warning')}>
            {data.coverage?.pending ? (
              <LoaderCircle className="spin" size={14} />
            ) : data.coverage?.complete ? (
              <Check size={14} />
            ) : (
              <ScanEye size={14} />
            )}
            <span>
              {tr('图片已理解')} {data.coverage?.ready || 0} / {data.images.length}
            </span>
          </span>
          <div>
            {id && initial.revision > 1 && (
              <button className="text-button" onClick={() => void showVersion(!oldVersion)}>
                {oldVersion ? tr('查看当前稿') : tr('查看原始稿')}
              </button>
            )}
            {id && (
              <a
                className="text-button"
                href={documentPath(id) + '/export?revision=' + data.revision}
                download
              >
                <Download size={14} />
                {tr('导出图文')}
              </a>
            )}
          </div>
        </div>
      )}
      {!shared && data.coverage?.failed > 0 && (
        <div className="rich-document-warning">
          <span>
            {data.coverage.failed} {tr('张图片尚未完成理解，摘要和问答可能覆盖不全。')}
          </span>
          {id && (
            <button className="text-button" disabled={retrying} onClick={() => void retry()}>
              <RefreshCw size={14} className={retrying ? 'spin' : ''} />
              {tr('重试')}
            </button>
          )}
        </div>
      )}
      {error && (
        <div className="alert" role="alert">
          {error}
        </div>
      )}
      <div className="assistant-markdown article-body rich-document-body">{blocks.map(render)}</div>
      {viewer !== null && (
        <RichImageViewer
          versionLabel={
            historicalViewer ? tr('报告引用 · 文稿版本 v') + viewerData!.revision : undefined
          }
          images={(viewerData || data).images}
          initial={viewer}
          close={() => {
            setViewer(null);
            setViewerData(null);
          }}
          onCorrect={
            id && !oldVersion && !historicalViewer
              ? (image) => {
                  setViewer(null);
                  setCorrection(image);
                }
              : undefined
          }
          onAsk={
            onAsk && !oldVersion && !historicalViewer
              ? (image) => {
                  setViewer(null);
                  onAsk(image);
                }
              : undefined
          }
          onLocate={(image) => {
            setViewer(null);
            if (historicalViewer && viewerData) {
              setData(viewerData);
              setOldVersion(true);
            }
            window.dispatchEvent(new CustomEvent('glean:close-minutes', { detail: id }));
            requestAnimationFrame(() =>
              root.current
                ?.querySelector(`[data-rich-image="${CSS.escape(image.id)}"]`)
                ?.scrollIntoView({ block: 'center', behavior: 'smooth' }),
            );
          }}
        />
      )}
      {correction && id && (
        <ImageCorrection
          id={id}
          revision={data.revision}
          image={correction}
          close={() => setCorrection(null)}
          saved={(value) => {
            setData(value);
            setCorrection(null);
            window.dispatchEvent(new CustomEvent('glean:document-changed', { detail: id }));
          }}
          onError={onError}
        />
      )}
    </div>
  );
}
function ImageCorrection({
  id,
  revision,
  image,
  close,
  saved,
  onError,
}: {
  id: string;
  revision: number;
  image: RichImage;
  close: () => void;
  saved: (d: RichDocumentData) => void;
  onError?: (e: unknown) => void;
}) {
  const [ocr, setOcr] = useState(image.analysis?.ocr_text || ''),
    [description, setDescription] = useState(image.analysis?.description || ''),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(''),
    dialog = useRef<HTMLElement>(null),
    busyRef = useRef(false);
  busyRef.current = busy;
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null,
      overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    dialog.current?.querySelector<HTMLElement>('button')?.focus();
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopImmediatePropagation();
        if (!busyRef.current) close();
      }
      if (event.key === 'Tab') {
        const items = Array.from(
          dialog.current?.querySelectorAll<HTMLElement>(
            'button:not(:disabled),textarea:not(:disabled)',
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
    document.addEventListener('keydown', key, true);
    return () => {
      document.removeEventListener('keydown', key, true);
      document.body.style.overflow = overflow;
      previous?.focus({ preventScroll: true });
    };
  }, []);
  async function save() {
    setBusy(true);
    setError('');
    try {
      saved(
        await request<RichDocumentData>(
          `/api/asr/recordings/${encodeURIComponent(id)}/images/${encodeURIComponent(image.id)}/correction`,
          {
            method: 'PATCH',
            body: JSON.stringify({
              expected_revision: revision,
              ocr_text: ocr,
              description,
              uncertainties: image.analysis?.uncertainties || [],
            }),
          },
        ),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : tr('保存失败'));
      onError?.(e);
    } finally {
      setBusy(false);
    }
  }
  return createPortal(
    <div className="rich-viewer-backdrop">
      <section
        ref={dialog}
        className="rich-image-dialog rich-correction"
        role="dialog"
        aria-modal="true"
        aria-label={tr('修订图片识别')}
      >
        <header>
          <button className="text-button" disabled={busy} onClick={close}>
            {tr('取消')}
          </button>
          <h2>{tr('修订图片识别')}</h2>
          <button className="text-button" disabled={busy} onClick={() => void save()}>
            {busy ? tr('保存中…') : tr('保存')}
          </button>
        </header>
        <div className="rich-correction-body">
          <p>{tr('原图与旧识别结果会保留；修订后需更新报告。')}</p>
          <label>
            {tr('识别文字')}
            <textarea
              value={ocr}
              onChange={(e) => setOcr(e.target.value)}
              aria-label={tr('图片识别文字')}
            />
          </label>
          <label>
            {tr('图片说明')}
            <textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              aria-label={tr('图片说明')}
            />
          </label>
          {error && (
            <div className="alert" role="alert">
              {error}
            </div>
          )}
        </div>
      </section>
    </div>,
    document.body,
  );
}
