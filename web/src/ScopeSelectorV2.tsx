import { libraryZone } from './libraryTime';
import { t as tr, locale as uiLocale } from './i18n';
import MobileSheet from './MobileSheet';
import { createPortal } from 'react-dom';
import { useEffect, useLayoutEffect, useRef, useState, useMemo } from 'react';
import {
  Folder,
  Inbox,
  Search,
  X,
  Check,
  Minus,
  ChevronRight,
  ChevronLeft,
  LoaderCircle,
  Calendar,
} from 'lucide-react';
import type { FolderData } from './Folders';
import { request } from './api';
import {
  initialScopeDraft,
  needsLegacyIntersection,
  orderScopeFolders,
  draftRecordSelected,
  draftFolderSelection,
} from './scopeDraft';
import { scopeKey } from './scopeTypes';
import type {
  KnowledgeScope,
  ScopeV2,
  RangeKnowledgeScope,
  ManualKnowledgeScope,
} from './scopeTypes';
import { scopeApi } from './scopeApi';
import type { ScopeFolder, ScopeRecording, ScopePreview, ScopeAction, ScopePage } from './scopeApi';
import { errorMessage } from './session';
import './ScopeSelectorV2.css';
type PageState = ScopePage<ScopeRecording> & { busy: boolean; error: string };
const recordDate = () =>
  new Intl.DateTimeFormat(uiLocale, {
    timeZone: libraryZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  });
const emptyRange = (): RangeKnowledgeScope => ({
  type: 'global',
  selector_version: 2,
  mode: 'range',
  folder_ids: [],
  date_from: null,
  date_to: null,
});
const emptyManual = (): ManualKnowledgeScope => ({
  type: 'global',
  selector_version: 2,
  mode: 'manual',
  folder_ids: [],
  recording_ids: [],
  exclude_recording_ids: [],
});
function Sentinel({ root, run }: { root: HTMLElement | null; run: () => void }) {
  const target = useRef<HTMLDivElement>(null),
    callback = useRef(run);
  callback.current = run;
  useEffect(() => {
    if (!target.current || !root) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) callback.current();
      },
      { root, rootMargin: '40px' },
    );
    observer.observe(target.current);
    return () => observer.disconnect();
  }, [root]);
  return (
    <div className="sv2-sentinel" ref={target}>
      {tr('继续下滑加载')}
    </div>
  );
}
export default function ScopeSelectorV2({
  initial,
  initialFolders,
  close,
  choose,
  supported,
  capabilityLoading,
}: {
  initial: KnowledgeScope;
  initialFolders?: FolderData | null;
  close: () => void;
  choose: (scope: KnowledgeScope) => void | Promise<void>;
  supported: boolean;
  capabilityLoading: boolean;
}) {
  const seed = useRef(initialScopeDraft(initial)),
    baseline = useRef(scopeKey(seed.current));
  const [mode, setMode] = useState<'range' | 'manual'>(seed.current.mode),
    [range, setRange] = useState<RangeKnowledgeScope>(() =>
      seed.current.mode === 'range' ? seed.current : emptyRange(),
    ),
    [manual, setManual] = useState<ManualKnowledgeScope>(() =>
      seed.current.mode === 'manual' ? seed.current : emptyManual(),
    );
  const [initializing, setInitializing] = useState(needsLegacyIntersection(initial)),
    [initialError, setInitialError] = useState(''),
    [initialRetry, setInitialRetry] = useState(0),
    [folderOrder, setFolderOrder] = useState<FolderData | null>(initialFolders || null);
  const [view, setView] = useState<'main' | 'dates' | 'folders' | 'selected'>('main'),
    [explicitFolders, setExplicitFolders] = useState(
      seed.current.mode === 'range' && seed.current.folder_ids.length > 0,
    );
  const [dateFrom, setDateFrom] = useState(''),
    [dateTo, setDateTo] = useState(''),
    [query, setQuery] = useState(''),
    [q, setQ] = useState(''),
    [expanded, setExpanded] = useState<string | null>(null),
    [directory, setDirectory] = useState<ScopeFolder[]>([]),
    [directoryCursor, setDirectoryCursor] = useState<string | null>(null),
    [directoryBusy, setDirectoryBusy] = useState(false),
    [directoryError, setDirectoryError] = useState(''),
    [directoryRetry, setDirectoryRetry] = useState(0),
    [pages, setPages] = useState<Record<string, PageState>>({});
  const [preview, setPreview] = useState<{ key: string; value: ScopePreview } | null>(null),
    [previewBusy, setPreviewBusy] = useState(false),
    [previewRetry, setPreviewRetry] = useState(0),
    [saving, setSaving] = useState(false),
    [pending, setPending] = useState<ScopeAction[]>([]),
    [error, setError] = useState('');
  const sheet = useRef<HTMLElement>(null),
    backdrop = useRef<HTMLDivElement>(null),
    bodyRef = useRef<HTMLDivElement>(null),
    outer = useRef<HTMLDivElement>(null),
    inner = useRef<HTMLDivElement>(null),
    [innerHeight, setInnerHeight] = useState(280);
  const actionPreviewKey = useRef<string | null>(null),
    live = useRef(true),
    requests = useRef(new Set<AbortController>()),
    pageRequests = useRef(new Set<string>()),
    pagesRef = useRef(pages),
    scrolls = useRef(new Map<string, number>()),
    outerScroll = useRef(0),
    directoryEpoch = useRef(0),
    actionEpoch = useRef(0),
    previewRequest = useRef<AbortController | null>(null);
  pagesRef.current = pages;
  const cachedRecords = useMemo(() => Object.values(pages).flatMap((page) => page.items), [pages]),
    recordsRef = useRef(cachedRecords);
  recordsRef.current = cachedRecords;
  const current: ScopeV2 = mode === 'range' ? range : manual,
    currentActions = mode === 'manual' ? pending : [],
    key = scopeKey(current) + (currentActions.length ? '|' + JSON.stringify(currentActions) : ''),
    currentRef = useRef(current),
    pendingRef = useRef(pending),
    requestKeyRef = useRef(key);
  currentRef.current = current;
  pendingRef.current = pending;
  requestKeyRef.current = key;
  const state = useRef({ close, saving, view });
  state.current = { close, saving, view };
  const invalidDates = !!range.date_from && !!range.date_to && range.date_from > range.date_to,
    emptyFolders = mode === 'range' && explicitFolders && !range.folder_ids.length,
    blocked = capabilityLoading || !supported || saving || initializing || !!initialError;
  const readyPreview = preview?.key === key ? preview.value : null;
  function aborter() {
    const controller = new AbortController();
    requests.current.add(controller);
    return controller;
  }
  function rememberScroll() {
    if (inner.current && expanded) scrolls.current.set(q + '|' + expanded, inner.current.scrollTop);
    if (outer.current) outerScroll.current = outer.current.scrollTop;
  }
  function main() {
    rememberScroll();
    setView('main');
    requestAnimationFrame(() =>
      sheet.current
        ?.querySelector<HTMLElement>('[role=tab][aria-selected=true]')
        ?.focus({ preventScroll: true }),
    );
  }
  useLayoutEffect(() => {
    live.current = true;
    const app = document.querySelector<HTMLElement>('.app-shell'),
      trigger = document.querySelector<HTMLElement>('.knowledge-scope-button'),
      previous = {
        inert: app?.inert,
        aria: app?.getAttribute('aria-hidden'),
        overflow: document.body.style.overflow,
      };
    sheet.current?.querySelector<HTMLElement>('button')?.focus({ preventScroll: true });
    if (app) {
      app.inert = true;
      app.setAttribute('aria-hidden', 'true');
    }
    document.body.style.overflow = 'hidden';
    const resize = () => {
      const height = visualViewport?.height || window.innerHeight;
      backdrop.current?.style.setProperty('--sv2-vh', height + 'px');
      backdrop.current?.style.setProperty('--sv2-top', (visualViewport?.offsetTop || 0) + 'px');
    };
    resize();
    visualViewport?.addEventListener('resize', resize);
    visualViewport?.addEventListener('scroll', resize);
    window.addEventListener('resize', resize);
    const marker = 'glean-scope-v2',
      token = crypto.randomUUID();
    history.pushState({ ...history.state, [marker]: token }, '');
    let popped = false;
    const back = () => {
      popped = true;
      if (state.current.saving || state.current.view !== 'main') {
        if (!state.current.saving) main();
        history.pushState({ ...history.state, [marker]: token }, '');
        popped = false;
      } else state.current.close();
    };
    window.addEventListener('popstate', back);
    const keyboard = (e: KeyboardEvent) => {
      if (document.querySelector('[role=alertdialog]')) return;
      if (e.key === 'Tab') {
        const controls = Array.from(
          sheet.current?.querySelectorAll<HTMLElement>(
            'button:not(:disabled),input:not(:disabled),[tabindex="0"]',
          ) || [],
        ).filter((el) => el.getClientRects().length);
        if (controls.length) {
          const i = controls.indexOf(document.activeElement as HTMLElement);
          e.preventDefault();
          e.stopImmediatePropagation();
          controls[
            i < 0
              ? e.shiftKey
                ? controls.length - 1
                : 0
              : (i + (e.shiftKey ? -1 : 1) + controls.length) % controls.length
          ].focus({ preventScroll: true });
        }
      } else if (e.key === 'Escape') {
        e.preventDefault();
        e.stopImmediatePropagation();
        if (state.current.saving) return;
        if (state.current.view === 'main') state.current.close();
        else main();
      }
    };
    document.addEventListener('keydown', keyboard, true);
    return () => {
      live.current = false;
      actionEpoch.current++;
      requests.current.forEach((c) => c.abort());
      requests.current.clear();
      document.body.style.overflow = previous.overflow;
      if (app) {
        app.inert = previous.inert || false;
        if (previous.aria == null) app.removeAttribute('aria-hidden');
        else app.setAttribute('aria-hidden', previous.aria);
      }
      visualViewport?.removeEventListener('resize', resize);
      visualViewport?.removeEventListener('scroll', resize);
      window.removeEventListener('resize', resize);
      document.removeEventListener('keydown', keyboard, true);
      window.removeEventListener('popstate', back);
      if (!popped && history.state?.[marker] === token) history.back();
      trigger?.focus({ preventScroll: true });
    };
  }, []);
  useLayoutEffect(() => {
    const body = bodyRef.current;
    if (!body) return;
    const measure = () => setInnerHeight(Math.max(56, Math.min(560, body.clientHeight - 140)));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(body);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    const timer = setTimeout(() => setQ(query.trim()), 250);
    return () => clearTimeout(timer);
  }, [query]);
  useEffect(() => {
    const controller = aborter();
    request<FolderData>('/api/folders', { signal: controller.signal })
      .then((value) => {
        if (!controller.signal.aborted) setFolderOrder(value);
      })
      .catch(() => {})
      .finally(() => requests.current.delete(controller));
    return () => controller.abort();
  }, []);
  useEffect(() => {
    if (!needsLegacyIntersection(initial)) return;
    const controller = aborter();
    setInitializing(true);
    setInitialError('');
    scopeApi
      .resolveLegacy(initial, controller.signal)
      .then((value) => {
        if (controller.signal.aborted) return;
        baseline.current = scopeKey(value.scope);
        actionPreviewKey.current = baseline.current;
        setPreview({ key: baseline.current, value });
        if (value.scope.mode === 'manual') setManual(value.scope);
        else setRange(value.scope);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setInitialError(errorMessage(e));
      })
      .finally(() => {
        requests.current.delete(controller);
        if (!controller.signal.aborted) setInitializing(false);
      });
    return () => controller.abort();
  }, [initialRetry]);
  const lastDirectoryQuery = useRef<string | null>(null),
    directoryPageCursors = useRef<(string | null)[]>([null]);
  // Selection changes update affected counts locally; only a new directory query reads folder metadata.
  const needsDirectory =
    supported && !initializing && !initialError && (mode === 'manual' || view === 'folders');
  useEffect(() => {
    if (!needsDirectory) return;
    const controller = aborter(),
      epoch = ++directoryEpoch.current;
    setDirectoryBusy(true);
    setDirectoryError('');
    if (lastDirectoryQuery.current !== (mode === 'manual' ? q : '')) {
      setDirectory([]);
      setDirectoryCursor(null);
      directoryPageCursors.current = [null];
    }
    lastDirectoryQuery.current = mode === 'manual' ? q : '';
    (async () => {
      const values = [];
      let cursor: string | null = null;
      const cursors: (string | null)[] = [];
      do {
        cursors.push(cursor);
        const value = await scopeApi.folders(
          current,
          mode === 'manual' ? q : '',
          cursor,
          controller.signal,
        );
        values.push(value);
        cursor = value.next_cursor;
      } while (cursor);
      directoryPageCursors.current = cursors;
      return values;
    })()
      .then((values) => {
        if (!controller.signal.aborted && epoch === directoryEpoch.current) {
          setDirectory(
            Array.from(
              new Map(
                values.flatMap((value) => value.items).map((folder) => [folder.id, folder]),
              ).values(),
            ),
          );
          setDirectoryCursor(values.at(-1)?.next_cursor || null);
        }
      })
      .catch((e) => {
        if (!controller.signal.aborted && epoch === directoryEpoch.current)
          setDirectoryError(errorMessage(e));
      })
      .finally(() => {
        requests.current.delete(controller);
        if (!controller.signal.aborted && epoch === directoryEpoch.current) setDirectoryBusy(false);
      });
    return () => controller.abort();
  }, [needsDirectory, q, mode, directoryRetry]);
  useEffect(() => {
    if (actionPreviewKey.current === key) {
      actionPreviewKey.current = null;
      setPreviewBusy(false);
      return;
    }
    if (
      !supported ||
      initializing ||
      !!initialError ||
      (invalidDates && mode === 'range') ||
      emptyFolders
    ) {
      setPreviewBusy(false);
      return;
    }
    const controller = aborter(),
      epoch = actionEpoch.current,
      actions = [...currentActions];
    previewRequest.current = controller;
    setPreviewBusy(true);
    setError('');
    const timer = setTimeout(
      () => {
        scopeApi
          .preview(current, controller.signal, actions)
          .then((value) => {
            if (
              controller.signal.aborted ||
              !live.current ||
              epoch !== actionEpoch.current ||
              requestKeyRef.current !== key
            )
              return;
            if (actions.length) {
              // Counts below are derived only for already-known rows. Server canonical scope owns hidden IDs.
              const records = recordsRef.current;
              setDirectory((items) =>
                items.map((folder) => ({
                  ...folder,
                  selected_count: draftFolderSelection(current, actions, folder, records).count,
                })),
              );
              directoryEpoch.current++;
              pendingRef.current = [];
              setPending([]);
              setManual(value.scope as ManualKnowledgeScope);
              const canonicalKey = scopeKey(value.scope);
              actionPreviewKey.current = canonicalKey;
              setPreview({ key: canonicalKey, value });
              // Refresh metadata once after the burst; existing controls and scroll positions stay usable.
              setDirectoryRetry((value) => value + 1);
            } else setPreview({ key, value });
          })
          .catch((e) => {
            if (
              !controller.signal.aborted &&
              epoch === actionEpoch.current &&
              requestKeyRef.current === key
            )
              setError(errorMessage(e));
          })
          .finally(() => {
            requests.current.delete(controller);
            if (
              !controller.signal.aborted &&
              epoch === actionEpoch.current &&
              requestKeyRef.current === key
            )
              setPreviewBusy(false);
          });
      },
      actions.length >= 240 ? 0 : 250,
    );
    return () => {
      clearTimeout(timer);
      controller.abort();
      requests.current.delete(controller);
      if (previewRequest.current === controller) previewRequest.current = null;
    };
  }, [supported, initializing, initialError, key, invalidDates, emptyFolders, previewRetry]);
  async function loadRecords(id: string, more = false) {
    const cacheKey = q + '|' + id,
      old = pagesRef.current[cacheKey];
    if (
      pageRequests.current.has(cacheKey) ||
      (!more && old && !old.error) ||
      (more && !old?.next_cursor)
    )
      return;
    pageRequests.current.add(cacheKey);
    const controller = aborter();
    setPages((p) => ({
      ...p,
      [cacheKey]: {
        items: old?.items || [],
        next_cursor: old?.next_cursor || null,
        busy: true,
        error: '',
      },
    }));
    try {
      const value = await scopeApi.recordings(
        currentRef.current,
        id,
        q,
        more ? old?.next_cursor : null,
        controller.signal,
      );
      if (controller.signal.aborted || !live.current) return;
      setPages((p) => ({
        ...p,
        [cacheKey]: {
          items: Array.from(
            new Map(
              [...(more ? p[cacheKey]?.items || [] : []), ...value.items].map((r) => [r.id, r]),
            ).values(),
          ),
          next_cursor: value.next_cursor,
          busy: false,
          error: '',
        },
      }));
    } catch (e) {
      if (!controller.signal.aborted && live.current)
        setPages((p) => ({
          ...p,
          [cacheKey]: {
            items: p[cacheKey]?.items || [],
            next_cursor: p[cacheKey]?.next_cursor || null,
            busy: false,
            error: errorMessage(e),
          },
        }));
    } finally {
      requests.current.delete(controller);
      pageRequests.current.delete(cacheKey);
    }
  }
  useEffect(() => {
    if (expanded && mode === 'manual' && supported && !initializing && !initialError)
      void loadRecords(expanded);
  }, [expanded, q, mode, supported, initializing, initialError]);
  useLayoutEffect(() => {
    if (inner.current && expanded)
      inner.current.scrollTop = scrolls.current.get(q + '|' + expanded) || 0;
  }, [expanded, q, view, mode]);
  async function moreFolders() {
    if (directoryBusy || !directoryCursor) return;
    const epoch = directoryEpoch.current,
      controller = aborter(),
      cursor = directoryCursor;
    setDirectoryBusy(true);
    try {
      const value = await scopeApi.folders(
        currentRef.current,
        mode === 'manual' ? q : '',
        cursor,
        controller.signal,
      );
      if (!controller.signal.aborted && epoch === directoryEpoch.current) {
        setDirectory((p) =>
          Array.from(new Map([...p, ...value.items].map((f) => [f.id, f])).values()),
        );
        if (!directoryPageCursors.current.includes(cursor))
          directoryPageCursors.current.push(cursor);
        setDirectoryCursor(value.next_cursor);
      }
    } catch (e) {
      if (!controller.signal.aborted && epoch === directoryEpoch.current)
        setDirectoryError(errorMessage(e));
    } finally {
      requests.current.delete(controller);
      if (!controller.signal.aborted && epoch === directoryEpoch.current) setDirectoryBusy(false);
    }
  }
  function action(value: ScopeAction) {
    if (blocked) return;
    if (pendingRef.current.length >= 256) {
      setError(tr('选择操作较多，正在计算，请稍候后继续。当前选择已保留。'));
      return;
    }
    actionEpoch.current++;
    previewRequest.current?.abort();
    const next = [...pendingRef.current, value];
    pendingRef.current = next;
    setPending(next);
    setError('');
  }
  function undoPending() {
    if (!pendingRef.current.length || saving) return;
    actionEpoch.current++;
    previewRequest.current?.abort();
    const next = pendingRef.current.slice(0, -1);
    pendingRef.current = next;
    setPending(next);
    setError('');
  }
  async function save() {
    if (blocked || previewBusy || !readyPreview || currentActions.length) return;
    if (baseline.current === key) {
      close();
      return;
    }
    if (invalidDates || emptyFolders || !readyPreview?.can_save) return;
    setSaving(true);
    setError('');
    try {
      await choose(readyPreview.scope);
    } catch (e) {
      if (live.current) setError(errorMessage(e));
    } finally {
      if (live.current) setSaving(false);
    }
  }
  function switchMode(next: 'range' | 'manual') {
    rememberScroll();
    setView('main');
    if (next !== mode) {
      setDirectory([]);
      setDirectoryCursor(null);
      lastDirectoryQuery.current = null;
    }
    setMode(next);
  }
  function openFolder(id: string) {
    rememberScroll();
    const opening = expanded !== id;
    setExpanded((p) => (p === id ? null : id));
    if (opening)
      requestAnimationFrame(() =>
        outer.current
          ?.querySelector<HTMLElement>('[data-folder="' + CSS.escape(id) + '"]')
          ?.scrollIntoView({ block: 'start', behavior: 'instant' }),
      );
  }
  const circle = (selected: boolean, mixed = false) => (
    <span className={'sv2-circle ' + (mixed ? 'mixed' : selected ? 'checked' : '')}>
      {mixed ? <Minus size={13} /> : selected ? <Check size={13} /> : null}
    </span>
  );
  function recordRow(record: ScopeRecording) {
    const selected = draftRecordSelected(manual, pending, record);
    return (
      <div className="sv2-row sv2-record" key={record.id}>
        <button
          className="sv2-check"
          aria-label={tr('选择录音 ') + record.title}
          aria-pressed={selected}
          disabled={blocked}
          onClick={() =>
            void action({
              type: 'select_record',
              recording_id: record.id,
              selected: !draftRecordSelected(manual, pendingRef.current, record),
            })
          }
        >
          {circle(selected)}
        </button>
        <div className="sv2-record-text">
          <strong title={record.title}>{record.title}</strong>
          <small>{recordDate().format(new Date(record.created_at * 1000))}</small>
        </div>
      </div>
    );
  }
  const orderedDirectory = orderScopeFolders(directory, folderOrder);
  const folderName =
    range.folder_ids.length === 1
      ? directory.find((f) => f.id === range.folder_ids[0])?.name ||
        folderOrder?.items.find((f) => f.id === range.folder_ids[0])?.name ||
        (range.folder_ids[0] === 'unfiled' ? tr('未分类') : tr('已选文件夹'))
      : range.folder_ids.length + tr('个文件夹');
  const summary =
    mode === 'manual' && pending.length
      ? tr('选择已更新，正在计算资料')
      : mode === 'range'
        ? (range.folder_ids.length ? folderName : tr('所有文件夹')) +
          ' · ' +
          (range.date_from || range.date_to
            ? (range.date_from || tr('不限起始')) + '—' + (range.date_to || tr('不限结束'))
            : tr('不限时间'))
        : manual.folder_ids.length +
          tr('个整文件夹 · ') +
          manual.recording_ids.length +
          tr('条散选') +
          (manual.exclude_recording_ids.length
            ? tr(' · 排除') + manual.exclude_recording_ids.length + tr('条')
            : '');
  return createPortal(
    <div
      className="sv2-backdrop"
      ref={backdrop}
      onClick={(e) => {
        if (e.target === e.currentTarget && !saving) close();
      }}
    >
      <MobileSheet
        dismiss={close}
        blocked={saving}
        dirty={key !== baseline.current}
        beforeDismiss={() => {
          if (view !== 'main') {
            main();
            return false;
          }
          return true;
        }}
      >
        <section
          className="sv2-sheet"
          ref={sheet}
          role="dialog"
          aria-modal="true"
          aria-label={tr('选择纪要范围')}
        >
          <div className="sv2-grab" />
          <header>
            <button
              className="sv2-header-action"
              disabled={saving}
              onClick={view === 'main' ? close : main}
            >
              {view === 'main' ? (
                tr('取消')
              ) : (
                <>
                  <ChevronLeft size={17} />
                  {tr('返回')}
                </>
              )}
            </button>
            <h3>
              {view === 'dates'
                ? tr('创建日期')
                : view === 'folders'
                  ? tr('选择文件夹')
                  : view === 'selected'
                    ? tr('已选资料')
                    : tr('选择资料')}
            </h3>
            <span />
          </header>
          {view === 'main' && (
            <div className="sv2-tabs" role="tablist" aria-label={tr('选择方式')}>
              <button
                role="tab"
                aria-selected={mode === 'range'}
                disabled={blocked}
                onClick={() => switchMode('range')}
              >
                {tr('按范围')}
              </button>
              <button
                role="tab"
                aria-selected={mode === 'manual'}
                disabled={blocked}
                onClick={() => switchMode('manual')}
              >
                {tr('按录音')}
              </button>
            </div>
          )}
          {view === 'main' && mode === 'manual' && (
            <label className="sv2-search">
              <Search size={17} />
              <input
                aria-label={tr('搜索文件夹或录音')}
                value={query}
                maxLength={200}
                placeholder={tr('搜索文件夹或录音')}
                disabled={saving}
                onChange={(e) => {
                  rememberScroll();
                  setQuery(e.target.value);
                }}
              />
            </label>
          )}
          <div className="sv2-body" ref={bodyRef}>
            {!supported ? (
              <div className="sv2-state" role="status">
                {capabilityLoading ? (
                  <>
                    <LoaderCircle className="spin" size={17} />
                    {tr('正在读取资料选择能力…')}
                  </>
                ) : (
                  tr('服务器暂不支持此资料范围，请稍后重试。原范围已保留。')
                )}
              </div>
            ) : initializing || initialError ? (
              <div className="sv2-state" role={initialError ? 'alert' : 'status'}>
                {initialError ? (
                  <>
                    {initialError}
                    <button
                      className="text-button"
                      onClick={() => setInitialRetry((value) => value + 1)}
                    >
                      {tr('重试读取原范围')}
                    </button>
                  </>
                ) : (
                  <>
                    <LoaderCircle className="spin" size={17} />
                    {tr('正在保留原范围中的选择…')}
                  </>
                )}
              </div>
            ) : view === 'dates' ? (
              <div className="sv2-outer">
                <div className="sv2-group sv2-dates">
                  <label>
                    {tr('开始日期')}
                    <input
                      type="date"
                      aria-label={tr('范围开始日期')}
                      value={dateFrom}
                      onChange={(e) => setDateFrom(e.target.value)}
                    />
                  </label>
                  <label>
                    {tr('结束日期')}
                    <input
                      type="date"
                      aria-label={tr('范围结束日期')}
                      value={dateTo}
                      onChange={(e) => setDateTo(e.target.value)}
                    />
                  </label>
                </div>
                <p className="sv2-description">{tr('按录音的创建日期查找')}</p>
              </div>
            ) : view === 'selected' ? (
              <div className="sv2-outer">
                <div className="sv2-group">
                  <div className="sv2-row">
                    <span className="sv2-name">{summary}</span>
                  </div>
                </div>
                <p className="sv2-description">
                  {mode === 'range'
                    ? tr('使用同时符合条件的资料')
                    : tr('整文件夹与指定录音共同使用，已取消的录音除外')}
                </p>
              </div>
            ) : mode === 'range' && view === 'main' ? (
              <div className="sv2-outer">
                <div className="sv2-section-title">{tr('划定资料范围')}</div>
                <div className="sv2-group">
                  <div className="sv2-row sv2-date-row">
                    <button
                      className="sv2-date-open"
                      disabled={blocked}
                      onClick={() => {
                        setDateFrom(range.date_from || '');
                        setDateTo(range.date_to || '');
                        setView('dates');
                      }}
                    >
                      <Calendar size={18} />
                      <span>{tr('创建日期')}</span>
                      <small>
                        {range.date_from || range.date_to
                          ? (range.date_from || tr('不限起始')) +
                            '—' +
                            (range.date_to || tr('不限结束'))
                          : tr('不限时间')}
                      </small>
                    </button>
                    {(range.date_from || range.date_to) && (
                      <span className="sv2-clear-slot">
                        <button
                          aria-label={tr('清除时间条件')}
                          disabled={blocked}
                          onClick={(e) => {
                            e.stopPropagation();
                            setRange((p) => ({ ...p, date_from: null, date_to: null }));
                          }}
                        >
                          <X size={12} />
                        </button>
                      </span>
                    )}
                    <ChevronRight size={15} />
                  </div>
                  <button
                    className="sv2-row sv2-folder-condition"
                    disabled={blocked}
                    onClick={() => setView('folders')}
                  >
                    <Folder size={18} />
                    <span className="sv2-name">{tr('文件夹')}</span>
                    <small>
                      {explicitFolders
                        ? range.folder_ids.length
                          ? folderName
                          : tr('请选择文件夹')
                        : tr('所有文件夹')}
                    </small>
                    <ChevronRight size={15} />
                  </button>
                </div>
                <p className="sv2-description">
                  {tr('资料需同时符合日期与文件夹条件。')}
                  <br />
                  {tr('想逐条挑选录音，可切换到“按录音”。')}
                </p>
              </div>
            ) : (
              <div
                className="sv2-outer"
                ref={outer}
                tabIndex={0}
                aria-label={tr('文件夹目录')}
                onScroll={() => {
                  if (outer.current) outerScroll.current = outer.current.scrollTop;
                }}
              >
                {view === 'folders' && (
                  <div className="sv2-group">
                    <div className="sv2-row">
                      <button
                        className="sv2-check"
                        aria-label={tr('所有文件夹')}
                        disabled={blocked}
                        onClick={() => {
                          setExplicitFolders(false);
                          setRange((p) => ({ ...p, folder_ids: [] }));
                        }}
                      >
                        {circle(!explicitFolders)}
                      </button>
                      <span className="sv2-name">{tr('所有文件夹')}</span>
                    </div>
                  </div>
                )}
                {orderedDirectory.map((folder, index) => {
                  const open = mode === 'manual' && expanded === folder.id,
                    { whole, mixed } = draftFolderSelection(manual, pending, folder, cachedRecords),
                    page = pages[q + '|' + folder.id],
                    next =
                      mode === 'manual' &&
                      expanded !== null &&
                      orderedDirectory.findIndex((f) => f.id === expanded) + 1 === index;
                  return (
                    <div
                      className={'sv2-group sv2-folder-group ' + (next ? 'sv2-next' : '')}
                      data-folder={folder.id}
                      key={folder.id}
                    >
                      <div className={'sv2-row sv2-folder-row ' + (open ? 'sv2-active' : '')}>
                        <button
                          className="sv2-check"
                          role="checkbox"
                          aria-label={
                            view === 'folders'
                              ? tr('范围文件夹 ') + folder.name
                              : tr('选择整个文件夹 ') + folder.name
                          }
                          aria-checked={
                            view === 'folders'
                              ? range.folder_ids.includes(folder.id)
                              : mixed
                                ? 'mixed'
                                : whole
                          }
                          aria-busy={false}
                          disabled={blocked}
                          onClick={() => {
                            if (view === 'folders') {
                              setExplicitFolders(true);
                              setRange((p) => ({
                                ...p,
                                folder_ids: p.folder_ids.includes(folder.id)
                                  ? p.folder_ids.filter((id) => id !== folder.id)
                                  : [...p.folder_ids, folder.id],
                              }));
                            } else {
                              const state = draftFolderSelection(
                                manual,
                                pendingRef.current,
                                folder,
                                recordsRef.current,
                              );
                              action({
                                type: 'toggle_folder',
                                folder_id: folder.id,
                                selected: !state.whole || state.mixed,
                              });
                            }
                          }}
                        >
                          {circle(
                            view === 'folders'
                              ? range.folder_ids.includes(folder.id)
                              : whole && !mixed,
                            view === 'folders' ? false : mixed,
                          )}
                        </button>
                        {folder.id === 'unfiled' ? <Inbox size={20} /> : <Folder size={20} />}
                        <button
                          className="sv2-disclosure"
                          disabled={blocked || view === 'folders'}
                          aria-expanded={open}
                          onClick={() => openFolder(folder.id)}
                        >
                          <span className="sv2-name" title={folder.name}>
                            {folder.name}
                          </span>
                          <small>
                            {view !== 'folders' && !pending.length && folder.selected_count > 0
                              ? folder.selected_count + '/'
                              : ''}
                            {folder.total_count}
                          </small>
                          {view !== 'folders' && (
                            <ChevronRight className={open ? 'sv2-expanded' : ''} size={16} />
                          )}
                        </button>
                      </div>
                      {open && (
                        <div
                          className="sv2-inner"
                          ref={inner}
                          style={{ height: innerHeight }}
                          tabIndex={0}
                          aria-label={folder.name + tr('内录音')}
                          onScroll={(e) =>
                            scrolls.current.set(q + '|' + folder.id, e.currentTarget.scrollTop)
                          }
                        >
                          {page?.items.map(recordRow)}
                          {page?.busy && (
                            <div className="sv2-load" role="status">
                              <LoaderCircle className="spin" size={15} />
                              {tr('正在读取录音…')}
                            </div>
                          )}
                          {page?.error && (
                            <div className="sv2-load" role="alert">
                              {tr('读取失败')}
                              <button
                                className="text-button"
                                onClick={() => void loadRecords(folder.id, !!page.items.length)}
                              >
                                {tr('重试')}
                              </button>
                            </div>
                          )}
                          {page && !page.busy && !page.error && page.next_cursor && (
                            <Sentinel
                              root={inner.current}
                              run={() => void loadRecords(folder.id, true)}
                            />
                          )}{' '}
                          {!page?.busy && !page?.error && page?.items.length === 0 && (
                            <div className="sv2-load">{tr('没有匹配录音')}</div>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
                {directoryError && (
                  <div className="sv2-state" role="alert">
                    {tr('读取文件夹失败')}
                    <button className="text-button" onClick={() => setDirectoryRetry((p) => p + 1)}>
                      {tr('重试')}
                    </button>
                  </div>
                )}
                {directoryBusy && !directory.length && (
                  <div className="sv2-state" role="status">
                    <LoaderCircle className="spin" size={16} />
                    {tr('正在读取文件夹…')}
                  </div>
                )}
                {!directoryBusy && !directoryError && !directory.length && (
                  <div className="sv2-state">{tr('没有匹配的文件夹或录音')}</div>
                )}
                {directoryCursor && !directoryBusy && !directoryError && (
                  <Sentinel root={outer.current} run={() => void moreFolders()} />
                )}
              </div>
            )}
          </div>
          <p className="sv2-hint">
            {mode === 'range'
              ? tr('后续同时符合条件的新录音也可进入范围')
              : tr('整文件夹可包含后续新录音，散选录音固定')}
          </p>
          <div
            className="sv2-error"
            role={error || emptyFolders || invalidDates ? 'alert' : undefined}
          >
            <span className="sv2-error-message">
              {view === 'dates' && dateFrom && dateTo && dateFrom > dateTo
                ? tr('结束日期不能早于开始日期')
                : emptyFolders
                  ? tr('请选择文件夹，或明确选择所有文件夹')
                  : invalidDates
                    ? tr('结束日期不能早于开始日期')
                    : error}
            </span>
            {error && (
              <>
                <button onClick={() => setPreviewRetry((p) => p + 1)}>{tr('重试预览')}</button>
                {mode === 'manual' && pending.length > 0 && (
                  <button onClick={undoPending}>{tr('撤销上一步')}</button>
                )}
              </>
            )}
          </div>
          <footer>
            <button className="sv2-summary" disabled={blocked} onClick={() => setView('selected')}>
              <strong>
                {previewBusy || currentActions.length
                  ? tr('正在计算资料…')
                  : readyPreview
                    ? tr('已选 ') + readyPreview.selected_count + tr(' 条 ›')
                    : tr('已选资料 ›')}
              </strong>
              <small title={summary}>{summary}</small>
            </button>
            <button
              className="sv2-confirm"
              onPointerDown={() => {
                if (view === 'dates' && document.activeElement instanceof HTMLInputElement)
                  document.activeElement.blur();
              }}
              disabled={
                blocked ||
                (view === 'dates' && !!dateFrom && !!dateTo && dateFrom > dateTo) ||
                (view === 'folders' && emptyFolders) ||
                (view === 'main' &&
                  (!readyPreview ||
                    previewBusy ||
                    currentActions.length > 0 ||
                    (key !== baseline.current &&
                      (!readyPreview?.can_save || previewBusy || emptyFolders || invalidDates))))
              }
              onClick={() => {
                if (view === 'dates') {
                  setRange((p) => ({ ...p, date_from: dateFrom || null, date_to: dateTo || null }));
                  main();
                } else if (view === 'folders' || view === 'selected') main();
                else void save();
              }}
            >
              {saving
                ? tr('保存中…')
                : view === 'main'
                  ? tr('应用范围')
                  : view === 'dates'
                    ? tr('确认日期')
                    : view === 'folders'
                      ? tr('确认文件夹')
                      : tr('返回选择')}
            </button>
          </footer>
        </section>
      </MobileSheet>
    </div>,
    document.body,
  );
}
