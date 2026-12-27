import { t as tr } from '../i18n';
import { useEffect, useRef } from 'react';
import type { ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import MobileSheet from '../MobileSheet';
export default function EchoDialog({
  title,
  close,
  children,
  className = '',
  back = false,
  sheet = false,
}: {
  title: string;
  close: () => void;
  children: ReactNode;
  className?: string;
  back?: boolean;
  sheet?: boolean;
}) {
  const root = useRef<HTMLElement>(null),
    closeRef = useRef(close);
  closeRef.current = close;
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const shell = document.querySelector<HTMLElement>('.app-shell');
    const wasInert = shell?.inert;
    if (shell) shell.inert = true;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    root.current
      ?.querySelector<HTMLElement>('button,input,textarea,select')
      ?.focus({ preventScroll: true });
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        closeRef.current();
      }
      if (event.key === 'Tab') {
        const nodes = Array.from(
          root.current?.querySelectorAll<HTMLElement>(
            'button:not(:disabled),input:not(:disabled),textarea:not(:disabled),select:not(:disabled),a[href]',
          ) || [],
        );
        const first = nodes[0],
          last = nodes.at(-1);
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last?.focus({ preventScroll: true });
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus({ preventScroll: true });
        }
      }
    };
    document.addEventListener('keydown', key);
    return () => {
      if (shell) shell.inert = !!wasInert;
      document.body.style.overflow = overflow;
      document.removeEventListener('keydown', key);
      previous?.focus({ preventScroll: true });
    };
  }, []);
  return createPortal(
    <div
      className={'echo-overlay' + (sheet ? ' echo-sheet-overlay' : '')}
      onClick={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <MobileSheet active={back || sheet} dismiss={close}>
        <section
          ref={root}
          className={
            'echo-dialog ' + (sheet ? 'app-settings-panel echo-evidence-sheet ' : '') + className
          }
          role="dialog"
          aria-modal="true"
          aria-label={title}
        >
          <header>
            {back && (
              <button className="text-button" onClick={close}>
                {tr('返回')}
              </button>
            )}
            <h2>{title}</h2>
            <button className="icon" aria-label={tr('关闭')} onClick={close}>
              <X size={20} />
            </button>
          </header>
          <div className="echo-dialog-body ios-scroll">{children}</div>
        </section>
      </MobileSheet>
    </div>,
    document.body,
  );
}
