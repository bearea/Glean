import test from 'node:test';
import assert from 'node:assert/strict';
import { infoTime, infoTimeText } from '../src/reportInfoTime.ts';
import type { ReportDisplayTime } from '../src/reportInfoTime.ts';
import type { RecordingBackground } from '../src/recordingTime.ts';
const recorded = Date.parse('2025-12-31T16:21:00Z') / 1000,
  generated = recorded + 86400,
  meeting = recorded - 86400;
const base: RecordingBackground = {
  recorded_at: recorded,
  meeting_at: null,
  timezone: 'Asia/Shanghai',
  time_source: 'recorded',
  confirmed: false,
  context_metadata_revision: 0,
};
const report: ReportDisplayTime = {
  display_at: generated,
  time_source: 'report_generated_fallback',
  timezone: 'Asia/Shanghai',
  confirmed: false,
  is_reference: true,
  local_date: '2026-01-02',
  report_generated_at: generated,
  report_revision: 2,
};
test('confirmed meeting time takes priority over actual recording and report generation', () => {
  const value = infoTime({ ...base, meeting_at: meeting, confirmed: true }, report, {
    revision: 2,
    generated_at: generated,
    generated_at_basis: 'published_revision',
  });
  assert.equal(value.kind, 'meeting');
  assert.equal(value.stamp, meeting);
  assert.equal(value.note, '已确认');
});
test('actual recorded_at takes priority over report time and preserves cross-year Shanghai date', () => {
  const value = infoTime(base, report);
  assert.equal(value.kind, 'recorded');
  assert.equal(value.label, '文稿时间');
  assert.equal(value.stamp, recorded);
  assert.match(infoTimeText(value), /2026\/01\/01.*00:21/);
});
test('report fallback remains reference-only and never mutates or confirms source context', () => {
  const background = { ...base, recorded_at: null, time_source: 'unknown' as const },
    snapshot = JSON.stringify(background),
    value = infoTime(background, report);
  assert.equal(value.kind, 'report');
  assert.equal(value.label, '文稿时间');
  assert.equal(value.note, '参考');
  assert.equal(value.stamp, generated);
  assert.equal(JSON.stringify(background), snapshot);
  assert.equal(background.meeting_at, null);
  assert.equal(background.confirmed, false);
});
test('failed/requeued job timestamps cannot change the published revision fallback', () => {
  const intelligence = {
    published: {
      revision: 2,
      generated_at: generated,
      generated_at_basis: 'published_revision' as const,
    },
    job: { state: 'failed', finished_at: generated + 9000 },
    created_at: generated + 8000,
  };
  assert.equal(
    infoTime({ ...base, recorded_at: null }, null, intelligence.published).stamp,
    generated,
  );
  assert.equal(
    infoTime({ ...base, recorded_at: null }, null, {
      revision: 2,
      generated_at: generated,
      generated_at_basis: 'unknown',
    }).kind,
    'unknown',
  );
});
test('unknown provenance stays unknown; no now/upload-created or invalid timestamps used', () => {
  const background = { ...base, recorded_at: null, created_at: generated };
  assert.equal(infoTime(background).stamp, null);
  assert.equal(
    infoTime(
      background,
      { ...report, time_source: 'unknown', display_at: null, report_generated_at: null },
      { revision: 2, generated_at: generated, generated_at_basis: 'published_revision' },
    ).kind,
    'unknown',
  );
  assert.equal(infoTime(background, { ...report, display_at: NaN }).kind, 'unknown');
  assert.equal(
    infoTime({ ...base, meeting_at: meeting, confirmed: false }, report).kind,
    'recorded',
  );
});
test('import date is display-only and cannot become an event date', () => {
  const input = {
    ...base,
    recorded_at: null,
    time_source: 'unknown' as const,
    source_type: 'text_paste' as const,
    document_time: {
      display_at: generated,
      time_source: 'imported' as const,
      is_event_time: false,
      timezone: 'Asia/Shanghai',
    },
  };
  const before = JSON.stringify(input),
    value = infoTime(input, report);
  assert.equal(value.kind, 'imported');
  assert.equal(value.label, '文稿时间');
  assert.equal(value.stamp, generated);
  assert.match(value.note, /不代表事件发生时间/);
  assert.equal(JSON.stringify(input), before);
});
