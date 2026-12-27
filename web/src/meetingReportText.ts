import { t as tr } from './i18n';
import type { Intelligence } from './generationState';
import type { RecordingBackground } from './recordingTime';
import type { ReportDisplayTime } from './reportInfoTime';
import { infoTime, infoTimeText } from './reportInfoTime';
import { visibleSpeakerName } from './speakerNames';
import { summaryAttribution } from './summaryAttribution';
import type { MindNode } from './api';

type Person = { speaker_id: string; display_name: string };
/** Build from one canonical response, including content hidden by UI folds. */
export function meetingReportText(
  data: (Intelligence & { report_time?: ReportDisplayTime }) | null,
  background: RecordingBackground | null,
  people?: Person[],
): string {
  if (!data?.minutes) return '';
  const minutesProduct = data.ai_products?.minutes_map,
    titleProduct = data.ai_products?.title_summary;
  if (minutesProduct && !minutesProduct.has_published) return '';
  if (!minutesProduct && data.summary_status !== 'ready') return '';
  const titlePublished = titleProduct ? titleProduct.has_published : data.title_status === 'ready';
  const metadata = data.recording_context || background;
  const participants = metadata?.participants ?? people;
  const time = infoTime(metadata, data.report_time, minutesProduct?.published);
  const lines = [`# ${data.title.trim() || tr('会议报告')}`];
  const running =
    minutesProduct?.job.state === 'generating' || minutesProduct?.job.state === 'queued';
  if (running || (titleProduct && ['queued', 'generating'].includes(titleProduct.job.state)))
    lines.push(tr('报告更新中，以下为已生成内容'));
  if (time.kind === 'unknown') lines.push(tr('文稿时间：未知（暂无可靠时间）'));
  else
    lines.push(
      `${time.label}：${infoTimeText(time)}（${time.kind === 'report' ? tr('参考，不代表真实会议时间') : time.kind === 'meeting' ? tr('已确认') : time.kind === 'imported' ? tr('导入时间，不代表事件发生时间') : tr('真实录音时间')}；${time.timezone}）`,
    );
  if (metadata?.source_type !== 'text_paste' && metadata?.source_type !== 'document_import')
    lines.push(
      participants
        ? tr(
            '参会人（{0}人）：{1}',
            participants.length,
            participants.length
              ? participants.map((person, index) => visibleSpeakerName(person, index)).join('、')
              : tr('暂无有效发言人'),
          )
        : tr('参会人：未知（名单尚未提供）'),
    );
  if (data.meeting_info?.location?.trim()) lines.push(tr('地点：{0}', data.meeting_info.location));
  if (titlePublished) {
    const blocks = data.summary_blocks?.filter((block) => block.text.trim());
    const summary = blocks?.length
      ? blocks
          .map((block) =>
            summaryAttribution(
              block.text,
              block.speakers?.map((person, index) => ({
                ...person,
                display_name: visibleSpeakerName(person, index),
              })),
            ),
          )
          .join('\n\n')
      : data.summary;
    if (summary?.trim()) lines.push(tr('\n## 摘要'), summary);
  }
  for (const section of data.minutes.sections)
    lines.push(`\n## ${section.heading || tr('会议纪要')}`, section.content);
  if (data.minutes.decisions.length)
    lines.push(tr('\n## 关键决策'), ...data.minutes.decisions.map((text) => `- ${text}`));
  if (data.minutes.action_items.length)
    lines.push(
      tr('\n## 行动事项'),
      ...data.minutes.action_items.map(
        (item) =>
          `- ${item.task}${item.owner ? tr('；负责人：{0}', item.owner) : ''}${item.due ? tr('；期限：{0}', item.due) : ''}`,
      ),
    );
  if (data.minutes.open_questions.length)
    lines.push(tr('\n## 待确认事项'), ...data.minutes.open_questions.map((text) => `- ${text}`));
  if (data.mindmap) {
    lines.push(tr('\n## 思维导图'));
    const visit = (node: MindNode, depth: number) => {
      lines.push(`${'  '.repeat(depth)}- ${node.label}`);
      node.children?.forEach((child) => visit(child, depth + 1));
    };
    visit(data.mindmap, 0);
  }
  return lines.join('\n');
}
