import { useLayoutEffect, useRef, useMemo } from 'react';
import type { DisplayUtterance } from './transcriptRender';
import { planLiveLayout } from './liveTranscriptLayout';
import type { LiveLayout, LiveTranscriptContinuity } from './liveTranscriptLayout';
export function useLiveLayoutRows(
  rows: DisplayUtterance[],
  enabled: boolean,
  scope: string,
  continuity?: LiveTranscriptContinuity,
) {
  const previous = useRef<LiveLayout | undefined>(continuity?.layout);
  const plan = useMemo(
    () => (enabled ? planLiveLayout(previous.current, rows, scope) : undefined),
    [enabled, rows, scope],
  );
  useLayoutEffect(() => {
    previous.current = plan;
    if (continuity) continuity.layout = plan;
  }, [plan]);
  return plan?.rows || rows;
}
