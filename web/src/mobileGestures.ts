import { useLayoutEffect, useRef } from 'react';
import type { RefObject } from 'react';
import './mobileGestures.css';
const controls =
  'button:not(.word):not(.sentence-seek),a,input,textarea,select,[contenteditable=true],[role=slider],.playback-bar,.recorder-bar,.transcript-timeline,.transcript-axis,.mindmap,[data-gesture-ignore]';
const mobile = () => matchMedia('(max-width:760px)').matches;
const selection = () => !!window.getSelection()?.toString();
function overlays() {
  return Array.from(
    document.querySelectorAll<HTMLElement>(
      '[role=dialog],[role=alertdialog],[role=menu],.ios-glass-menu,details[open]',
    ),
  ).filter((el) => el.getClientRects().length > 0);
}
function sideways(target: Element, root: Element) {
  for (let el: Element | null = target; el && el !== root; el = el.parentElement) {
    const style = getComputedStyle(el);
    if (el.scrollWidth > el.clientWidth + 2 && /auto|scroll/.test(style.overflowX)) return true;
  }
  return false;
}
function scrolled(target: Element, root: Element) {
  if (root.scrollTop > 1 && root.scrollHeight > root.clientHeight + 2) return true;
  for (let el: Element | null = target; el && el !== root; el = el.parentElement) {
    const style = getComputedStyle(el);
    if (
      el.scrollHeight > el.clientHeight + 2 &&
      /auto|scroll/.test(style.overflowY) &&
      el.scrollTop > 1
    )
      return true;
  }
  return false;
}
function suppressClick(root: HTMLElement, target: Element) {
  const stop = (event: MouseEvent) => {
    if (!(event.target instanceof Node) || !target.contains(event.target)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
  };
  root.addEventListener('click', stop, true);
  setTimeout(() => root.removeEventListener('click', stop, true), 350);
}
const reduced = () => matchMedia('(prefers-reduced-motion:reduce)').matches;
const duration = () => (reduced() ? 1 : 240);
function travel(root: HTMLElement, axis: 'x' | 'y', to: number, done: () => void) {
  const from = root.style.translate || '0px 0px';
  const dest = axis === 'x' ? `${to}px 0px` : `0px ${to}px`;
  const animation = root.animate([{ translate: from }, { translate: dest }], {
    duration: duration(),
    easing: 'cubic-bezier(.22,.75,.24,1)',
    fill: 'forwards',
  });
  animation.finished.then(done).catch(() => {});
  return animation;
}
function positionWriter() {
  let frame = 0,
    pane: HTMLElement | undefined,
    value = '';
  const flush = () => {
    cancelAnimationFrame(frame);
    frame = 0;
    if (pane) pane.style.translate = value;
  };
  return {
    set: (root: HTMLElement, next: string) => {
      pane = root;
      value = next;
      if (!frame) frame = requestAnimationFrame(flush);
    },
    flush,
    cancel: () => {
      cancelAnimationFrame(frame);
      frame = 0;
      pane = undefined;
    },
  };
}
function pinFixed(root: HTMLElement) {
  const rect = root.getBoundingClientRect();
  const oldPosition = root.style.position;
  if (getComputedStyle(root).position === 'static') root.style.position = 'relative';
  const nodes = Array.from(
    root.querySelectorAll<HTMLElement>(
      '.playback-bar,.recorder-bar,.transcript-timeline,.compact-play-circle',
    ),
  );
  const saved = nodes
    .filter((el) => getComputedStyle(el).position === 'fixed')
    .map((el) => ({ el, style: el.getAttribute('style'), rect: el.getBoundingClientRect() }));
  for (const { el, rect: r } of saved) {
    Object.assign(el.style, {
      position: 'fixed',
      top: r.top - rect.top + root.scrollTop + 'px',
      left: r.left - rect.left + root.scrollLeft + 'px',
      width: r.width + 'px',
      height: r.height + 'px',
      right: 'auto',
      bottom: 'auto',
    });
  }
  return () => {
    root.style.position = oldPosition;
    for (const { el, style } of saved) {
      if (style === null) el.removeAttribute('style');
      else el.setAttribute('style', style);
    }
  };
}
export function useMobileDetailBack(enabled: boolean, back: () => void) {
  const latest = useRef({ enabled, back });
  latest.current = { enabled, back };
  const clear = useRef<() => void>(() => {});
  useLayoutEffect(() => {
    if (!enabled) clear.current();
  }, [enabled]);
  useLayoutEffect(() => {
    let g:
      | { x: number; y: number; dx: number; locked: boolean; root: HTMLElement; started: number }
      | undefined;
    const paint = positionWriter();
    let animation: Animation | undefined,
      restore: (() => void) | undefined,
      root: HTMLElement | undefined,
      settling = false,
      frame = 0;
    const reset = () => {
      paint.cancel();
      animation?.cancel();
      animation = undefined;
      cancelAnimationFrame(frame);
      restore?.();
      restore = undefined;
      if (root) {
        root.style.removeProperty('translate');
        root.style.removeProperty('will-change');
        root.style.removeProperty('visibility');
        root.classList.remove('detail-back-moving');
      }
      root = undefined;
      g = undefined;
      settling = false;
    };
    clear.current = reset;
    const bounce = () => {
      g = undefined;
      if (!root) return;
      settling = true;
      animation?.cancel();
      animation = travel(root, 'x', 0, reset);
    };
    const start = (event: TouchEvent) => {
      if (settling) return;
      g = undefined;
      const target = event.target;
      if (
        !latest.current.enabled ||
        !mobile() ||
        event.touches.length !== 1 ||
        !(target instanceof Element) ||
        selection() ||
        target.closest(controls) ||
        overlays().length
      )
        return;
      const t = event.touches[0];
      if (t.clientX < 0 || t.clientX > 32) return;
      const pane =
        target.closest<HTMLElement>('.detail-main') ||
        document.querySelector<HTMLElement>('.detail-main');
      if (
        !pane ||
        t.clientY < pane.getBoundingClientRect().top ||
        t.clientY > pane.getBoundingClientRect().bottom ||
        sideways(target, pane)
      )
        return;
      if (event.cancelable) event.preventDefault();
      g = {
        x: t.clientX,
        y: t.clientY,
        dx: 0,
        locked: false,
        root: pane,
        started: performance.now(),
      };
    };
    const move = (event: TouchEvent) => {
      if (!g || settling) return;
      if (event.touches.length !== 1 || selection() || !latest.current.enabled) {
        bounce();
        return;
      }
      const dx = event.touches[0].clientX - g.x,
        dy = event.touches[0].clientY - g.y;
      if (!g.locked) {
        if (
          (Math.abs(dy) > 12 && Math.abs(dy) >= Math.abs(dx)) ||
          dx < -12 ||
          performance.now() - g.started > 450
        ) {
          g = undefined;
          return;
        }
        if (dx > 14 && dx > Math.abs(dy) * 1.5) {
          g.locked = true;
          root = g.root;
          restore = pinFixed(root);
          root.classList.add('detail-back-moving');
          root.style.willChange = 'translate';
        } else return;
      }
      g.dx = Math.max(0, Math.min(innerWidth, dx));
      paint.set(g.root, `${g.dx}px 0px`);
      if (event.cancelable) event.preventDefault();
    };
    const end = () => {
      paint.flush();
      const value = g;
      g = undefined;
      if (!value?.locked) return;
      if (value.dx > 72 && latest.current.enabled && !selection() && !overlays().length) {
        settling = true;
        animation = travel(value.root, 'x', innerWidth + 12, () => {
          value.root.style.visibility = 'hidden';
          latest.current.back();
          frame = requestAnimationFrame(() => {
            frame = requestAnimationFrame(() => {
              if (root) reset();
            });
          });
        });
      } else bounce();
    };
    const cancel = () => {
      paint.flush();
      if (g?.locked) bounce();
      else g = undefined;
    };
    document.addEventListener('touchstart', start, { passive: false, capture: true });
    document.addEventListener('touchmove', move, { passive: false, capture: true });
    document.addEventListener('touchend', end, true);
    document.addEventListener('touchcancel', cancel, true);
    return () => {
      reset();
      document.removeEventListener('touchstart', start, true);
      document.removeEventListener('touchmove', move, true);
      document.removeEventListener('touchend', end, true);
      document.removeEventListener('touchcancel', cancel, true);
    };
  }, []);
}
export type SheetDismissOptions = {
  blocked?: boolean;
  beforeDismiss?: () => boolean | Promise<boolean>;
};
export function useMobileSheetDismiss(
  ref: RefObject<HTMLElement | null>,
  enabled: boolean,
  dismiss: () => void,
  options: SheetDismissOptions = {},
) {
  const latest = useRef({ dismiss, options });
  latest.current = { dismiss, options };
  useLayoutEffect(() => {
    const root = ref.current;
    if (!root || !enabled) return;
    let g:
        | {
            x: number;
            y: number;
            target: Element;
            locked: boolean;
            distance: number;
            started: number;
          }
        | undefined,
      animation: Animation | undefined,
      closing = false,
      disposed = false;
    const paint = positionWriter();
    const reset = () => {
      paint.cancel();
      animation?.cancel();
      animation = undefined;
      g = undefined;
      closing = false;
      root.style.removeProperty('translate');
      root.style.removeProperty('will-change');
      root.style.removeProperty('visibility');
      root.classList.remove('is-pulling');
    };
    const bounce = () => {
      g = undefined;
      closing = true;
      root.classList.remove('is-pulling');
      animation?.cancel();
      animation = travel(root, 'y', 0, reset);
    };
    const start = (event: TouchEvent) => {
      if (closing) return;
      g = undefined;
      const target = event.target;
      if (
        latest.current.options.blocked ||
        !mobile() ||
        event.touches.length !== 1 ||
        !(target instanceof Element) ||
        selection() ||
        target.closest(controls) ||
        sideways(target, root) ||
        overlays().some((el) => el !== root && !el.contains(root))
      )
        return;
      g = {
        x: event.touches[0].clientX,
        y: event.touches[0].clientY,
        target,
        locked: false,
        distance: 0,
        started: performance.now(),
      };
    };
    const move = (event: TouchEvent) => {
      if (!g || closing) return;
      if (event.touches.length !== 1 || selection() || latest.current.options.blocked) {
        bounce();
        return;
      }
      const t = event.touches[0],
        dx = t.clientX - g.x,
        dy = t.clientY - g.y;
      if (!g.locked) {
        if (
          (Math.abs(dx) > 12 && Math.abs(dx) >= Math.abs(dy)) ||
          performance.now() - g.started > 450
        ) {
          g = undefined;
          return;
        }
        if (scrolled(g.target, root) || dy < 0) {
          g.y = t.clientY;
          g.x = t.clientX;
          g.started = performance.now();
          return;
        }
        if (dy > 12 && dy > Math.abs(dx) * 1.4) {
          g.locked = true;
          root.classList.add('is-pulling');
          root.style.willChange = 'translate';
        } else return;
      }
      g.distance = Math.max(0, t.clientY - g.y);
      if (event.cancelable) event.preventDefault();
      paint.set(root, `0px ${g.distance * 0.9}px`);
    };
    const finish = () => {
      if (disposed || latest.current.options.blocked) {
        if (!disposed) bounce();
        return;
      }
      root.classList.remove('is-pulling');
      closing = true;
      animation = travel(root, 'y', root.offsetHeight + 64, () => {
        root.style.visibility = 'hidden';
        latest.current.dismiss(); /* Keep the final frame until React hides/unmounts this panel. */
      });
    };
    const end = async () => {
      paint.flush();
      if (!g?.locked) {
        g = undefined;
        return;
      }
      const value = g;
      g = undefined;
      suppressClick(root, value.target);
      if (value.distance < 90) {
        bounce();
        return;
      }
      closing = true;
      if (latest.current.options.beforeDismiss) {
        root.classList.remove('is-pulling');
        animation = travel(root, 'y', 0, () => {});
        let allowed = false;
        try {
          allowed = await latest.current.options.beforeDismiss();
        } catch {}
        if (disposed) return;
        animation?.cancel();
        root.style.translate = '0px 0px';
        if (!allowed) {
          reset();
          return;
        }
      }
      finish();
    };
    const cancel = () => {
      paint.flush();
      if (g?.locked) bounce();
      else g = undefined;
    };
    root.dataset.sheetMotion = 'true';
    root.addEventListener('touchstart', start, { passive: true });
    root.addEventListener('touchmove', move, { passive: false });
    root.addEventListener('touchend', end);
    root.addEventListener('touchcancel', cancel);
    return () => {
      disposed = true;
      reset();
      delete root.dataset.sheetMotion;
      root.removeEventListener('touchstart', start);
      root.removeEventListener('touchmove', move);
      root.removeEventListener('touchend', end);
      root.removeEventListener('touchcancel', cancel);
    };
  }, [ref, enabled]);
}
