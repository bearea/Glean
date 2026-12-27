import { t as tr } from './i18n';
import { installation } from './installation';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ArrowUp, LoaderCircle, Mic, Square, X } from 'lucide-react';
import { DictationSession, type DictationState } from './dictation';
import { request, clock } from './api';
import VoiceWaveform from './VoiceWaveform';

type Voice = {
  messageId: string;
  draft: string;
  session: DictationSession;
  cancelled: boolean;
  sendRequested: boolean;
  finalText?: string;
};
type Phase = 'idle' | 'preparing' | 'recording' | 'transcribing' | 'review' | 'failed';
export default function ChatComposer({
  text,
  onText,
  send,
  stop,
  streaming,
  disabled,
  microphoneBusy,
  scopeKey,
  suspended,
  global,
  onError,
  onBusy,
}: {
  text: string;
  onText: (value: string) => void;
  send: (text: string, id?: string) => Promise<void>;
  stop: () => void;
  streaming: boolean;
  disabled: boolean;
  microphoneBusy: boolean;
  scopeKey: string;
  suspended: boolean;
  global: boolean;
  onError: (error: unknown) => void;
  onBusy: (busy: boolean) => void;
}) {
  const [phase, setPhase] = useState<Phase>('idle'),
    [seconds, setSeconds] = useState(0),
    [wave, setWave] = useState<number[]>(Array(90).fill(0)),
    [error, setError] = useState(''),
    [voiceAudio, setVoiceAudio] = useState<string | null>(null),
    [captureWarning, setCaptureWarning] = useState('');
  const voice = useRef<Voice | null>(null),
    input = useRef<HTMLTextAreaElement>(null),
    alive = useRef(true),
    phaseRef = useRef(phase);
  phaseRef.current = phase;
  useEffect(
    () => () => {
      if (voiceAudio) URL.revokeObjectURL(voiceAudio);
    },
    [voiceAudio],
  );
  const active = phase !== 'idle';
  useLayoutEffect(() => {
    const el = input.current;
    if (el) {
      el.style.height = '28px';
      el.style.height = Math.min(100, Math.max(28, el.scrollHeight)) + 'px';
    }
  }, [text, phase]);
  function cancel() {
    setCaptureWarning('');
    if (voiceAudio) URL.revokeObjectURL(voiceAudio);
    setVoiceAudio(null);
    onBusy(false);
    const v = voice.current;
    voice.current = null;
    if (v) {
      v.cancelled = true;
      v.session.cancel();
    }
    if (alive.current) {
      setPhase('idle');
      setError('');
      setWave(Array(90).fill(0));
    }
  }
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      cancel();
    };
  }, []);
  useEffect(() => {
    cancel();
  }, [scopeKey, suspended]);
  async function submit(v: Voice) {
    if (v.cancelled || voice.current !== v || !alive.current) return;
    const spoken = v.finalText?.trim();
    if (!spoken) {
      setPhase('failed');
      setError(tr('未识别到文字，可重新录音或取消'));
      return;
    }
    const merged = [v.draft.trim(), spoken].filter(Boolean).join('\n');
    voice.current = null;
    v.session.cancel();
    setVoiceAudio(null);
    onBusy(false);
    setPhase('idle');
    onText(merged);
    await send(merged, v.messageId);
  }
  async function begin() {
    if (voice.current || disabled || streaming || microphoneBusy) return;
    setError('');
    setPhase('preparing');
    setSeconds(0);
    setWave(Array(90).fill(0));
    onBusy(true);
    const context = new AudioContext();
    void context.resume();
    let v: Voice;
    const update = (state: DictationState) => {
      if (!v || v.cancelled || voice.current !== v || !alive.current) return;
      setSeconds(state.seconds);
      setWave(state.wave);
      setCaptureWarning(state.captureWarning || '');
      if (state.audio) {
        setVoiceAudio((previous) => {
          if (previous) URL.revokeObjectURL(previous);
          return URL.createObjectURL(state.audio!);
        });
      }
      if (state.error) setError(state.error);
      if (state.phase === 'listening') setPhase('recording');
      else if (state.phase === 'finishing') {
        setPhase('transcribing');
      } else if (state.phase === 'done') {
        v.finalText = state.text;
        if (v.sendRequested) void submit(v);
        else {
          setPhase('review');
          setError(tr('录音已结束，点击发送或取消'));
        }
      } else if (state.phase === 'error') {
        setPhase('failed');
        setError(state.error || tr('语音未完成，可重新录音或取消'));
      }
    };
    v = {
      messageId: crypto.randomUUID(),
      draft: text,
      session: new DictationSession(update, 60, context),
      cancelled: false,
      sendRequested: false,
    };
    voice.current = v;
    try {
      const config = await request<{ enabled: boolean; stream_url?: string }>(
        '/api/asr/dictation-config',
      );
      if (v.cancelled) return;
      if (!config.enabled || !config.stream_url)
        throw new Error(tr('语音输入暂不可用，请使用文字'));
      await v.session.start();
    } catch (e) {
      if (v.cancelled) return;
      v.session.cancel();
      setPhase('failed');
      setError(e instanceof Error ? e.message : tr('无法使用麦克风'));
      onError(e);
    }
  }
  async function transcribe() {
    const v = voice.current;
    if (
      !v ||
      v.cancelled ||
      phaseRef.current === 'transcribing' ||
      phaseRef.current === 'preparing'
    )
      return;
    if (phaseRef.current === 'failed') {
      cancel();
      void begin();
      return;
    }
    v.sendRequested = true;
    setError('');
    setPhase('transcribing');
    if (v.finalText !== undefined) await submit(v);
    else await v.session.finish();
  }
  const unavailable = microphoneBusy
    ? tr('会议录音正在使用麦克风')
    : streaming
      ? tr('请先停止生成')
      : disabled
        ? tr('正在加载对话')
        : tr('语音输入');
  return (
    <form
      className="chat-composer glass-composer"
      data-voice-state={phase}
      onSubmit={(event) => {
        event.preventDefault();
        if (active) void transcribe();
        else void send(text);
      }}
    >
      <div className="composer-capsule">
        <button
          type="button"
          className="composer-cancel"
          aria-label={tr('取消语音输入')}
          style={{
            visibility: active ? 'visible' : 'hidden',
            display: active ? undefined : 'none',
          }}
          onClick={cancel}
        >
          <X size={21} />
        </button>
        {active ? (
          <div className="voice-content" role="status" aria-live="polite">
            <VoiceWaveform
              wave={wave}
              recording={phase === 'recording'}
              processing={phase === 'transcribing'}
            />
            <span>
              {phase === 'preparing'
                ? tr('连接语音服务')
                : phase === 'transcribing'
                  ? tr('正在转录')
                  : phase === 'failed'
                    ? tr('语音未完成')
                    : phase === 'review'
                      ? tr('录音已结束')
                      : clock(seconds)}
            </span>
          </div>
        ) : (
          <textarea
            ref={input}
            aria-label={tr('输入你的问题')}
            placeholder={
              !installation.ai
                ? tr('搜索原文中的词语…')
                : global
                  ? tr('向你的资料提问…')
                  : tr('针对这份录音，问点什么…')
            }
            value={text}
            onChange={(event) => onText(event.target.value)}
            maxLength={10000}
            rows={1}
            onKeyDown={(event) => {
              if (
                event.key === 'Enter' &&
                !event.shiftKey &&
                !event.nativeEvent.isComposing &&
                matchMedia('(min-width:761px)').matches
              ) {
                event.preventDefault();
                void send(text);
              }
            }}
          />
        )}
        {installation.live_asr && !active && (
          <button
            type="button"
            className="composer-mic"
            aria-label={tr('语音输入')}
            title={unavailable}
            disabled={disabled || streaming || microphoneBusy}
            onClick={() => void begin()}
          >
            <Mic size={23} />
          </button>
        )}
        <button
          className="send-button"
          type={streaming ? 'button' : 'submit'}
          aria-label={
            streaming
              ? tr('停止生成')
              : phase === 'transcribing'
                ? tr('正在转录')
                : phase === 'failed'
                  ? tr('重新录音')
                  : active
                    ? tr('发送录音')
                    : tr('发送问题')
          }
          disabled={
            !streaming &&
            (disabled ||
              phase === 'preparing' ||
              phase === 'transcribing' ||
              (!active && !text.trim()))
          }
          onClick={streaming ? stop : undefined}
        >
          {streaming ? (
            <Square size={16} fill="currentColor" />
          ) : phase === 'transcribing' || phase === 'preparing' ? (
            <LoaderCircle size={21} className="spin" />
          ) : phase === 'failed' ? (
            <Mic size={21} />
          ) : (
            <ArrowUp size={24} />
          )}
        </button>
      </div>
      <p
        className={error ? 'composer-note has-error' : 'composer-note'}
        role={error ? 'alert' : undefined}
        title={error || undefined}
      >
        {error ||
          (!installation.ai
            ? tr('本地检索 · 无需 API Key')
            : active
              ? tr('录制时临时识别，聊天只保存文字')
              : global
                ? tr('仅依据所选资料 · AI 内容请核对')
                : tr('基于本份录音 · AI 内容请核对'))}
      </p>
      {captureWarning && (
        <div className="alert notice" role="status">
          <span>{captureWarning}</span>
          <button
            type="button"
            className="text-button"
            onClick={() => void voice.current?.session.cancelCaptureWait()}
          >
            {tr('取消等待，保留已交付原音')}
          </button>
        </div>
      )}
      {voiceAudio && (
        <a href={voiceAudio} download={tr('临时语音原音.wav')}>
          {tr('下载临时原音（取消后清除）')}
        </a>
      )}
    </form>
  );
}
