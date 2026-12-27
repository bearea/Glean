import test from 'node:test';
import assert from 'node:assert/strict';
import { backgroundTimeLabel, parseShanghaiInput, shanghaiInput } from '../src/recordingTime.ts';
test('source dates preserve year, timezone and provenance without inferring event completion', () => {
  const stamp = Date.parse('2025-12-31T16:21:00Z') / 1000;
  assert.equal(shanghaiInput(stamp), '2026-01-01T00:21');
  assert.equal(parseShanghaiInput('2026-01-01T00:21'), stamp);
  assert.match(
    backgroundTimeLabel({
      recorded_at: stamp,
      meeting_at: null,
      timezone: 'Asia/Shanghai',
      time_source: 'recorded',
      confirmed: false,
      context_metadata_revision: 0,
    }),
    /^文稿.*2026/,
  );
  assert.equal(
    backgroundTimeLabel({
      recorded_at: null,
      meeting_at: null,
      timezone: 'Asia/Shanghai',
      time_source: 'unknown',
      confirmed: false,
      context_metadata_revision: 0,
    }),
    '文稿日期未知',
  );
  assert.equal(parseShanghaiInput('2026-02-30T09:21'), null);
  assert.equal(parseShanghaiInput('not a date'), null);
});
