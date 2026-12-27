import { t as tr } from './i18n';
import { memo } from 'react';
import { SpeakerLabel } from './RecordingContext';
import { clock } from './api';
import { sameLiveUtterance } from './transcriptRender';
import type { LiveTurn } from './liveTranscriptTurns';
export default memo(
  function LiveTranscriptTurn({ turn, query }: { turn: LiveTurn; query: string }) {
    const first = turn.rows[0],
      pending = turn.rows.some((row) => !row.u.definite);
    return (
      <article
        className={
          'utterance live-transcript-turn' +
          (query && turn.text.toLowerCase().includes(query.toLowerCase()) ? ' search-match' : '')
        }
        data-window-continuation={turn.continuation || undefined}
        data-live-turn={turn.key}
        data-display-key={turn.key}
        data-source-index={first.sourceIndex ?? undefined}
      >
        <div className="utterance-meta">
          <SpeakerLabel live vendorId={first.u.speaker_id} index={first.sourceIndex ?? 0} />
          {first.u.start_ms !== null && (
            <button className="time-link" disabled>
              {clock(first.u.start_ms / 1000)}
            </button>
          )}
          <span className="live-confirmation-state" aria-hidden={!pending}>
            {pending ? tr('识别中') : ''}
          </span>
        </div>
        <p className="utterance-text">
          {turn.rows.map((row) => (
            <span
              key={row.key}
              data-live-fragment
              data-source-index={row.sourceIndex ?? undefined}
              data-speaker={row.speaker ?? undefined}
              data-definite={row.u.definite}
              className={row.u.definite ? 'live-confirmed' : 'live-provisional'}
            >
              {row.u.text}
            </span>
          ))}
        </p>
      </article>
    );
  },
  (a, b) =>
    a.query === b.query &&
    a.turn.key === b.turn.key &&
    a.turn.continuation === b.turn.continuation &&
    a.turn.rows.length === b.turn.rows.length &&
    a.turn.rows.every((row, i) => {
      const next = b.turn.rows[i];
      return (
        row.key === next.key &&
        row.sourceIndex === next.sourceIndex &&
        row.speaker === next.speaker &&
        sameLiveUtterance(row.u, next.u)
      );
    }),
);
