import { t as tr } from './i18n';
import { useEffect, useRef, useState } from 'react';
type Options = {
  title: string;
  body?: string;
  value?: string;
  confirmText?: string;
  danger?: boolean;
  maxLength?: number;
};
type Pending = Options & { resolve: (value: string | null) => void; id: number };
export function useNativeDialog() {
  const [pending, setPending] = useState<Pending | null>(null),
    sequence = useRef(0),
    current = useRef<Pending | null>(null);
  current.current = pending;
  useEffect(() => () => current.current?.resolve(null), []);
  const ask = (options: Options) =>
    new Promise<string | null>((resolve) => {
      current.current?.resolve(null);
      const next = { ...options, resolve, id: ++sequence.current };
      current.current = next;
      setPending(next);
    });
  const dialog = pending ? (
    <Dialog
      key={pending.id}
      options={pending}
      finish={(value) => {
        pending.resolve(value);
        setPending(null);
      }}
    />
  ) : null;
  return {
    dialog,
    cancel: () => {
      current.current?.resolve(null);
      current.current = null;
      setPending(null);
    },
    prompt: ask,
    confirm: async (options: Options) => (await ask(options)) !== null,
  };
}
function Dialog({ options, finish }: { options: Options; finish: (value: string | null) => void }) {
  const [value, setValue] = useState(options.value || ''),
    pane = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const focusable = () =>
      Array.from(pane.current?.querySelectorAll<HTMLElement>('input,button') || []);
    focusable()[0]?.focus({ preventScroll: true });
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopImmediatePropagation();
        finish(null);
      }
      if (event.key === 'Tab') {
        const controls = focusable(),
          first = controls[0],
          last = controls.at(-1);
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          event.stopImmediatePropagation();
          last?.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          event.stopImmediatePropagation();
          first?.focus();
        }
      }
    };
    document.addEventListener('keydown', key, true);
    return () => {
      document.removeEventListener('keydown', key, true);
      previous?.focus({ preventScroll: true });
    };
  }, []);
  return (
    <div className="native-dialog-backdrop">
      <div
        className="native-dialog"
        ref={pane}
        role="alertdialog"
        aria-modal="true"
        aria-label={options.title}
      >
        <div>
          <h3>{options.title}</h3>
          {options.body && <p>{options.body}</p>}
          {options.value !== undefined && (
            <input
              aria-label={options.title}
              autoComplete="off"
              value={value}
              maxLength={options.maxLength || 100}
              onChange={(event) => setValue(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && value.trim()) finish(value.trim());
              }}
            />
          )}
        </div>
        <footer>
          <button onClick={() => finish(null)}>{tr('取消')}</button>
          <button
            className={options.danger ? 'danger' : ''}
            disabled={options.value !== undefined && !value.trim()}
            onClick={() => finish(options.value !== undefined ? value.trim() : 'confirmed')}
          >
            {options.confirmText || tr('确定')}
          </button>
        </footer>
      </div>
    </div>
  );
}
