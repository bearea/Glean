import { t as tr } from './i18n';
import { useEffect, useRef, useState } from 'react';
import type { ReactNode, PointerEvent } from 'react';
import { Trash2 } from 'lucide-react';
import './SwipeRow.css';
export default function SwipeRow({
  id,
  label,
  children,
  remove,
  disabled = false,
  hideDelete = false,
  className = '',
}: {
  id: string;
  label: string;
  children: ReactNode;
  remove: () => void;
  disabled?: boolean;
  hideDelete?: boolean;
  className?: string;
}) {
  const [open, setOpen] = useState(false),
    root = useRef<HTMLDivElement>(null),
    gesture = useRef<{
      x: number;
      y: number;
      initial: boolean;
      horizontal: boolean;
      dx: number;
    } | null>(null),
    suppress = useRef(false);
  useEffect(() => {
    const other = (event: Event) => {
      if ((event as CustomEvent).detail !== id) setOpen(false);
    };
    const outside = (event: globalThis.PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    const scroll = () => setOpen(false);
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    window.addEventListener('glean:swipe-open', other);
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('scroll', scroll, true);
    document.addEventListener('keydown', key);
    return () => {
      window.removeEventListener('glean:swipe-open', other);
      document.removeEventListener('pointerdown', outside, true);
      document.removeEventListener('scroll', scroll, true);
      document.removeEventListener('keydown', key);
    };
  }, [id]);
  useEffect(() => {
    if (disabled) setOpen(false);
  }, [disabled]);
  function reveal(value: boolean) {
    setOpen(value);
    if (value) window.dispatchEvent(new CustomEvent('glean:swipe-open', { detail: id }));
  }
  function down(event: PointerEvent) {
    if (
      disabled ||
      event.pointerType === 'mouse' ||
      event.button !== 0 ||
      (event.target as Element).closest('.swipe-delete-action')
    )
      return;
    suppress.current = false;
    gesture.current = {
      x: event.clientX,
      y: event.clientY,
      initial: open,
      horizontal: false,
      dx: 0,
    };
  }
  function move(event: PointerEvent) {
    const g = gesture.current;
    if (!g) return;
    const dx = event.clientX - g.x,
      dy = event.clientY - g.y;
    if (!g.horizontal) {
      if (Math.abs(dy) > 10 && Math.abs(dy) >= Math.abs(dx)) {
        gesture.current = null;
        setOpen(false);
        return;
      }
      if (Math.abs(dx) > 12 && Math.abs(dx) > Math.abs(dy) * 1.2) {
        g.horizontal = true;
        suppress.current = true;
        event.currentTarget.setPointerCapture(event.pointerId);
      } else return;
    }
    g.dx = dx;
    event.preventDefault();
  }
  function up() {
    const g = gesture.current;
    gesture.current = null;
    if (!g?.horizontal) return;
    reveal(g.dx < -30 ? true : g.dx > 30 ? false : g.initial);
  }
  return (
    <div
      ref={root}
      className={'swipe-row ' + className + (open ? ' is-open' : '')}
      data-swipe-id={id}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={up}
      onPointerCancel={() => {
        gesture.current = null;
      }}
      onClickCapture={(event) => {
        if ((event.target as Element).closest('.swipe-delete-action')) return;
        if (suppress.current) {
          suppress.current = false;
          event.preventDefault();
          event.stopPropagation();
        } else if (open) {
          reveal(false);
          event.preventDefault();
          event.stopPropagation();
        }
      }}
    >
      <div className="swipe-content">{children}</div>
      {!hideDelete && (
        <button
          className="swipe-delete-action"
          aria-label={tr('删除 ') + label}
          title={tr('删除 ') + label}
          disabled={disabled}
          onFocus={() => {
            if (matchMedia('(max-width:760px)').matches && !disabled) reveal(true);
          }}
          onClick={(event) => {
            event.stopPropagation();
            reveal(false);
            remove();
          }}
        >
          <Trash2 size={18} />
          <span>{tr('删除')}</span>
        </button>
      )}
    </div>
  );
}
