import { libraryZone } from '../libraryTime';
import { t as tr, locale as uiLocale } from '../i18n';
import { useEffect, useRef, useState } from 'react';
import { request } from '../api';
import { ChevronLeft } from 'lucide-react';
import EchoDialog from './EchoDialog';
import StableSlot from '../StableSlot';
import { echoApi } from './echoApi';
import type { ImportedDocument } from './echoTypes';
export default function Documents({
  close,
  onError,
}: {
  close: () => void;
  onError: (e: unknown) => void;
}) {
  const [items, setItems] = useState<ImportedDocument[]>([]),
    [cursor, setCursor] = useState<string | null>(null),
    [selected, setSelected] = useState<ImportedDocument | null>(null),
    [loading, setLoading] = useState(true),
    [error, setError] = useState(''),
    [edit, setEdit] = useState(false),
    [title, setTitle] = useState(''),
    [content, setContent] = useState(''),
    [pending, setPending] = useState(false),
    [deleted, setDeleted] = useState<ImportedDocument | null>(null);
  const abort = useRef(new AbortController()),
    sequence = useRef(0),
    requestId = useRef(crypto.randomUUID());
  useEffect(() => {
    const controller = (abort.current = new AbortController());
    void list();
    return () => {
      sequence.current++;
      controller.abort();
    };
  }, []);
  function fail(e: unknown) {
    if (e instanceof DOMException && e.name === 'AbortError') return;
    if (!abort.current.signal.aborted) {
      setError(e instanceof Error ? e.message : tr('请求未完成'));
      onError(e);
    }
  }
  async function list(more = false) {
    const controller = abort.current;
    const seq = ++sequence.current;
    setLoading(true);
    setError('');
    try {
      const value = await echoApi.documents(
        more ? cursor || undefined : undefined,
        controller.signal,
      );
      if (!controller.signal.aborted && seq === sequence.current) {
        setItems((previous) => (more ? [...previous, ...value.items] : value.items));
        setCursor(value.next_cursor);
      }
    } catch (e) {
      fail(e);
    } finally {
      if (!controller.signal.aborted && seq === sequence.current) setLoading(false);
    }
  }
  async function open(id: string) {
    const controller = abort.current;
    const seq = ++sequence.current;
    setSelected(null);
    setLoading(true);
    setError('');
    try {
      const value = await echoApi.document(id, controller.signal);
      if (!controller.signal.aborted && seq === sequence.current) {
        setSelected(value);
        setTitle(value.title);
        setContent(value.content);
      }
    } catch (e) {
      fail(e);
    } finally {
      if (!controller.signal.aborted && seq === sequence.current) setLoading(false);
    }
  }
  async function save() {
    if (!selected || pending || !content.trim() || !title.trim()) return;
    const controller = abort.current;
    if (new TextEncoder().encode(content).byteLength > 1048576) {
      setError(tr('正文不能超过 1 MiB'));
      return;
    }
    setPending(true);
    setError('');
    try {
      const value = await request<ImportedDocument>(
        '/api/documents/' + encodeURIComponent(selected.id),
        {
          method: 'PATCH',
          signal: controller.signal,
          body: JSON.stringify({
            expected_revision: selected.revision,
            title,
            content,
            request_id: requestId.current,
          }),
        },
      );
      if (!controller.signal.aborted) {
        setSelected(value);
        setEdit(false);
        requestId.current = crypto.randomUUID();
      }
    } catch (e) {
      fail(e);
    } finally {
      if (!controller.signal.aborted) setPending(false);
    }
  }
  async function trash(restore = false) {
    const doc = restore ? deleted : selected;
    if (!doc || pending) return;
    const controller = abort.current;
    setPending(true);
    try {
      await request(
        '/api/documents/' + encodeURIComponent(doc.id) + (restore ? '/restore' : '/trash'),
        {
          method: 'POST',
          signal: controller.signal,
          body: JSON.stringify({ request_id: requestId.current }),
        },
      );
      if (!controller.signal.aborted) {
        requestId.current = crypto.randomUUID();
        if (restore) setDeleted(null);
        else {
          setDeleted(doc);
          setSelected(null);
        }
        void list();
      }
    } catch (e) {
      fail(e);
    } finally {
      if (!controller.signal.aborted) setPending(false);
    }
  }
  return (
    <EchoDialog title={selected ? tr('文稿详情') : tr('我的文稿')} close={close}>
      <StableSlot height={52} loading={loading} error={error} retry={() => void list()} />
      {deleted && (
        <div className="echo-actions">
          <span>{tr('文稿已移到已删除')}</span>
          <button className="text-button" disabled={pending} onClick={() => void trash(true)}>
            {tr('恢复')}
          </button>
        </div>
      )}
      {selected ? (
        <>
          <button
            className="icon"
            aria-label={tr('返回文稿列表')}
            disabled={pending}
            onClick={() => {
              sequence.current++;
              setSelected(null);
              setEdit(false);
            }}
          >
            <ChevronLeft size={21} />
          </button>
          <p className="echo-fine">
            {tr('版本')} {selected.revision} {tr('· 收录')}{' '}
            {selected.ingested_at
              ? new Date(selected.ingested_at * 1000).toLocaleDateString(uiLocale, {
                  timeZone: libraryZone,
                })
              : tr('未知')}{' '}
            {tr('· 事件日期')}
            {selected.event_at
              ? new Date(selected.event_at * 1000).toLocaleDateString(uiLocale, {
                  timeZone: libraryZone,
                })
              : tr('未知')}
          </p>
          {edit ? (
            <>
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
                  rows={12}
                  value={content}
                  onChange={(e) => {
                    setContent(e.target.value);
                    requestId.current = crypto.randomUUID();
                  }}
                />
              </label>
              <div className="echo-actions">
                <button
                  className="button"
                  disabled={pending || !title.trim() || !content.trim()}
                  onClick={() => void save()}
                >
                  {tr('保存新版本')}
                </button>
                <button className="text-button" disabled={pending} onClick={() => setEdit(false)}>
                  {tr('取消编辑')}
                </button>
              </div>
            </>
          ) : (
            <article className="echo-document">
              <h3>{selected.title}</h3>
              <p>{selected.content}</p>
              <div className="echo-actions">
                <button className="text-button" onClick={() => setEdit(true)}>
                  {tr('编辑文稿')}
                </button>
                <details>
                  <summary className="text-button">{tr('删除文稿')}</summary>
                  <p>{tr('移到已删除后，回响中的相关派生内容也会撤回，可在本次操作后恢复。')}</p>
                  <button className="button danger" disabled={pending} onClick={() => void trash()}>
                    {tr('确认移到已删除')}
                  </button>
                </details>
              </div>
            </article>
          )}
        </>
      ) : (
        <>
          {!items.length && !loading && <p>{tr('还没有导入文稿。')}</p>}
          {items.map((item) => (
            <button className="echo-day-card" key={item.id} onClick={() => void open(item.id)}>
              <strong>{item.title}</strong>
              <span>
                {tr('文稿 · 版本')} {item.revision}
              </span>
            </button>
          ))}
          {cursor && (
            <button className="text-button" disabled={loading} onClick={() => void list(true)}>
              {tr('加载更多')}
            </button>
          )}
        </>
      )}
    </EchoDialog>
  );
}
