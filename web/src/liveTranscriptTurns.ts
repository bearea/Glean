import type { GroupedRow } from './transcriptGroups';
export const LIVE_TURN_ROWS = 4,
  LIVE_TURN_CHARACTERS = 160,
  LONG_PROVISIONAL_CHARACTERS = 80;
type Window = { key: string; start: number; end: number; sealed: boolean };
export type LiveTurn = {
  key: string;
  rows: GroupedRow[];
  text: string;
  speaker: string | null;
  window?: string;
  continuation?: boolean;
};
export type LiveTurnPlan = {
  scope: string;
  windows: Window[];
  turns: LiveTurn[];
  counts: Map<string, number>;
  pending: Set<string>;
  preserve: boolean;
};
function windowAt(windows: Window[], time: number) {
  let lo = 0,
    hi = windows.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (windows[mid].start <= time) lo = mid + 1;
    else hi = mid;
  }
  const window = windows[lo - 1];
  return window && time < window.end ? window : undefined;
}
/** Only fragments originating inside an observed long provisional time window
 * may share presentation. Independent meeting sentences remain independent. */
export function planLiveTurns(
  previous: LiveTurnPlan | undefined,
  rows: GroupedRow[],
  scope: string,
): LiveTurnPlan {
  const old = previous?.scope === scope ? previous : undefined,
    windows = old?.windows.map((window) => ({ ...window })) || [];
  for (const row of rows) {
    const { start_ms: start, end_ms: end } = row.u;
    if (
      row.u.definite ||
      row.u.text.length < LONG_PROVISIONAL_CHARACTERS ||
      start === null ||
      end === null ||
      end <= start
    )
      continue;
    const found = windowAt(windows, start);
    if (found) {
      if (!found.sealed && found.start === start) {
        found.end = Math.max(found.end, end);
        continue;
      }
      // A new long provisional suffix can begin inside the last observed window.
      // Its native start closes the old display window; it does not absorb it.
      if (found.sealed && start > found.start && end > found.end + 250) found.end = start;
      else continue;
    }
    if (windows.some((window) => window.start < end && window.end > start)) continue;
    windows.push({ key: 'window:' + start, start, end, sealed: false });
    windows.sort((a, b) => a.start - b.start);
  }
  const turns: LiveTurn[] = [],
    counts = new Map<string, number>(),
    pending = new Set<string>();
  for (const row of rows) {
    const start = row.u.start_ms,
      end = row.u.end_ms,
      window = start === null ? undefined : windowAt(windows, start);
    const eligible = window && end !== null && end <= window.end + 250 ? window : undefined;
    if (eligible) {
      counts.set(eligible.key, (counts.get(eligible.key) || 0) + 1);
      if (!row.u.definite) pending.add(eligible.key);
      if (row.u.definite || start !== eligible.start) eligible.sealed = true;
    }
    const last = turns.at(-1),
      known = row.speaker !== null && row.speaker !== '';
    if (
      last &&
      eligible &&
      known &&
      last.window === eligible.key &&
      last.speaker === row.speaker &&
      last.rows.length < LIVE_TURN_ROWS &&
      last.text.length + row.u.text.length <= LIVE_TURN_CHARACTERS
    ) {
      last.rows.push(row);
      last.text += row.u.text;
    } else
      turns.push({
        key: row.key,
        rows: [row],
        text: row.u.text,
        speaker: row.speaker,
        window: eligible?.key,
        continuation:
          !!eligible && known && last?.window === eligible.key && last.speaker === row.speaker,
      });
  }
  const preserve =
    !!old &&
    Array.from(counts).some(
      ([key, count]) => old.pending.has(key) && old.counts.get(key) !== count,
    );
  return { scope, windows, turns, counts, pending, preserve };
}
