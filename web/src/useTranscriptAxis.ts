import { useCallback, useEffect, useRef } from 'react';
import type { RefObject } from 'react';
import type { GroupedRow } from './transcriptGroups';
import { transcriptScrollAnchors, interpolateTranscriptScroll } from './transcriptPosition';
import type { ScrollAnchor } from './transcriptPosition';
type Coordinates = { owner: HTMLElement; page: boolean; width: number; anchors: ScrollAnchor[] };
/** Freeze document coordinates per gesture; input frames only interpolate and scroll. */
export function useTranscriptAxis(
  rows: GroupedRow[],
  end: RefObject<HTMLDivElement | null>,
  scope: string,
  interrupt: () => void,
) {
  const frame = useRef(0),
    coordinates = useRef<Coordinates | null>(null);
  const measure = useCallback(() => {
    const body = end.current?.parentElement,
      card = body?.closest<HTMLElement>('.transcript-card'),
      page = !matchMedia('(min-width:1180px)').matches,
      owner = page ? (document.scrollingElement as HTMLElement | null) : card;
    if (!body || !owner) return null;
    const ownerTop = page ? 0 : owner.getBoundingClientRect().top + owner.clientTop,
      scrollTop = owner.scrollTop,
      geometry = new Map<string, { top: number; height: number }>();
    for (const node of body.querySelectorAll<HTMLElement>('[data-display-key]')) {
      const rect = node.getBoundingClientRect();
      geometry.set(node.dataset.displayKey!, {
        top: rect.top + scrollTop - ownerTop,
        height: rect.height,
      });
    }
    const inset = page
      ? Math.max(
          0,
          document.querySelector('.ios-detail-toolbar')?.getBoundingClientRect().bottom || 0,
        ) + 12
      : 16;
    return {
      owner,
      page,
      width: body.getBoundingClientRect().width,
      anchors: transcriptScrollAnchors(rows, geometry, inset),
    };
  }, [rows, end]);
  const scroll = useCallback(
    (time: number) => {
      cancelAnimationFrame(frame.current);
      frame.current = requestAnimationFrame(() => {
        frame.current = 0;
        const body = end.current?.parentElement;
        if (!body) return;
        let map = coordinates.current;
        if (!map || Math.abs(body.getBoundingClientRect().width - map.width) > 0.5)
          map = coordinates.current = measure();
        if (!map?.anchors.length) return;
        const height = map.page ? innerHeight : map.owner.clientHeight,
          max = Math.max(0, map.owner.scrollHeight - height),
          top = Math.max(0, Math.min(max, interpolateTranscriptScroll(map.anchors, time)));
        if (map.page) window.scrollTo({ top, behavior: 'instant' });
        else map.owner.scrollTo({ top, behavior: 'instant' });
      });
    },
    [end, measure],
  );
  const begin = useCallback(() => {
    interrupt();
    cancelAnimationFrame(frame.current);
    coordinates.current = null;
  }, [interrupt]);
  const preview = useCallback((time: number) => scroll(time), [scroll]);
  useEffect(
    () => () => {
      cancelAnimationFrame(frame.current);
      coordinates.current = null;
    },
    [scope, rows],
  );
  return { begin, preview };
}
