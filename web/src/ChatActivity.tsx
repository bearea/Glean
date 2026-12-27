import { t as tr, serverMessage } from './i18n';
import { useState } from 'react';
import {
  Check,
  ChevronDown,
  LoaderCircle,
  Search,
  BookOpen,
  MessageCircle,
  Square,
} from 'lucide-react';
import './ChatActivity.css';
export type ActivityStep = {
  id: string;
  stage: string;
  status: 'running' | 'completed' | 'failed' | 'cancelled';
  label: string;
  started_at?: number;
  finished_at?: number;
  duration_ms?: number;
  counts?: { segments?: number };
};
export default function ChatActivity({
  steps,
  live,
  answerStarted,
  incomplete = false,
}: {
  steps: ActivityStep[];
  live: boolean;
  answerStarted: boolean;
  incomplete?: boolean;
}) {
  const [expanded, setExpanded] = useState<boolean | undefined>(undefined);
  if (!steps.length) return null;
  const open = expanded ?? (live && !answerStarted),
    running = steps.find((s) => s.status === 'running'),
    failed =
      incomplete ||
      steps.some(
        (s) =>
          s.status === 'failed' || s.status === 'cancelled' || (!live && s.status === 'running'),
      ),
    title = live
      ? serverMessage(running?.label) || tr('正在读取资料')
      : failed
        ? tr('查证过程未全部完成')
        : tr('已完成资料查证');
  return (
    <div className="chat-activity" data-live={live}>
      <button
        className="chat-activity-toggle"
        aria-expanded={open}
        onClick={() => setExpanded(!open)}
      >
        {live ? (
          <LoaderCircle className="spin" size={14} />
        ) : failed ? (
          <Square size={13} />
        ) : (
          <Check size={14} />
        )}
        <span aria-live="polite">{title}</span>
        <small>
          {steps.filter((s) => s.status === 'completed').length} {tr('步')}
        </small>
        <ChevronDown size={13} style={{ transform: open ? 'rotate(180deg)' : undefined }} />
      </button>
      {open && (
        <ol>
          {steps.slice(0, 16).map((step) => {
            const state = step.status === 'running' && !live ? 'cancelled' : step.status;
            return (
              <li key={step.id} data-state={state}>
                {state === 'running' ? (
                  <LoaderCircle size={14} className="spin" />
                ) : state === 'completed' ? (
                  <Check size={14} />
                ) : (
                  <Square size={12} />
                )}
                <span>
                  {state !== step.status
                    ? tr('已停止：') + (serverMessage(step.label) || tr('正在读取资料'))
                    : serverMessage(step.label) || tr('正在读取资料')}
                  {typeof step.counts?.segments === 'number' && (
                    <small>
                      {' '}
                      · {step.counts.segments} {tr('段')}
                    </small>
                  )}
                </span>
                {step.stage === 'search' ? (
                  <Search size={13} />
                ) : step.stage === 'read' ? (
                  <BookOpen size={13} />
                ) : step.stage === 'answer' ? (
                  <MessageCircle size={13} />
                ) : null}
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}
