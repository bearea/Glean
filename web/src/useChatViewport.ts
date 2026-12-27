import { useLayoutEffect } from 'react';
import type { RefObject } from 'react';

const editable = (element: Element | null): element is HTMLElement =>
  !!element?.matches('input,textarea,[contenteditable=true]');
const surfaces = new Set<HTMLElement>();
let restorePage: (() => void) | null = null,
  anchorPage = () => {};

/** The document owns background scroll; a chat surface never compensates for document pan. */
function lockPage(root: HTMLElement) {
  if (!surfaces.size) {
    const html = document.documentElement,
      body = document.body,
      x = scrollX,
      y = scrollY;
    const before = { htmlOverflow: html.style.overflow, bodyOverflow: body.style.overflow };
    html.style.overflow = 'hidden';
    body.style.overflow = 'hidden';
    let anchoring = false;
    anchorPage = () => {
      const active = document.activeElement;
      if (
        anchoring ||
        (editable(active) && ![...surfaces].some((surface) => surface.contains(active)))
      )
        return;
      if (scrollX !== x || scrollY !== y) {
        anchoring = true;
        window.scrollTo({ left: x, top: y, behavior: 'instant' });
        anchoring = false;
      }
    };
    restorePage = () => {
      html.style.overflow = before.htmlOverflow;
      body.style.overflow = before.bodyOverflow;
      window.scrollTo({ left: x, top: y, behavior: 'instant' });
    };
    window.addEventListener('scroll', anchorPage, { passive: true });
  }
  surfaces.add(root);
  return {
    anchor: () => anchorPage(),
    release: () => {
      if (!surfaces.delete(root) || surfaces.size) return;
      window.removeEventListener('scroll', anchorPage);
      restorePage?.();
      restorePage = null;
      anchorPage = () => {};
    },
  };
}

/** A stable CSS layout frame; VisualViewport moves only the composer, never its background. */
export function useChatViewport(ref: RefObject<HTMLElement | null>, enabled: boolean) {
  useLayoutEffect(() => {
    const root = ref.current;
    if (!enabled || !root) return;
    const lock = lockPage(root),
      viewport = window.visualViewport,
      property = '--chat-keyboard-gap',
      frameProperty = '--chat-layout-height';
    const before = root.style.getPropertyValue(property),
      beforeFrame = root.style.getPropertyValue(frameProperty),
      previousKeyboard = root.getAttribute('data-keyboard-open');
    // CSS supplies the layout frame. Freeze it while editing so resize-content keyboards cannot shrink the background.
    const layout = document.createElement('div');
    layout.setAttribute('aria-hidden', 'true');
    layout.style.cssText =
      'position:fixed;top:0;left:0;width:0;height:100dvh;visibility:hidden;pointer-events:none';
    document.body.append(layout);
    let raf = 0,
      updating = false,
      inputFrame: number | null = null,
      frameWidth = innerWidth;
    const update = () => {
      if (updating) return;
      updating = true;
      try {
        const ownsInput = editable(document.activeElement) && root.contains(document.activeElement);
        lock.anchor();
        if (ownsInput) {
          if (inputFrame === null || frameWidth !== innerWidth) {
            inputFrame = layout.getBoundingClientRect().height;
            frameWidth = innerWidth;
          }
          root.style.setProperty(frameProperty, inputFrame + 'px');
        } else {
          inputFrame = null;
          root.style.removeProperty(frameProperty);
        }
        const gap =
          ownsInput && viewport
            ? Math.max(
                0,
                root.getBoundingClientRect().bottom - viewport.height - viewport.offsetTop,
              )
            : 0;
        root.style.setProperty(property, gap + 'px');
        root.setAttribute('data-keyboard-open', String(gap > 1));
        // Only the message pane may follow new available space; the layout frame never moves.
        for (const pane of root.querySelectorAll<HTMLElement>('.chat-messages'))
          if (pane.getClientRects().length) pane.dispatchEvent(new Event('glean:composer-layout'));
      } finally {
        updating = false;
      }
    };
    // A single follow-up reads metrics after the event; no focus polling or settling timers.
    const refresh = () => {
      update();
      if (!raf)
        raf = requestAnimationFrame(() => {
          raf = 0;
          update();
        });
    };
    const focus = (event: Event) => {
      if (root.contains(event.target as Node)) refresh();
    };
    update();
    viewport?.addEventListener('resize', refresh);
    viewport?.addEventListener('scroll', refresh);
    window.addEventListener('resize', refresh);
    window.addEventListener('orientationchange', refresh);
    window.addEventListener('pageshow', refresh);
    document.addEventListener('focusin', focus, true);
    document.addEventListener('focusout', focus, true);
    document.addEventListener('pointerdown', focus, true);
    return () => {
      viewport?.removeEventListener('resize', refresh);
      viewport?.removeEventListener('scroll', refresh);
      window.removeEventListener('resize', refresh);
      window.removeEventListener('orientationchange', refresh);
      window.removeEventListener('pageshow', refresh);
      document.removeEventListener('focusin', focus, true);
      document.removeEventListener('focusout', focus, true);
      document.removeEventListener('pointerdown', focus, true);
      cancelAnimationFrame(raf);
      if (root.contains(document.activeElement)) (document.activeElement as HTMLElement)?.blur();
      if (before) root.style.setProperty(property, before);
      else root.style.removeProperty(property);
      if (beforeFrame) root.style.setProperty(frameProperty, beforeFrame);
      else root.style.removeProperty(frameProperty);
      if (previousKeyboard === null) root.removeAttribute('data-keyboard-open');
      else root.setAttribute('data-keyboard-open', previousKeyboard);
      layout.remove();
      lock.release();
    };
  }, [ref, enabled]);
}
