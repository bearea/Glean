import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  coverageRatio,
  dateLabel,
  hasGeneratedEcho,
  displayDayState,
  groupEchoItems,
  monthLabel,
  shiftDay,
  weekDays,
  weekStart,
} from '../src/echo/echoPresentation';
import type { EchoDay, EchoItem } from '../src/echo/echoTypes';
test('七日日历以周一开始，跨月跨年与闰年均为真实自然日', () => {
  assert.equal(weekStart('2026-01-01'), '2025-12-29');
  assert.deepEqual(weekDays('2026-01-01'), [
    '2025-12-29',
    '2025-12-30',
    '2025-12-31',
    '2026-01-01',
    '2026-01-02',
    '2026-01-03',
    '2026-01-04',
  ]);
  assert.equal(shiftDay('2024-02-28', 1), '2024-02-29');
  assert.equal(shiftDay('2024-02-29', 1), '2024-03-01');
  assert.equal(shiftDay('2026-01-01', -7), '2025-12-25');
});
test('月与收录日期沿用审定原型的中文间距', () => {
  assert.equal(monthLabel('2026-10-12'), '2026 年 10 月');
  assert.equal(dateLabel('2026-10-17'), '10 月 17 日');
  assert.equal(dateLabel('2026-10-17', true), '2026 年 10 月 17 日');
});
test('实际四kind精确分组，观察不伪装进展，缺类不补假内容，正文不拆写', () => {
  const text = '课程引用“已完成”的说法。并不说明本人的任务已完成。';
  const observation = {
    item_id: 'a',
    kind: 'observation',
    text,
    evidence_refs: ['ref1'],
  } as EchoItem;
  const groups = groupEchoItems([observation]);
  assert.equal(groups.length, 1);
  assert.equal(groups[0].kind, 'observation');
  assert.equal(groups[0].title, '资料中的记录');
  assert.equal(groups[0].items[0].text, text);
  assert.deepEqual(groupEchoItems([]), []);
  const all = groupEchoItems(
    ['suggestion', 'follow_up', 'progress', 'observation'].map((kind) => ({
      ...observation,
      item_id: kind,
      kind,
    })),
  );
  assert.deepEqual(
    all.map((group) => group.kind),
    ['progress', 'observation', 'follow_up', 'suggestion'],
  );
  assert.equal(
    all.reduce((count, group) => count + group.items.length, 0),
    4,
  );
});
test('覆盖条不将未知枚举或零分母伪装全覆盖，有补充状态独立显示', () => {
  assert.equal(coverageRatio({ eligible: 4, included: 3, complete: false }), 75);
  assert.equal(
    coverageRatio({ eligible: 4, included: 3, complete: false, enumeration_complete: false }),
    null,
  );
  assert.equal(coverageRatio({ eligible: 0, included: 0, complete: true }), null);
  assert.equal(coverageRatio(null), null);
  assert.equal(displayDayState({ state: 'ready', has_update: true }), 'updated');
  assert.equal(displayDayState({ state: 'partial', has_update: false }), 'partial');
});

test('日期只定位已生成且未撤回的回响，未生成和无资料日期不可选', () => {
  const base = { current_revision: 1, state: 'ready' } as EchoDay;
  assert.equal(hasGeneratedEcho(base), true);
  assert.equal(hasGeneratedEcho({ ...base, state: 'partial' }), true);
  for (const state of ['empty', 'no_material', 'not_generated', 'revoked', 'invalidated'])
    assert.equal(hasGeneratedEcho({ ...base, state }), false);
  assert.equal(hasGeneratedEcho({ ...base, state: 'queued', current_revision: null }), false);
});

import {
  echoHeadline,
  shortEchoOverview,
  calendarSelected,
  latestEchoDate,
} from '../src/echo/echoPresentation';
test('回响兜底标题只展示一次日期，短摘要保留原文表达', () => {
  assert.equal(echoHeadline('2026-10-17 · 每日回响'), '拾起这一天，留住点滴回声');
  assert.equal(echoHeadline('想法有了落点，细节留待回应'), '想法有了落点，细节留待回应');
  assert.equal(shortEchoOverview('第一句。' + '后文'.repeat(80)).length, 120);
  assert.equal(shortEchoOverview('原来的简短摘要。'), '原来的简短摘要。');
});
test('索引未返回不选中，无回响的今天不可选中，周末不冒充周中的今天', () => {
  assert.equal(
    calendarSelected('2026-10-18', '2026-10-18', '2026-10-18', new Set(['2026-10-17'])),
    false,
  );
  assert.equal(calendarSelected('2026-10-18', '2026-10-18', '2026-10-18', new Set(), false), false);
  assert.equal(calendarSelected('2026-10-18', '2026-10-14', '2026-10-14', new Set()), false);
  assert.equal(
    calendarSelected('2026-10-14', '2026-10-14', '2026-10-14', new Set(['2026-10-14'])),
    true,
  );
});

import { echoJobStatus, mergeCalendarDates } from '../src/echo/echoPresentation';
test('真实任务状态优先于有补充，旧预算中断不伪装完成', () => {
  const base = { state: 'partial', has_update: true, coverage: null } as EchoDay;
  assert.equal(displayDayState({ ...base, job: { state: 'leased', stage: 'write' } }), 'leased');
  assert.equal(
    echoJobStatus({ ...base, job: { state: 'leased', stage: 'verify' } })?.label,
    '正在核对依据',
  );
  assert.equal(echoJobStatus(base, true)?.label, '正在提交');
  const interrupted = {
    ...base,
    job: { state: 'succeeded' },
    coverage: {
      eligible: 19,
      included: 3,
      complete: false,
      reason_codes: ['synthesis_budget_exhausted'],
    },
  };
  assert.equal(displayDayState(interrupted), 'incomplete');
  assert.equal(echoJobStatus(interrupted)?.error, true);
  assert.equal(echoJobStatus({ ...base, job: { state: 'failed' } })?.label, '整理失败');
});
test('初始索引未返回保持灰色，空索引缓存不覆盖已发布的新回响日期', () => {
  const item = {
    id: '2026-10-17',
    local_date: '2026-10-17',
    state: 'partial',
    current_revision: 2,
    read_revision: 1,
    coverage: null,
    body: null,
  } as EchoDay;
  assert.equal(mergeCalendarDates(null, [item]), null);
  const dates = mergeCalendarDates([], [item]);
  assert.equal(dates?.[0].current_revision, 2);
  assert.equal(dates?.[0].has_echo, true);
  assert.equal(mergeCalendarDates([], [{ ...item, state: 'invalidated' }])?.length, 0);
  const newest = mergeCalendarDates(
    [
      {
        local_date: item.id,
        state: 'ready',
        current_revision: 3,
        has_echo: true,
        unread: true,
        has_update: false,
      },
    ],
    [item],
  );
  assert.equal(newest?.[0].current_revision, 3);
});

test('默认日期为最新有回响的日期，不假定昨天必有报告，不选未来或空报告', () => {
  const dates = ['2026-10-10', '2026-10-19', '2026-10-17', '2026-10-18'].map((local_date) => ({
    local_date,
    has_echo: local_date !== '2026-10-18',
    state: 'ready',
    current_revision: 1,
    unread: false,
    has_update: false,
  }));
  assert.equal(latestEchoDate(null, '2026-10-18'), '');
  assert.equal(latestEchoDate([], '2026-10-18'), '');
  assert.equal(latestEchoDate(dates, '2026-10-18'), '2026-10-17');
  assert.equal(
    latestEchoDate(
      dates.filter((item) => item.local_date !== '2026-10-17'),
      '2026-10-18',
    ),
    '2026-10-10',
  );
});

import { echoMarkdown } from '../src/echo/echoPresentation';
test('回响复制仅包含标题摘要和三类正文，使用纠正值并排除已忽略及资料元数据', () => {
  const item = {
    item_id: 'a',
    kind: 'progress',
    text: '原说法',
    corrected_value: '已完成预览',
    evidence_refs: ['internal-ref'],
  };
  const day = {
    headline: '旧标题',
    body: {
      headline: '2026-10-17 · 留住进展',
      overview: '这一天有了落点。',
      items: [
        item,
        { ...item, item_id: 'b', kind: 'follow_up', corrected_value: '核对范围' },
        { ...item, item_id: 'c', kind: 'suggestion', corrected_value: '可以试一次' },
        { ...item, item_id: 'd', ignored: true, corrected_value: '不要复制' },
        { ...item, item_id: 'e', kind: 'observation', corrected_value: '资料记录' },
      ],
    },
  } as EchoDay;
  assert.equal(echoMarkdown(null), '');
  assert.equal(
    echoMarkdown(day),
    '# 留住进展\n\n## 摘要\n\n这一天有了落点。\n\n## 记录中的进展\n\n- 已完成预览\n\n## 值得跟进\n\n- 核对范围\n\n## 可以试试\n\n- 可以试一次',
  );
});

test('来源撤回的状态不能被有补充提示掩盖', () => {
  assert.equal(displayDayState({ state: 'invalidated', has_update: true }), 'invalidated');
  assert.equal(displayDayState({ state: 'revoked', has_update: true }), 'revoked');
});

test('verified remainder is explicitly a partial generation', () => {
  const day = {
    state: 'partial',
    has_update: false,
    coverage: {
      eligible: 1,
      included: 1,
      complete: false,
      reason_codes: ['synthesis_items_omitted'],
    },
    job: { state: 'succeeded', stage: 'published_partial' },
  };
  assert.equal(echoJobStatus(day as any)?.label, '部分生成');
  assert.equal(echoJobStatus(day as any)?.error, false);
});
