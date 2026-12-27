import { t as tr } from './i18n';
import './RecordingShareMenu.css';
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Copy, UserRoundPen, AudioLines } from 'lucide-react';
import type { PointerEvent as ReactPointerEvent, MouseEvent as ReactMouseEvent } from 'react';
import type { GroupedRow } from './transcriptGroups';
type Menu = { row: GroupedRow; left: number; top: number };
export function useTranscriptActions(
  rows: GroupedRow[],
  enabled: boolean,
  edit: (row: GroupedRow) => void,
  canEdit: (row: GroupedRow) => boolean,
  scope: string,
  remember?: {
    start: (row: GroupedRow) => void;
    available: (row: GroupedRow) => boolean;
    reason: string;
  },
) {
  const [menu, setMenu] = useState<Menu | null>(null),
    [notice, setNotice] = useState('');
  const pending = useRef<{
      id: number;
      x: number;
      y: number;
      timer: ReturnType<typeof setTimeout>;
    } | null>(null),
    suppress = useRef(false),
    pane = useRef<HTMLDivElement>(null),
    toast = useRef<ReturnType<typeof setTimeout> | undefined>(undefined),
    release = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const latest = useRef({ rows, edit, canEdit });
  latest.current = { rows, edit, canEdit };
  const cancel = () => {
    if (pending.current) clearTimeout(pending.current.timer);
    pending.current = null;
  };
  function rowAt(target: EventTarget | null) {
    if (!(target instanceof Element) || !target.closest('.utterance-text')) return;
    const article = target.closest<HTMLElement>('[data-display-key]');
    return latest.current.rows.find((row) => row.key === article?.dataset.displayKey);
  }
  function open(row: GroupedRow, target: EventTarget | null) {
    const article = (target as Element)?.closest('.utterance');
    const rect = article?.getBoundingClientRect();
    const height = remember ? 228 : 168,
      width = innerWidth <= 360 ? 224 : 260;
    const viewport = window.visualViewport;
    const topEdge = viewport?.offsetTop || 0,
      bottom = topEdge + (viewport?.height || innerHeight);
    const anchor = rect ? rect.bottom + 7 : topEdge + 100;
    setMenu({
      row,
      left: Math.max(12, Math.min((rect?.right || innerWidth) - width, innerWidth - width - 12)),
      top: Math.max(topEdge + 12, Math.min(anchor, bottom - height - 18)),
    });
  }
  useEffect(() => {
    cancel();
    setMenu(null);
    setNotice('');
    suppress.current = false;
    return () => {
      cancel();
      clearTimeout(release.current);
      clearTimeout(toast.current);
    };
  }, [scope, enabled, rows]);
  useEffect(() => {
    if (!menu) return;
    const previous = document.activeElement as HTMLElement | null;
    pane.current?.querySelector<HTMLButtonElement>('button')?.focus({ preventScroll: true });
    const close = () => {
        suppress.current = false;
        setMenu(null);
      },
      outside = (event: Event) => {
        if (!pane.current?.contains(event.target as Node)) close();
      },
      key = (event: KeyboardEvent) => {
        if (event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          close();
        }
        if (['ArrowDown', 'ArrowUp'].includes(event.key)) {
          event.preventDefault();
          const buttons = Array.from(
              pane.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') || [],
            ),
            at = buttons.indexOf(document.activeElement as HTMLButtonElement);
          buttons[
            (at + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length
          ]?.focus({ preventScroll: true });
        }
      };
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('keydown', key);
    window.addEventListener('scroll', close, true);
    window.addEventListener('resize', close);
    return () => {
      document.removeEventListener('pointerdown', outside, true);
      document.removeEventListener('keydown', key);
      window.removeEventListener('scroll', close, true);
      window.removeEventListener('resize', close);
      if (previous?.isConnected) previous.focus({ preventScroll: true });
    };
  }, [menu]);
  const handlers = {
    onPointerDownCapture: (event: ReactPointerEvent) => {
      cancel();
      clearTimeout(release.current);
      suppress.current = false;
      if (!enabled || !event.isPrimary || event.button !== 0 || event.pointerType === 'mouse')
        return;
      const row = rowAt(event.target);
      if (!row) return;
      const target = event.target;
      pending.current = {
        id: event.pointerId,
        x: event.clientX,
        y: event.clientY,
        timer: setTimeout(() => {
          pending.current = null;
          suppress.current = true;
          open(row, target);
        }, 500),
      };
    },
    onPointerMoveCapture: (event: ReactPointerEvent) => {
      const p = pending.current;
      if (
        p &&
        (p.id !== event.pointerId || Math.hypot(event.clientX - p.x, event.clientY - p.y) > 10)
      )
        cancel();
    },
    onPointerUpCapture: () => {
      cancel();
      if (suppress.current)
        release.current = setTimeout(() => {
          suppress.current = false;
        }, 400);
    },
    onPointerCancelCapture: () => {
      cancel();
      clearTimeout(release.current);
      suppress.current = false;
    },
    onClickCapture: (event: ReactMouseEvent) => {
      if (suppress.current) {
        suppress.current = false;
        event.preventDefault();
        event.stopPropagation();
      }
    },
    onContextMenu: (event: ReactMouseEvent) => {
      if (!enabled) return;
      const row = rowAt(event.target);
      if (!row) return;
      event.preventDefault();
      const touch =
        !!pending.current ||
        suppress.current ||
        (event.nativeEvent as PointerEvent).pointerType === 'touch';
      cancel();
      suppress.current = touch;
      open(row, event.target);
    },
  };
  async function copy() {
    if (!menu) return;
    try {
      await navigator.clipboard.writeText(menu.row.u.text);
      setNotice(tr('已复制本段'));
    } catch {
      setNotice(tr('复制未成功，请重试'));
    }
    setMenu(null);
    clearTimeout(toast.current);
    toast.current = setTimeout(() => setNotice(''), 2200);
  }
  const overlay = (
    <>
      {menu &&
        createPortal(
          <div
            ref={pane}
            className="transcript-context-menu ios-glass-menu"
            role="menu"
            aria-label={tr('段落操作')}
            style={{ left: menu.left, top: menu.top }}
          >
            <small>{tr('仅当前这一段')}</small>
            <button
              role="menuitem"
              disabled={!canEdit(menu.row) || menu.row.sourceIndex === null}
              onClick={() => {
                latest.current.edit(menu.row);
                setMenu(null);
              }}
            >
              <UserRoundPen size={22} />
              <span>{tr('修改说话人')}</span>
            </button>
            {remember && (
              <button
                role="menuitem"
                className="transcript-remember-action"
                disabled={!remember.available(menu.row)}
                title={remember.available(menu.row) ? tr('记住这段声音') : remember.reason}
                onClick={() => {
                  remember.start(menu.row);
                  setMenu(null);
                }}
              >
                <AudioLines size={22} />
                <span>
                  {tr('记住声纹')}
                  {!remember.available(menu.row) && (
                    <small style={{ display: 'block', fontSize: 10 }}>{remember.reason}</small>
                  )}
                </span>
              </button>
            )}
            <button role="menuitem" onClick={() => void copy()}>
              <Copy size={22} />
              <span>{tr('复制本段')}</span>
            </button>
          </div>,
          document.body,
        )}
      {notice &&
        createPortal(
          <div className="transcript-action-toast" role="status">
            {notice}
          </div>,
          document.body,
        )}
    </>
  );
  return { handlers, overlay, selectedKey: menu?.row.key };
}
