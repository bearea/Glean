import { test } from 'node:test';
import assert from 'node:assert/strict';
import { meetingReportText } from '../src/meetingReportText';
const source = {
  asr_version: 1,
  mapping_revision: 1,
  assignment_revision: 1,
  context_metadata_revision: 1,
  edited_text_revision: 1,
};
const product = {
  state: 'current' as const,
  update_required: false,
  stale_reasons: [],
  has_published: true,
  current_source: source,
  published: { revision: 4, source, quality_issue: null },
  job: {
    operation_id: 'internal-op',
    state: 'ready' as const,
    captured_source: source,
    started_at: 1,
    finished_at: 2,
    error: null,
    published_revision: 4,
  },
};
const data = {
  title: '完整会议',
  title_status: 'ready' as const,
  summary_status: 'ready' as const,
  summary: '不应重复的短摘要',
  summary_blocks: [
    {
      text: '完整长摘要尾部',
      speaker_ids: ['p1'],
      speakers: [{ speaker_id: 'p1', display_name: '甲' }],
    },
  ],
  minutes: {
    sections: [{ heading: '议题', content: '完整纪要尾部' }],
    decisions: ['唯一决策'],
    action_items: [{ task: '执行任务', owner: '乙', due: '明日' }],
    open_questions: ['未决问题'],
  },
  mindmap: { label: '根节点', children: [{ label: '完整图节点' }] },
  ai_products: { minutes_map: product, title_summary: product },
};
const background = {
  recorded_at: null,
  meeting_at: null,
  timezone: 'Asia/Shanghai',
  time_source: 'unknown' as const,
  confirmed: false,
  context_metadata_revision: 1,
  participants: [
    { speaker_id: 'p1', display_name: '甲' },
    { speaker_id: 'p2', display_name: '乙' },
    { speaker_id: 'p3', display_name: '丙' },
  ],
};
test('exports all published report fields, full people and hidden summary without internals', () => {
  const text = meetingReportText(data, background);
  for (const part of [
    '完整会议',
    '文稿时间：未知',
    '参会人（3人）：甲、乙、丙',
    '甲：完整长摘要尾部',
    '完整纪要尾部',
    '唯一决策',
    '执行任务；负责人：乙；期限：明日',
    '未决问题',
    '完整图节点',
  ])
    assert.ok(text.includes(part), part);
  for (const forbidden of ['internal-op', 'speaker_id', 'p1', '纪要版本', '不应重复的短摘要'])
    assert.ok(!text.includes(forbidden), forbidden);
});
test('running report copies published content with a readable caveat', () => {
  const running = {
    ...data,
    ai_products: {
      ...data.ai_products,
      minutes_map: { ...product, job: { ...product.job, state: 'generating' as const } },
    },
  };
  assert.ok(meetingReportText(running, background).includes('报告更新中，以下为已生成内容'));
  assert.ok(meetingReportText(running, background).includes('完整纪要尾部'));
});
test('unpublished minutes cannot be copied', () => {
  assert.equal(
    meetingReportText(
      {
        ...data,
        ai_products: {
          ...data.ai_products,
          minutes_map: { ...product, has_published: false, published: null },
        },
      },
      background,
    ),
    '',
  );
});
test('fallback generated time is explicitly reference rather than a meeting date', () => {
  const text = meetingReportText(
    {
      ...data,
      report_time: {
        display_at: 1792198800,
        report_generated_at: 1792198800,
        time_source: 'report_generated_fallback',
        is_reference: true,
        confirmed: false,
        timezone: 'Asia/Shanghai',
        local_date: null,
        report_revision: 4,
      },
    },
    background,
  );
  assert.ok(text.includes('文稿时间：'));
  assert.ok(text.includes('参考，不代表真实会议时间'));
  assert.ok(!text.includes('会议时间：2026'));
});
test('summary attribution uses readable names instead of internal IDs', () => {
  const text = meetingReportText(
    {
      ...data,
      summary_blocks: [
        {
          text: '摘要正文',
          speaker_ids: ['internal-id'],
          speakers: [{ speaker_id: 'internal-id', display_name: 'local_private_key' }],
        },
      ],
    },
    background,
  );
  assert.ok(text.includes('说话人1：摘要正文'));
  assert.ok(!text.includes('local_private_key'));
});
test('keeps the saved record title before title and summary generation', () => {
  const text = meetingReportText(
    {
      ...data,
      title: '人工保存的会议标题',
      ai_products: {
        ...data.ai_products,
        title_summary: { ...product, has_published: false, published: null },
      },
    },
    background,
  );
  assert.ok(text.startsWith('# 人工保存的会议标题\n'));
  assert.ok(!text.includes('完整长摘要尾部'));
  assert.ok(text.includes('完整纪要尾部'));
});
test('text imports export no participant row and distinguish ingestion time', () => {
  const text = meetingReportText(data, {
    ...background,
    source_type: 'text_paste',
    document_time: {
      display_at: 1792198800,
      time_source: 'imported',
      is_event_time: false,
      timezone: 'Asia/Shanghai',
    },
  });
  assert.ok(!text.includes('参会人'));
  assert.ok(text.includes('文稿时间'));
  assert.ok(text.includes('导入时间，不代表事件发生时间'));
});
