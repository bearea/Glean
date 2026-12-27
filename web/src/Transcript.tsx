import { t as tr } from './i18n';
import RememberVoiceSheet from './RememberVoiceSheet';
import type { RememberSelection } from './RememberVoiceSheet';
import { useTranscriptAxis } from './useTranscriptAxis';
import TranscriptTimeline from './TranscriptTimeline';
import { groupTranscriptRows } from './transcriptGroups';
import { useTranscriptActions } from './useTranscriptActions';
import { useTranscriptSpeakerContext } from './RecordingContext';
import { useTranscriptCulling } from './useTranscriptCulling';
import { useLiveTailReveal } from './useLiveTailReveal';
import { projectTranscript } from './transcriptRender';
import { createPortal } from 'react-dom';
import type { LiveTranscriptContinuity } from './liveTranscriptLayout';
import { useLiveTranscriptTurns } from './useLiveTranscriptTurns';
import LiveTranscriptTurn from './LiveTranscriptTurn';
import LiveTranscriptViewport from './LiveTranscriptViewport';
import { useLiveTranscriptFollow } from './useLiveTranscriptFollow';
import TranscriptUtterance from './TranscriptUtterance';
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { RefObject } from 'react';
import { AudioLines, ArrowDown } from 'lucide-react';
import type { Snapshot } from './api';

const Transcript = memo(function Transcript({
  onError,
  rememberReady = false,
  continuity,
  editedText,
  snapshot,
  player,
  playable,
  live,
  preparing = false,
  animateProvisional = false,
  durationHint = 0,
  query = '',
  next = 0,
}: {
  onError: (error: unknown) => void;
  rememberReady?: boolean;
  continuity?: LiveTranscriptContinuity;
  editedText?: string;
  snapshot: Snapshot | null;
  player: RefObject<HTMLAudioElement | null>;
  playable: boolean;
  live: boolean;
  preparing?: boolean;
  animateProvisional?: boolean;
  durationHint?: number;
  query?: string;
  next?: number;
}) {
  useEffect(() => {
    if (query) {
      const matches = Array.from(document.querySelectorAll<HTMLElement>('.utterance.search-match'));
      matches[next % Math.max(1, matches.length)]?.scrollIntoView({
        block: 'center',
        behavior: 'smooth',
      });
    }
  }, [query, next]);
  const projection = useMemo(() => projectTranscript(snapshot), [snapshot]);
  const continuous = live && !playable;
  const layoutRows = projection.rows;
  const displayRows = useLiveTailReveal(
    layoutRows,
    snapshot?.text || '',
    live && animateProvisional && !snapshot?.is_final,
    snapshot?.recording_id || '',
  );
  const speakerContext = useTranscriptSpeakerContext();
  const turnLookup = useMemo(
    () => new Map(speakerContext.data?.utterances?.map((turn) => [turn.utterance_index, turn])),
    [speakerContext.data],
  );
  const identities = useMemo(
    () => new Map(Array.from(turnLookup, ([index, turn]) => [index, turn.speaker_id])),
    [turnLookup],
  );
  const presented = useMemo(
    () => groupTranscriptRows(displayRows, continuous ? new Map() : identities),
    [displayRows, identities, continuous],
  );
  const transcriptDuration = useMemo(
    () => durationHint || presented.reduce((max, row) => Math.max(max, row.u.end_ms || 0), 0),
    [durationHint, presented],
  );
  const [remember, setRemember] = useState<RememberSelection | null>(null),
    [voiceNotice, setVoiceNotice] = useState('');
  useEffect(() => {
    setRemember(null);
    setVoiceNotice('');
  }, [snapshot?.recording_id, snapshot?.version]);
  useEffect(() => {
    if (!voiceNotice) return;
    const timer = setTimeout(() => setVoiceNotice(''), 2500);
    return () => clearTimeout(timer);
  }, [voiceNotice]);
  const readingCorrection = useRef<(() => void) | null>(null);
  const livePlan = useLiveTranscriptTurns(presented, continuous, snapshot?.recording_id || '');
  const liveTurns = livePlan?.turns || [];
  const grouped = editedText === undefined && !live && snapshot?.is_final === true;
  const actions = useTranscriptActions(
    presented,
    grouped,
    (row) => {
      const turn = row.sourceIndex === null ? undefined : turnLookup.get(row.sourceIndex);
      if (turn?.utterance_id)
        speakerContext.edit(row.speaker ?? '__unknown', turn.utterance_id, 'one');
    },
    (row) =>
      speakerContext.editable &&
      row.sourceIndex !== null &&
      !!turnLookup.get(row.sourceIndex)?.utterance_id,
    snapshot?.recording_id || '',
    {
      reason: rememberReady ? tr('此段没有有效的音频时间') : tr('请先保存原音'),
      available: (row) =>
        rememberReady &&
        row.sourceIndex !== null &&
        row.u.start_ms !== null &&
        row.u.end_ms !== null &&
        row.u.end_ms > row.u.start_ms &&
        !!turnLookup.get(row.sourceIndex)?.utterance_id,
      start: (row) => {
        const turn = row.sourceIndex === null ? undefined : turnLookup.get(row.sourceIndex);
        if (turn && snapshot)
          setRemember({
            recordingId: snapshot.recording_id,
            utteranceId: turn.utterance_id,
            version: snapshot.version,
            assignmentRevision: speakerContext.data?.assignment_revision || 0,
            name: turn.display_name,
            text: row.u.text,
            seconds: Math.max(0, ((row.u.end_ms || 0) - (row.u.start_ms || 0)) / 1000),
          });
      },
    },
  );
  const { bottom, following, stop, resume } = useLiveTranscriptFollow(
    live,
    snapshot?.version,
    snapshot?.text,
    displayRows.at(-1)?.u.text,
    snapshot?.recording_id,
    continuous ? liveTurns.at(-1)?.text : layoutRows.at(-1)?.u.text,
    continuity,
    livePlan?.preserve,
    readingCorrection,
  );
  useTranscriptCulling(bottom, grouped && presented.length >= 100, presented);
  const [currentIndex, setCurrentIndex] = useState(-1);
  const currentUtterance = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const audio = player.current;
    if (!audio || !playable) {
      setCurrentIndex(-1);
      return;
    }
    let previous: number | null = null;
    const tick = () => {
      const time = audio.currentTime * 1000;
      const index =
        snapshot?.utterances?.findIndex(
          (u) => u.start_ms !== null && u.end_ms !== null && time >= u.start_ms && time < u.end_ms,
        ) ?? -1;
      if (index !== previous) {
        previous = index;
        setCurrentIndex(index);
      }
    };
    tick();
    audio.addEventListener('timeupdate', tick);
    audio.addEventListener('seeked', tick);
    return () => {
      audio.removeEventListener('timeupdate', tick);
      audio.removeEventListener('seeked', tick);
    };
  }, [playable, player, snapshot]);
  useEffect(() => {
    if (!live && following && currentIndex >= 0)
      currentUtterance.current?.scrollIntoView({
        block: 'nearest',
        behavior: 'smooth',
      });
  }, [currentIndex, live, following]);
  const seek = useCallback(
    (ms: number | null) => {
      const audio = player.current;
      if (!audio || ms === null || !Number.isFinite(ms)) return;
      stop();
      audio.currentTime = Math.max(0, ms / 1000);
      if (audio.paused)
        void audio.play().catch((error) => {
          if (error.name !== 'AbortError') onError(new Error(tr('无法播放音频，请重试')));
        });
    },
    [player, stop, onError],
  );
  const axis = useTranscriptAxis(presented, bottom, snapshot?.recording_id || '', stop);
  const contentHistory = useRef({ scope: snapshot?.recording_id, seen: false });
  if (contentHistory.current.scope !== snapshot?.recording_id)
    contentHistory.current = { scope: snapshot?.recording_id, seen: false };
  if (projection.rows.length) contentHistory.current.seen = true;
  if (editedText !== undefined)
    return (
      <div className="transcript-body edited-transcript-body" data-kind="edited">
        <p className="plain-transcript">{editedText || tr('编辑稿为空')}</p>
      </div>
    );
  const empty = !projection.rows.length;
  const emptyContent = (
    <div className="transcript-empty" data-live-empty={live || undefined}>
      <span className={live ? 'listening-icon' : ''}>
        <AudioLines size={32} />
      </span>
      <h3>{preparing ? tr('等待共享音频') : live ? tr('正在聆听') : tr('尚无转写文字')}</h3>
      <p>
        {preparing
          ? tr('录音开始后会显示转写文字。')
          : live
            ? tr('声音会在这里，慢慢成为文字。')
            : playable
              ? tr('识别未返回文字，已有音频仍可回放。')
              : tr('当前没有可显示的转写文字。')}
      </p>
    </div>
  );
  if (empty && (!live || !contentHistory.current.seen)) return emptyContent;
  return (
    <>
      <div
        className={`transcript-body ${grouped ? 'grouped-transcript' : ''}`}
        {...actions.handlers}
        data-version={snapshot?.version}
        data-final={snapshot?.is_final}
        onWheel={live ? undefined : stop}
        onTouchMove={live ? undefined : stop}
      >
        <LiveTranscriptViewport
          correction={readingCorrection}
          content={continuous ? liveTurns : presented}
          enabled={continuous}
          following={following && !livePlan?.preserve}
          scope={snapshot?.recording_id || ''}
        >
          <div data-live-leading aria-hidden="true" />
          {empty && (
            <>
              <div data-live-empty-reserve aria-hidden="true" />
              {emptyContent}
            </>
          )}
          {continuous
            ? liveTurns.map((turn) => (
                <LiveTranscriptTurn key={turn.key} turn={turn} query={query} />
              ))
            : presented.map(({ key, sourceIndex, u, continuation }, displayIndex) => (
                <TranscriptUtterance
                  key={key}
                  displayKey={key}
                  grouped={grouped}
                  continuation={grouped && continuation}
                  selected={actions.selectedKey === key}
                  u={u}
                  i={sourceIndex ?? displayIndex}
                  detached={sourceIndex === null}
                  current={sourceIndex !== null && sourceIndex === currentIndex}
                  currentUtterance={currentUtterance}
                  playable={playable}
                  player={player}
                  query={query}
                  seek={seek}
                />
              ))}
        </LiveTranscriptViewport>
        {live &&
          !following &&
          createPortal(
            <button
              className="live-follow-button"
              onClick={resume}
              aria-label={tr('回到最新并继续跟随')}
              title={tr('回到最新并继续跟随')}
            >
              <ArrowDown size={21} />
              <span>{tr('回到最新')}</span>
            </button>,
            bottom.current?.closest('.transcript-card')?.querySelector('.live-follow-slot') ||
              document.body,
          )}
        <div ref={bottom} className={live ? 'live-transcript-end' : undefined} />
      </div>
      {grouped && playable && (
        <TranscriptTimeline
          player={player}
          rows={presented}
          durationHint={transcriptDuration}
          preview={axis.preview}
          begin={axis.begin}
        />
      )}
      {actions.overlay}
      {remember &&
        createPortal(
          <RememberVoiceSheet
            key={remember.recordingId + remember.utteranceId}
            selection={remember}
            close={() => setRemember(null)}
            onError={onError}
            onSaved={(name) => {
              setRemember(null);
              setVoiceNotice(tr('已将“{0}”加入声纹库', name));
            }}
          />,
          document.body,
        )}
      {voiceNotice &&
        createPortal(
          <div className="transcript-action-toast" role="status">
            {voiceNotice}
          </div>,
          document.body,
        )}
    </>
  );
});

export default Transcript;
