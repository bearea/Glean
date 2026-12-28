import { t as tr } from '../i18n';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useEchoCalendarIndex } from './useEchoCalendarIndex';
import { ApiError } from '../api';
import { echoApi, echoPollDelay, updateEchoCard } from './echoApi';
import type { EchoDay, EchoSettings } from './echoTypes';
export function useEcho(
  owner: string,
  visible: boolean,
  date: string,
  onError: (e: unknown) => void,
) {
  const [readState, setReadState] = useState<'all' | 'unread' | 'read'>('all');

  const [loadedOwner, setLoadedOwner] = useState(owner);
  const [items, setItems] = useState<EchoDay[]>([]),
    [cursor, setCursor] = useState<string | null>(null),
    [day, setDay] = useState<EchoDay | null>(null),
    [settings, setSettings] = useState<EchoSettings | null>(null),
    [loading, setLoading] = useState(false),
    [error, setError] = useState(''),
    [unread, setUnread] = useState(0),
    [revision, setRevision] = useState(0);
  const lifecycle = useRef(0),
    sequence = useRef(0),
    abort = useRef<AbortController | null>(null),
    onErrorRef = useRef(onError);
  onErrorRef.current = onError;
  const fail = useCallback((e: unknown) => {
    if (e instanceof DOMException && e.name === 'AbortError') return;
    setError(e instanceof Error ? e.message : tr('读取未完成'));
    if (e instanceof ApiError && e.status === 401) onErrorRef.current(e);
  }, []);
  useEffect(() => {
    if (!owner) return;
    const generation = ++lifecycle.current;
    setReadState('all');
    setItems([]);
    setDay(null);
    setSettings(null);
    setUnread(0);
    setLoadedOwner(owner);
    const controller = new AbortController();
    echoApi
      .settings(controller.signal)
      .then((s) => {
        if (generation === lifecycle.current) setSettings(s);
      })
      .catch((e) => {
        if (!controller.signal.aborted) fail(e);
      });
    return () => {
      lifecycle.current++;
      controller.abort();
      abort.current?.abort();
    };
  }, [owner, fail]);
  const tombstones = useRef<{ owner: string; ids: Set<string> }>({ owner, ids: new Set() });
  if (tombstones.current.owner !== owner) tombstones.current = { owner, ids: new Set() };
  const isDeleted = (id: string) => tombstones.current.ids.has(id);
  const [publication, setPublication] = useState(0),
    published = useRef({ owner, versions: new Map<string, number>() });
  useEffect(() => {
    if (loadedOwner !== owner) return;
    if (published.current.owner !== owner) published.current = { owner, versions: new Map() };
    let changed = false;
    for (const item of [...items, ...(day ? [day] : [])]) {
      const old = published.current.versions.get(item.id),
        next = item.current_revision || 0;
      if (old !== undefined && next > old) changed = true;
      published.current.versions.set(item.id, Math.max(old || 0, next));
    }
    if (changed) setPublication((value) => value + 1);
  }, [owner, loadedOwner, items, day]);
  const calendar = useEchoCalendarIndex(owner, visible, revision + ':' + publication, fail);
  const load = useCallback(
    async (more = false, _force = false) => {
      abort.current?.abort();
      const controller = (abort.current = new AbortController()),
        request = ++sequence.current,
        generation = lifecycle.current;
      setLoading(true);
      setError('');
      try {
        const list = await echoApi.list(
          more ? cursor || undefined : undefined,
          controller.signal,
          readState,
        );
        if (
          controller.signal.aborted ||
          request !== sequence.current ||
          generation !== lifecycle.current
        )
          return false;
        const value = { ...list, items: list.items.filter((item) => !isDeleted(item.id)) };
        setItems((previous) =>
          more
            ? [
                ...previous,
                ...value.items.filter((item) => !previous.some((p) => p.id === item.id)),
              ]
            : value.items,
        );
        setCursor(value.next_cursor);
        return true;
      } catch (e) {
        if (
          !controller.signal.aborted &&
          generation === lifecycle.current &&
          request === sequence.current
        )
          fail(e);
        return false;
      } finally {
        if (
          !controller.signal.aborted &&
          generation === lifecycle.current &&
          request === sequence.current
        )
          setLoading(false);
      }
    },
    [cursor, fail, readState],
  );
  const [detailLoading, setDetailLoading] = useState(false),
    [detailError, setDetailError] = useState('');
  const [detailRefresh, setDetailRefresh] = useState(0);
  const loadRef = useRef(load);
  loadRef.current = load;
  useEffect(() => {
    setDay(null);
  }, [date, owner]);
  useEffect(() => {
    if (visible) void loadRef.current();
    else {
      abort.current?.abort();
      setLoading(false);
    }
    return () => abort.current?.abort();
  }, [visible, owner, revision, readState]);
  useEffect(() => {
    if (!visible || !date || isDeleted(date)) {
      setDetailLoading(false);
      setDetailError('');
      return;
    }
    let alive = true;
    const controller = new AbortController(),
      generation = lifecycle.current;
    setDetailLoading(true);
    setDetailError('');
    echoApi
      .day(date, controller.signal)
      .then((value) => {
        if (!alive || generation !== lifecycle.current || isDeleted(value.id)) return;
        setDay(value);
        setItems((items) => items.map((card) => updateEchoCard(card, value)));
      })
      .catch((e) => {
        if (!alive || controller.signal.aborted || generation !== lifecycle.current) return;
        if (e instanceof ApiError && [403, 404, 410].includes(e.status)) setDay(null);
        setDetailError(e instanceof Error ? e.message : tr('读取未完成'));
        if (e instanceof ApiError && e.status === 401) onErrorRef.current(e);
      })
      .finally(() => {
        if (alive && generation === lifecycle.current) setDetailLoading(false);
      });
    return () => {
      alive = false;
      controller.abort();
    };
  }, [visible, date, owner, revision, detailRefresh]);
  useEffect(() => {
    if (!visible) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const wake = () => {
      if (document.visibilityState === 'visible') {
        if (date) setDetailRefresh((value) => value + 1);
        else void loadRef.current();
      }
    };
    const tick = () => {
      const delays = (date ? [day] : items)
        .map(echoPollDelay)
        .filter((value): value is 5000 | 30000 => value !== null);
      const delay = delays.length ? Math.min(...delays) : null;
      if (delay && document.visibilityState === 'visible') timer = setTimeout(wake, delay);
    };
    tick();
    document.addEventListener('visibilitychange', wake);
    window.addEventListener('focus', wake);
    window.addEventListener('online', wake);
    return () => {
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', wake);
      window.removeEventListener('focus', wake);
      window.removeEventListener('online', wake);
    };
  }, [visible, day, items, date]);
  useEffect(() => {
    if (!owner) return;
    let timer: ReturnType<typeof setTimeout> | undefined,
      controller: AbortController | null = null;
    let alive = true;
    const update = async () => {
      clearTimeout(timer);
      if (document.visibilityState !== 'visible') return;
      controller?.abort();
      controller = new AbortController();
      try {
        const value = await echoApi.unread(controller.signal);
        if (alive && !controller.signal.aborted) setUnread(value.count);
      } catch (e) {
        if (alive && !controller.signal.aborted && e instanceof ApiError && e.status === 401)
          onErrorRef.current(e);
      } finally {
        if (alive && document.visibilityState === 'visible') timer = setTimeout(update, 60000);
      }
    };
    void update();
    window.addEventListener('focus', update);
    window.addEventListener('online', update);
    document.addEventListener('visibilitychange', update);
    return () => {
      alive = false;
      clearTimeout(timer);
      controller?.abort();
      window.removeEventListener('focus', update);
      window.removeEventListener('online', update);
      document.removeEventListener('visibilitychange', update);
    };
  }, [owner]);
  const lastBadge = useRef({ owner, count: 0 });
  useEffect(() => {
    if (lastBadge.current.owner !== owner) {
      lastBadge.current = { owner, count: unread };
      return;
    }
    const previous = lastBadge.current.count;
    lastBadge.current.count = unread;
    if (visible && unread > previous) void loadRef.current();
  }, [owner, visible, unread]);
  const refresh = () => setRevision((value) => value + 1);
  const sameOwner = loadedOwner === owner;
  const [historyVersion, setHistoryVersion] = useState(0);
  return {
    readState,
    setReadState: (value: 'all' | 'unread' | 'read') => {
      if (value === readState) return;
      abort.current?.abort();
      sequence.current++;
      setItems([]);
      setCursor(null);
      setReadState(value);
    },
    ...calendar,
    calendarIndex: calendar.calendarIndex?.filter((item) => !isDeleted(item.local_date)) ?? null,
    historyVersion,
    isDeleted,
    removeDays: (ids: string[]) => {
      for (const id of ids) tombstones.current.ids.add(id);
      setItems((previous) => previous.filter((item) => !isDeleted(item.id)));
      setDay((previous) => (previous && isDeleted(previous.id) ? null : previous));
      setPublication((value) => value + 1);
    },
    invalidateHistory: () => {
      abort.current?.abort();
      sequence.current++;
      setHistoryVersion((value) => value + 1);
    },
    owner: sameOwner ? owner : '',
    items: sameOwner ? items : [],
    cursor: sameOwner ? cursor : null,
    day: sameOwner && day?.local_date === date ? day : null,
    settings: sameOwner ? settings : null,
    setSettings,
    setCursor,
    refreshIndex: () => setPublication((value) => value + 1),
    loading: date ? detailLoading : loading,
    listLoading: loading,
    listError: error,
    error: date ? detailError : error,
    unread: sameOwner ? unread : 0,
    load,
    refresh,
    fail,
    setDay,
    setUnread,
    setItems,
  };
}
