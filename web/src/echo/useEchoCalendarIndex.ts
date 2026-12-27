import { t as tr } from '../i18n';
import { useEffect, useRef, useState } from 'react';
import { echoApi } from './echoApi';
import type { EchoCalendarDate } from './echoTypes';
export function useEchoCalendarIndex(
  owner: string,
  visible: boolean,
  revision: string,
  onError: (error: unknown) => void,
) {
  const cache = useRef<{
    owner: string;
    items: EchoCalendarDate[];
    at: number;
    revision: string;
  } | null>(null);
  const [view, setView] = useState<{
    owner: string;
    items: EchoCalendarDate[] | null;
    error: string;
  }>({ owner, items: null, error: '' });
  const errorRef = useRef(onError);
  errorRef.current = onError;
  useEffect(() => {
    if (!owner || !visible) return;
    let alive = true,
      controller: AbortController | null = null;
    if (cache.current?.owner !== owner) {
      cache.current = null;
      setView({ owner, items: null, error: '' });
    }
    async function load() {
      if (document.visibilityState !== 'visible' || controller) return;
      const previous = cache.current;
      if (
        previous?.owner === owner &&
        previous.revision === revision &&
        Date.now() - previous.at < 60000
      )
        return;
      const current = (controller = new AbortController());
      try {
        const result = await echoApi.calendarIndex(current.signal);
        if (!alive) return;
        if (!result.complete || !Array.isArray(result.items))
          throw new Error(tr('日期索引未完整返回'));
        cache.current = { owner, items: result.items, at: Date.now(), revision };
        setView({ owner, items: result.items, error: '' });
      } catch (error) {
        if (alive && !current.signal.aborted) {
          setView({
            owner,
            items: cache.current?.owner === owner ? cache.current.items : null,
            error: tr('日期状态暂未读取，请刷新重试'),
          });
          errorRef.current(error);
        }
      } finally {
        if (controller === current) controller = null;
      }
    }
    void load();
    const wake = () => void load(),
      timer = setInterval(wake, 60000);
    window.addEventListener('focus', wake);
    document.addEventListener('visibilitychange', wake);
    return () => {
      alive = false;
      controller?.abort();
      clearInterval(timer);
      window.removeEventListener('focus', wake);
      document.removeEventListener('visibilitychange', wake);
    };
  }, [owner, visible, revision]);
  return {
    calendarIndex: view.owner === owner ? view.items : null,
    calendarIndexError: view.owner === owner ? view.error : '',
  };
}
