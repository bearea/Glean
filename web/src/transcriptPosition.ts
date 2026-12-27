import type { GroupedRow } from './transcriptGroups';
export type ScrollAnchor = { time: number; offset: number };
export type ParagraphGeometry = { top: number; height: number };
/** Monotone document coordinates; never snap the viewport to a paragraph center. */
export function transcriptScrollAnchors(
  rows: GroupedRow[],
  geometry: ReadonlyMap<string, ParagraphGeometry>,
  inset: number,
) {
  const anchors: ScrollAnchor[] = [];
  let tail: ScrollAnchor | null = null;
  for (const row of rows) {
    const box = geometry.get(row.key),
      start = row.u.start_ms,
      end = row.u.end_ms;
    if (!box || start === null || !Number.isFinite(start)) continue;
    const time = Math.max(0, start),
      offset = Math.max(0, box.top - inset),
      previous = anchors.at(-1);
    if (previous && (time <= previous.time || offset < previous.offset)) continue;
    anchors.push({ time, offset });
    tail = {
      time: end !== null && Number.isFinite(end) ? Math.max(time, end) : time,
      offset: Math.max(offset, box.top + box.height - inset),
    };
  }
  if (tail && tail.time > anchors.at(-1)!.time) anchors.push(tail);
  return anchors;
}
/** Linear interpolation makes motion continuous inside paragraphs and across pauses. */
export function interpolateTranscriptScroll(anchors: ScrollAnchor[], time: number) {
  if (!anchors.length) return 0;
  if (!Number.isFinite(time) || time <= anchors[0].time) return anchors[0].offset;
  const last = anchors.at(-1)!;
  if (time >= last.time) return last.offset;
  let low = 0,
    high = anchors.length - 1;
  while (high - low > 1) {
    const mid = (low + high) >> 1;
    if (anchors[mid].time <= time) low = mid;
    else high = mid;
  }
  const from = anchors[low],
    to = anchors[high],
    ratio = (time - from.time) / (to.time - from.time);
  return from.offset + (to.offset - from.offset) * ratio;
}
