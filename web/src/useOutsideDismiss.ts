import { useEffect, useRef } from 'react';
import type { RefObject } from 'react';
const layers: symbol[] = [];
export function useOutsideDismiss(
  open: boolean,
  container: RefObject<HTMLElement | null>,
  close: () => void,
  focus?: () => void,
) {
  const latest = useRef({ close, focus });
  latest.current = { close, focus };
  useEffect(() => {
    if (!open) return;
    const token = Symbol();
    layers.push(token);
    const top = () =>
      layers.at(-1) === token &&
      !Array.from(document.querySelectorAll('[role=alertdialog]')).some(
        (element) => element.getClientRects().length,
      );
    const dismiss = () => {
      latest.current.close();
      queueMicrotask(() => latest.current.focus?.());
    };
    const pointer = (event: PointerEvent) => {
      if (
        !top() ||
        event.composedPath().includes(container.current as EventTarget) ||
        container.current?.contains(event.target as Node)
      )
        return;
      event.preventDefault();
      event.stopImmediatePropagation();
      const target = event.target;
      const block = (click: MouseEvent) => {
        if (click.target === target) {
          click.preventDefault();
          click.stopImmediatePropagation();
        }
        document.removeEventListener('click', block, true);
        clearTimeout(timer);
      };
      document.addEventListener('click', block, true);
      const timer = setTimeout(() => document.removeEventListener('click', block, true), 500);
      dismiss();
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && top()) {
        event.preventDefault();
        event.stopImmediatePropagation();
        dismiss();
      }
    };
    document.addEventListener('pointerdown', pointer, true);
    document.addEventListener('keydown', key, true);
    return () => {
      const at = layers.indexOf(token);
      if (at >= 0) layers.splice(at, 1);
      document.removeEventListener('pointerdown', pointer, true);
      document.removeEventListener('keydown', key, true);
    };
  }, [open, container]);
}
