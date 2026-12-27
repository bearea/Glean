import { useLayoutEffect } from 'react';
import type { RefObject } from 'react';
/** Keep real block geometry while the browser skips offscreen long-form text.
 * No estimate, window scroll handler or playback-driven measurement loop. */
export function useTranscriptCulling(
  end: RefObject<HTMLDivElement | null>,
  enabled: boolean,
  rows: unknown,
) {
  useLayoutEffect(() => {
    const body = end.current?.parentElement,
      layout = body?.querySelector<HTMLElement>('[data-live-layout]');
    if (
      !enabled ||
      !layout ||
      !body ||
      !CSS.supports('content-visibility', 'auto') ||
      !CSS.supports('contain-intrinsic-block-size', 'auto 1px')
    )
      return;
    const nodes = Array.from(layout.querySelectorAll<HTMLElement>(':scope > .utterance'));
    const original = nodes.map((node) => node.style.containIntrinsicBlockSize);
    let frame = 0,
      alive = true,
      width = 0;
    const measure = () => {
      frame = 0;
      if (!alive || !layout.isConnected) return;
      delete layout.dataset.cullTranscript;
      // Finish every layout read before writing any placeholder height.
      const heights = nodes.map((node) => node.getBoundingClientRect().height);
      width = layout.getBoundingClientRect().width;
      nodes.forEach((node, i) => {
        node.style.containIntrinsicBlockSize = `auto ${heights[i]}px`;
      });
      layout.dataset.cullTranscript = 'true';
    };
    const schedule = () => {
      if (!frame && alive) frame = requestAnimationFrame(measure);
    };
    measure();
    const resize = new ResizeObserver((entries) => {
      if (entries.some((entry) => Math.abs(entry.contentRect.width - width) > 0.5)) schedule();
    });
    // Observe the same content width that the rows use, not the document height.
    resize.observe(layout);
    const font = new MutationObserver(schedule);
    font.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-font-size'],
    });
    document.fonts?.addEventListener('loadingdone', schedule);
    return () => {
      alive = false;
      cancelAnimationFrame(frame);
      resize.disconnect();
      font.disconnect();
      document.fonts?.removeEventListener('loadingdone', schedule);
      delete layout.dataset.cullTranscript;
      nodes.forEach((node, i) => {
        node.style.containIntrinsicBlockSize = original[i];
      });
    };
  }, [end, enabled, rows]);
}
