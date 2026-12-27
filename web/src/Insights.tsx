import { t as tr } from './i18n';
import { installation } from './installation';
import ImageCitations from './ImageCitations';
import { useMobileSheetDismiss } from './mobileGestures';
import { useChatViewport } from './useChatViewport';
import { reportUpdateState } from './reportUpdateState';
import CopyTextButton from './CopyTextButton';
import { meetingReportText } from './meetingReportText';
import AIRegenerationMenu from './AIRegenerationMenu';
import MeetingInfoCard from './MeetingInfoCard';
import { generationView } from './generationState';
import { useRecordingContext } from './RecordingContext';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import {
  Sparkles,
  MessageCircle,
  LoaderCircle,
  X,
  Share,
  Image as ImageIcon,
  GitBranch,
  ChevronRight,
} from 'lucide-react';
import { hasUsableMinutes } from './api';
import type { Summary } from './api';
import type { ReactNode } from 'react';
import Mindmap from './Mindmap';
import Chat from './Chat';
export default function Insights({
  preserveTranscriptPosition = false,
  recordingId,
  createdAt,
  initialReady,
  autoOpenReady = false,
  detailLoading = false,
  detailError,
  retryRead,
  final,
  sourceStatus,
  transcript,
  onError,
  onTitle,
}: {
  preserveTranscriptPosition?: boolean;
  recordingId: string;
  createdAt?: number;
  initialReady: boolean;
  autoOpenReady?: boolean;
  detailLoading?: boolean;
  detailError?: string;
  retryRead?: () => void;
  final: boolean;
  sourceStatus?: string;
  transcript: ReactNode;
  chat: () => void;
  onError: (e: unknown) => void;
  onTitle: (title: string) => void;
}) {
  const firstPosition = useRef(preserveTranscriptPosition);
  const context = useRecordingContext();
  const [wide, setWide] = useState(() => matchMedia('(min-width:1180px)').matches);
  const viewport = useRef<HTMLDivElement>(null),
    leftScroll = useRef(0),
    narrowScroll = useRef(0),
    stableWidth = useRef(innerWidth);
  useEffect(() => {
    const media = matchMedia('(min-width:1180px)');
    const change = () => {
      firstPosition.current = false;
      if (media.matches && scrollY) narrowScroll.current = scrollY;
      setWide(media.matches);
    };
    media.addEventListener('change', change);
    return () => media.removeEventListener('change', change);
  }, []);
  useLayoutEffect(() => {
    const restore = () => {
      if (matchMedia('(min-width:1180px)').matches) {
        const left = viewport.current?.querySelector<HTMLElement>(':scope > .transcript-card');
        if (left) left.scrollTop = leftScroll.current;
      }
      stableWidth.current = innerWidth;
    };
    const changed = () => {
      firstPosition.current = false;
      requestAnimationFrame(restore);
    };
    if (firstPosition.current) {
      /* Live handoff owns the initial anchor, including StrictMode replay. */
    } else if (wide) restore();
    else window.scrollTo({ top: narrowScroll.current, behavior: 'instant' });
    window.addEventListener('resize', changed);
    return () => window.removeEventListener('resize', changed);
  }, [wide]);
  const [everOpened, setEverOpened] = useState(initialReady);
  const [open, setOpen] = useState(initialReady),
    [mode, setMode] = useState<'minutes' | 'chat'>('minutes'),
    [graph, setGraph] = useState<'overview' | 'mindmap'>('overview'),
    [preview, setPreview] = useState(false);
  const [imageContext, setImageContext] = useState<
    { recording_id: string; occurrence_id: string; label: string } | undefined
  >();
  useEffect(() => {
    const ask = (event: Event) => {
      const detail = (event as CustomEvent).detail;
      if (detail.recordingId !== recordingId) return;
      setImageContext({
        recording_id: recordingId,
        occurrence_id: detail.occurrence_id,
        label: detail.label,
      });
      setOpen(true);
      setMode('chat');
    };
    const hide = (event: Event) => {
      if ((event as CustomEvent).detail === recordingId) setOpen(false);
    };
    window.addEventListener('glean:ask-image', ask);
    window.addEventListener('glean:close-minutes', hide);
    return () => {
      window.removeEventListener('glean:ask-image', ask);
      window.removeEventListener('glean:close-minutes', hide);
    };
  }, [recordingId]);
  const manualInteraction = useRef(false),
    autoOpened = useRef(initialReady);
  const showMinutes = () => {
    manualInteraction.current = true;
    setOpen(true);
    setMode('minutes');
  };
  const blurChat = () => {
    const input = pane.current?.querySelector<HTMLElement>('textarea:focus,input:focus');
    input?.blur();
  };
  const dismiss = () => {
    blurChat();
    manualInteraction.current = true;
    setOpen(false);
  };
  useEffect(() => {
    if (!autoOpenReady || autoOpened.current) return;
    autoOpened.current = true;
    if (!manualInteraction.current) {
      setMode('minutes');
      setOpen(true);
    }
  }, [autoOpenReady]);
  const data = context.intelligence,
    error = context.generationError;
  const readError = detailError || (!data ? error : '');
  const reportText = meetingReportText(data, context.background, context.data?.participants);
  const minutesState = generationView(data, 'summary'),
    titleState = generationView(data, 'title'),
    reportState = reportUpdateState(data);
  const overlay = useRef<HTMLDivElement>(null);
  useChatViewport(overlay, open && !wide);
  const pane = useRef<HTMLElement>(null),
    callbacks = useRef({ onError, onTitle });
  callbacks.current = { onError, onTitle };
  useMobileSheetDismiss(pane, open && !wide, dismiss);
  useEffect(() => {
    if (data?.title_status === 'ready' && data.title) callbacks.current.onTitle(data.title);
  }, [data?.title_status, data?.title]);
  useEffect(() => {
    const show = (event: Event) => {
      if ((event as CustomEvent).detail === recordingId) {
        showMinutes();
      }
    };
    window.addEventListener('glean:open-minutes', show);
    return () => window.removeEventListener('glean:open-minutes', show);
  }, [recordingId]);
  useEffect(() => {
    if (open) void context.refresh();
  }, [open, recordingId]);
  useEffect(() => {
    if (open) setEverOpened(true);
    if (!open) return;
    document.documentElement.classList.add('minutes-open');
    const targets = Array.from(
      document.querySelectorAll<HTMLElement>(
        '.playback-bar,.recorder-bar,.ios-detail-toolbar,.detail-heading,.detail-search,.meeting-preview,.transcript-card',
      ),
    ).filter((el) => !el.contains(pane.current) && !pane.current?.contains(el));
    const previous = targets.map((el) => ({
      el,
      inert: el.inert,
      aria: el.getAttribute('aria-hidden'),
    }));
    if (!wide)
      for (const { el } of previous) {
        el.inert = true;
        el.setAttribute('aria-hidden', 'true');
      }

    const key = (event: KeyboardEvent) => {
      if (document.querySelector('[role=alertdialog]')) return;
      const top = Array.from(document.querySelectorAll('[role=dialog]'))
        .filter((el) => el.getClientRects().length)
        .at(-1);
      if (event.key === 'Escape' && ((wide && !top) || top === pane.current)) {
        dismiss();
        return;
      }
      if (!wide && event.key === 'Tab' && top === pane.current) {
        const items = Array.from(
          pane.current?.querySelectorAll<HTMLElement>(
            'button:not(:disabled),input:not(:disabled),textarea:not(:disabled),a[href]',
          ) || [],
        ).filter((el) => el.getClientRects().length);
        const first = items[0],
          last = items.at(-1);
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last?.focus({ preventScroll: true });
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus({ preventScroll: true });
        }
      }
    };
    document.addEventListener('keydown', key);
    return () => {
      for (const { el, inert, aria } of previous) {
        el.inert = inert;
        if (aria === null) el.removeAttribute('aria-hidden');
        else el.setAttribute('aria-hidden', aria);
      }
      document.documentElement.classList.remove('minutes-open');
      document.removeEventListener('keydown', key);
    };
  }, [open, wide]);
  async function retry() {
    await context.updateReport();
  }
  async function share() {
    if (!data) return;
    const text = [
      data.title,
      data.summary,
      ...(data.minutes?.sections || []).flatMap((section) => [section.heading, section.content]),
    ]
      .filter(Boolean)
      .join('\n\n');
    if (navigator.share) {
      try {
        await navigator.share({ title: data.title, text });
      } catch (e) {
        if (!(e instanceof DOMException && e.name === 'AbortError')) onError(e);
      }
    } else {
      const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' })),
        a = document.createElement('a');
      a.href = url;
      a.download = `${data.title}.txt`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
  }
  const ready = minutesState.hasPublished || !!data?.minutes;
  const previewStatus =
    (!data
      ? tr('正在读取报告…')
      : minutesState.running
        ? ready
          ? tr('纪要更新中 · 原版本可阅读')
          : tr('正在整理纪要')
        : minutesState.failed
          ? ready
            ? tr('上次更新未完成 · 原版本保留')
            : tr('纪要暂未完成 · 原文原音已保留')
          : minutesState.required
            ? tr('纪要与导图待更新')
            : ready
              ? tr('纪要与思维导图已完成')
              : tr('正文与纪要独立保存')) +
    (titleState.running
      ? tr(' · 独立摘要更新中')
      : titleState.failed
        ? tr(' · 独立摘要更新失败')
        : titleState.required
          ? tr(' · 独立摘要待更新')
          : '');
  useEffect(() => {
    const update = (event: Event) => {
      if ((event as CustomEvent).detail === recordingId && final) {
        showMinutes();
        if (!reportState.running) void retry();
      }
    };
    window.addEventListener('glean:update-minutes', update);
    return () => window.removeEventListener('glean:update-minutes', update);
  }, [recordingId, final, reportState.running]);
  return (
    <div
      ref={viewport}
      onScrollCapture={(event) => {
        if (
          wide &&
          innerWidth === stableWidth.current &&
          matchMedia('(min-width:1180px)').matches &&
          (event.target as HTMLElement).classList.contains('transcript-card')
        )
          leftScroll.current = (event.target as HTMLElement).scrollTop;
      }}
      className={'insights' + (wide ? ' wide-insights' : '')}
      data-minutes-open={open}
      data-summary-state={minutesState.product?.state || 'loading'}
      data-ai-state-revision={data?.ai_state_revision}
    >
      <section className="meeting-preview" aria-label={tr('会议背景预览')}>
        <header className="meeting-preview-heading">
          <span>
            <Sparkles size={16} />
            <strong>{installation.ai ? tr('AI纪要') : tr('原文摘录')}</strong>
          </span>
          <small className="meeting-preview-state" title={previewStatus}>
            {previewStatus}
          </small>
          <button
            className="text-button meeting-preview-open"
            aria-label={tr('查看会议纪要')}
            onClick={() => {
              showMinutes();
            }}
          >
            {tr('查看')}
            <ChevronRight size={14} />
          </button>
        </header>
        <MeetingInfoCard recordingId={recordingId} final={final} />
      </section>
      {transcript}
      {(open || everOpened) && (
        <div
          ref={overlay}
          className="minutes-backdrop"
          style={open ? undefined : { display: 'none' }}
        >
          <section
            className="minutes-sheet"
            ref={pane}
            role={wide ? 'region' : 'dialog'}
            aria-modal={wide ? undefined : true}
            aria-label={tr('会议纪要')}
          >
            <div className="sheet-grab">
              <i />
            </div>
            <header className="minutes-sheet-header">
              <div
                className="native-segment"
                role="tablist"
                aria-label={installation.ai ? tr('AI内容') : tr('摘录和检索')}
              >
                <button
                  role="tab"
                  aria-selected={mode === 'minutes'}
                  onClick={() => {
                    blurChat();
                    manualInteraction.current = true;
                    setMode('minutes');
                  }}
                >
                  <Sparkles size={14} aria-hidden="true" />
                  {installation.ai ? tr('AI纪要') : tr('原文摘录')}
                </button>
                <button
                  role="tab"
                  aria-selected={mode === 'chat'}
                  onClick={() => {
                    manualInteraction.current = true;
                    setMode('chat');
                  }}
                >
                  <MessageCircle size={14} aria-hidden="true" />
                  {installation.ai ? 'Chat' : tr('搜索')}
                </button>
              </div>
              <div>
                {installation.ai && <AIRegenerationMenu visible={open} enabled={final} />}
                <button className="icon" aria-label={tr('收起会议纪要')} onClick={dismiss}>
                  <X size={22} />
                </button>
              </div>
            </header>
            <div className="minutes-chat-content" hidden={mode !== 'chat'}>
              <Chat
                imageContext={imageContext}
                suspended={!open || mode !== 'chat'}
                meetingInfo={{
                  title: data?.title || tr('这份录音'),
                  createdAt,
                  summary: data,
                  background: context.background,
                }}
                minutesReady={
                  (typeof data?.chat_ready === 'boolean'
                    ? data.chat_ready
                    : hasUsableMinutes(data)) &&
                  final &&
                  (!sourceStatus || sourceStatus === 'completed')
                }
                minutesState={
                  ['failed', 'disconnected', 'error', 'cancelled'].includes(sourceStatus || '')
                    ? 'interrupted'
                    : !final
                      ? 'recording'
                      : minutesState.running
                        ? 'generating'
                        : data?.summary_status || 'pending'
                }
                onViewTranscript={dismiss}
                onViewReport={() => setMode('minutes')}
                recordingId={recordingId}
                embedded
                close={() => setMode('minutes')}
                onError={onError}
              />
            </div>
            <div className="minutes-sheet-scroll ios-scroll" hidden={mode !== 'minutes'}>
              {(ready || !!data?.minutes) && data ? (
                <article className="minutes-paper">
                  <div className="minutes-title-row">
                    <h1>{data.title}</h1>
                    {reportText && (
                      <CopyTextButton
                        key={recordingId}
                        text={reportText}
                        iconOnly
                        iconSize={16}
                        label={tr('复制会议纪要')}
                      />
                    )}
                  </div>
                  <MeetingInfoCard recordingId={recordingId} final={final} />
                  <div className="minutes-visual">
                    <div className="visual-mode">
                      <span>{graph === 'overview' ? tr('重点概览') : tr('思维导图')}</span>
                      <div>
                        <button
                          className={graph === 'overview' ? 'selected' : ''}
                          aria-label={tr('显示摘要图')}
                          aria-pressed={graph === 'overview'}
                          onClick={() => setGraph('overview')}
                        >
                          <ImageIcon size={18} />
                        </button>
                        <button
                          className={graph === 'mindmap' ? 'selected' : ''}
                          aria-label={tr('显示思维导图')}
                          aria-pressed={graph === 'mindmap'}
                          onClick={() => setGraph('mindmap')}
                        >
                          <GitBranch size={18} />
                        </button>
                      </div>
                    </div>
                    {graph === 'mindmap' && data.mindmap ? (
                      <Mindmap root={data.mindmap} />
                    ) : (
                      <button
                        className="overview-preview"
                        aria-label={tr('查看摘要图大图')}
                        onClick={() => setPreview(true)}
                      >
                        <Overview data={data} compact />
                        <span>{tr('点击查看大图')}</span>
                      </button>
                    )}
                  </div>
                  <div className="minutes-document">
                    {data.minutes?.sections?.map((section, i) => (
                      <section key={i}>
                        <h2>{section.heading}</h2>
                        <p>
                          <ImageCitations
                            text={section.content}
                            recordingId={recordingId}
                            source={minutesState.product?.published?.source}
                          />
                        </p>
                      </section>
                    ))}
                    {data.minutes?.decisions?.length ? (
                      <section>
                        <h2>{tr('关键决策')}</h2>
                        <ul>
                          {data.minutes.decisions.map((item, i) => (
                            <li key={i}>{item}</li>
                          ))}
                        </ul>
                      </section>
                    ) : null}
                    {data.minutes?.action_items?.length ? (
                      <section>
                        <h2>{tr('行动事项')}</h2>
                        <ul>
                          {data.minutes.action_items.map((item, i) => (
                            <li key={i}>
                              {item.task}
                              {(item.owner || item.due) && (
                                <small>{[item.owner, item.due].filter(Boolean).join(' · ')}</small>
                              )}
                            </li>
                          ))}
                        </ul>
                      </section>
                    ) : null}
                    {data.minutes?.open_questions?.length ? (
                      <section>
                        <h2>{tr('待确认事项')}</h2>
                        <ul>
                          {data.minutes.open_questions.map((item, i) => (
                            <li key={i}>{item}</li>
                          ))}
                        </ul>
                      </section>
                    ) : null}
                  </div>
                  <p className="minutes-disclosure" role="status">
                    {data.summary_origin === 'extractive' || !installation.ai
                      ? tr('本地摘录保留原文措辞，不调用生成模型。')
                      : reportState.message || tr('以上内容由人工智能整理，请核对重要信息')}
                  </p>
                </article>
              ) : (
                <div className="minutes-loading">
                  {readError ? (
                    <>
                      <Sparkles size={32} />
                      <h3>{tr('纪要暂未读取')}</h3>
                      <p>{readError}</p>
                      <button
                        className="button light"
                        onClick={() => {
                          if (retryRead) retryRead();
                          else void context.refresh();
                        }}
                      >
                        {tr('重试读取')}
                      </button>
                    </>
                  ) : !data && (detailLoading || initialReady || autoOpenReady) ? (
                    <>
                      <LoaderCircle className="spin" size={26} />
                      <h3>{tr('正在读取会议纪要')}</h3>
                      <p>{tr('可以先收起面板阅读文本稿。')}</p>
                    </>
                  ) : data?.summary_status === 'failed' ? (
                    <>
                      <Sparkles size={32} />
                      <h3>{tr('纪要暂未完成')}</h3>
                      <p>{tr('原文和原音已保留，请使用右上角更新报告。')}</p>
                    </>
                  ) : !final ? (
                    <>
                      <Sparkles size={32} />
                      <h3>{tr('录音结束后自动整理')}</h3>
                      <p>{tr('你可以收起面板，继续查看实时文字。')}</p>
                    </>
                  ) : (
                    <>
                      <LoaderCircle className="spin" size={26} />
                      <h3>{tr('正在整理会议纪要')}</h3>
                      <p>{tr('原文和原音已保存，可以先收起面板阅读。')}</p>
                    </>
                  )}
                </div>
              )}
              {error && data && (
                <div className="alert" role="alert">
                  {error}
                </div>
              )}
            </div>
          </section>
        </div>
      )}
      {preview && data && (
        <div className="overview-fullscreen" role="dialog" aria-label={tr('摘要图预览')}>
          <header>
            <button
              className="icon"
              aria-label={tr('关闭摘要图预览')}
              onClick={() => setPreview(false)}
            >
              <X size={22} />
            </button>
            <button className="text-button" onClick={() => void share()}>
              <Share size={18} />
              {tr('分享')}
            </button>
          </header>
          <div>
            <Overview data={data} />
          </div>
        </div>
      )}
    </div>
  );
}
function Overview({ data, compact = false }: { data: Summary; compact?: boolean }) {
  return (
    <div className="summary-graphic">
      <h2>{data.title}</h2>
      {!compact && data.summary && <p>{data.summary}</p>}
      <div>
        {data.minutes?.sections?.map((section, i) => (
          <section className={`graphic-group graphic-${i % 3}`} key={i}>
            <h3>{section.heading}</h3>
            <p>{section.content}</p>
          </section>
        ))}
      </div>
    </div>
  );
}
