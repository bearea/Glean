import { t as tr } from './i18n';
import MobileSheet from './MobileSheet';
import { createPortal } from 'react-dom';
import './ScopeSelector.css';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import {
  Folder,
  Inbox,
  Search,
  X,
  LoaderCircle,
  Calendar,
  ChevronRight,
  ChevronLeft,
  Check,
  FileAudio,
} from 'lucide-react';
import { api, request, countLabel } from './api';
import type { Recording } from './api';
import type { FolderData } from './Folders';
import { errorMessage } from './session';
import { scopeKey } from './scopeTypes';
import type { LegacyKnowledgeScope as KnowledgeScope } from './scopeTypes';
export type ScopeMode = 'range' | 'records';
export function scopeValueForMode(draft: KnowledgeScope, mode: ScopeMode): KnowledgeScope {
  return mode === 'records' ? { ...draft } : { ...draft, recording_ids: undefined };
}
export default function ScopeSelector({
  initial,
  initialFolders,
  close,
  choose,
}: {
  initial: KnowledgeScope;
  initialFolders?: FolderData | null;
  close: () => void;
  choose: (scope: KnowledgeScope) => void | Promise<void>;
}) {
  const [folders, setFolders] = useState<FolderData | null>(initialFolders || null),
    [scope, setScope] = useState<KnowledgeScope>(() => ({
      ...initial,
      folder_ids: initial.folder_ids?.slice(),
      recording_ids: initial.recording_ids?.slice(),
    }));
  const [folderMode, setFolderMode] = useState<'all' | 'explicit'>(
    initial.folder_ids?.length ? 'explicit' : 'all',
  );
  const [mode, setMode] = useState<ScopeMode>(initial.recording_ids?.length ? 'records' : 'range');
  const [view, setView] = useState<'main' | 'folders' | 'dates' | 'selected'>('main');
  const [items, setItems] = useState<Recording[]>([]),
    [cursor, setCursor] = useState<string | null>(null);
  const [query, setQuery] = useState(''),
    [appliedQuery, setAppliedQuery] = useState(''),
    [nonce, setNonce] = useState(0);
  const [busy, setBusy] = useState(mode === 'records'),
    [saving, setSaving] = useState(false),
    [error, setError] = useState('');
  const generation = useRef(0),
    queryAbort = useRef<AbortController | null>(null),
    titles = useRef(new Map<string, string>()),
    pane = useRef<HTMLElement>(null),
    backdrop = useRef<HTMLDivElement>(null),
    folderTrigger = useRef<HTMLButtonElement>(null),
    dateTrigger = useRef<HTMLButtonElement>(null),
    lastFilter = useRef<'folders' | 'dates'>('folders');
  const callbacks = useRef({ close, saving, view });
  callbacks.current = { close, saving, view };
  const selectedIds = scope.recording_ids || [],
    folderIds = scope.folder_ids || [];
  const allFolders = folderMode === 'all',
    emptyFolders = folderMode === 'explicit' && !folderIds.length,
    invalidDates = !!scope.date_from && !!scope.date_to && scope.date_from > scope.date_to;
  const effective = {
      ...scopeValueForMode(scope, mode),
      folder_ids: allFolders ? undefined : folderIds,
    },
    emptySelection = mode === 'records' && !selectedIds.length;
  const folderText = allFolders
    ? tr('所有文件夹')
    : !folderIds.length
      ? tr('请选择文件夹')
      : folderIds.length === 1
        ? folderIds[0] === 'unfiled'
          ? tr('未分类')
          : folders?.items.find((f) => f.id === folderIds[0])?.name || tr('已选文件夹')
        : tr('{0}个文件夹', folderIds.length);
  const dateText =
    scope.date_from || scope.date_to
      ? tr('{0} 至 {1}', scope.date_from || tr('不限起始'), scope.date_to || tr('不限结束'))
      : tr('不限创建日期');
  const summary =
    [
      mode === 'records' ? tr('已选{0}条', selectedIds.length) : null,
      !allFolders ? folderText : null,
      scope.date_from || scope.date_to ? dateText : null,
    ]
      .filter(Boolean)
      .join(' · ') || tr('全部纪要');
  useEffect(() => {
    const abort = new AbortController();
    request<FolderData>('/api/folders', { signal: abort.signal })
      .then((value) => {
        if (!abort.signal.aborted) setFolders(value);
      })
      .catch((e) => {
        if (!abort.signal.aborted) setError(errorMessage(e));
      });
    return () => abort.abort();
  }, []);
  useEffect(() => {
    const timer = setTimeout(() => setAppliedQuery(query.trim()), 250);
    return () => clearTimeout(timer);
  }, [query]);
  useEffect(() => {
    const current = ++generation.current,
      abort = new AbortController();
    queryAbort.current?.abort();
    queryAbort.current = abort;
    if (mode !== 'records') {
      setBusy(false);
      return () => abort.abort();
    }
    setItems([]);
    setCursor(null);
    setError('');
    if (invalidDates || emptyFolders) {
      setBusy(false);
      return () => abort.abort();
    }
    setBusy(true);
    api
      .list(
        undefined,
        'all',
        appliedQuery,
        {
          date_from: scope.date_from,
          date_to: scope.date_to,
          folder_ids: allFolders ? undefined : folderIds,
        },
        abort.signal,
      )
      .then((value) => {
        if (abort.signal.aborted || current !== generation.current) return;
        value.items.forEach((item) => titles.current.set(item.recording_id, item.title));
        setItems(value.items);
        setCursor(value.next_cursor);
      })
      .catch((e) => {
        if (!abort.signal.aborted && current === generation.current) setError(errorMessage(e));
      })
      .finally(() => {
        if (!abort.signal.aborted && current === generation.current) setBusy(false);
      });
    return () => abort.abort();
  }, [
    mode,
    appliedQuery,
    scope.date_from,
    scope.date_to,
    folderIds.join(','),
    nonce,
    invalidDates,
    emptyFolders,
  ]);
  useLayoutEffect(() => {
    const app = document.querySelector<HTMLElement>('.app-shell'),
      trigger = document.querySelector<HTMLElement>('.knowledge-scope-button'),
      previous = {
        inert: app?.inert,
        aria: app?.getAttribute('aria-hidden'),
        overflow: document.body.style.overflow,
      };
    pane.current?.querySelector<HTMLElement>('button')?.focus({ preventScroll: true });
    if (app) {
      app.inert = true;
      app.setAttribute('aria-hidden', 'true');
    }
    document.body.style.overflow = 'hidden';
    const resize = () => {
      backdrop.current?.style.setProperty(
        '--scope-visible-height',
        (visualViewport?.height || innerHeight) + 'px',
      );
      backdrop.current?.style.setProperty(
        '--scope-visible-top',
        (visualViewport?.offsetTop || 0) + 'px',
      );
    };
    resize();
    visualViewport?.addEventListener('resize', resize);
    visualViewport?.addEventListener('scroll', resize);
    const marker = 'glean-chat-scope',
      token = String(Date.now()) + Math.random();
    window.history.pushState({ ...window.history.state, [marker]: token }, '');
    let popped = false;
    const back = () => {
      popped = true;
      if (callbacks.current.saving) {
        window.history.pushState({ ...window.history.state, [marker]: token }, '');
        popped = false;
        return;
      }
      if (callbacks.current.view !== 'main') {
        returnMain();
        window.history.pushState({ ...window.history.state, [marker]: token }, '');
        popped = false;
      } else callbacks.current.close();
    };
    window.addEventListener('popstate', back);
    const key = (event: KeyboardEvent) => {
      if (document.querySelector('[role=alertdialog]')) return;
      if (event.key === 'Tab') {
        const controls = Array.from(
          pane.current?.querySelectorAll<HTMLElement>(
            'button:not(:disabled),input:not(:disabled),textarea:not(:disabled),select:not(:disabled),a[href]',
          ) || [],
        ).filter((el) => el.getClientRects().length);
        if (controls.length) {
          const index = controls.indexOf(document.activeElement as HTMLElement),
            next = event.shiftKey
              ? index <= 0
                ? controls.length - 1
                : index - 1
              : (index + 1) % controls.length;
          event.preventDefault();
          event.stopImmediatePropagation();
          controls[next].focus({ preventScroll: true });
        }
        return;
      }
      if (event.key !== 'Escape') return;
      if (callbacks.current.saving || callbacks.current.view !== 'main') {
        event.preventDefault();
        event.stopImmediatePropagation();
        if (!callbacks.current.saving) returnMain();
      }
    };
    document.addEventListener('keydown', key, true);
    return () => {
      window.removeEventListener('popstate', back);
      if (!popped && window.history.state?.[marker] === token) window.history.back();
      document.body.style.overflow = previous.overflow;
      if (app) {
        app.inert = previous.inert || false;
        if (previous.aria == null) app.removeAttribute('aria-hidden');
        else app.setAttribute('aria-hidden', previous.aria);
      }
      visualViewport?.removeEventListener('resize', resize);
      visualViewport?.removeEventListener('scroll', resize);
      document.removeEventListener('keydown', key, true);
      trigger?.focus({ preventScroll: true });
    };
  }, []);
  useEffect(() => {
    if (view === 'main') return;
    pane.current?.querySelector<HTMLElement>('.scope-subpage-back')?.focus({ preventScroll: true });
  }, [view]);
  function openFilter(next: 'folders' | 'dates') {
    lastFilter.current = next;
    setView(next);
  }
  function returnMain() {
    setView('main');
    requestAnimationFrame(() => {
      (lastFilter.current === 'folders' ? folderTrigger : dateTrigger).current?.focus({
        preventScroll: true,
      });
    });
  }
  function toggleFolder(id: string) {
    setFolderMode('explicit');
    setScope((previous) => {
      const ids = previous.folder_ids || [];
      return {
        ...previous,
        folder_ids: ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id],
      };
    });
  }
  function toggleRecord(id: string) {
    if (!selectedIds.includes(id) && selectedIds.length >= 200) {
      setError(tr('最多选择200条录音'));
      return;
    }
    setScope((previous) => ({
      ...previous,
      recording_ids: previous.recording_ids?.includes(id)
        ? previous.recording_ids.filter((x) => x !== id)
        : [...(previous.recording_ids || []), id],
    }));
  }
  async function more() {
    if (!cursor || busy || invalidDates || emptyFolders) return;
    const current = generation.current,
      signal = queryAbort.current?.signal;
    setBusy(true);
    setError('');
    try {
      const value = await api.list(
        cursor,
        'all',
        appliedQuery,
        {
          date_from: scope.date_from,
          date_to: scope.date_to,
          folder_ids: allFolders ? undefined : folderIds,
        },
        signal,
      );
      if (signal?.aborted || current !== generation.current) return;
      value.items.forEach((item) => titles.current.set(item.recording_id, item.title));
      setItems((previous) =>
        Array.from(
          new Map([...previous, ...value.items].map((item) => [item.recording_id, item])).values(),
        ),
      );
      setCursor(value.next_cursor);
    } catch (e) {
      if (!signal?.aborted && current === generation.current) setError(errorMessage(e));
    } finally {
      if (!signal?.aborted && current === generation.current) setBusy(false);
    }
  }
  async function save() {
    if (scopeKey(effective) === scopeKey(initial)) {
      close();
      return;
    }
    setSaving(true);
    setError('');
    try {
      await choose(effective);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }
  const filters = (
    <>
      <button
        ref={folderTrigger}
        className="scope-filter-chip"
        onClick={() => openFilter('folders')}
      >
        <Folder size={16} />
        <span>{folderText}</span>
        <ChevronRight size={14} />
      </button>
      <button ref={dateTrigger} className="scope-filter-chip" onClick={() => openFilter('dates')}>
        <Calendar size={16} />
        <span>{dateText}</span>
        <ChevronRight size={14} />
      </button>
    </>
  );
  return createPortal(
    <div
      ref={backdrop}
      className="scope-sheet-backdrop"
      onClick={(event) => {
        if (event.target === event.currentTarget && !saving) close();
      }}
    >
      <MobileSheet
        dismiss={close}
        blocked={saving}
        dirty={scopeKey(effective) !== scopeKey(initial)}
        beforeDismiss={() => {
          if (view !== 'main') {
            setView('main');
            return false;
          }
          return true;
        }}
      >
        <section
          ref={pane}
          className="scope-selector scope-picker"
          role="dialog"
          aria-modal="true"
          aria-label={tr('选择纪要范围')}
          data-mode={mode}
          data-view={view}
        >
          <div className="sheet-grab">
            <i />
          </div>
          <header>
            {view === 'main' ? (
              <div>
                <h3>{tr('资料范围')}</h3>
                <p>{tr('新问题使用新范围，历史引用保持原样')}</p>
              </div>
            ) : (
              <>
                <button
                  className="icon scope-subpage-back"
                  aria-label={tr('返回资料范围')}
                  onClick={returnMain}
                >
                  <ChevronLeft size={21} />
                </button>
                <h3>
                  {view === 'folders'
                    ? tr('选择文件夹')
                    : view === 'dates'
                      ? tr('创建日期')
                      : tr('已选录音')}
                </h3>
              </>
            )}
            <button
              className="icon"
              aria-label={tr('关闭范围选择')}
              disabled={saving}
              onClick={close}
            >
              <X size={21} />
            </button>
          </header>
          {view === 'main' ? (
            <>
              <div
                className="scope-mode-tabs native-segment"
                role="tablist"
                aria-label={tr('选择方式')}
              >
                <button
                  role="tab"
                  aria-selected={mode === 'range'}
                  onClick={() => setMode('range')}
                >
                  {tr('按范围')}
                </button>
                <button
                  role="tab"
                  aria-selected={mode === 'records'}
                  onClick={() => setMode('records')}
                >
                  {tr('选录音')}
                </button>
              </div>
              <div
                className={
                  'scope-picker-body ios-scroll ' +
                  (mode === 'records' ? 'scope-picking-records' : '')
                }
              >
                {mode === 'range' ? (
                  <div className="scope-range-rows">{filters}</div>
                ) : (
                  <div className="scope-filter-chips">{filters}</div>
                )}
                <p className="scope-mode-note">
                  {mode === 'range'
                    ? selectedIds.length
                      ? tr('保存后不再限制为已选{0}条录音', selectedIds.length)
                      : tr('包含同时符合条件的录音，后续新增录音也可能进入范围')
                    : allFolders && !scope.date_from && !scope.date_to
                      ? tr('仅使用指定录音，不随新录音自动扩展')
                      : tr('仅使用同时符合上述条件的已选录音')}
                </p>
                {mode === 'records' && (
                  <>
                    <div className="scope-record-search">
                      <label className="search">
                        <Search size={17} />
                        <input
                          aria-label={tr('搜索范围内录音')}
                          maxLength={200}
                          placeholder={tr('搜索录音')}
                          value={query}
                          onChange={(event) => setQuery(event.target.value)}
                          onKeyDown={(event) => {
                            if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
                              event.preventDefault();
                              setAppliedQuery(query.trim());
                              setNonce((n) => n + 1);
                            }
                          }}
                        />
                      </label>
                    </div>
                    <div className="scope-record-pick-heading">
                      <span>{tr('可选录音')}</span>
                      <button onClick={() => setView('selected')}>
                        {tr('已选')}
                        {selectedIds.length}
                        {tr('条')}
                        <ChevronRight size={13} />
                      </button>
                    </div>
                    <div className="scope-record-results ios-scroll">
                      {busy && !items.length ? (
                        <p className="scope-candidates-state" role="status">
                          <LoaderCircle size={16} className="spin" />
                          {tr('正在读取录音…')}
                        </p>
                      ) : !items.length && !error ? (
                        <p className="scope-candidates-state">{tr('没有符合条件的录音')}</p>
                      ) : (
                        items.map((record) => (
                          <label key={record.recording_id}>
                            <input
                              type="checkbox"
                              aria-label={record.title}
                              checked={selectedIds.includes(record.recording_id)}
                              onChange={() => toggleRecord(record.recording_id)}
                            />
                            <span>
                              <strong>{record.title}</strong>
                              <small>
                                {record.summary_status === 'ready'
                                  ? tr('纪要可用')
                                  : tr('纪要尚未完成')}
                              </small>
                            </span>
                          </label>
                        ))
                      )}
                      {cursor && (
                        <button className="text-button" disabled={busy} onClick={() => void more()}>
                          {tr('加载更多录音')}
                        </button>
                      )}
                    </div>
                  </>
                )}
              </div>
            </>
          ) : (
            <div className="scope-picker-body scope-subpage-body ios-scroll">
              {view === 'folders' ? (
                <>
                  <p className="scope-field-note">{tr('文件夹条件会限制实际使用的资料范围')}</p>
                  <button
                    className="scope-all-folders"
                    onClick={() => {
                      setFolderMode('all');
                      setScope((previous) => ({ ...previous, folder_ids: undefined }));
                    }}
                  >
                    <Folder size={19} />
                    <span>{tr('所有文件夹')}</span>
                    {allFolders && <Check size={17} />}
                  </button>
                  <div className="scope-folder-choices">
                    {folders ? (
                      <>
                        <label>
                          <input
                            aria-label={tr('未分类')}
                            type="checkbox"
                            checked={folderIds.includes('unfiled')}
                            onChange={() => toggleFolder('unfiled')}
                          />
                          <Inbox size={18} />
                          <span>{tr('未分类')}</span>
                          <small>{countLabel(folders.system.unfiled_count)}</small>
                        </label>
                        {folders.items.map((folder) => (
                          <label key={folder.id}>
                            <input
                              aria-label={folder.name}
                              type="checkbox"
                              checked={folderIds.includes(folder.id)}
                              onChange={() => toggleFolder(folder.id)}
                            />
                            <Folder size={18} />
                            <span>{folder.name}</span>
                            <small>{countLabel(folder.count)}</small>
                          </label>
                        ))}
                      </>
                    ) : (
                      <p role="status">{tr('正在读取文件夹…')}</p>
                    )}
                  </div>
                </>
              ) : view === 'dates' ? (
                <>
                  <p className="scope-field-note">
                    {tr('按录音的创建日期筛选，不是录音内容中提到的日期')}
                  </p>
                  <div className="scope-date-fields">
                    <label>
                      {tr('起始日期')}
                      <input
                        type="date"
                        aria-label={tr('范围开始日期')}
                        value={scope.date_from || ''}
                        onChange={(event) =>
                          setScope((previous) => ({
                            ...previous,
                            date_from: event.target.value || undefined,
                          }))
                        }
                      />
                    </label>
                    <label>
                      {tr('结束日期')}
                      <input
                        type="date"
                        aria-label={tr('范围结束日期')}
                        value={scope.date_to || ''}
                        onChange={(event) =>
                          setScope((previous) => ({
                            ...previous,
                            date_to: event.target.value || undefined,
                          }))
                        }
                      />
                    </label>
                  </div>
                  <button
                    className="text-button"
                    onClick={() =>
                      setScope((previous) => ({
                        ...previous,
                        date_from: undefined,
                        date_to: undefined,
                      }))
                    }
                  >
                    {tr('不限创建日期')}
                  </button>
                </>
              ) : (
                <>
                  <p className="scope-field-note">{tr('已选录音会保留，可能不在当前筛选列表中')}</p>
                  {selectedIds.map((id, index) => (
                    <div className="scope-chosen-row" key={id}>
                      <FileAudio size={18} />
                      <span>{titles.current.get(id) || tr('已选录音{0}', index + 1)}</span>
                      <button
                        className="icon"
                        aria-label={tr('移除已选录音{0}', index + 1)}
                        onClick={() => toggleRecord(id)}
                      >
                        <X size={18} />
                      </button>
                    </div>
                  ))}
                </>
              )}
            </div>
          )}
          <div
            className="scope-picker-error"
            role={
              error || invalidDates || emptyFolders || selectedIds.length > 200
                ? 'alert'
                : undefined
            }
          >
            {emptyFolders
              ? tr('请选择文件夹，或选择所有文件夹')
              : invalidDates
                ? tr('结束日期不能早于起始日期')
                : selectedIds.length > 200
                  ? tr('最多选择200条录音，请减少已选录音')
                  : error}
          </div>
          <footer>
            {view === 'main' ? (
              <>
                <div className="scope-save-preview">
                  <span>{tr('保存范围')}</span>
                  <strong title={summary}>{summary}</strong>
                </div>
                <button
                  className="button"
                  disabled={
                    saving ||
                    invalidDates ||
                    emptyFolders ||
                    emptySelection ||
                    (selectedIds.length > 200 && mode === 'records')
                  }
                  onClick={() => void save()}
                >
                  {saving ? tr('正在保存…') : tr('保存范围')}
                </button>
              </>
            ) : (
              <button
                className="button"
                disabled={invalidDates || emptyFolders}
                onClick={returnMain}
              >
                {tr('完成')}
              </button>
            )}
          </footer>
        </section>
      </MobileSheet>
    </div>,
    document.body,
  );
}
