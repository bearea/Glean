import { t as tr } from './i18n';
import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import './PullToRefresh.css';
export default function PullToRefresh({
  children,
  refresh,
  disabled,
  label = tr('录音列表'),
}: {
  children: ReactNode;
  refresh: () => Promise<unknown>;
  disabled: boolean;
  label?: string;
}) {
  const root = useRef<HTMLDivElement>(null),
    latest = useRef({ refresh, disabled }),
    busy = useRef(false);
  latest.current = { refresh, disabled };
  const [distance, setDistance] = useState(0),
    [dragging, setDragging] = useState(false),
    [refreshing, setRefreshing] = useState(false),
    [failed, setFailed] = useState(false);
  async function run() {
    if (busy.current || latest.current.disabled) return;
    busy.current = true;
    setRefreshing(true);
    setDistance(0);
    setFailed(false);
    try {
      await latest.current.refresh();
    } catch {
      setFailed(true);
    } finally {
      busy.current = false;
      setRefreshing(false);
    }
  }
  useEffect(() => {
    const element = root.current;
    if (!element) return;
    document.documentElement.classList.add('library-pull-refresh');
    const center = () => {
      const view = window.visualViewport;
      element.style.setProperty(
        '--refresh-center-x',
        (view?.offsetLeft || 0) + (view?.width || innerWidth) / 2 + 'px',
      );
      element.style.setProperty(
        '--refresh-center-y',
        (view?.offsetTop || 0) + (view?.height || innerHeight) / 2 + 'px',
      );
    };
    center();
    window.addEventListener('resize', center);
    window.visualViewport?.addEventListener('resize', center);
    window.visualViewport?.addEventListener('scroll', center);
    let gesture: { x: number; y: number; dy: number; vertical: boolean } | null = null;
    const cancel = () => {
      gesture = null;
      setDragging(false);
      setDistance(0);
    };
    const start = (event: TouchEvent) => {
      cancel();
      if (
        !matchMedia('(max-width:760px)').matches ||
        busy.current ||
        latest.current.disabled ||
        scrollY > 1 ||
        event.touches.length !== 1 ||
        (event.target as Element).closest(
          'input,textarea,select,[contenteditable],.section-heading,[role=dialog],.swipe-delete-action',
        )
      )
        return;
      const p = event.touches[0];
      gesture = { x: p.clientX, y: p.clientY, dy: 0, vertical: false };
    };
    const move = (event: TouchEvent) => {
      if (!gesture) return;
      if (event.touches.length !== 1 || busy.current || latest.current.disabled || scrollY > 1) {
        cancel();
        return;
      }
      const point = event.touches[0],
        dx = point.clientX - gesture.x,
        dy = point.clientY - gesture.y;
      if (!gesture.vertical) {
        if (Math.max(Math.abs(dx), Math.abs(dy)) < 8) return;
        if (dy <= 0 || dy < Math.abs(dx) * 1.2) {
          cancel();
          return;
        }
        gesture.vertical = true;
        setDragging(true);
        setFailed(false);
      }
      gesture.dy = Math.max(0, dy);
      if (event.cancelable) event.preventDefault();
      // Only the list follows the finger; the fixed viewport spinner is its sibling.
      setDistance(88 * (1 - Math.exp(-gesture.dy / 160)));
    };
    const end = () => {
      const trigger = gesture?.vertical && gesture.dy >= 72;
      cancel();
      if (trigger) void run();
    };
    element.addEventListener('touchstart', start, { passive: true });
    element.addEventListener('touchmove', move, { passive: false });
    element.addEventListener('touchend', end, { passive: true });
    element.addEventListener('touchcancel', cancel, { passive: true });
    return () => {
      document.documentElement.classList.remove('library-pull-refresh');
      window.removeEventListener('resize', center);
      window.visualViewport?.removeEventListener('resize', center);
      window.visualViewport?.removeEventListener('scroll', center);
      element.removeEventListener('touchstart', start);
      element.removeEventListener('touchmove', move);
      element.removeEventListener('touchend', end);
      element.removeEventListener('touchcancel', cancel);
    };
  }, []);
  return (
    <div ref={root} className="pull-refresh-library" aria-busy={refreshing}>
      {(distance > 0 || refreshing) && (
        <div
          className="pull-refresh-indicator"
          style={{ opacity: refreshing ? 1 : Math.min(1, distance / 24) }}
          role="status"
          aria-label={
            refreshing
              ? tr('正在刷新') + label
              : distance >= 88 * (1 - Math.exp(-72 / 160))
                ? tr('松开刷新')
                : tr('下拉刷新')
          }
        >
          <span className="ios-refresh-spinner" aria-hidden="true">
            {Array.from({ length: 12 }, (_, i) => (
              <i
                key={i}
                style={{ transform: `rotate(${i * 30}deg)`, animationDelay: `${-1 + i / 12}s` }}
              />
            ))}
          </span>
        </div>
      )}
      <button
        className="keyboard-library-refresh"
        aria-label={tr('键盘刷新') + label}
        aria-keyshortcuts="Alt+R"
        onClick={() => void run()}
        onKeyDown={(event) => {
          if (event.altKey && event.key.toLowerCase() === 'r') {
            event.preventDefault();
            void run();
          }
        }}
      >
        {tr('刷新')}
        {label}
      </button>
      <div className="pull-refresh-error" role="alert" hidden={!failed}>
        <span>{tr('刷新失败，列表已保留')}</span>
        <button className="text-button" onClick={() => void run()}>
          {tr('重试刷新')}
        </button>
      </div>
      <div
        className={'pull-refresh-content' + (dragging ? ' is-dragging' : '')}
        style={{ transform: distance > 0 ? `translate3d(0,${distance}px,0)` : undefined }}
      >
        {children}
      </div>
    </div>
  );
}
