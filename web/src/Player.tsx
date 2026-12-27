import { t as tr } from './i18n';
import { usePlayerCompact } from './usePlayerCompact';
import './PlayerCompact.css';
import './PlayerNative.css';
import { useOutsideDismiss } from './useOutsideDismiss';
import { useEffect, useState, useRef } from 'react';
import type { RefObject } from 'react';
import { Play, Pause, ChevronsLeft, ChevronsRight, Check, RefreshCw } from 'lucide-react';
import { clock } from './api';
export default function Player({
  player,
  url,
  unsynced,
  syncing,
  retry,
}: {
  player: RefObject<HTMLAudioElement | null>;
  url: string;
  title: string;
  unsynced: boolean;
  syncing?: boolean;
  retry: () => void;
}) {
  const { compact, expand } = usePlayerCompact(url, player);
  const speedPane = useRef<HTMLDivElement>(null);
  const [position, setPosition] = useState(0),
    [duration, setDuration] = useState(0),
    [playing, setPlaying] = useState(false),
    [rate, setRate] = useState(1),
    [error, setError] = useState(''),
    [speedOpen, setSpeedOpen] = useState(false);
  useOutsideDismiss(
    speedOpen,
    speedPane,
    () => setSpeedOpen(false),
    () =>
      speedPane.current
        ?.querySelector<HTMLButtonElement>('.speed-trigger')
        ?.focus({ preventScroll: true }),
  );
  useEffect(() => {
    const audio = player.current;
    if (!audio) return;
    setPosition(0);
    setDuration(0);
    setPlaying(false);
    setError('');
    const update = () => {
      setPosition(audio.currentTime);
      setDuration(Number.isFinite(audio.duration) ? audio.duration : 0);
      setPlaying(!audio.paused);
    };
    const failed = () => {
      expand();
      setError(tr('原音暂不可播放，请重试读取。'));
    };
    audio.addEventListener('timeupdate', update);
    audio.addEventListener('loadedmetadata', update);
    audio.addEventListener('play', update);
    audio.addEventListener('pause', update);
    audio.addEventListener('ended', update);
    audio.addEventListener('error', failed);
    return () => {
      for (const event of ['timeupdate', 'loadedmetadata', 'play', 'pause', 'ended'])
        audio.removeEventListener(event, update);
      audio.removeEventListener('error', failed);
    };
  }, [url, player]);
  useEffect(() => {
    const bar = player.current?.closest('.playback-bar');
    if (!bar) return;
    const observer = new ResizeObserver(() =>
      document.documentElement.style.setProperty(
        '--player-height',
        `${bar.getBoundingClientRect().height}px`,
      ),
    );
    observer.observe(bar);
    return () => observer.disconnect();
  }, [url, player]);
  useEffect(() => {
    if (compact) setSpeedOpen(false);
  }, [compact]);
  const seek = (seconds: number) => {
    if (player.current) {
      player.current.currentTime = Math.max(0, Math.min(duration || Infinity, seconds));
      setPosition(player.current.currentTime);
    }
  };
  return (
    <div className="adaptive-player" data-compact={compact}>
      <div
        className="native-player adaptive-player-full"
        inert={compact}
        aria-hidden={compact || undefined}
      >
        <audio ref={player} preload="metadata" src={url} />
        <div className="native-player-controls">
          <div className="speed-control" ref={speedPane}>
            <button
              className="speed-trigger"
              aria-label={tr('播放倍速')}
              aria-haspopup="menu"
              aria-expanded={speedOpen}
              onClick={() => setSpeedOpen(!speedOpen)}
            >
              <span>{Number.isInteger(rate) ? rate.toFixed(1) : rate}x</span>
              <sup aria-hidden="true">SET</sup>
            </button>
            {speedOpen && (
              <>
                <div
                  className="speed-popover"
                  role="menu"
                  aria-label={tr('播放倍速选项')}
                  onKeyDown={(e) => {
                    if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) {
                      e.preventDefault();
                      const buttons = Array.from(
                        e.currentTarget.querySelectorAll<HTMLButtonElement>('button'),
                      );
                      const at = buttons.indexOf(document.activeElement as HTMLButtonElement);
                      buttons[
                        e.key === 'Home'
                          ? 0
                          : e.key === 'End'
                            ? buttons.length - 1
                            : (at + (e.key === 'ArrowDown' ? 1 : -1) + buttons.length) %
                              buttons.length
                      ]?.focus({ preventScroll: true });
                    }
                    if (e.key === 'Escape') {
                      setSpeedOpen(false);
                      e.currentTarget.parentElement
                        ?.querySelector<HTMLButtonElement>('.speed-trigger')
                        ?.focus({ preventScroll: true });
                    }
                  }}
                >
                  {[0.75, 1, 1.25, 1.5, 2].map((value) => (
                    <button
                      key={value}
                      role="menuitemradio"
                      aria-checked={rate === value}
                      onClick={(event) => {
                        event.currentTarget
                          .closest('.speed-control')
                          ?.querySelector<HTMLButtonElement>('.speed-trigger')
                          ?.focus({ preventScroll: true });
                        setRate(value);
                        if (player.current) player.current.playbackRate = value;
                        setSpeedOpen(false);
                      }}
                    >
                      <span>{value}×</span>
                      <Check
                        size={16}
                        style={{ visibility: rate === value ? 'visible' : 'hidden' }}
                      />
                    </button>
                  ))}
                </div>
              </>
            )}
          </div>
          <div className="native-play-buttons">
            <button
              className="icon"
              aria-label={tr('后退10秒')}
              disabled={!duration}
              onClick={() => seek(position - 10)}
            >
              <ChevronsLeft size={23} strokeWidth={1.5} aria-hidden="true" />
              <small>10</small>
            </button>
            <button
              className="play-circle"
              aria-label={playing ? tr('暂停播放') : tr('播放')}
              disabled={!duration}
              onClick={() => {
                const audio = player.current;
                if (!audio) return;
                if (audio.paused)
                  void audio.play().catch(() => setError(tr('无法播放音频，请重试')));
                else audio.pause();
              }}
            >
              {playing ? (
                <Pause size={28} fill="currentColor" strokeWidth={1.5} aria-hidden="true" />
              ) : (
                <Play size={30} fill="currentColor" strokeWidth={1.5} aria-hidden="true" />
              )}
            </button>
            <button
              className="icon"
              aria-label={tr('前进10秒')}
              disabled={!duration}
              onClick={() => seek(position + 10)}
            >
              <ChevronsRight size={23} strokeWidth={1.5} aria-hidden="true" />
              <small>10</small>
            </button>
          </div>
          <div className="native-player-times">
            <strong>{clock(position)}</strong>
            <span>{clock(duration)}</span>
          </div>
        </div>
        {unsynced && (
          <div className="player-meta">
            <span>{tr('原音保留在本机 · 尚未同步')}</span>
            <button className="text-button" disabled={syncing} onClick={retry}>
              <RefreshCw size={12} />
              {tr('重试同步')}
            </button>
          </div>
        )}
        {error && (
          <p className="player-error" role="alert">
            {error}
            <button
              className="text-button"
              onClick={() => {
                setError('');
                player.current?.load();
              }}
            >
              {tr('重试')}
            </button>
          </p>
        )}
      </div>
      <button
        className="compact-play-circle"
        aria-label={playing ? tr('暂停并展开播放器') : tr('播放并展开播放器')}
        title={playing ? tr('暂停并展开') : tr('播放并展开')}
        aria-hidden={!compact}
        tabIndex={compact ? 0 : -1}
        disabled={!duration}
        onClick={() => {
          const audio = player.current;
          if (audio) {
            if (audio.paused) void audio.play().catch(() => setError(tr('无法播放音频，请重试')));
            else audio.pause();
          }
          expand();
        }}
      >
        {playing ? (
          <Pause size={26} fill="currentColor" aria-hidden="true" />
        ) : (
          <Play size={26} fill="currentColor" aria-hidden="true" />
        )}
      </button>
    </div>
  );
}
