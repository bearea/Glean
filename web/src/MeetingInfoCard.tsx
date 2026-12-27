import { t as tr } from './i18n';
import ImageCitations from './ImageCitations';
import { visibleSpeakerName } from './speakerNames';
import ParticipantsSheet from './ParticipantsSheet';
import { summaryAttribution } from './summaryAttribution';
import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { Calendar, ChevronDown, ChevronUp, ChevronRight, Users } from 'lucide-react';
import { useRecordingContext } from './RecordingContext';
import { generationView } from './generationState';
import type { Intelligence } from './generationState';
import { infoTime, infoTimeText } from './reportInfoTime';
import type { ReportDisplayTime } from './reportInfoTime';
import './MeetingInfoCard.css';

function ParticipantNames({ names }: { names: string[] }) {
  const root = useRef<HTMLSpanElement>(null),
    measure = useRef<HTMLSpanElement>(null);
  const [limit, setLimit] = useState(1);
  useLayoutEffect(() => {
    const element = root.current,
      probe = measure.current;
    if (!element || !probe) return;
    let active = true;
    const update = () => {
      let count = 0;
      const available = element.getBoundingClientRect().width;
      const start = probe.getBoundingClientRect().left;
      for (const child of Array.from(probe.children)) {
        if (child.getBoundingClientRect().right - start > available) break;
        count++;
      }
      if (active) setLimit(Math.max(1, count));
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(element);
    observer.observe(probe);
    void document.fonts.ready.then(update);
    return () => {
      active = false;
      observer.disconnect();
    };
  }, [names.join('、')]);
  return (
    <span ref={root} className="info-people-names">
      <span className="info-people-visible">{names.slice(0, limit).join('、')}</span>
      <span ref={measure} className="info-people-measure" aria-hidden="true">
        {names.map((name, index) => (
          <span key={index}>
            {index ? '、' : ''}
            {name}
          </span>
        ))}
      </span>
    </span>
  );
}

export default function MeetingInfoCard({ recordingId }: { recordingId: string; final: boolean }) {
  const summaryId = 'info-summary-' + useId();
  const context = useRecordingContext(),
    data = context.intelligence as (Intelligence & { report_time?: ReportDisplayTime }) | null;
  const background = data?.recording_context || context.background,
    time = infoTime(background, data?.report_time, data?.ai_products?.minutes_map.published),
    timeText = infoTimeText(time);
  const participants = background?.participants ?? context.data?.participants;
  const [peopleOpen, setPeopleOpen] = useState(false),
    [expanded, setExpanded] = useState(false),
    [overflowing, setOverflowing] = useState(false),
    copy = useRef<HTMLDivElement>(null),
    viewport = useRef<HTMLDivElement>(null);
  const titleState = generationView(data, 'title'),
    blocks = data?.summary_blocks,
    hasText = !!(blocks?.some((block) => block.text.trim()) || data?.summary?.trim());
  const placeholder = !data
    ? tr('正在读取摘要…')
    : titleState.running
      ? tr('正在更新摘要…')
      : titleState.failed
        ? tr('摘要更新未完成，原稿已保留')
        : titleState.hasPublished
          ? tr('当前版本暂无摘要')
          : tr('摘要尚未生成');
  useEffect(() => {
    setExpanded(false);
    setPeopleOpen(false);
  }, [recordingId]);
  useEffect(() => {
    const element = copy.current,
      frame = viewport.current;
    if (!element || !frame) return;
    const measure = () => setOverflowing(element.scrollHeight > 44 + 1);
    measure();
    const resize = new ResizeObserver(measure);
    resize.observe(element);
    return () => resize.disconnect();
  }, [recordingId, hasText, blocks, data?.summary, placeholder]);
  return (
    <section
      className="meeting-info-card"
      aria-label={tr('会议背景与摘要')}
      data-time-source={time.kind}
      data-expanded={expanded}
    >
      <button
        className="info-meta-row info-meta-button"
        aria-label={tr('编辑文稿时间')}
        aria-description={`${time.label} · ${timeText} · ${time.note}`}
        title={`${time.label}：${timeText} · ${time.note} · ${time.timezone}`}
        disabled={!context.dateEditable || context.busy}
        onClick={context.editDate}
      >
        <span className="info-meta-label">
          <Calendar size={15} />
          <span>{tr('文稿时间')}</span>
        </span>
        <span className="info-date-value">
          <time
            dateTime={time.stamp === null ? undefined : new Date(time.stamp * 1000).toISOString()}
          >
            {!data && !background ? tr('正在读取时间…') : timeText}
          </time>
          <ChevronRight size={14} />
        </span>
      </button>
      {!context.textSource && (
        <button
          className="info-meta-row info-meta-button"
          aria-label={tr('查看参会人名单')}
          disabled={!participants}
          onClick={() => setPeopleOpen(true)}
        >
          <span className="info-meta-label">
            <Users size={15} />
            <span>{tr('参会人')}</span>
          </span>
          <span className="info-people-value">
            <ParticipantNames
              names={
                participants?.length
                  ? participants.map((p, index) => visibleSpeakerName(p, index))
                  : [participants ? tr('暂无有效发言人') : tr('正在读取…')]
              }
            />
            {participants && participants.length > 1 && (
              <span className="info-people-count">
                {tr('等')}
                {participants.length}
                {tr('人')}
              </span>
            )}
            <ChevronRight size={14} />
          </span>
        </button>
      )}
      <div className="info-summary-heading">
        <h2>{tr('摘要')}</h2>
      </div>
      <div
        ref={viewport}
        className="info-summary-viewport ios-scroll"
        id={summaryId}
        data-expanded={expanded}
      >
        <div ref={copy} className="info-summary-copy">
          {blocks?.length ? (
            blocks.map((block, index) => (
              <p key={index}>
                <ImageCitations
                  text={summaryAttribution(block.text, block.speakers)}
                  recordingId={recordingId}
                  source={titleState.product?.published?.source}
                />
              </p>
            ))
          ) : (
            <p>
              <ImageCitations
                text={data?.summary || placeholder}
                recordingId={recordingId}
                source={titleState.product?.published?.source}
              />
            </p>
          )}
        </div>
      </div>
      <div className="info-summary-footer">
        {hasText && (overflowing || expanded) ? (
          <button
            aria-expanded={expanded}
            aria-controls={summaryId}
            onClick={(event) => {
              event.currentTarget.focus({ preventScroll: true });
              if (expanded && viewport.current) viewport.current.scrollTop = 0;
              setExpanded((value) => !value);
            }}
          >
            {expanded ? tr('收起摘要') : tr('展开摘要')}
            {expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
          </button>
        ) : (
          <span>{hasText ? tr('摘要已完整显示') : ''}</span>
        )}
      </div>
      {peopleOpen && (
        <ParticipantsSheet people={participants || []} close={() => setPeopleOpen(false)} />
      )}
    </section>
  );
}
