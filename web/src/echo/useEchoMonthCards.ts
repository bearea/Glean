import { startTransition, useCallback, useEffect, useMemo, useRef } from 'react';
import { ApiError } from '../api';
import { echoApi, acknowledgeDay } from './echoApi';
import type { EchoDay } from './echoTypes';
import { useEcho } from './useEcho';
// Fetching cards is background work and never controls the calendar's local track.
export function useEchoMonthCards(model: ReturnType<typeof useEcho>, visible: boolean) {
  const signatures = useMemo(() => {
    const map = new Map<string, string>();
    for (const day of model.calendarIndex || []) {
      if (day.has_echo) {
        const month = day.local_date.slice(0, 7);
        map.set(
          month,
          (map.get(month) || '') +
            day.local_date +
            ':' +
            day.current_revision +
            ':' +
            Number(day.has_update) +
            ':' +
            Number(day.unread) +
            ';',
        );
      }
    }
    return map;
  }, [model.calendarIndex]);
  const latest = useRef({ model, visible, signatures });
  latest.current = { model, visible, signatures };
  const cache = useRef(new Map<string, { signature: string; items: EchoDay[] }>()),
    queue = useRef<string[]>([]),
    inflight = useRef(new Map<string, AbortController>()),
    focused = useRef<string[]>([]),
    alive = useRef(true),
    pump = useRef<() => void>(() => {});
  function merge(items: EchoDay[], fresh = false) {
    startTransition(() =>
      latest.current.model.setItems((previous) => {
        const values = new Map(previous.map((item) => [item.id, item]));
        let changed = false;
        for (const item of items) {
          if (latest.current.model.isDeleted(item.id)) continue;
          const old = values.get(item.id);
          if (!old || fresh) {
            values.set(
              item.id,
              old
                ? (old.current_revision || 0) > (item.current_revision || 0)
                  ? old
                  : acknowledgeDay(item, old.read_revision, old.read_change_seq)
                : item,
            );
            changed = true;
          }
        }
        return changed
          ? [...values.values()].sort((a, b) => b.local_date.localeCompare(a.local_date))
          : previous;
      }),
    );
  }
  pump.current = () => {
    const state = latest.current;
    if (!alive.current || !state.visible || !state.model.calendarIndex) return;
    while (inflight.current.size < 2 && queue.current.length) {
      const month = queue.current.shift()!,
        signature = state.signatures.get(month) || '';
      if (inflight.current.has(month)) continue;
      const cached = cache.current.get(month);
      if (cached?.signature === signature) {
        merge(cached.items);
        continue;
      }
      if (!signature) {
        cache.current.set(month, { signature, items: [] });
        continue;
      }
      const controller = new AbortController();
      inflight.current.set(month, controller);
      echoApi
        .monthCards(month, controller.signal)
        .then((result) => {
          if (!alive.current || controller.signal.aborted) return;
          cache.current.set(month, { signature, items: result.items });
          merge(result.items, true);
        })
        .catch((error) => {
          if (!controller.signal.aborted && error instanceof ApiError && error.status === 401)
            latest.current.model.fail(error);
        })
        .finally(() => {
          if (inflight.current.get(month) === controller) inflight.current.delete(month);
          pump.current();
        });
    }
  };
  const prefetch = useCallback((months: string[]) => {
    focused.current = months;
    for (const month of months)
      if (!queue.current.includes(month) && !inflight.current.has(month)) queue.current.push(month);
    pump.current();
  }, []);
  useEffect(() => {
    for (const controller of inflight.current.values()) controller.abort();
    inflight.current.clear();
    cache.current.clear();
    queue.current = [];
  }, [model.historyVersion, model.owner]);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      for (const controller of inflight.current.values()) controller.abort();
      inflight.current.clear();
      queue.current = [];
    };
  }, []);
  useEffect(() => {
    if (visible) prefetch(focused.current);
    else {
      for (const controller of inflight.current.values()) controller.abort();
      inflight.current.clear();
      queue.current = [];
    }
  }, [visible, signatures, prefetch]);
  useEffect(() => {
    if (visible) prefetch(focused.current);
  }, [model.items, visible, prefetch]);
  return prefetch;
}
