import type { DisplayUtterance } from './transcriptRender';
export const TAIL_REVEAL_STEP_MS = 24,
  TAIL_REVEAL_LIMIT_MS = 180;
export type TailInput = {
  rows: DisplayUtterance[];
  canonical: string;
  enabled: boolean;
  scope: string;
};
export type TailReveal = { input: TailInput; parts: string[]; shown: number; deadline: number };
const segmenter =
  typeof Intl.Segmenter === 'function'
    ? new Intl.Segmenter(undefined, { granularity: 'grapheme' })
    : null;
const identity = (a: DisplayUtterance, b: DisplayUtterance) =>
  a.key === b.key &&
  a.sourceIndex === b.sourceIndex &&
  a.u.id === b.u.id &&
  a.u.speaker_id === b.u.speaker_id &&
  a.u.start_ms === b.u.start_ms &&
  a.u.end_ms === b.u.end_ms;
const unchanged = (a: DisplayUtterance, b: DisplayUtterance) =>
  identity(a, b) && a.u.text === b.u.text && a.u.definite === b.u.definite;
const full = (input: TailInput): TailReveal => ({ input, parts: [], shown: 0, deadline: 0 });
/** Only a proven append may retain a partial display. Corrections are never queued. */
export function planTailReveal(
  previous: TailReveal | undefined,
  input: TailInput,
  now: number,
): TailReveal {
  const tail = input.rows.at(-1);
  if (!input.enabled || !segmenter || !tail || tail.u.definite || !tail.u.text.trim())
    return full(input);
  if (previous?.input === input)
    return previous.deadline && now >= previous.deadline ? full(input) : previous;
  if (
    previous &&
    previous.input.rows === input.rows &&
    previous.input.canonical === input.canonical &&
    previous.input.enabled === input.enabled &&
    previous.input.scope === input.scope
  )
    return previous.deadline && now >= previous.deadline ? full(input) : previous;
  const before = previous?.input,
    oldTail = before?.rows.at(-1);
  if (
    !before ||
    !before.enabled ||
    before.scope !== input.scope ||
    !input.canonical.startsWith(before.canonical)
  )
    return full(input);
  const extendingTail =
    !!oldTail &&
    oldTail.key === tail.key &&
    oldTail.sourceIndex === tail.sourceIndex &&
    oldTail.u.id === tail.u.id &&
    oldTail.u.speaker_id === tail.u.speaker_id &&
    oldTail.u.start_ms === tail.u.start_ms &&
    (oldTail.u.end_ms === tail.u.end_ms ||
      (typeof oldTail.u.end_ms === 'number' &&
        typeof tail.u.end_ms === 'number' &&
        tail.u.end_ms >= oldTail.u.end_ms));
  const sameTail =
    before.rows.length === input.rows.length &&
    extendingTail &&
    !oldTail.u.definite &&
    tail.u.text.startsWith(oldTail.u.text) &&
    before.rows.slice(0, -1).every((row, i) => unchanged(row, input.rows[i]));
  const newTail =
    input.rows.length === before.rows.length + 1 &&
    before.rows.every((row, i) => row.u.definite && unchanged(row, input.rows[i]));
  if ((!sameTail && !newTail) || (sameTail && previous!.deadline > 0 && now >= previous!.deadline))
    return full(input);
  const parts = Array.from(segmenter.segment(tail.u.text), (part) => part.segment);
  const oldVisible = sameTail
    ? previous!.deadline
      ? previous!.parts.slice(0, previous!.shown).join('')
      : oldTail!.u.text
    : parts[0];
  let shown = 0,
    length = 0;
  while (shown < parts.length && length < oldVisible.length) length += parts[shown++].length;
  if (shown >= parts.length) return full(input);
  return {
    input,
    parts,
    shown: Math.max(1, shown),
    deadline: sameTail && previous!.deadline ? previous!.deadline : now + TAIL_REVEAL_LIMIT_MS,
  };
}
export function advanceTailReveal(state: TailReveal, now: number): TailReveal {
  if (!state.deadline) return state;
  if (now >= state.deadline) return full(state.input);
  const remaining = state.parts.length - state.shown,
    slots = Math.max(1, Math.floor((state.deadline - now) / TAIL_REVEAL_STEP_MS));
  const shown = Math.min(
    state.parts.length,
    state.shown + Math.max(1, Math.ceil(remaining / slots)),
  );
  return shown === state.parts.length ? full(state.input) : { ...state, shown };
}
export function revealedTailRows(state: TailReveal): DisplayUtterance[] {
  if (!state.deadline) return state.input.rows;
  const rows = state.input.rows,
    tail = rows.at(-1)!;
  return [
    ...rows.slice(0, -1),
    { ...tail, u: { ...tail.u, text: state.parts.slice(0, state.shown).join('') } },
  ];
}
