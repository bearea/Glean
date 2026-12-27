import type { DisplayUtterance } from './transcriptRender';
export type LiveLayout = {
  scope: string;
  input: DisplayUtterance[];
  start: number;
  coalesced?: boolean;
  rows: DisplayUtterance[];
};
export type LiveTranscriptContinuity = {
  layout?: LiveLayout;
  geometry?: {
    scope?: string;
    floor: number;
    leading: number;
    naturalPeak: number;
    anchor?: number;
    wasLive: boolean;
  };
};
const same = (a: DisplayUtterance, b: DisplayUtterance) =>
  a.u.text === b.u.text && a.u.speaker_id === b.u.speaker_id && a.u.start_ms === b.u.start_ms;
/** Provider resegmentation within the mutable tail is a display projection only.
 * The untouched snapshot remains authoritative for editing, copy and playback. */
export function planLiveLayout(
  previous: LiveLayout | undefined,
  input: DisplayUtterance[],
  scope: string,
): LiveLayout {
  if (!input.length && previous?.scope === scope) return { ...previous, rows: [] };
  let start =
    previous?.scope === scope
      ? Math.min(previous.start, Math.max(0, input.length - 1))
      : Math.max(0, input.length - 1);
  if (previous?.scope === scope) {
    for (let i = 0; i < start; i++)
      if (!input[i] || !previous.input[i] || !same(input[i], previous.input[i])) {
        start = i;
        break;
      }
    // Only archive a confirmed prefix when a genuinely new suffix arrives.
    // Same-content split/merge or confirmation alone keeps the active generation.
    const before = previous.input.map((r) => r.u.text).join(''),
      after = input.map((r) => r.u.text).join('');
    if (after.length > before.length && after.startsWith(before)) {
      while (
        start < input.length - 1 &&
        previous.input[start]?.u.definite &&
        input[start]?.u.definite &&
        same(previous.input[start], input[start])
      )
        start++;
    }
  }
  const before = previous?.scope === scope ? previous.input.map((r) => r.u.text).join('') : null;
  const after = input.map((r) => r.u.text).join('');
  const coalesce =
    !!previous &&
    previous.scope === scope &&
    start >= previous.start &&
    (previous.coalesced === true || (before === after && input.length !== previous.input.length));
  const rows = input.slice(0, start);
  for (const row of input.slice(start)) {
    const last = rows.at(-1);
    if (
      coalesce &&
      rows.length > start &&
      last &&
      last.u.speaker_id === row.u.speaker_id &&
      last.sourceIndex !== null &&
      row.sourceIndex !== null
    ) {
      rows[rows.length - 1] = {
        ...last,
        u: {
          ...last.u,
          text: last.u.text + row.u.text,
          end_ms: row.u.end_ms,
          definite: last.u.definite && row.u.definite,
          words: [...(last.u.words || []), ...(row.u.words || [])],
        },
      };
    } else rows.push(row);
  }
  return { scope, input, start, coalesced: rows.length < input.length, rows };
}
