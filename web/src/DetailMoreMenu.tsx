import { t as tr } from './i18n';
import { useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { MoreHorizontal } from 'lucide-react';
import { useOutsideDismiss } from './useOutsideDismiss';
export default function DetailMoreMenu({ children }: { children: ReactNode }) {
  const pane = useRef<HTMLDetailsElement>(null),
    [open, setOpen] = useState(false);
  const close = () => {
    if (pane.current) pane.current.open = false;
    setOpen(false);
  };
  useOutsideDismiss(open, pane, close, () =>
    pane.current?.querySelector('summary')?.focus({ preventScroll: true }),
  );
  return (
    <details
      className="detail-more"
      ref={pane}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className="icon" aria-label={tr('更多录音操作')}>
        <MoreHorizontal size={21} />
      </summary>
      <div
        onClick={(event) => {
          if ((event.target as Element).closest('button,a')) close();
        }}
      >
        {children}
      </div>
    </details>
  );
}
