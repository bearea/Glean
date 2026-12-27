import { t as tr } from '../i18n';
import { useEffect, useRef, useState } from 'react';
import { echoApi, acknowledgeDay } from './echoApi';
import { ApiError } from '../api';
import { hasGeneratedEcho } from './echoPresentation';
import type { useEcho } from './useEcho';
export function useEchoReadSelection(
  model: ReturnType<typeof useEcho>,
  visible: boolean,
  date: string,
) {
  const [active, setActive] = useState(false),
    [selected, setSelected] = useState<Set<string>>(new Set()),
    [busy, setBusy] = useState(false),
    [message, setMessage] = useState('');
  const request = useRef<AbortController | null>(null),
    scope = useRef('');
  scope.current = JSON.stringify([model.owner, visible, date, model.readState]);
  useEffect(() => {
    request.current?.abort();
    setActive(false);
    setSelected(new Set());
    setBusy(false);
    setMessage('');
    return () => request.current?.abort();
  }, [model.owner, visible, date, model.readState]);
  const candidates = model.items.filter(hasGeneratedEcho),
    ids = candidates.map((item) => item.id),
    all = !!ids.length && ids.every((id) => selected.has(id));
  function toggle(id: string) {
    if (busy) return;
    setSelected((previous) => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
    setMessage('');
  }
  function cancel() {
    if (busy) return;
    setActive(false);
    setSelected(new Set());
    setMessage('');
  }
  async function markRead(unread = false) {
    if (busy || (request.current && !request.current.signal.aborted)) return;
    const context = scope.current,
      controller = (request.current = new AbortController()),
      stale = () => controller.signal.aborted || scope.current !== context,
      snapshot = candidates.filter((item) => selected.has(item.id));
    if (!snapshot.length) {
      request.current = null;
      return;
    }
    setBusy(true);
    setMessage('');
    const failed = new Set<string>();
    let completed = 0;
    try {
      for (let start = 0; start < snapshot.length; start += 4) {
        if (stale()) return;
        await Promise.all(
          snapshot.slice(start, start + 4).map(async (item) => {
            try {
              const value = await (unread
                ? echoApi.markUnread(item, controller.signal)
                : echoApi.read(item, controller.signal));
              if (stale()) return;
              if (!unread && value.read_revision < (item.current_revision || 0))
                throw new Error(tr('已读状态尚未确认'));
              const acknowledge = (current: typeof item) =>
                current.id === item.id
                  ? unread
                    ? { ...current, read_revision: 0, read_change_seq: 0, unread: true }
                    : acknowledgeDay(current, value.read_revision, value.read_change_seq)
                  : current;
              model.setItems((previous) => previous.map(acknowledge));
              model.setDay((previous) => (previous ? acknowledge(previous) : previous));
              completed++;
            } catch (error) {
              if (!stale()) {
                failed.add(item.id);
                if (error instanceof ApiError && error.status === 401) model.fail(error);
              }
            }
          }),
        );
      }
      if (stale()) return;
      let badgeFailed = false;
      try {
        const badge = await echoApi.unread(controller.signal);
        if (!stale()) model.setUnread(badge.count);
      } catch (error) {
        if (!stale()) {
          badgeFailed = true;
          model.fail(error);
        }
      }
      if (stale()) return;
      model.refreshIndex();
      if (!failed.size) {
        setActive(false);
        void model.load(false, true);
      }
      setSelected(failed);
      setMessage(
        failed.size
          ? tr('已标记 {0} 份，{1} 份未完成，可重试', completed, failed.size)
          : tr(
              '已将 {0} 份回响标为{1}{2}',
              completed,
              unread ? tr('未读') : tr('已读'),
              badgeFailed ? tr('，提醒状态暂未刷新') : '',
            ),
      );
    } finally {
      if (request.current === controller) {
        request.current = null;
        if (!stale()) setBusy(false);
      }
    }
  }
  async function historyAction(trash = false) {
    if (busy || (request.current && !request.current.signal.aborted)) return;
    const context = scope.current,
      controller = (request.current = new AbortController()),
      stale = () => controller.signal.aborted || scope.current !== context;
    const ids = candidates.filter((item) => selected.has(item.id)).map((item) => item.id);
    if (trash && !ids.length) {
      request.current = null;
      return;
    }
    setBusy(true);
    setMessage('');
    try {
      const result = trash
        ? await echoApi.trash(ids, crypto.randomUUID(), controller.signal)
        : await echoApi.readAll(crypto.randomUUID(), controller.signal);
      if (stale()) return;
      model.invalidateHistory();
      if (trash) {
        model.removeDays(ids);
        setActive(false);
        setSelected(new Set());
      }
      await model.load(false, true);
      if (stale()) return;
      model.refreshIndex();
      setMessage(trash ? tr('已删除 {0} 份回响', result.count) : tr('已将全部历史回响标为已读'));
    } catch (error) {
      if (!stale()) {
        model.fail(error);
        setMessage(trash ? tr('删除未完成，请重试') : tr('全部已读未完成，请重试'));
      }
    } finally {
      if (request.current === controller) {
        request.current = null;
        if (!stale()) setBusy(false);
      }
    }
  }
  return {
    active,
    selected,
    busy,
    message,
    all,
    count: candidates.filter((item) => selected.has(item.id)).length,
    canSelect: (id: string) => ids.includes(id),
    toggle,
    cancel,
    readAll: () => historyAction(),
    trash: () => historyAction(true),
    begin: () => {
      setActive(true);
      setMessage('');
    },
    toggleAll: () => {
      if (!busy) setSelected(all ? new Set() : new Set(ids));
    },
    markRead,
    markUnread: () => markRead(true),
  };
}
