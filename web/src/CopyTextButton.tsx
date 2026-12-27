import { t as tr } from './i18n';
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Copy } from 'lucide-react';

function legacyCopy(text: string): boolean {
  const focus = document.activeElement as HTMLElement | null;
  const selection = window.getSelection();
  const ranges = selection
    ? Array.from({ length: selection.rangeCount }, (_, i) => selection.getRangeAt(i).cloneRange())
    : [];
  const input =
    focus instanceof HTMLInputElement || focus instanceof HTMLTextAreaElement ? focus : null;
  const inputRange = input
    ? { start: input.selectionStart, end: input.selectionEnd, direction: input.selectionDirection }
    : null;
  const positions: Array<{ element: Element; x: number; y: number }> = [];
  for (let element = focus; element; element = element.parentElement)
    positions.push({ element, x: element.scrollLeft, y: element.scrollTop });
  const x = window.scrollX,
    y = window.scrollY;
  const field = document.createElement('textarea');
  field.value = text;
  field.readOnly = true;
  field.tabIndex = -1;
  field.style.cssText = 'position:fixed;left:-10000px;top:0;opacity:0;font-size:16px';
  (focus?.closest('dialog[open]') || document.body).append(field);
  try {
    field.focus({ preventScroll: true });
    field.select();
    return document.execCommand('copy');
  } catch {
    return false;
  } finally {
    field.remove();
    focus?.focus({ preventScroll: true });
    if (selection) {
      selection.removeAllRanges();
      ranges.forEach((range) => selection.addRange(range));
    }
    if (input && inputRange && inputRange.start !== null && inputRange.end !== null)
      try {
        input.setSelectionRange(
          inputRange.start,
          inputRange.end,
          inputRange.direction || undefined,
        );
      } catch {
        /* Non-text input. */
      }
    positions.forEach(({ element, x, y }) => {
      element.scrollLeft = x;
      element.scrollTop = y;
    });
    window.scrollTo({ left: x, top: y, behavior: 'instant' });
  }
}

export default function CopyTextButton({
  text,
  iconOnly = false,
  label = tr('复制'),
  disabled = false,
  iconSize,
  className = '',
}: {
  text: string;
  iconOnly?: boolean;
  label?: string;
  disabled?: boolean;
  iconSize?: number;
  className?: string;
}) {
  const [copied, setCopied] = useState(false);
  const [manualText, setManualText] = useState<string | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const current = useRef(true),
    attempt = useRef(0);
  useEffect(() => {
    current.current = true;
    return () => {
      current.current = false;
      clearTimeout(timer.current);
    };
  }, []);
  useEffect(() => {
    const pane = dialog.current;
    if (!pane || pane.open) return;
    pane.showModal();
    field.current?.select();
  }, [manualText]);

  function copy() {
    const id = ++attempt.current;
    clearTimeout(timer.current);
    setCopied(false);
    const finish = (success: boolean) => {
      if (!current.current || id !== attempt.current) return;
      if (!success) {
        setManualText(text);
        return;
      }
      setCopied(true);
      timer.current = setTimeout(() => setCopied(false), 1800);
    };
    const fallback = () => {
      if (current.current && id === attempt.current) finish(legacyCopy(text));
    };
    const policy = (
      document as Document & { featurePolicy?: { allowsFeature: (feature: string) => boolean } }
    ).featurePolicy;
    // Embedded Chromium may expose the API while the frame policy denies writes.
    try {
      if (navigator.clipboard?.writeText && policy?.allowsFeature('clipboard-write') !== false) {
        void navigator.clipboard.writeText(text).then(() => finish(true), fallback);
        return;
      }
    } catch {
      /* The browser may reject synchronously while checking clipboard access. */
    }
    fallback();
  }
  return (
    <>
      <button
        type="button"
        className={
          (iconOnly ? 'icon minutes-copy-button' : 'detail-copy-button') +
          (className ? ' ' + className : '')
        }
        aria-label={label}
        title={label}
        disabled={disabled}
        onClick={copy}
      >
        <Copy size={iconSize ?? (iconOnly ? 19 : 14)} strokeWidth={1.7} />
        {!iconOnly && tr('复制')}
      </button>
      {copied && (
        <div className="detail-copy-toast" role="status">
          {tr('已复制')}
        </div>
      )}
      {manualText !== null &&
        createPortal(
          <dialog
            className="manual-copy-dialog"
            ref={dialog}
            aria-label={tr('手动复制')}
            onClose={() => setManualText(null)}
          >
            <p>{tr('请使用系统的复制命令复制已选中的文本。')}</p>
            <textarea
              ref={field}
              value={manualText}
              readOnly
              rows={8}
              aria-label={tr('待复制的文本')}
            />
            <form method="dialog">
              <button className="button light">{tr('关闭')}</button>
            </form>
          </dialog>,
          document.body,
        )}
    </>
  );
}
