import { t as tr } from './i18n';
import { installation } from './installation';
import { backgroundTimeLabel } from './recordingTime';
import type { RecordingBackground } from './recordingTime';
import { AudioLines, ChevronRight } from 'lucide-react';
import type { Summary } from './api';
export type MeetingInfo = {
  title: string;
  createdAt?: number;
  background?: RecordingBackground | null;
  summary?: Summary | null;
};
export function meetingQuestions(info?: MeetingInfo) {
  const minutes = info?.summary?.minutes;
  if (!minutes) return [];
  const questions: string[] = [];
  if (minutes.decisions.length) questions.push(tr('这次会议明确了哪些决策？'));
  if (minutes.action_items.length) questions.push(tr('有哪些待办、负责人和时间要求？'));
  if (minutes.open_questions.length) questions.push(tr('有哪些事项还需要确认？'));
  for (const section of minutes.sections)
    if (section.content.trim() && section.heading.trim())
      questions.push(tr('关于「{0}」有哪些要点？', section.heading.slice(0, 32)));
  for (const text of [
    tr('概括这份纪要的核心内容'),
    tr('按主题梳理本次讨论的要点'),
    tr('列出纪要中明确提到的事实'),
  ])
    questions.push(text);
  return [...new Set(questions)].slice(0, 3);
}
export default function MeetingWelcome({
  info,
  ready,
  disabled,
  send,
}: {
  info?: MeetingInfo;
  ready: boolean;
  disabled: boolean;
  send: (question: string) => void;
}) {
  const local = !installation.ai;
  const sample = info?.summary?.minutes?.sections.some((section) =>
    section.content.includes('Two people lost their notes when they went offline on the train.'),
  );
  const questions = local
    ? sample
      ? [tr('断网'), 'Maya', tr('周五')]
      : []
    : meetingQuestions(info);
  return (
    <section className="meeting-chat-welcome">
      <span className="meeting-chat-mark">
        <AudioLines size={27} />
      </span>
      <p className="meeting-chat-date">{backgroundTimeLabel(info?.background || null)}</p>
      <h2>{info?.title || tr('这份录音')}</h2>
      <p>
        {local
          ? !ready
            ? tr('原文就绪后就能搜索。')
            : sample
              ? tr('输入原文中的词语，找到匹配的段落。点时间可回听原音。')
              : tr('可以搜索原文里的词语。')
          : ready
            ? tr('我可以帮你梳理重点，也可以围绕本次纪要提问。')
            : tr('纪要就绪后，可以围绕本次录音提问。')}
      </p>
      {ready && questions.length > 0 && (
        <div className="meeting-chat-questions">
          {questions.map((question) => (
            <button key={question} disabled={disabled} onClick={() => send(question)}>
              <span>{question}</span>
              <ChevronRight size={17} />
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
