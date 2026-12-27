import { t as tr } from './i18n';
import { RichImageViewer } from './RichDocument';
import type { RichImage } from './illustratedDocument';
import { clock } from './api';
import { backgroundTimeLabel } from './recordingTime';
import type { RecordingBackground } from './recordingTime';
import { useEffect, useState } from 'react';
import CitationPlayer, { hasClip } from './CitationPlayer';
import { ChevronLeft, LoaderCircle } from 'lucide-react';
import { request } from './api';
import { errorMessage } from './session';

export type KnowledgeSource = {
  image?: RichImage | null;
  document_revision?: number;
  source_kind?: 'minutes' | 'transcript';
  source_revision?: string;
  edited?: boolean;
  start_ms?: number | null;
  end_ms?: number | null;
  recording_context?: RecordingBackground;
  source_id: string;
  recording_id: string;
  minutes_version: number;
  chunk_id?: string;
  section_path?: string;
  title?: string;
  recorded_at?: number;
  excerpt?: string;
  text?: string;
  available?: boolean;
  status?: string;
  heading?: string;
  view_url?: string;
  start_char?: number;
  end_char?: number;
  offset_unit?: 'unicode_codepoint';
  old_scope?: boolean;
  scope_revision?: number;
};
export type Coverage = {
  images_total?: number;
  images_ready?: number;
  images_pending?: number;
  images_failed?: number;
  eligible_recordings?: number;
  ready_documents?: number;
  pending_recordings?: number;
  failed_recordings?: number;
  index_pending?: number;
  read_documents?: number;
  read_chunks?: number;
  total_chunks?: number;
  mode?: string;
  complete?: boolean;
  omitted_reason?: string;
};
export function sourceLabel(source: KnowledgeSource) {
  const heading = source.heading;
  if (source.source_kind !== 'transcript') return heading;
  if (!heading || heading === '文本稿') return tr('文本稿');
  if (!heading.startsWith('文本稿 · ')) return heading;
  const speaker = heading.slice('文本稿 · '.length);
  if (speaker === '说话人未提供') return tr('文本稿');
  const numbered = /^说话人\s*(\d+)$/.exec(speaker);
  return tr('文本稿') + ' · ' + (numbered ? tr('说话人 {0}', numbered[1]) : speaker);
}
export function Sources({
  sources,
  open,
  expanded,
  onExpandedChange,
}: {
  sources: KnowledgeSource[];
  open: (source: KnowledgeSource) => void;
  expanded: boolean;
  onExpandedChange: (value: boolean) => void;
}) {
  const [desktop, setDesktop] = useState(() => matchMedia('(min-width:1000px)').matches);
  useEffect(() => {
    const media = matchMedia('(min-width:1000px)'),
      change = () => setDesktop(media.matches);
    media.addEventListener('change', change);
    return () => media.removeEventListener('change', change);
  }, []);
  const limit = desktop ? 3 : 2;
  return (
    <div className="answer-sources">
      {(expanded ? sources : sources.slice(0, limit)).map((source) => (
        <div className="citation-card" key={source.source_id}>
          <button
            className="citation-open"
            disabled={source.available === false}
            onClick={() => open(source)}
          >
            <span>{source.source_id}</span>
            <div>
              <strong title={source.title || tr('引用资料')}>
                {source.title || tr('引用资料')}
              </strong>
              <small>
                {source.available === false
                  ? source.status === 'deleted'
                    ? tr('来源已删除')
                    : tr('来源已不可用')
                  : [
                      source.recording_context?.local_date,
                      sourceLabel(source) || source.section_path,
                      source.image
                        ? tr('图 ') + source.image.number
                        : source.source_kind === 'transcript'
                          ? hasClip(source)
                            ? null
                            : typeof source.start_ms === 'number'
                              ? clock(source.start_ms / 1000)
                              : sourceLabel(source)
                                ? null
                                : source.edited
                                  ? tr('编辑稿')
                                  : tr('文本稿')
                          : tr('纪要 v{0}', source.minutes_version),
                    ]
                      .filter(Boolean)
                      .join(' · ')}
              </small>
            </div>
          </button>
          {hasClip(source) && <CitationPlayer source={source} />}
        </div>
      ))}
      {sources.length > limit && (
        <button
          className="sources-expand"
          aria-expanded={expanded}
          onClick={() => onExpandedChange(!expanded)}
        >
          {expanded ? tr('收起引用') : tr('查看全部引用（{0}）', sources.length)}
        </button>
      )}
    </div>
  );
}
export function CoverageLine({ coverage }: { coverage: Coverage }) {
  const available = coverage.ready_documents,
    read = coverage.read_documents;
  return (
    <p className={`coverage-line ${coverage.complete === false ? 'partial' : ''}`}>
      {typeof read === 'number'
        ? tr(
            '已读取 {0}{1} 份可用资料',
            read,
            typeof available === 'number' ? ` / ${available}` : '',
          )
        : tr('正在读取当前范围资料')}
      {coverage.images_total
        ? tr(' · 图片 {0}/{1}', coverage.images_ready || 0, coverage.images_total)
        : ''}
      {coverage.complete === false ? tr(' · 部分覆盖，请缩小范围核对') : ''}
      {coverage.pending_recordings ? tr(' · {0}条纪要尚未完成', coverage.pending_recordings) : ''}
      {coverage.failed_recordings ? tr(' · {0}条生成失败', coverage.failed_recordings) : ''}
      {coverage.omitted_reason && <span>{tr('本轮仅覆盖可读取且在预算内的相关资料。')}</span>}
    </p>
  );
}
type SourceView = {
  current_recording_context?: RecordingBackground;
  current_speakers?: { speaker_id: string; display_name: string }[];
  old_scope?: boolean;
  scope_revision?: number;
  source: KnowledgeSource;
  title: string;
  minutes_version: number;
  minutes: {
    sections: { heading: string; content: string }[];
    decisions: string[];
    action_items: { task: string; owner: string | null; due: string | null }[];
    open_questions?: string[];
  };
  focus: { section_path: string; start_char: number; end_char: number };
  audio_ref: null;
};
export function SourcePreview({
  source,
  messageId,
  conversationId,
  close,
  onOpenRecording,
}: {
  onOpenRecording?: (source: KnowledgeSource) => Promise<void>;
  source: KnowledgeSource;
  messageId: string;
  conversationId: string;
  close: () => void;
}) {
  const [availabilityEpoch, setAvailabilityEpoch] = useState(0),
    [imageOpen, setImageOpen] = useState(false);
  useEffect(() => {
    const changed = (event: Event) => {
      if ((event as CustomEvent).detail?.id === source.recording_id)
        setAvailabilityEpoch((value) => value + 1);
    };
    window.addEventListener('glean:recording-availability', changed);
    return () => window.removeEventListener('glean:recording-availability', changed);
  }, [source.recording_id]);
  const [data, setData] = useState<SourceView | null>(null),
    [error, setError] = useState(''),
    [opening, setOpening] = useState(false),
    [navigationError, setNavigationError] = useState('');
  useEffect(() => {
    const abort = new AbortController();
    setData(null);
    setError('');
    const path =
      source.view_url ||
      `/api/chat/conversations/${encodeURIComponent(conversationId)}/messages/${encodeURIComponent(messageId)}/sources/${encodeURIComponent(source.source_id)}`;
    const url = new URL(path, location.origin);
    if (url.origin !== location.origin || !url.pathname.startsWith('/api/chat/')) {
      setError(tr('来源地址不属于当前站点'));
      return;
    }
    request<SourceView>(url.pathname + url.search, { signal: abort.signal })
      .then(setData)
      .catch((e) => {
        if (!abort.signal.aborted) setError(errorMessage(e));
      });
    return () => abort.abort();
  }, [source.source_id, messageId, conversationId, availabilityEpoch]);
  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopImmediatePropagation();
        close();
      }
    };
    document.addEventListener('keydown', key, true);
    return () => document.removeEventListener('keydown', key, true);
  }, []);
  return (
    <div className="source-preview" role="dialog" aria-modal="true" aria-label={tr('引用资料来源')}>
      <header>
        <button className="text-button" onClick={close}>
          <ChevronLeft size={17} />
          {tr('返回对话')}
        </button>
        <span>{source.source_kind === 'transcript' ? tr('文本稿来源') : tr('纪要来源')}</span>
        {onOpenRecording && (
          <button
            className="text-button source-open-recording"
            disabled={
              !data || opening || data.source.available === false || source.available === false
            }
            onClick={async () => {
              if (!data) return;
              setOpening(true);
              setNavigationError('');
              try {
                await onOpenRecording({ ...data.source, minutes_version: data.minutes_version });
              } catch (e) {
                setNavigationError(errorMessage(e));
              } finally {
                setOpening(false);
              }
            }}
          >
            {opening ? tr('正在打开…') : tr('打开完整资料')}
          </button>
        )}
      </header>
      {navigationError && (
        <div className="alert" role="alert">
          {navigationError}
        </div>
      )}
      {source.available === false ? (
        <div className="source-loading">{tr('来源已删除，可恢复后再查看')}</div>
      ) : error ? (
        <div className="alert" role="alert">
          {error}
        </div>
      ) : !data ? (
        <div className="source-loading">
          <LoaderCircle className="spin" />
        </div>
      ) : data.source.available === false ? (
        <div className="source-loading">{tr('来源已不可用')}</div>
      ) : (
        <article>
          {(data.old_scope || data.source.old_scope) && (
            <p className="historical-scope">{tr('历史回答引用 · 保留当轮资料范围')}</p>
          )}
          <span className="source-version">
            {tr('纪要 v')}
            {data.minutes_version}
          </span>
          <h2>{data.title || tr('引用资料')}</h2>
          <small>
            {backgroundTimeLabel(data.source.recording_context || null)}
            {data.source.recording_context?.timezone
              ? ` · ${data.source.recording_context.timezone}`
              : ''}
          </small>
          {data.source.recording_context?.participants?.length ? (
            <p className="source-background-people">
              {tr('引用时参会人：')}
              {data.source.recording_context.participants
                .map((person) => person.display_name)
                .join('、')}
            </p>
          ) : null}
          {data.current_recording_context &&
            data.current_recording_context.context_metadata_revision !==
              data.source.recording_context?.context_metadata_revision && (
              <small className="source-current-background">
                {tr('当前人工背景：')}
                {backgroundTimeLabel(data.current_recording_context)} {tr('· 此引用仍保留当轮版本')}
              </small>
            )}
          <h3>{sourceLabel(data.source) || data.focus.section_path || tr('相关章节')}</h3>
          <p className="source-focus">
            <SourceFocus data={data} />
          </p>
          {data.source.image && (
            <button className="source-image-open" onClick={() => setImageOpen(true)}>
              {data.source.image.asset && (
                <img
                  src={data.source.image.asset.preview_url || data.source.image.asset.url}
                  alt={data.source.image.alt || tr('图片依据')}
                />
              )}
              {tr('查看图')} {data.source.image.number} {tr('原图与识别依据')}
            </button>
          )}
          {imageOpen && data.source.image && (
            <RichImageViewer images={[data.source.image]} close={() => setImageOpen(false)} />
          )}
          <details>
            <summary>
              {source.source_kind === 'transcript'
                ? tr('查看此版本文本稿')
                : tr('查看此版本完整纪要')}
            </summary>
            {data.minutes.sections?.map((section, i) => (
              <section key={i}>
                <h3>{section.heading}</h3>
                <p>{section.content}</p>
              </section>
            ))}
            {data.minutes.decisions?.length > 0 && (
              <section>
                <h3>{tr('决定')}</h3>
                <ul>
                  {data.minutes.decisions.map((text, i) => (
                    <li key={i}>{text}</li>
                  ))}
                </ul>
              </section>
            )}
            {data.minutes.action_items?.length > 0 && (
              <section>
                <h3>{tr('待办')}</h3>
                <ul>
                  {data.minutes.action_items.map((item, i) => (
                    <li key={i}>
                      {item.task}
                      {item.owner ? ` · ${item.owner}` : ''}
                      {item.due ? ` · ${item.due}` : ''}
                    </li>
                  ))}
                </ul>
              </section>
            )}
            {data.minutes.open_questions?.length ? (
              <section>
                <h3>{tr('待确认')}</h3>
                <ul>
                  {data.minutes.open_questions.map((text, i) => (
                    <li key={i}>{text}</li>
                  ))}
                </ul>
              </section>
            ) : null}
          </details>
          <footer>
            {tr('引用来自此版本')} ·{' '}
            {source.source_kind === 'transcript' ? tr('文本稿') : tr('纪要')}{' '}
            {typeof data.source.start_ms === 'number'
              ? '· ' + tr('原音段落起点 ') + clock(data.source.start_ms / 1000)
              : ''}
            {data.source.edited ? tr('编辑稿未关联精确原音位置。') : ''}
          </footer>
        </article>
      )}
    </div>
  );
}

function SourceFocus({ data }: { data: SourceView }) {
  const excerpt = data.source.text || data.source.excerpt || '';
  const match = /^minutes\.sections\.(\d+)\.content$/.exec(data.focus.section_path);
  const context = match ? data.minutes.sections[Number(match[1])]?.content : undefined;
  if (context && data.source.offset_unit === 'unicode_codepoint') {
    const chars = Array.from(context),
      start = data.focus.start_char,
      end = data.focus.end_char;
    if (
      start >= 0 &&
      end >= start &&
      end <= chars.length &&
      chars.slice(start, end).join('') === excerpt
    )
      return (
        <>
          {chars.slice(Math.max(0, start - 80), start).join('')}
          <mark>{excerpt}</mark>
          {chars.slice(end, end + 80).join('')}
        </>
      );
  }
  return <>{excerpt || tr('此来源没有可展示的文字。')}</>;
}
