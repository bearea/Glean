import { useEffect, useRef, useState } from 'react';
import type { RefObject } from 'react';
/** Reading scroll requires a recent user gesture; seeking/layout alone cannot authorize it. */
export function usePlayerCompact(url: string, player: RefObject<HTMLAudioElement | null>) {
  const [compact, setCompact] = useState(false),
    hold = useRef(0),
    reset = useRef<() => void>(() => {});
  const expand = () => {
    hold.current = performance.now() + 900;
    reset.current();
    setCompact(false);
  };
  useEffect(() => {
    setCompact(false);
    let lastTop = 0,
      direction = 0,
      distance = 0,
      intentUntil = 0,
      expected = 0,
      touchY: number | null = null,
      dragging = false,
      controlsHeld = false;
    const wide = () => matchMedia('(min-width:1180px)').matches;
    const source = () =>
      wide()
        ? player.current?.closest('.detail-main')?.querySelector<HTMLElement>('.transcript-card') ||
          null
        : (document.scrollingElement as HTMLElement | null);
    const top = () => {
      const element = source();
      return element
        ? Math.max(0, Math.min(element.scrollTop, element.scrollHeight - element.clientHeight))
        : 0;
    };
    const baseline = () => {
      lastTop = top();
      direction = 0;
      distance = 0;
      intentUntil = 0;
      expected = 0;
    };
    reset.current = baseline;
    baseline();
    const blocked = () =>
      (!wide() && document.documentElement.classList.contains('minutes-open')) ||
      Array.from(
        document.querySelectorAll('.native-dialog-backdrop,.chat-backdrop,.global-chat-page'),
      ).some((element) => element.getClientRects().length > 0);
    const reading = (target: EventTarget | null) => {
      const element =
        target instanceof Element ? target : target instanceof Node ? target.parentElement : null;
      if (
        blocked() ||
        element?.closest(
          '.playback-bar,.transcript-timeline,.minutes-backdrop,.native-dialog-backdrop,.chat-panel,input,textarea,select,[role=dialog]',
        )
      )
        return false;
      return wide()
        ? !!element && !!source()?.contains(element)
        : !!element?.closest('.detail-main') ||
            element === document.documentElement ||
            element === document.body;
    };
    // Touch delivery, native scrolling and inertia are asynchronous. Authorize a
    // direction briefly instead of requiring their pixel deltas to match.
    const intent = (sign: number) => {
      if (controlsHeld) return;
      const focus = document.activeElement;
      if (focus instanceof HTMLElement && focus.closest('.playback-bar')) focus.blur();
      if (performance.now() > intentUntil || (expected && expected !== sign)) {
        distance = 0;
        direction = 0;
      }
      expected = sign;
      intentUntil = performance.now() + 1100;
    };
    const wheel = (event: WheelEvent) => {
      if (reading(event.target) && Math.abs(event.deltaY) > Math.abs(event.deltaX) && event.deltaY)
        intent(Math.sign(event.deltaY));
    };
    const touchStart = (event: TouchEvent) => {
      touchY = reading(event.target) ? (event.touches[0]?.clientY ?? null) : null;
    };
    const touchMove = (event: TouchEvent) => {
      if (touchY === null || !reading(event.target)) return;
      const y = event.touches[0]?.clientY;
      if (y === undefined) return;
      const delta = touchY - y;
      touchY = y;
      if (Math.abs(delta) > 1) intent(Math.sign(delta));
    };
    const key = (event: KeyboardEvent) => {
      if (
        !reading(event.target) ||
        (event.target instanceof Element &&
          event.target.closest('button,a,[contenteditable=true]')) ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey
      )
        return;
      const sign =
        ['ArrowDown', 'PageDown', 'End'].includes(event.key) ||
        (event.key === ' ' && !event.shiftKey)
          ? 1
          : ['ArrowUp', 'PageUp', 'Home'].includes(event.key) ||
              (event.key === ' ' && event.shiftKey)
            ? -1
            : 0;
      if (sign) intent(sign);
    };
    const pointer = (event: PointerEvent) => {
      controlsHeld = event.target instanceof Element && !!event.target.closest('.playback-bar');
      if (controlsHeld) {
        hold.current = performance.now() + 650;
        baseline();
        return;
      }
      const element = source();
      if (!element || !reading(event.target)) {
        baseline();
        return;
      }
      const rect = element.getBoundingClientRect();
      dragging = wide()
        ? event.clientX >= rect.right - 18
        : event.clientX >= document.documentElement.clientWidth - 18;
      if (dragging) intent(0);
    };
    const move = () => {
      if (dragging) intent(0);
    };
    const up = () => {
      dragging = false;
      controlsHeld = false;
    };
    const scroll = (event: Event) => {
      const element = source();
      if (!element) return;
      const documentScroll = event.target === document || event.target === window;
      if (wide() ? event.target !== element : !documentScroll && event.target !== element) return;
      const current = top(),
        delta = current - lastTop;
      lastTop = current;
      if (current <= 40) {
        setCompact(false);
        distance = 0;
        direction = 0;
        intentUntil = 0;
        return;
      }
      if (
        blocked() ||
        controlsHeld ||
        performance.now() > intentUntil ||
        !delta ||
        (expected && Math.sign(delta) !== expected)
      ) {
        distance = 0;
        direction = 0;
        return;
      }
      if (delta > 0 && performance.now() < hold.current) {
        distance = 0;
        direction = 0;
        return;
      }
      const sign = Math.sign(delta);
      if (sign !== direction) {
        direction = sign;
        distance = 0;
      }
      distance += Math.abs(delta);
      if (sign > 0 && distance >= 24) {
        setCompact(true);
        distance = 0;
      } else if (sign < 0 && distance >= 18) {
        setCompact(false);
        distance = 0;
      }
    };
    // Browser chrome changes the visual viewport while a finger scrolls. Only a
    // width/breakpoint change invalidates the reading coordinates; height changes
    // must not repeatedly cancel the gesture or extend the expand hold.
    let viewportWidth = innerWidth;
    const viewportLayout = () => {
      if (innerWidth === viewportWidth) return;
      viewportWidth = innerWidth;
      layout();
    };
    const layout = () => {
      baseline();
    };
    const touchEnd = () => {
      touchY = null;
    };
    const element = source(),
      body = player.current?.closest('.detail-main')?.querySelector('.transcript-body');
    const observer = new ResizeObserver((entries) => {
      // Actual transcript reflow invalidates the anchor, even during a gesture.
      // The document viewport can resize for browser chrome without text reflow.
      if (
        entries.some((entry) => entry.target === body) ||
        wide() ||
        (touchY === null && performance.now() > intentUntil)
      )
        baseline();
    });
    if (element) observer.observe(element);
    if (body && body !== element) observer.observe(body);
    const audio = player.current;
    audio?.addEventListener('seeking', layout);
    document.addEventListener('scroll', scroll, true);
    document.addEventListener('wheel', wheel, { passive: true, capture: true });
    document.addEventListener('touchstart', touchStart, { passive: true, capture: true });
    document.addEventListener('touchmove', touchMove, { passive: true, capture: true });
    document.addEventListener('keydown', key, true);
    document.addEventListener('pointerdown', pointer, true);
    document.addEventListener('pointermove', move, { passive: true });
    document.addEventListener('pointerup', up);
    document.addEventListener('touchend', touchEnd, { passive: true });
    document.addEventListener('touchcancel', touchEnd, { passive: true });
    window.addEventListener('resize', viewportLayout);
    visualViewport?.addEventListener('resize', viewportLayout);
    return () => {
      reset.current = () => {};
      observer.disconnect();
      audio?.removeEventListener('seeking', layout);
      document.removeEventListener('scroll', scroll, true);
      document.removeEventListener('wheel', wheel, true);
      document.removeEventListener('touchstart', touchStart, true);
      document.removeEventListener('touchmove', touchMove, true);
      document.removeEventListener('keydown', key, true);
      document.removeEventListener('pointerdown', pointer, true);
      document.removeEventListener('pointermove', move);
      document.removeEventListener('pointerup', up);
      document.removeEventListener('touchend', touchEnd);
      document.removeEventListener('touchcancel', touchEnd);
      window.removeEventListener('resize', viewportLayout);
      visualViewport?.removeEventListener('resize', viewportLayout);
    };
  }, [url, player]);
  return { compact, expand };
}
