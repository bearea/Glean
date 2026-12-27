import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError, request } from './api';
export type FolderRun = {
  run_id: string | null;
  status: string;
  total: number;
  completed: number;
  failed: number;
  total_recordings?: number;
  archived?: number;
  unclassified?: number;
  unclassified_reasons?: Record<string, number>;
  pending?: number;
  complete?: boolean;
  pending_reasons?: Record<string, number>;
};
export const organizationActive = (run: FolderRun | null | undefined) =>
  !!run && ['queued', 'running', 'generating', 'processing'].includes(run.status);
export function useFolderOrganization(
  owner: string | null,
  onChange: (finished: boolean) => void,
  onError: (error: unknown) => void,
) {
  const [state, setState] = useState<{
    owner: string | null;
    run: FolderRun | null;
    checking: boolean;
  }>({ owner: null, run: null, checking: false });
  const callbacks = useRef({ onChange, onError });
  callbacks.current = { onChange, onError };
  const ownerRef = useRef(owner);
  ownerRef.current = owner;
  const controls = useRef<{ refresh: () => void; accept: (run: FolderRun) => void } | null>(null);
  useEffect(() => {
    setState({ owner, run: null, checking: !!owner });
    if (!owner) return;
    let stopped = false,
      sequence = 0,
      timer: ReturnType<typeof setTimeout> | undefined,
      controller: AbortController | undefined,
      previous: FolderRun | null = null;
    const apply = (run: FolderRun) => {
      const changed = JSON.stringify(run) !== JSON.stringify(previous),
        prior = previous;
      if (!changed) return;
      previous = run;
      setState({ owner, run, checking: false });
      const signature = (v: FolderRun | null) =>
        v ? `${v.run_id}:${v.status}:${v.total}:${v.completed}:${v.failed}` : '';
      if (signature(prior) !== signature(run))
        callbacks.current.onChange(
          !!prior &&
            !organizationActive(run) &&
            (organizationActive(prior) ||
              prior.run_id !== run.run_id ||
              prior.completed !== run.completed),
        );
    };
    const poll = async () => {
      clearTimeout(timer);
      controller?.abort();
      const ticket = ++sequence;
      controller = new AbortController();
      if (document.hidden) {
        timer = setTimeout(() => void poll(), 8000);
        return;
      }
      try {
        const run = await request<FolderRun>('/api/folders/organize', {
          signal: controller.signal,
        });
        if (stopped || ticket !== sequence || ownerRef.current !== owner) return;
        if (typeof run.status === 'string') apply(run);
      } catch (error) {
        if (stopped || ticket !== sequence || ownerRef.current !== owner) return;
        if (error instanceof ApiError && error.status === 401) {
          callbacks.current.onError(error);
          return;
        }
      } finally {
        if (!stopped && ticket === sequence && ownerRef.current === owner) {
          setState((value) =>
            value.owner === owner && value.checking ? { ...value, checking: false } : value,
          );
          timer = setTimeout(() => void poll(), organizationActive(previous) ? 1500 : 6000);
        }
      }
    };
    controls.current = {
      refresh: () => void poll(),
      accept: (run) => {
        ++sequence;
        controller?.abort();
        clearTimeout(timer);
        apply(run);
        timer = setTimeout(() => void poll(), organizationActive(run) ? 1000 : 6000);
      },
    };
    const visible = () => {
      if (!document.hidden) void poll();
    };
    document.addEventListener('visibilitychange', visible);
    void poll();
    return () => {
      stopped = true;
      ++sequence;
      clearTimeout(timer);
      controller?.abort();
      controls.current = null;
      document.removeEventListener('visibilitychange', visible);
    };
  }, [owner]);
  const refresh = useCallback(() => {
    if (ownerRef.current === owner) {
      setState((value) => (value.owner === owner ? { ...value, checking: true } : value));
      controls.current?.refresh();
    }
  }, [owner]);
  const accept = useCallback(
    (run: FolderRun) => {
      if (ownerRef.current === owner) controls.current?.accept(run);
    },
    [owner],
  );
  const run = state.owner === owner ? state.run : null;
  return {
    run,
    checking: state.owner === owner ? state.checking : !!owner,
    active: organizationActive(run),
    refresh,
    accept,
  };
}
