import type { LiveTranscriptContinuity } from './liveTranscriptLayout';
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

/** Streaming follows only while the reader has not asked to read earlier text. */
export function useLiveTranscriptFollow(
  live: boolean,
  version: number | undefined,
  text: string | undefined,
  visibleTail?: string,
  scope?: string,
  canonicalTail?: string,
  continuity?: LiveTranscriptContinuity,
  preserveUpdate = false,
  readingCorrection?: { current: (() => void) | null },
) {
  const bottom = useRef<HTMLDivElement>(null);
  const [following, setFollowing] = useState(true);
  const active = useRef(true);
  const saved =
    continuity?.geometry && continuity.geometry.scope === scope ? continuity.geometry : undefined;
  const floor = useRef(saved?.floor || 0);
  const leading = useRef(saved?.leading || 0);
  const naturalPeak = useRef(saved?.naturalPeak || 0);
  const previousAnchor = useRef<number | undefined>(saved?.anchor);
  const wasLive = useRef(saved?.wasLive || false);
  const tailSlot = useRef<{ node: HTMLElement; height: number; canonical?: string } | null>(null);
  const previousScope = useRef(scope);
  const acknowledgeScroll = useRef<() => void>(() => {});
  const stop = useCallback(() => {
    active.current = false;
    setFollowing(false);
  }, []);
  // A single owner scrolls just enough to reveal actual text, never the reserve.
  const reveal = useCallback(() => {
    const end = bottom.current,
      body = end?.parentElement;
    if (!end || !body) return;
    const texts = body.querySelectorAll<HTMLElement>(
      '.utterance-text,.transcript-full-text,[data-live-empty]',
    );
    const latest = texts.item(texts.length - 1);
    if (!latest) return;
    let target = latest.getBoundingClientRect().bottom;
    const walker = document.createTreeWalker(latest, NodeFilter.SHOW_TEXT);
    let last: Text | null = null;
    while (walker.nextNode())
      if (walker.currentNode.textContent?.trim()) last = walker.currentNode as Text;
    if (last) {
      const range = document.createRange();
      range.setStart(last, Math.max(0, last.length - 1));
      range.setEnd(last, last.length);
      target = range.getBoundingClientRect().bottom;
    }
    let owner: HTMLElement | null = body;
    while (owner && !/auto|scroll|overlay/.test(getComputedStyle(owner).overflowY))
      owner = owner.parentElement;
    const viewportBottom =
      (window.visualViewport?.offsetTop || 0) + (window.visualViewport?.height || innerHeight);
    const hint = document.querySelector<HTMLElement>('.live-tail');
    const hintTop =
      hint && getComputedStyle(hint).position === 'fixed'
        ? hint.getBoundingClientRect().top
        : viewportBottom;
    const edge =
      Math.min(
        viewportBottom,
        hintTop,
        owner
          ? owner.getBoundingClientRect().top + owner.clientTop + owner.clientHeight
          : viewportBottom,
      ) - 20;
    const delta = Math.max(0, target - edge);
    if (delta > 1) {
      if (owner) owner.scrollTop += delta;
      else window.scrollBy({ top: delta, behavior: 'instant' });
    }
    const paragraphs = body.querySelectorAll<HTMLElement>('.utterance-text');
    previousAnchor.current = paragraphs.item(paragraphs.length - 1)?.getBoundingClientRect().top;
    if (continuity?.geometry) continuity.geometry.anchor = previousAnchor.current;
    acknowledgeScroll.current();
  }, [continuity]);
  const resume = useCallback(() => {
    active.current = true;
    setFollowing(true);
    reveal();
  }, [reveal]);
  useEffect(() => {
    if (!live || !bottom.current) return;
    const node = bottom.current.closest('.transcript-body')!;
    const ancestors: Element[] = [];
    for (let el: Element | null = node; el; el = el.parentElement) ancestors.push(el);
    let touchY: number | null = null;
    const relevant = (target: EventTarget | null) =>
      target instanceof Node &&
      ancestors.some((el) => el === target || (el === node && el.contains(target)));
    const wheel = (e: WheelEvent) => {
      if (relevant(e.target) && e.deltaY < 0) stop();
    };
    const touchStart = (e: TouchEvent) => {
      touchY = relevant(e.target) && e.touches.length === 1 ? e.touches[0].clientY : null;
    };
    const touchMove = (e: TouchEvent) => {
      if (touchY !== null && e.touches.length === 1) {
        if (e.touches[0].clientY > touchY + 2) stop();
        touchY = e.touches[0].clientY;
      }
    };
    const key = (e: KeyboardEvent) => {
      if (
        (e.key === 'ArrowUp' ||
          e.key === 'PageUp' ||
          e.key === 'Home' ||
          (e.key === ' ' && e.shiftKey)) &&
        !(
          e.target instanceof HTMLElement &&
          e.target.closest('input,textarea,select,[contenteditable=true],[role=dialog]')
        )
      )
        stop();
    };
    const positions = new Map(ancestors.map((el) => [el, el.scrollTop]));
    let windowY = window.scrollY;
    const rememberPositions = () => {
      windowY = window.scrollY;
      for (const el of ancestors) positions.set(el, el.scrollTop);
    };
    acknowledgeScroll.current = rememberPositions;
    let pointerDown = false;
    const pointerStart = (e: PointerEvent) => {
      pointerDown = relevant(e.target);
    };
    const pointerEnd = () => {
      pointerDown = false;
    };
    const scroll = (e: Event) => {
      // Acknowledge programmatic downward corrections before scroll events arrive.
      if (e.target === document) {
        if (pointerDown && window.scrollY < windowY - 1) stop();
        windowY = window.scrollY;
      } else if (e.target instanceof Element && positions.has(e.target)) {
        const y = e.target.scrollTop;
        if (pointerDown && y < positions.get(e.target)! - 1) stop();
        positions.set(e.target, y);
      }
    };
    window.addEventListener('wheel', wheel, { passive: true });
    window.addEventListener('touchstart', touchStart, { passive: true });
    window.addEventListener('touchmove', touchMove, { passive: true });
    window.addEventListener('keydown', key);
    window.addEventListener('pointerdown', pointerStart, { passive: true });
    window.addEventListener('pointerup', pointerEnd);
    window.addEventListener('pointercancel', pointerEnd);
    window.addEventListener('scroll', scroll, true);
    return () => {
      if (acknowledgeScroll.current === rememberPositions) acknowledgeScroll.current = () => {};
      window.removeEventListener('wheel', wheel);
      window.removeEventListener('touchstart', touchStart);
      window.removeEventListener('touchmove', touchMove);
      window.removeEventListener('keydown', key);
      window.removeEventListener('scroll', scroll, true);
      window.removeEventListener('pointerdown', pointerStart);
      window.removeEventListener('pointerup', pointerEnd);
      window.removeEventListener('pointercancel', pointerEnd);
    };
  }, [live, scope, Boolean(text), stop]);
  useLayoutEffect(() => {
    const body = bottom.current?.parentElement;
    const layout = body?.querySelector<HTMLElement>('[data-live-layout]');
    if (previousScope.current !== scope) {
      floor.current = 0;
      leading.current = 0;
      naturalPeak.current = 0;
      tailSlot.current = null;
      active.current = true;
      setFollowing(true);
      previousScope.current = scope;
      if (layout) layout.style.minHeight = '';
    }
    if (!layout || !body) return;
    layout.style.minHeight = `${floor.current}px`;
    const inheritedLead = layout.querySelector<HTMLElement>('[data-live-leading]');
    if (inheritedLead) inheritedLead.style.height = `${leading.current}px`;
    // The floor is installed before releasing an old row slot: changing an
    // overflow child's height first would synchronously clamp its scroll owner.
    if (live) {
      layout.style.minHeight = `${floor.current}px`;
      const empty = layout.querySelector<HTMLElement>('[data-live-empty]');
      const reserve = layout.querySelector<HTMLElement>('[data-live-empty-reserve]');
      if (empty && reserve)
        reserve.style.height = `${Math.max(0, floor.current - leading.current - empty.getBoundingClientRect().height)}px`;
      const rows = layout.querySelectorAll<HTMLElement>('.utterance');
      const last = rows.item(rows.length - 1);
      if (tailSlot.current && tailSlot.current.node !== last) {
        tailSlot.current.node.style.minHeight = '';
        tailSlot.current = null;
      }
      if (last) {
        const line =
          parseFloat(getComputedStyle(last.querySelector('.utterance-text')!).lineHeight) || 30;
        let measured = last.getBoundingClientRect().height;
        if (tailSlot.current?.canonical !== canonicalTail) {
          const clone = last.cloneNode(true) as HTMLElement;
          clone.style.cssText = `position:absolute;visibility:hidden;pointer-events:none;width:${last.getBoundingClientRect().width}px;min-height:0;margin:0;`;
          clone.setAttribute('aria-hidden', 'true');
          clone.querySelector('.utterance-text')!.textContent = canonicalTail || '';
          layout.appendChild(clone);
          measured = Math.max(measured, clone.getBoundingClientRect().height);
          clone.remove();
        }
        const meta = 36;
        const height = Math.max(
          tailSlot.current?.height || 0,
          meta + Math.max(1, Math.ceil((measured - meta) / (line * 3))) * line * 3,
        );
        last.style.minHeight = `${height}px`;
        tailSlot.current = { node: last, height, canonical: canonicalTail };
      }
      // Measure natural content via its children, never by clearing the floor.
      // Empty provider revisions remove text truthfully but retain geometry.
      // Rows are normal-flow blocks. The final block determines natural extent;
      // do not force geometry/style reads for every historical utterance.
      const edge = last || (layout.lastElementChild as HTMLElement | null);
      const natural = edge
        ? Math.max(
            0,
            edge.getBoundingClientRect().bottom -
              layout.getBoundingClientRect().top -
              leading.current +
              (parseFloat(getComputedStyle(edge).marginBottom) || 0),
          )
        : 0;
      const lead = layout.querySelector<HTMLElement>('[data-live-leading]');
      if (last && lead) {
        // A wholesale provider revision can remove historical rows. Keep the
        // truthful replacement in view rather than leave a blank viewport.
        const missing = Math.max(0, naturalPeak.current - natural);
        if (
          leading.current ||
          last.getBoundingClientRect().bottom < Math.max(0, body.getBoundingClientRect().top)
        ) {
          leading.current = missing;
          lead.style.height = `${missing}px`;
        }
      }
      naturalPeak.current = Math.max(naturalPeak.current, natural);
      floor.current = Math.max(floor.current, natural + leading.current);
      layout.style.minHeight = `${floor.current}px`;
      if (text && !performance.getEntriesByName('glean:first-dom').length)
        performance.mark('glean:first-dom');
      const correct = readingCorrection?.current;
      if (correct) {
        readingCorrection!.current = null;
        correct();
        acknowledgeScroll.current();
      }
      if (active.current && !preserveUpdate) reveal();
      previousAnchor.current = layout
        .querySelectorAll<HTMLElement>('.utterance-text')
        .item(rows.length - 1)
        ?.getBoundingClientRect().top;
    }
    if (!live && wasLive.current && previousAnchor.current !== undefined) {
      const texts = layout.querySelectorAll<HTMLElement>('.utterance-text');
      const last = texts.item(texts.length - 1);
      if (last) {
        const delta = last.getBoundingClientRect().top - previousAnchor.current;
        let owner: HTMLElement | null = body;
        while (owner && !/auto|scroll|overlay/.test(getComputedStyle(owner).overflowY))
          owner = owner.parentElement;
        if (owner) owner.scrollTop += delta;
        else window.scrollBy({ top: delta, behavior: 'instant' });
        acknowledgeScroll.current();
      }
    }
    wasLive.current = live;
    if (continuity)
      continuity.geometry = {
        scope,
        floor: floor.current,
        leading: leading.current,
        naturalPeak: naturalPeak.current,
        anchor: previousAnchor.current,
        wasLive: live,
      };
    // Keep the last floor through pause/finalization in this mounted view.
    // A subsequent ordinary detail mount starts compact, with no historical holes.
  }, [
    live,
    version,
    text,
    visibleTail,
    scope,
    reveal,
    canonicalTail,
    preserveUpdate,
    readingCorrection,
  ]);
  return { bottom, following, stop, resume };
}
