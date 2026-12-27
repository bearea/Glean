import type { DisplayUtterance } from './transcriptRender';
export type GroupedRow = DisplayUtterance & { continuation: boolean; speaker: string | null };
export function groupTranscriptRows(
  rows: DisplayUtterance[],
  identities: ReadonlyMap<number, string | null>,
): GroupedRow[] {
  let previous: string | null = null;
  return rows.map((row) => {
    const id =
      row.sourceIndex === null
        ? null
        : identities.has(row.sourceIndex)
          ? identities.get(row.sourceIndex)!
          : row.u.speaker_id;
    const continuation = id !== null && id !== '' && id === previous;
    previous = id;
    return { ...row, speaker: id, continuation };
  });
}
export type TimelineBand = { start: number; end: number; tone: number };
/** Speaker-turn ranges, separate from text height; preserve even brief identity changes. */
export function timelineBands(rows: GroupedRow[], duration: number): TimelineBand[] {
  if (!Number.isFinite(duration) || duration <= 0) return [];
  const bands: TimelineBand[] = [];
  let group = 0,
    lastGroup = -1,
    groupTone = 0;
  for (const row of rows) {
    if (!row.continuation) {
      group++;
      groupTone = row.sourceIndex === null ? 0 : row.sourceIndex % 3;
    }
    const start = row.u.start_ms,
      end = row.u.end_ms;
    if (start === null || end === null || end <= start) continue;
    const last = bands.at(-1);
    if (row.continuation && last && lastGroup === group)
      last.end = Math.max(last.end, Math.min(duration, end));
    else {
      bands.push({ start: Math.max(0, start), end: Math.min(duration, end), tone: groupTone });
      lastGroup = group;
    }
  }
  return bands.filter((b) => b.end > b.start).sort((a, b) => a.start - b.start);
}
