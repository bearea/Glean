import { libraryZone } from './libraryTime';
import { t as tr, locale as uiLocale } from './i18n';
import { useEffect, useRef, useState } from 'react';
import {
  AudioLines,
  ChevronLeft,
  ChevronRight,
  Plus,
  Search,
  ShieldCheck,
  UserRound,
  Upload,
  Mic,
  Square,
  LoaderCircle,
  RefreshCw,
  Copy,
  Check,
} from 'lucide-react';
import MobileSheet from './MobileSheet';
import StableSlot from './StableSlot';
import { useNativeDialog } from './NativeDialog';
import { ApiError, clock } from './api';
import { voiceprints, voiceprintStatus } from './voiceprints';
import type { Voiceprint } from './voiceprints';
import { microphone, Resampler, wav } from './audio';
import type { Microphone } from './audio';
import { errorMessage } from './session';
import VoiceWaveform from './VoiceWaveform';
import { WaveEnvelope } from './waveform';
import './VoiceprintsSheet.css';

type View = 'list' | 'detail' | 'enroll';
export default function VoiceprintsSheet({
  close,
  onError,
  microphoneBlocked = false,
}: {
  close: () => void;
  onError: (e: unknown) => void;
  microphoneBlocked?: boolean;
}) {
  const [view, setView] = useState<View>('list'),
    [items, setItems] = useState<Voiceprint[]>([]),
    [selected, setSelected] = useState<string | null>(null);
  const [loading, setLoading] = useState(true),
    [pending, setPending] = useState(false),
    [error, setError] = useState(''),
    [query, setQuery] = useState(''),
    [retry, setRetry] = useState(0),
    [name, setName] = useState('');
  const [wave, setWave] = useState<number[]>(Array(90).fill(0));
  const [sample, setSample] = useState<Blob | null>(null),
    [sampleUrl, setSampleUrl] = useState(''),
    [duration, setDuration] = useState(0),
    [recording, setRecording] = useState(false),
    [consent, setConsent] = useState(false),
    [idOpen, setIdOpen] = useState(false),
    [copied, setCopied] = useState(false);
  const session = useRef(new AbortController()),
    capture = useRef<Microphone | null>(null),
    context = useRef<AudioContext | null>(null),
    chunks = useRef<Int16Array[]>([]),
    sampleCount = useRef(0),
    starting = useRef(false),
    stopping = useRef(false),
    input = useRef<HTMLInputElement>(null),
    requestId = useRef(crypto.randomUUID()),
    dialogs = useNativeDialog();
  const person = items.find((p) => p.id === selected),
    busy = pending || recording;
  useEffect(() => {
    const controller = new AbortController();
    session.current = controller;
    return () => {
      controller.abort();
      void capture.current?.stop().catch(() => {});
      void context.current?.close().catch(() => {});
    };
  }, []);
  useEffect(() => {
    if (!sample) {
      setSampleUrl('');
      return;
    }
    const url = URL.createObjectURL(sample);
    setSampleUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [sample]);
  useEffect(() => {
    const abort = new AbortController();
    setLoading(true);
    setError('');
    voiceprints
      .list(abort.signal)
      .then((data) => {
        if (!abort.signal.aborted) {
          setItems(data.items);
        }
      })
      .catch((e) => {
        if (!abort.signal.aborted) fail(e);
      })
      .finally(() => {
        if (!abort.signal.aborted) setLoading(false);
      });
    return () => abort.abort();
  }, [retry]);
  function fail(e: unknown) {
    if (session.current.signal.aborted) return;
    if (e instanceof ApiError && e.status === 401) {
      onError(e);
      return;
    }
    setError(errorMessage(e));
  }
  function update(p: Voiceprint) {
    setItems((all) =>
      p.state === 'deleted'
        ? all.filter((x) => x.id !== p.id)
        : [p, ...all.filter((x) => x.id !== p.id)],
    );
  }
  async function action(fn: () => Promise<Voiceprint>) {
    if (pending) return;
    setPending(true);
    setError('');
    try {
      const p = await fn();
      if (session.current.signal.aborted) return;
      update(p);
      if (p.state === 'deleted') {
        setSelected(null);
        setView('list');
      }
      if (p.error) setError(p.error);
    } catch (e) {
      fail(e);
    } finally {
      if (!session.current.signal.aborted) setPending(false);
    }
  }
  async function back() {
    if (busy) return;
    if (
      view === 'enroll' &&
      (sample || name) &&
      !(await dialogs.confirm({
        title: tr('放弃这次采集？'),
        body: tr('尚未注册的样本和姓名将被清除。'),
        confirmText: tr('放弃采集'),
      }))
    )
      return;
    if (session.current.signal.aborted) return;
    setError('');
    if (view === 'list') {
      close();
      return;
    }
    setSample(null);
    setConsent(false);
    setView(view === 'enroll' && selected ? 'detail' : 'list');
  }
  function begin(p?: Voiceprint) {
    setSelected(p?.id || null);
    setName(p?.display_name || '');
    setSample(null);
    setDuration(0);
    setWave(Array(90).fill(0));
    setConsent(false);
    setError('');
    requestId.current = crypto.randomUUID();
    setView('enroll');
  }
  async function stop() {
    if (stopping.current) return;
    stopping.current = true;
    try {
      await capture.current?.stop();
      capture.current = null;
      await context.current?.close();
      context.current = null;
      if (!session.current.signal.aborted) {
        setSample(wav(chunks.current));
        setDuration(sampleCount.current / 16000);
      }
    } catch (e) {
      fail(e);
    } finally {
      stopping.current = false;
      if (!session.current.signal.aborted) {
        setRecording(false);
        setPending(false);
      }
    }
  }
  async function record() {
    if (starting.current || busy || microphoneBlocked) return;
    starting.current = true;
    setPending(true);
    setError('');
    setSample(null);
    chunks.current = [];
    sampleCount.current = 0;
    setWave(Array(90).fill(0));
    requestId.current = crypto.randomUUID();
    try {
      const audio = (context.current = new AudioContext());
      await audio.resume();
      const resampler = new Resampler(audio.sampleRate),
        envelope = new WaveEnvelope(audio.sampleRate, 90);
      const mic = await microphone(
        audio,
        (data) => {
          const pcm = resampler.push(data),
            remaining = 480000 - sampleCount.current;
          if (remaining > 0) {
            const part = pcm.slice(0, remaining);
            chunks.current.push(part);
            sampleCount.current += part.length;
            if (envelope.push(data) && !session.current.signal.aborted) {
              setDuration(sampleCount.current / 16000);
              setWave([...envelope.history]);
            }
          }
          if (sampleCount.current >= 480000) void stop();
        },
        () => {
          if (!session.current.signal.aborted) {
            setError(tr('音频采集中断，请重新录制。'));
            void stop();
          }
        },
        'voiceprint',
        undefined,
        undefined,
        {
          signal: session.current.signal,
          onInterrupted: () => {
            if (!session.current.signal.aborted) {
              setError(tr('录音已中断，请重新录制。'));
              void stop();
            }
          },
        },
      );
      if (session.current.signal.aborted) {
        await mic.stop().catch(() => {});
        return;
      }
      capture.current = mic;
      setRecording(true);
      setDuration(0);
    } catch (e) {
      fail(e);
      await context.current?.close().catch(() => {});
      context.current = null;
    } finally {
      starting.current = false;
      if (!session.current.signal.aborted) setPending(false);
    }
  }
  async function choose(file?: File) {
    if (!file) return;
    setError('');
    if (file.size > 10 * 1024 * 1024) {
      setError(tr('请选择10MB以内的音频样本。'));
      return;
    }
    setSample(file);
    requestId.current = crypto.randomUUID();
    setDuration(0);
  }
  async function register() {
    if (!sample || !consent || !name.trim() || busy) return;
    setPending(true);
    setError('');
    try {
      const uploaded = await voiceprints.upload(sample, session.current.signal);
      const result = await voiceprints.enroll(
        {
          display_name: name.trim(),
          sample_id: uploaded.sample_id,
          consent,
          client_request_id: requestId.current,
        },
        selected || undefined,
        session.current.signal,
      );
      if (session.current.signal.aborted) return;
      update(result);
      setSelected(result.id);
      setSample(null);
      setView('detail');
      if (result.error) setError(result.error);
    } catch (e) {
      fail(e);
      if (!session.current.signal.aborted) {
        void voiceprints
          .list(session.current.signal)
          .then((data) => {
            if (!session.current.signal.aborted) setItems(data.items);
          })
          .catch(() => {});
      }
    } finally {
      if (!session.current.signal.aborted) setPending(false);
    }
  }
  async function setSelf() {
    if (!person || pending) return;
    const current = items.find((p) => p.is_self);
    if (
      !person.is_self &&
      current &&
      !(await dialogs.confirm({
        title: tr('更换我的声纹？'),
        body: tr(
          '将从“{0}”切换为“{1}”，仅对新录音生效。',
          current.display_name,
          person.display_name,
        ),
        confirmText: tr('设为我'),
      }))
    )
      return;
    if (session.current.signal.aborted) return;
    setPending(true);
    setError('');
    try {
      const data = await voiceprints.self(
        person.is_self ? null : person.id,
        session.current.signal,
      );
      if (!session.current.signal.aborted) setItems(data.items);
    } catch (e) {
      fail(e);
    } finally {
      if (!session.current.signal.aborted) setPending(false);
    }
  }
  async function rename() {
    if (!person) return;
    const value = await dialogs.prompt({
      title: tr('修改姓名'),
      value: person.display_name,
      maxLength: 32,
      confirmText: tr('保存'),
    });
    if (value && !session.current.signal.aborted)
      await action(() => voiceprints.rename(person.id, value, session.current.signal));
  }
  async function remove() {
    if (!person) return;
    if (
      (await dialogs.confirm({
        title: tr('删除此声纹？'),
        body: tr('将停止后续匹配并提交服务端软删除。已生成的文稿不受影响。'),
        confirmText: tr('删除声纹'),
        danger: true,
      })) &&
      !session.current.signal.aborted
    )
      await action(() => voiceprints.remove(person.id, session.current.signal));
  }
  return (
    <div className="sheet-backdrop vp-backdrop">
      <MobileSheet dismiss={() => void back()} blocked={busy} active={!dialogs.dialog}>
        <section
          className="native-sheet vp-sheet"
          role="dialog"
          aria-modal="true"
          aria-label={
            view === 'list' ? tr('声纹库') : view === 'enroll' ? tr('添加声纹') : tr('声纹详情')
          }
          aria-busy={pending}
        >
          <header>
            <button className="text-button vp-back" disabled={busy} onClick={() => void back()}>
              <ChevronLeft size={18} />
              {view === 'enroll' ? tr('取消') : tr('返回')}
            </button>
            <h2>
              {view === 'list'
                ? tr('声纹库')
                : view === 'enroll'
                  ? selected
                    ? tr('重新采集')
                    : tr('添加声纹')
                  : tr('声纹详情')}
            </h2>
            {view === 'list' ? (
              <button
                className="text-button vp-add"
                disabled={loading || items.length >= 50}
                onClick={() => begin()}
              >
                <Plus size={17} />
                {tr('添加')}
              </button>
            ) : (
              <span className="sheet-header-space" />
            )}
          </header>
          <div className="vp-content ios-scroll">
            {view === 'list' && (
              <>
                <div className="vp-intro">
                  <h3>{tr('让录音认出熟悉的声音')}</h3>
                  <p>{tr('设置人物声纹、启用范围和“我”的标记。')}</p>
                </div>
                <label className="vp-search">
                  <Search size={19} />
                  <input
                    aria-label={tr('搜索声纹姓名')}
                    placeholder={tr('搜索姓名')}
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    maxLength={32}
                  />
                </label>
                <div className="vp-count">
                  <span>
                    {tr('已注册')} {items.length} / 50
                  </span>
                  <span>
                    {tr('已启用')} {items.filter((p) => p.state === 'active' && p.enabled).length}{' '}
                    {tr('人')}
                  </span>
                </div>
                <StableSlot
                  height={Math.max(
                    300,
                    items.filter((p) => p.display_name.includes(query.trim())).length * 93,
                  )}
                  loading={loading}
                  error={loading ? undefined : !items.length && error ? error : undefined}
                  retry={() => setRetry((n) => n + 1)}
                  label={tr('正在读取声纹库')}
                >
                  <div className="vp-card vp-people">
                    {items
                      .filter((p) => p.display_name.includes(query.trim()))
                      .map((p, i) => (
                        <button
                          className="vp-person"
                          key={p.id}
                          onClick={() => {
                            setSelected(p.id);
                            setView('detail');
                            setIdOpen(false);
                            setError('');
                          }}
                        >
                          <span className={'vp-avatar color-' + (i % 3)}>
                            {i % 3 === 0 ? <AudioLines size={27} /> : <UserRound size={27} />}
                          </span>
                          <span className="vp-person-text">
                            <strong>
                              {p.display_name}
                              {!!p.is_self && <span className="vp-self-badge">{tr('我')}</span>}
                            </strong>
                            <small
                              className={p.state === 'active' && p.enabled ? 'is-enabled' : ''}
                            >
                              <i />
                              {voiceprintStatus(p)}
                            </small>
                          </span>
                          <ChevronRight size={18} />
                        </button>
                      ))}
                    {!loading && !items.length && (
                      <div className="vp-empty">
                        <AudioLines size={30} />
                        <strong>{tr('还没有声纹')}</strong>
                        <p>{tr('添加你自己或已获得授权的人物声音。')}</p>
                        <button className="text-button" onClick={() => begin()}>
                          {tr('添加第一个声纹')}
                        </button>
                      </div>
                    )}
                    {items.length > 0 &&
                      !items.some((p) => p.display_name.includes(query.trim())) && (
                        <div className="vp-empty">{tr('没有找到这个姓名')}</div>
                      )}
                  </div>
                </StableSlot>
                <div className="vp-private">
                  <ShieldCheck size={26} />
                  <div>
                    <strong>{tr('按账号保存')}</strong>
                    <p>{tr('声纹库和识别身份仅在当前账号内使用。')}</p>
                  </div>
                </div>
                <p className="vp-hint">{tr('未匹配的人保留说话人编号，你仍可手动修改姓名。')}</p>
              </>
            )}
            {view === 'enroll' && (
              <>
                <div className="vp-steps">
                  <span>
                    <b>1</b>
                    {tr('填写姓名')}
                  </span>
                  <i />
                  <span className={!sample ? 'current' : ''}>
                    <b>2</b>
                    {tr('采集声音')}
                  </span>
                  <i />
                  <span className={sample ? 'current' : ''}>
                    <b>3</b>
                    {tr('试听注册')}
                  </span>
                </div>
                <h3 className="vp-label">{tr('人物信息')}</h3>
                <label className="vp-card vp-name">
                  <span>{tr('姓名')}</span>
                  <input
                    aria-label={tr('声纹显示姓名')}
                    value={name}
                    maxLength={32}
                    placeholder={tr('姓名或称呼')}
                    disabled={busy || !!selected}
                    onChange={(e) => setName(e.target.value)}
                  />
                </label>
                <p className="vp-hint">{tr('请使用容易辨认的姓名或称呼。')}</p>
                <div className="vp-card vp-sample">
                  <span className="vp-pill">{tr('建议录制 15–20 秒')}</span>
                  <h3>{sample ? tr('试听声音样本') : tr('请本人自然朗读')}</h3>
                  <p className="vp-reading">
                    {tr(
                      '今天，我想用声音记录生活中的想法。无论是一次讨论，还是一个新的发现，都值得认真记下。',
                    )}
                  </p>
                  <div className="vp-wave">
                    <VoiceWaveform wave={wave} recording={recording} processing={pending} />
                  </div>
                  <div className="vp-timer">{clock(duration)} / 00:30</div>
                  {sample ? (
                    <>
                      <audio
                        controls
                        src={sampleUrl}
                        preload="metadata"
                        onLoadedMetadata={(e) => {
                          const n = e.currentTarget.duration;
                          if (Number.isFinite(n)) setDuration(n);
                        }}
                      />
                      <button
                        className="text-button"
                        disabled={busy}
                        onClick={() => {
                          setSample(null);
                          setDuration(0);
                        }}
                      >
                        {tr('重新选择或录制')}
                      </button>
                    </>
                  ) : (
                    <>
                      <button
                        className="vp-record"
                        aria-label={recording ? tr('结束声纹录音') : tr('开始声纹录音')}
                        disabled={pending || microphoneBlocked}
                        onClick={() => (recording ? void stop() : void record())}
                      >
                        {pending ? (
                          <LoaderCircle size={25} className="spin" />
                        ) : recording ? (
                          <Square size={22} fill="currentColor" />
                        ) : (
                          <Mic size={27} />
                        )}
                      </button>
                      <span className="vp-record-label">
                        {recording ? tr('正在录音') : pending ? tr('正在准备') : tr('开始录音')}
                      </span>
                    </>
                  )}
                </div>
                <input
                  ref={input}
                  type="file"
                  accept="audio/*,.wav,.mp3,.m4a,.ogg,.webm"
                  hidden
                  onChange={(e) => {
                    void choose(e.target.files?.[0]);
                    e.target.value = '';
                  }}
                />
                <button
                  className="text-button vp-upload"
                  disabled={busy}
                  onClick={() => input.current?.click()}
                >
                  <Upload size={17} />
                  {tr('或上传音频样本')}
                </button>
                <p className="vp-hint vp-center">
                  {microphoneBlocked
                    ? tr('请先结束当前录音，再采集声纹；也可上传样本。')
                    : tr('请保持单人讲话，避免背景人声。样本需5～30秒。')}
                </p>
              </>
            )}
            {view === 'detail' && person && (
              <>
                <div className="vp-card vp-identity">
                  <span className="vp-avatar color-1">
                    <UserRound size={36} />
                  </span>
                  <div>
                    <div className="vp-title">
                      <h3>{person.display_name}</h3>
                      {!!person.is_self && <span className="vp-self-badge">{tr('我')}</span>}
                      <span
                        className={'vp-badge ' + (person.state === 'active' ? '' : 'is-pending')}
                      >
                        {person.state === 'active' ? tr('可用') : tr('待核对')}
                      </span>
                    </div>
                    <p>
                      {tr('更新于')}{' '}
                      {new Date(person.updated_at * 1000).toLocaleDateString(uiLocale, {
                        timeZone: libraryZone,
                      })}
                    </p>
                  </div>
                </div>
                {person.state === 'active' ? (
                  <>
                    <h3 className="vp-label">{tr('本人声纹')}</h3>
                    <div className="vp-card">
                      <button className="vp-row" disabled={pending} onClick={() => void setSelf()}>
                        <span>{person.is_self ? tr('这是我的声纹') : tr('设为我')}</span>
                        {person.is_self ? (
                          <span className="vp-self-action">{tr('取消标记')}</span>
                        ) : (
                          <ChevronRight size={18} />
                        )}
                      </button>
                    </div>
                    <p className="vp-hint">
                      {tr('“我”用于标记本人身份。实时录音只区分不同说话人，不使用声纹匹配姓名。')}
                    </p>
                    <h3 className="vp-label">{tr('使用范围')}</h3>
                    <div className="vp-card">
                      <button
                        className="vp-row"
                        role="switch"
                        aria-checked={!!person.enabled}
                        aria-label={tr('导入音频时自动匹配')}
                        disabled={pending}
                        onClick={() =>
                          void action(() =>
                            voiceprints.enable(person.id, !person.enabled, session.current.signal),
                          )
                        }
                      >
                        <span>{tr('导入音频时自动匹配')}</span>
                        <span className={'vp-toggle ' + (person.enabled ? 'on' : '')}>
                          <i />
                        </span>
                      </button>
                    </div>
                    <p className="vp-hint">
                      {tr('开启后，使用豆包转写新导入的音频时，会提交此人的声纹编号来匹配姓名。')}
                    </p>
                    <h3 className="vp-label">{tr('管理')}</h3>
                    <div className="vp-card vp-management">
                      <button className="vp-row" disabled={pending} onClick={() => void rename()}>
                        <span>{tr('修改姓名')}</span>
                        <ChevronRight size={18} />
                      </button>
                      <button className="vp-row" disabled={pending} onClick={() => begin(person)}>
                        <span>{tr('重新采集声音')}</span>
                        <ChevronRight size={18} />
                      </button>
                      <button
                        className="vp-row"
                        aria-expanded={idOpen}
                        onClick={() => {
                          setIdOpen((x) => !x);
                          setCopied(false);
                        }}
                      >
                        <span>{tr('查看声纹 ID')}</span>
                        <ChevronRight size={18} />
                      </button>
                      {idOpen && (
                        <div className="vp-id">
                          <code>{person.provider_id}</code>
                          <button
                            className="text-button"
                            aria-label={tr('复制声纹ID')}
                            onClick={() => {
                              void navigator.clipboard
                                .writeText(person.provider_id || '')
                                .then(() => {
                                  if (!session.current.signal.aborted) setCopied(true);
                                })
                                .catch(fail);
                            }}
                          >
                            {copied ? <Check size={17} /> : <Copy size={17} />}
                          </button>
                        </div>
                      )}
                    </div>
                    <div className="vp-card vp-delete">
                      <button className="vp-row" disabled={pending} onClick={() => void remove()}>
                        {tr('删除此声纹')}
                      </button>
                    </div>
                    <p className="vp-hint">
                      {tr('删除后停止后续匹配，已生成的文稿不受影响。')}
                      <br />
                      {tr('服务方声纹删除为软删除。')}
                    </p>
                  </>
                ) : (
                  <div className="vp-card vp-uncertain">
                    <RefreshCw size={26} />
                    <h3>{tr('操作结果尚待核对')}</h3>
                    <p>{tr('此声纹暂不参与匹配。刷新只核对服务端结果，不会重复注册。')}</p>
                    <button
                      className="button light"
                      disabled={pending}
                      onClick={() =>
                        void action(() => voiceprints.reconcile(person.id, session.current.signal))
                      }
                    >
                      {tr('刷新核对')}
                    </button>
                  </div>
                )}
              </>
            )}
            <div className="vp-feedback" hidden={view === 'enroll'} aria-live="polite">
              {error && <p role="alert">{error}</p>}
              {pending && <span role="status">{tr('正在处理，请稍候…')}</span>}
            </div>
          </div>
          {view === 'enroll' && (
            <div className="vp-enroll-footer">
              <label className="vp-consent">
                <input
                  type="checkbox"
                  checked={consent}
                  disabled={busy}
                  onChange={(e) => setConsent(e.target.checked)}
                />
                <span>{tr('已获得本人同意，将样本提交至豆包语音进行声纹注册与匹配')}</span>
              </label>
              <button
                className="button vp-submit"
                disabled={
                  busy || !sample || !consent || !name.trim() || duration < 5 || duration > 30
                }
                onClick={() => void register()}
              >
                {pending && <LoaderCircle size={17} className="spin" />}
                {pending
                  ? tr('正在注册，请稍候')
                  : sample
                    ? tr('确认注册声纹')
                    : tr('录完后试听并注册')}
              </button>
              <div className="vp-feedback" aria-live="polite">
                {error && <p role="alert">{error}</p>}
                {pending && <span role="status">{tr('正在处理，请稍候…')}</span>}
              </div>
            </div>
          )}
        </section>
      </MobileSheet>
      {dialogs.dialog}
    </div>
  );
}
