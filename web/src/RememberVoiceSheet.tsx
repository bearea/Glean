import { t as tr } from './i18n';
import { useEffect, useRef, useState } from 'react';
import {
  X,
  UserRound,
  Play,
  Pause,
  Link,
  Repeat2,
  Check,
  AlertCircle,
  LoaderCircle,
  CheckCircle2,
} from 'lucide-react';
import MobileSheet from './MobileSheet';
import { ApiError, request } from './api';
import { voiceprints } from './voiceprints';
import type { Voiceprint } from './voiceprints';
import { errorMessage } from './session';
import './RememberVoiceSheet.css';
export type RememberSelection = {
  recordingId: string;
  utteranceId: string;
  version: number;
  assignmentRevision: number;
  name: string;
  text: string;
  seconds: number;
};
type Sample = {
  sample_id: string;
  duration: number;
  original_duration: number;
  real_duration: number;
  supplemented_count: number;
  repeat_count: number;
  strategy: 'auto' | 'repeat';
  display_name: string;
  text: string;
  audio_url: string;
};
const seconds = (n: number) => '00:' + Math.floor(n).toString().padStart(2, '0');
export default function RememberVoiceSheet({
  selection,
  close,
  onSaved,
  onError,
}: {
  selection: RememberSelection;
  close: () => void;
  onSaved: (name: string) => void;
  onError: (error: unknown) => void;
}) {
  const [name, setName] = useState(/^说话人|^vp_/.test(selection.name) ? '' : selection.name),
    [strategy, setStrategy] = useState<'auto' | 'repeat'>('auto'),
    [sample, setSample] = useState<Sample | null>(null),
    [audioUrl, setAudioUrl] = useState(''),
    [wave, setWave] = useState<number[]>(Array(64).fill(0.12)),
    [people, setPeople] = useState<Voiceprint[]>([]),
    [target, setTarget] = useState(''),
    [consent, setConsent] = useState(false),
    [loading, setLoading] = useState(true),
    [pending, setPending] = useState(false),
    [error, setError] = useState(''),
    [retry, setRetry] = useState(0),
    [playing, setPlaying] = useState(false),
    [position, setPosition] = useState(0),
    [outcome, setOutcome] = useState<Voiceprint | null>(null),
    [uncertain, setUncertain] = useState(false);
  const life = useRef(new AbortController()),
    audio = useRef<HTMLAudioElement | null>(null),
    requestId = useRef(crypto.randomUUID()),
    generation = useRef(0),
    sampleRef = useRef<Sample | null>(null),
    pendingRef = useRef(false),
    mounted = useRef(true);
  const short = selection.seconds < 5;
  function fail(e: unknown) {
    if (!mounted.current) return;
    if (e instanceof ApiError && e.status === 401) onError(e);
    else setError(errorMessage(e));
  }
  function discard(id: string) {
    void request('/api/asr/voiceprint-samples/' + id, { method: 'DELETE' }).catch(() => {});
  }
  useEffect(() => {
    window.getSelection()?.removeAllRanges();
    const previous = document.activeElement as HTMLElement | null;
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !pendingRef.current) {
        e.preventDefault();
        e.stopPropagation();
        close();
      }
    };
    document.addEventListener('keydown', key);
    return () => {
      document.removeEventListener('keydown', key);
      if (previous?.isConnected) previous.focus({ preventScroll: true });
    };
  }, [close]);
  useEffect(() => {
    mounted.current = true;
    const abort = new AbortController(),
      player = audio.current;
    life.current = abort;
    return () => {
      mounted.current = false;
      abort.abort();
      player?.pause();
      if (sampleRef.current && !pendingRef.current) discard(sampleRef.current.sample_id);
    };
  }, []);
  useEffect(() => {
    const abort = new AbortController();
    voiceprints
      .list(abort.signal)
      .then((data) => {
        if (!abort.signal.aborted) setPeople(data.items);
      })
      .catch((e) => {
        if (!abort.signal.aborted) fail(e);
      });
    return () => abort.abort();
  }, [retry]);
  useEffect(() => {
    const epoch = ++generation.current,
      abort = new AbortController();
    let url = '',
      identity: string | undefined,
      kept = false;
    if (sampleRef.current) discard(sampleRef.current.sample_id);
    sampleRef.current = null;
    setSample(null);
    setAudioUrl('');
    setLoading(true);
    setError('');
    setPosition(0);
    setPlaying(false);
    requestId.current = crypto.randomUUID();
    void request<Sample>('/api/asr/recordings/' + selection.recordingId + '/voiceprint-samples', {
      method: 'POST',
      body: JSON.stringify({
        utterance_id: selection.utteranceId,
        version: selection.version,
        assignment_revision: selection.assignmentRevision,
        strategy,
      }),
      signal: abort.signal,
    })
      .then(async (data) => {
        identity = data.sample_id;
        if (abort.signal.aborted || epoch !== generation.current) {
          discard(identity);
          return;
        }
        sampleRef.current = data;
        const response = await fetch(data.audio_url, {
          credentials: 'same-origin',
          signal: abort.signal,
        });
        if (!response.ok) throw new ApiError(response.status, tr('声音预览读取失败，请重试'));
        const blob = await response.blob();
        if (abort.signal.aborted) return;
        url = URL.createObjectURL(blob);
        kept = true;
        setSample(data);
        setAudioUrl(url);
        // The server returns canonical PCM16 WAV. Read its real amplitude for the preview.
        const bytes = await blob.arrayBuffer(),
          view = new DataView(bytes);
        let at = 12,
          offset = -1,
          length = 0;
        while (at + 8 <= bytes.byteLength) {
          const tag = String.fromCharCode(...new Uint8Array(bytes, at, 4)),
            n = view.getUint32(at + 4, true);
          if (tag === 'data') {
            offset = at + 8;
            length = Math.min(n, bytes.byteLength - offset);
            break;
          }
          at += 8 + n + (n % 2);
        }
        if (offset >= 0 && length > 0) {
          const values = Array.from({ length: 64 }, (_, i) => {
            let peak = 0;
            const begin = Math.floor((i * length) / 128) * 2,
              end = Math.floor(((i + 1) * length) / 128) * 2;
            for (let k = begin; k + 1 < end; k += 2)
              peak = Math.max(peak, Math.abs(view.getInt16(offset + k, true)) / 32768);
            return Math.max(0.08, Math.min(1, peak * 3));
          });
          if (!abort.signal.aborted) setWave(values);
        }
      })
      .catch((e) => {
        if (!abort.signal.aborted) fail(e);
      })
      .finally(() => {
        if (!abort.signal.aborted && epoch === generation.current) setLoading(false);
      });
    return () => {
      abort.abort();
      if (url) URL.revokeObjectURL(url);
      if (identity && !kept) discard(identity);
    };
  }, [
    selection.recordingId,
    selection.utteranceId,
    selection.version,
    selection.assignmentRevision,
    strategy,
    retry,
  ]);
  async function toggle() {
    if (!audio.current || !audioUrl) return;
    if (playing) audio.current.pause();
    else
      try {
        await audio.current.play();
      } catch (e) {
        fail(e);
      }
  }
  async function save() {
    if (!sample || pendingRef.current || !name.trim() || !consent || outcome || uncertain) return;
    pendingRef.current = true;
    setPending(true);
    setError('');
    try {
      const value = await voiceprints.enroll(
        {
          display_name: name.trim(),
          sample_id: sample.sample_id,
          client_request_id: requestId.current,
          consent: true,
        },
        target || undefined,
        life.current.signal,
      );
      if (!mounted.current) return;
      setOutcome(value);
      if (value.state === 'active') onSaved(value.display_name);
      else setError(value.error || tr('注册结果尚待核对，请前往声纹库刷新核对，勿重复注册。'));
    } catch (e) {
      fail(e);
      if (!(e instanceof ApiError && [400, 404, 409, 422, 429].includes(e.status)))
        setUncertain(true);
      if (mounted.current) {
        try {
          const list = await voiceprints.list(life.current.signal);
          const uncertain = list.items.find((p) => p.id === target && p.state !== 'active');
          if (uncertain) setOutcome(uncertain);
        } catch {}
      }
    } finally {
      pendingRef.current = false;
      if (mounted.current) setPending(false);
    }
  }
  const updateTarget = (value: string) => {
    setTarget(value);
    if (value) {
      const person = people.find((p) => p.id === value);
      if (person) setName(person.display_name);
    } else setName(/^说话人|^vp_/.test(selection.name) ? '' : selection.name);
  };
  return (
    <div className="sheet-backdrop remember-backdrop">
      <MobileSheet dismiss={close} blocked={pending}>
        <section
          className="native-sheet settings-sheet remember-sheet"
          role="dialog"
          aria-modal="true"
          aria-label={tr('记住声纹')}
          aria-busy={loading || pending}
        >
          <header>
            <h2>{tr('记住声纹')}</h2>
            <button
              className="icon remember-close"
              aria-label={tr('关闭记住声纹')}
              disabled={pending}
              onClick={close}
            >
              <X size={21} />
            </button>
          </header>
          <div className="remember-content ios-scroll">
            <div className="remember-source">
              <span className="remember-avatar">
                <UserRound size={26} />
              </span>
              <span>
                {short ? tr('原始片段') : tr('来自当前段落')} · {seconds(selection.seconds)}
              </span>
            </div>
            <div className="remember-preview">
              {!short && <p className="remember-quote">{selection.text}</p>}
              <div className="remember-player">
                <button
                  className="remember-play"
                  aria-label={playing ? tr('暂停试听') : tr('试听声音片段')}
                  disabled={loading || !audioUrl || pending}
                  onClick={() => void toggle()}
                >
                  {loading ? (
                    <LoaderCircle className="spin" size={19} />
                  ) : playing ? (
                    <Pause size={20} fill="currentColor" />
                  ) : (
                    <Play size={20} fill="currentColor" />
                  )}
                </button>
                <div className="remember-track">
                  <div className="remember-wave" aria-hidden="true">
                    {wave.map((value, i) => (
                      <i
                        key={i}
                        style={{
                          height: Math.max(3, value * 28),
                          background:
                            i / 64 <= position / (sample?.duration || 1)
                              ? 'var(--blue)'
                              : undefined,
                        }}
                      />
                    ))}
                  </div>
                  <div className="remember-times">
                    <span>{seconds(position)}</span>
                    <span>{seconds(sample?.duration || Math.max(5, selection.seconds))}</span>
                  </div>
                </div>
              </div>
              <audio
                ref={audio}
                src={audioUrl || undefined}
                onPlay={() => setPlaying(true)}
                onPause={() => setPlaying(false)}
                onEnded={() => {
                  setPlaying(false);
                  setPosition(0);
                }}
                onTimeUpdate={(e) => setPosition(e.currentTarget.currentTime)}
              />
            </div>
            {short && (
              <div className="remember-short">
                <div className="remember-warning">
                  <AlertCircle size={19} />
                  <div>
                    <strong>{tr('片段不足 5 秒')}</strong>
                    <p>{tr('重复拼接只延长时长，不增加声音信息。')}</p>
                  </div>
                </div>
                <button
                  className={'remember-option ' + (strategy === 'auto' ? 'selected' : '')}
                  role="radio"
                  aria-checked={strategy === 'auto'}
                  disabled={pending || !!outcome || uncertain}
                  onClick={() => setStrategy('auto')}
                >
                  <Link size={20} />
                  <span>
                    <strong>
                      {tr('补充同一人的其他片段')} <small>{tr('默认')}</small>
                    </strong>
                    <em>
                      {sample
                        ? tr(
                            '补充 {0} 段{1} · {2} 秒',
                            sample.supplemented_count,
                            sample.repeat_count
                              ? tr('，自动重复当前片段 ') + sample.repeat_count + tr(' 次')
                              : '',
                            sample.duration.toFixed(1),
                          )
                        : tr('优先补充真实发言，仍不足时自动重复当前片段')}
                    </em>
                  </span>
                  <i>{strategy === 'auto' && <Check size={12} />}</i>
                </button>
                <button
                  className={'remember-option ' + (strategy === 'repeat' ? 'selected' : '')}
                  role="radio"
                  aria-checked={strategy === 'repeat'}
                  disabled={pending || !!outcome || uncertain}
                  onClick={() => setStrategy('repeat')}
                >
                  <Repeat2 size={20} />
                  <span>
                    <strong>{tr('重复当前片段')}</strong>
                    <em>{tr('仅使用当前声音，自动拼接至不少于 5 秒')}</em>
                  </span>
                  <i>{strategy === 'repeat' && <Check size={12} />}</i>
                </button>
              </div>
            )}
            <label className="remember-label">
              {tr('姓名或称呼')}
              <input
                aria-label={tr('声纹姓名或称呼')}
                placeholder={tr('输入姓名或称呼')}
                maxLength={32}
                value={name}
                disabled={pending || !!target || !!outcome || uncertain}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <div className="remember-label">{tr('保存方式')}</div>
            <div className="remember-save-mode">
              <button
                className={!target ? 'selected' : ''}
                disabled={pending || !!outcome || uncertain}
                onClick={() => updateTarget('')}
              >
                <i>{!target && <Check size={12} />}</i>
                {tr('新建人物')}
              </button>
              <label className={target ? 'selected' : ''}>
                <i>{!!target && <Check size={12} />}</i>
                <select
                  aria-label={tr('更新已有声纹')}
                  value={target}
                  disabled={pending || !!outcome || uncertain}
                  onChange={(e) => updateTarget(e.target.value)}
                >
                  <option value="">{tr('更新已有声纹')}</option>
                  {people
                    .filter((p) => p.state === 'active')
                    .map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.display_name}
                      </option>
                    ))}
                </select>
              </label>
            </div>
            {!!target && (
              <p className="remember-update-note">
                {tr('将替换所选人物的声音样本，保留原姓名、“我”的标记和启用状态。')}
              </p>
            )}
          </div>
          <footer className="remember-footer">
            <label className="remember-consent">
              <input
                type="checkbox"
                checked={consent}
                disabled={pending || !!outcome || uncertain}
                onChange={(e) => setConsent(e.target.checked)}
              />
              <span>{tr('已确认是同一人声音，并已获得本人同意')}</span>
            </label>
            <div className="remember-feedback" aria-live="polite">
              {error && (
                <span role="alert">
                  {uncertain ? tr('注册结果暂未确认，请关闭后前往声纹库核对，勿重复注册。') : error}
                </span>
              )}
              {loading && !error && <span>{tr('正在准备声音片段…')}</span>}
              {!loading && error && !pending && !outcome && !uncertain && (
                <button className="text-button" onClick={() => setRetry((n) => n + 1)}>
                  {tr('重新读取')}
                </button>
              )}
            </div>
            <button
              className="button remember-submit"
              disabled={
                loading ||
                pending ||
                !sample ||
                !audioUrl ||
                !name.trim() ||
                !consent ||
                !!outcome ||
                uncertain
              }
              onClick={() => void save()}
            >
              {pending ? (
                <>
                  <LoaderCircle className="spin" size={18} />
                  {tr('正在注册，请稍候')}
                </>
              ) : outcome || uncertain ? (
                <>
                  <CheckCircle2 size={18} />
                  {tr('请前往声纹库核对')}
                </>
              ) : target ? (
                tr('确认更新声纹')
              ) : short ? (
                tr('尝试注册声纹')
              ) : (
                tr('加入声纹库')
              )}
            </button>
            <p>{tr('保存后用于后续录音和导入音频的姓名匹配')}</p>
          </footer>
        </section>
      </MobileSheet>
    </div>
  );
}
