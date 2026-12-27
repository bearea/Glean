import { useEffect, useRef, useState } from 'react';
import { LoaderCircle, Pause, Play, VolumeX } from 'lucide-react';
import { clock } from './api';
import { t as tr } from './i18n';
import type { KnowledgeSource } from './KnowledgeSources';
import './CitationPlayer.css';

export function hasClip(source: KnowledgeSource) {
  return (
    source.available !== false &&
    !source.edited &&
    source.source_kind === 'transcript' &&
    typeof source.start_ms === 'number' &&
    Number.isFinite(source.start_ms) &&
    source.start_ms >= 0 &&
    typeof source.end_ms === 'number' &&
    Number.isFinite(source.end_ms) &&
    source.end_ms > source.start_ms
  );
}

// The URL is created from a recording ID on the current origin. Never play a model-supplied URL.
export default function CitationPlayer({ source }: { source: KnowledgeSource }) {
  const ref = useRef<HTMLAudioElement>(null);
  const [state, setState] = useState<'ready' | 'loading' | 'playing' | 'error'>('ready');
  const active = state === 'playing' || state === 'loading';
  const start = source.start_ms! / 1000;
  const end = source.end_ms! / 1000;
  const id = source.recording_id;
  useEffect(() => {
    const audio = ref.current!;
    const other = (event: Event) => {
      if (event.target !== audio) audio.pause();
    };
    document.addEventListener('play', other, true);
    return () => {
      document.removeEventListener('play', other, true);
      audio.pause();
      audio.removeAttribute('src');
      audio.load();
    };
  }, [id, start, end]);

  function toggle() {
    const audio = ref.current;
    if (!audio) return;
    if (active) {
      audio.pause();
      setState('ready');
      return;
    }
    for (const el of document.querySelectorAll<HTMLMediaElement>('audio, video'))
      if (el !== audio) el.pause();
    setState('loading');
    if (!audio.src) audio.src = '/api/asr/recordings/' + encodeURIComponent(id) + '/audio';
    audio.currentTime = start;
    void audio.play().catch((error) => {
      if (error.name !== 'AbortError') setState('error');
    });
  }
  const title = active
    ? tr('暂停引用 {0}', source.source_id)
    : tr('播放引用 {0} · {1}', source.source_id, clock(start));
  return (
    <div className="citation-player">
      <audio
        ref={ref}
        preload="none"
        hidden
        onPlaying={() => setState('playing')}
        onError={() => setState('error')}
        onPause={() => setState((value) => (value === 'error' ? 'error' : 'ready'))}
        onTimeUpdate={(event) => {
          if (event.currentTarget.currentTime >= end) event.currentTarget.pause();
        }}
      />
      <button
        type="button"
        onClick={toggle}
        title={title}
        aria-label={title}
        aria-pressed={active}
        className="citation-play"
      >
        {state === 'error' ? (
          <VolumeX size={15} />
        ) : state === 'loading' ? (
          <LoaderCircle size={15} className="spin" />
        ) : active ? (
          <Pause size={13} fill="currentColor" />
        ) : (
          <Play size={13} fill="currentColor" />
        )}
        <span>{clock(start)}</span>
      </button>
      {state === 'error' && <small role="alert">{tr('这里没有可回放的原音')}</small>}
    </div>
  );
}
