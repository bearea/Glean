import { t as tr } from './i18n';
import { memo, useMemo, useEffect, useState } from 'react';
import type { RefObject } from 'react';
import { SpeakerLabel } from './RecordingContext';
import { alignWords, clock } from './api';
import type { Utterance } from './api';
import { sameLiveUtterance } from './transcriptRender';
type Props = {
  u: Utterance;
  displayKey: string;
  grouped: boolean;
  continuation: boolean;
  selected: boolean;
  detached?: boolean;
  i: number;
  current: boolean;
  currentUtterance: RefObject<HTMLElement | null>;
  playable: boolean;
  player: RefObject<HTMLAudioElement | null>;
  query: string;
  seek: (ms: number | null) => void;
};
const TranscriptUtterance = memo(
  function TranscriptUtterance({
    u,
    i,
    displayKey,
    grouped,
    continuation,
    selected,
    detached = false,
    current,
    currentUtterance,
    playable,
    player,
    query,
    seek,
  }: Props) {
    const [time, setTime] = useState(-1);
    useEffect(() => {
      const audio = player.current;
      if (!current || !playable || !audio) return;
      const tick = () => setTime(audio.currentTime * 1000);
      tick();
      audio.addEventListener('timeupdate', tick);
      audio.addEventListener('seeked', tick);
      return () => {
        audio.removeEventListener('timeupdate', tick);
        audio.removeEventListener('seeked', tick);
      };
    }, [current, playable, player]);
    const playTime = current ? time : -1;
    const aligned = useMemo(
      () => (playable && u.words?.length ? alignWords(u.text, u.words) : null),
      [playable, u.text, u.words],
    );
    return (
      <article
        onClick={(event) => {
          if (
            !grouped ||
            !playable ||
            event.defaultPrevented ||
            !(event.target instanceof Element) ||
            event.target.closest('button,a,input,textarea,[role="button"],.speaker-identity') ||
            window.getSelection()?.isCollapsed === false
          )
            return;
          seek(u.start_ms);
        }}
        data-display-key={displayKey}
        data-source-index={i}
        data-continuation={continuation || undefined}
        ref={current ? currentUtterance : undefined}
        className={`utterance ${grouped ? 'grouped-utterance' : ''} ${continuation ? 'same-speaker-continuation' : ''} ${selected ? 'context-selected' : ''} ${u.definite ? '' : 'provisional'} ${current ? 'current' : ''} ${query && u.text.toLowerCase().includes(query.toLowerCase()) ? 'search-match' : ''}`}
      >
        <div className="utterance-meta">
          {continuation ? null : detached ? (
            <span className="speaker-identity">
              <span className="speaker-avatar speaker-0" aria-hidden="true">
                ?
              </span>
              <strong className="effective-speaker-name">{tr('说话人未提供')}</strong>
            </span>
          ) : (
            <SpeakerLabel vendorId={u.speaker_id} index={i} />
          )}
          {u.start_ms !== null && (
            <button
              className="time-link"
              disabled={!playable}
              onClick={() => seek(u.start_ms)}
              aria-label={tr('定位第{0}句原音', i + 1)}
            >
              {clock(u.start_ms / 1000)}
            </button>
          )}
          {!u.definite && <span className="recognizing">{tr('识别中')}</span>}
        </div>
        <p className="utterance-text">
          {aligned ? (
            aligned.map((w, n) =>
              w.timed ? (
                <button
                  className={`word ${w.start_ms !== null && w.end_ms !== null && playTime >= w.start_ms && playTime < w.end_ms ? 'playing' : ''}`}
                  key={n}
                  disabled={w.start_ms === null}
                  onClick={() => seek(w.start_ms)}
                  title={
                    w.start_ms === null ? tr('时间未提供') : `${(w.start_ms / 1000).toFixed(2)}s`
                  }
                >
                  {w.text}
                </button>
              ) : (
                <span key={n}>{w.text}</span>
              ),
            )
          ) : playable && u.start_ms !== null ? (
            <button
              className="sentence-seek"
              onClick={() => seek(u.start_ms)}
              aria-label={tr('播放第{0}句', i + 1)}
            >
              {u.text}
            </button>
          ) : (
            <span>{u.text}</span>
          )}
        </p>
      </article>
    );
  },
  (previous, next) =>
    previous.displayKey === next.displayKey &&
    previous.grouped === next.grouped &&
    previous.continuation === next.continuation &&
    previous.selected === next.selected &&
    previous.detached === next.detached &&
    previous.i === next.i &&
    previous.current === next.current &&
    previous.currentUtterance === next.currentUtterance &&
    previous.playable === next.playable &&
    previous.player === next.player &&
    previous.query === next.query &&
    previous.seek === next.seek &&
    sameLiveUtterance(previous.u, next.u) &&
    (!next.playable || previous.u.words === next.u.words),
);
export default TranscriptUtterance;
