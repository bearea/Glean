import { useLayoutEffect, useMemo, useRef } from 'react';
import type { GroupedRow } from './transcriptGroups';
import { planLiveTurns } from './liveTranscriptTurns';
import type { LiveTurnPlan } from './liveTranscriptTurns';
export function useLiveTranscriptTurns(rows: GroupedRow[], enabled: boolean, scope: string) {
  const previous = useRef<LiveTurnPlan | undefined>(undefined);
  const plan = useMemo(
    () => (enabled ? planLiveTurns(previous.current, rows, scope) : undefined),
    [rows, enabled, scope],
  );
  useLayoutEffect(() => {
    previous.current = plan;
  }, [plan]);
  return plan;
}
