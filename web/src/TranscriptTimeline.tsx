import { t as tr } from './i18n';
import { useEffect, useMemo, useRef, useState } from 'react';
import type { RefObject } from 'react';
import { clock } from './api';
import { timelineBands } from './transcriptGroups';
import type { GroupedRow } from './transcriptGroups';
export default function TranscriptTimeline({
  player,
  rows,
  durationHint,
  preview: previewPosition,
  begin,
}: {
  player: RefObject<HTMLAudioElement | null>;
  rows: GroupedRow[];
  durationHint: number;
  preview?: (time: number) => void;
  begin?: () => void;
}) {
  const [position, setPosition] = useState(0),
    [duration, setDuration] = useState(durationHint),
    [preview, setPreview] = useState<number | null>(null),
    [browse, setBrowse] = useState<number | null>(null);
  const geometryFrame = useRef(0),
    geometry = useRef<() => void>(() => {});
  const rail = useRef<HTMLDivElement>(null),
    drag = useRef<{ id: number; y: number; value: number } | null>(null);
  useEffect(() => {
    const audio = player.current;
    if (!audio) return;
    const time = () => setPosition(audio.currentTime * 1000),
      metadata = () =>
        setDuration(
          Number.isFinite(audio.duration) && audio.duration > 0
            ? audio.duration * 1000
            : durationHint,
        );
    time();
    metadata();
    audio.addEventListener('timeupdate', time);
    audio.addEventListener('seeked', time);
    audio.addEventListener('loadedmetadata', metadata);
    audio.addEventListener('durationchange', metadata);
    return () => {
      audio.removeEventListener('timeupdate', time);
      audio.removeEventListener('seeked', time);
      audio.removeEventListener('loadedmetadata', metadata);
      audio.removeEventListener('durationchange', metadata);
    };
  }, [player, durationHint]);
  useEffect(() => {
    const cancel = () => {
      drag.current = null;
      setPreview(null);
    };
    window.addEventListener('blur', cancel);
    document.addEventListener('visibilitychange', cancel);
    return () => {
      drag.current = null;
      window.removeEventListener('blur', cancel);
      document.removeEventListener('visibilitychange', cancel);
    };
  }, []);
  const bands = useMemo(() => timelineBands(rows, duration), [rows, duration]);
  const drawing = useMemo(
    () =>
      bands.map((band, i) => {
        const start = (band.start / duration) * 1000,
          end = (band.end / duration) * 1000,
          gap = Math.min(2, (end - start) * 0.08);
        return (
          <line
            key={i}
            className={`speaker-${band.tone}`}
            x1="2"
            x2="2"
            y1={start + gap}
            y2={Math.max(start + gap, end - gap)}
          />
        );
      }),
    [bands, duration],
  );
  const value = Math.max(0, Math.min(duration, preview ?? browse ?? position)),
    percent = duration > 0 ? (value / duration) * 100 : 0;
  function move(y: number) {
    const current = drag.current,
      rect = rail.current?.getBoundingClientRect();
    if (!current || !rect) return;
    current.y = y;
    const time = Math.max(0, Math.min(1, (y - rect.top) / Math.max(1, rect.height))) * duration;
    current.value = time;
    setPreview(time);
    setBrowse(time);
    previewPosition?.(time);
  }
  geometry.current = () => {
    if (!drag.current) return;
    cancelAnimationFrame(geometryFrame.current);
    geometryFrame.current = requestAnimationFrame(() => {
      if (drag.current) move(drag.current.y);
    });
  };
  useEffect(() => {
    const update = () => geometry.current();
    window.addEventListener('resize', update);
    visualViewport?.addEventListener('resize', update);
    visualViewport?.addEventListener('scroll', update);
    return () => {
      cancelAnimationFrame(geometryFrame.current);
      window.removeEventListener('resize', update);
      visualViewport?.removeEventListener('resize', update);
      visualViewport?.removeEventListener('scroll', update);
    };
  }, []);
  if (!duration || !bands.length) return null;
  return (
    <div
      className="transcript-timeline"
      role="slider"
      aria-label={tr('文本稿浏览位置')}
      aria-orientation="vertical"
      aria-valuemin={0}
      aria-valuemax={Math.round(duration / 1000)}
      aria-valuenow={Math.round(value / 1000)}
      aria-valuetext={`${clock(value / 1000)} / ${clock(duration / 1000)}`}
      tabIndex={0}
      onKeyDown={(event) => {
        const next =
          event.key === 'Home'
            ? 0
            : event.key === 'End'
              ? duration
              : ['ArrowDown', 'ArrowRight'].includes(event.key)
                ? value + 5000
                : ['ArrowUp', 'ArrowLeft'].includes(event.key)
                  ? value - 5000
                  : null;
        if (next === null) return;
        event.preventDefault();
        begin?.();
        const time = Math.max(0, Math.min(duration, next));
        setBrowse(time);
        previewPosition?.(time);
      }}
      onPointerDown={(event) => {
        if (!event.isPrimary || event.button !== 0) return;
        event.preventDefault();
        begin?.();
        drag.current = { id: event.pointerId, y: event.clientY, value };
        event.currentTarget.setPointerCapture(event.pointerId);
        move(event.clientY);
      }}
      onPointerMove={(event) => {
        if (drag.current?.id === event.pointerId) move(event.clientY);
      }}
      onPointerUp={(event) => {
        if (drag.current?.id !== event.pointerId) return;
        drag.current = null;
        setPreview(null);
      }}
      onPointerCancel={() => {
        drag.current = null;
        setPreview(null);
      }}
      onLostPointerCapture={() => {
        drag.current = null;
        setPreview(null);
      }}
    >
      <div className="timeline-rail" ref={rail}>
        <svg viewBox="0 0 4 1000" preserveAspectRatio="none" aria-hidden="true">
          {drawing}
        </svg>
        <svg
          className="timeline-played"
          style={{
            clipPath: `inset(0 0 ${100 - (duration > 0 ? (position / duration) * 100 : 0)}% 0)`,
          }}
          viewBox="0 0 4 1000"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          {drawing}
        </svg>
        <span className="timeline-thumb" style={{ top: `${percent}%` }} />
        {preview !== null && (
          <span className="timeline-preview" style={{ top: `${percent}%` }}>
            {clock(preview / 1000)}
          </span>
        )}
      </div>
    </div>
  );
}
