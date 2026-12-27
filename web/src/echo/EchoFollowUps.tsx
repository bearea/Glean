import { t as tr } from '../i18n';
import {
  ArrowUpRight,
  Check,
  ChevronDown,
  ChevronRight,
  Clock,
  FileText,
  MessageCircle,
} from 'lucide-react';
import type { EchoFollowUp } from './echoTypes';

type Props = {
  events: EchoFollowUp[];
  dayId: string;
  navigate: (date: string) => void;
  setReference: (event: EchoFollowUp, ref: string) => void;
  adjust: (event: EchoFollowUp) => void;
};
export default function EchoFollowUps({ events, dayId, navigate, setReference, adjust }: Props) {
  if (!events.length) return null;
  return (
    <section className="echo-follow-events" aria-label={tr('后来的消息')}>
      <div className="echo-follow-heading">
        <span className="echo-follow-heading-icon">
          <MessageCircle size={16} />
        </span>
        <h3>{tr('后来的消息')}</h3>
        <span className="echo-follow-count">
          {events.length} {tr('条跟进')}
        </span>
      </div>
      <div className="echo-follow-stack">
        {events.map((event) => {
          const done = event.status === 'done',
            label = done ? tr('已完成') : event.status === 'reopened' ? tr('有变化') : tr('有进展');
          const note = tr('依据 {0} 第 {1} 版回响', event.new_day, event.new_revision),
            suffix = `（${note}）`;
          const text =
            event.basis && event.text.endsWith(suffix)
              ? event.text.slice(0, -suffix.length)
              : event.text;
          return (
            <details
              className={'echo-follow-event' + (done ? ' echo-follow-done' : '')}
              key={event.id}
            >
              <summary className="echo-follow-summary">
                <span className="echo-follow-status-icon">
                  {done ? <Check size={17} /> : <Clock size={17} />}
                </span>
                <span className="echo-follow-summary-body">
                  <span className="echo-follow-meta">
                    <span className="echo-follow-status">{label}</span>
                    <span>{note}</span>
                  </span>
                  <span className="echo-follow-title">{event.original_text}</span>
                  <span className="echo-follow-preview">{text}</span>
                </span>
                <span className="echo-follow-disclosure">
                  <span className="echo-follow-expand">{tr('展开')}</span>
                  <span className="echo-follow-collapse">{tr('收起')}</span>
                  <ChevronDown size={16} />
                </span>
              </summary>
              <div className="echo-follow-expanded">
                <div className="echo-follow-original">
                  <span>
                    {tr('原待办 ·')} {event.origin_day} {tr('的回响')}
                  </span>
                  <p>{event.original_text}</p>
                </div>
                <div className="echo-follow-update">
                  <span>{tr('本次进展')}</span>
                  <p>{text}</p>
                </div>
                <div className="echo-follow-basis">
                  <ArrowUpRight size={14} />
                  <span>{note}</span>
                </div>
                {!!event.evidence_refs?.length && (
                  <div className="echo-follow-sources">
                    {event.evidence_refs.map((ref, index) => (
                      <button
                        className="echo-source-chip"
                        key={ref}
                        onClick={() => setReference(event, ref)}
                      >
                        <FileText size={13} />
                        {tr('后续依据')} {index + 1}
                      </button>
                    ))}
                  </div>
                )}
                <footer className="echo-follow-actions">
                  <button className="echo-quiet" onClick={() => adjust(event)}>
                    {tr('调整跟进')}
                  </button>
                  <button
                    className="text-button"
                    onClick={() =>
                      navigate(event.new_day === dayId ? event.origin_day : event.new_day)
                    }
                  >
                    {tr('查看')}
                    {event.new_day === dayId ? tr('原回响') : tr('依据回响')}
                    <ChevronRight size={14} />
                  </button>
                </footer>
              </div>
            </details>
          );
        })}
      </div>
    </section>
  );
}
