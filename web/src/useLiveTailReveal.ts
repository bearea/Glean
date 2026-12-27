import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import {
  advanceTailReveal,
  planTailReveal,
  revealedTailRows,
  TAIL_REVEAL_STEP_MS,
} from './tailReveal';
import type { TailInput, TailReveal } from './tailReveal';
import type { DisplayUtterance } from './transcriptRender';
/** Canonical rows are immutable; only an append-only live provisional tail is projected. */
export function useLiveTailReveal(
  rows: DisplayUtterance[],
  canonical: string,
  enabled: boolean,
  scope: string,
) {
  const [allowed, setAllowed] = useState(
    () => !document.hidden && !matchMedia('(prefers-reduced-motion: reduce)').matches,
  );
  const [tick, setTick] = useState(0),
    current = useRef<TailReveal | undefined>(undefined),
    timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => {
    const media = matchMedia('(prefers-reduced-motion: reduce)'),
      changed = () => setAllowed(!document.hidden && !media.matches);
    media.addEventListener('change', changed);
    document.addEventListener('visibilitychange', changed);
    return () => {
      media.removeEventListener('change', changed);
      document.removeEventListener('visibilitychange', changed);
    };
  }, []);
  const input: TailInput = { rows, canonical, enabled: enabled && allowed, scope };
  const view = planTailReveal(current.current, input, performance.now());
  useLayoutEffect(() => {
    clearTimeout(timer.current);
    timer.current = undefined;
    const state = (current.current = planTailReveal(current.current, input, performance.now()));
    if (state.deadline)
      timer.current = setTimeout(
        () => {
          timer.current = undefined;
          if (current.current !== state) return;
          current.current =
            !document.hidden && !matchMedia('(prefers-reduced-motion: reduce)').matches
              ? advanceTailReveal(state, performance.now())
              : { input: state.input, parts: [], shown: 0, deadline: 0 };
          setTick((value) => value + 1);
        },
        Math.min(TAIL_REVEAL_STEP_MS, Math.max(0, state.deadline - performance.now())),
      );
    return () => {
      clearTimeout(timer.current);
      timer.current = undefined;
    };
  }, [rows, canonical, enabled, allowed, scope, tick]);
  return revealedTailRows(view);
}
