import { test } from 'node:test';
import assert from 'node:assert/strict';
import { DetailRequestGate, detailShell } from '../src/detailNavigation';
import type { Recording } from '../src/api';
test('navigation shell preserves known metadata but never lists a truncated transcript as full detail', () => {
  const record: Recording = {
    recording_id: 'A',
    title: '列表完整长标题',
    created_at: 10,
    status: 'completed',
    summary: '列表裁切摘要',
    summary_status: 'ready',
    has_audio: false,
    edited_text: '列表残留编辑稿',
    audio_url: null,
    latest_result: {
      recording_id: 'A',
      type: 'result',
      version: 1,
      is_final: true,
      text: '列表截断正文',
      utterances: [],
    },
  };
  const shell = detailShell(record);
  assert.equal(shell.title, record.title);
  assert.equal(shell.created_at, 10);
  assert.equal(shell.status, 'completed');
  assert.equal(shell.summary_status, 'ready');
  assert.equal(shell.has_audio, false);
  assert.equal(shell.latest_result, null);
  assert.equal(shell.edited_text, undefined);
  assert.equal(shell.summary, undefined);
  assert.equal(detailShell({ ...record, has_audio: undefined }).has_audio, undefined);
});
test('latest request wins; back and account epochs reject late success and errors', () => {
  const gate = new DetailRequestGate();
  const a = gate.begin('A', 1);
  assert.ok(gate.accepts(a, 1));
  const b = gate.begin('B', 1);
  assert.ok(a.controller.signal.aborted);
  assert.ok(!gate.accepts(a, 1));
  assert.ok(gate.accepts(b, 1));
  assert.ok(!gate.accepts(b, 2));
  gate.cancel();
  assert.ok(b.controller.signal.aborted);
  assert.ok(!gate.accepts(b, 1));
});

test('text navigation shell keeps source capabilities before the full request', () => {
  const shell = detailShell({
    recording_id: 'T',
    title: '文本',
    created_at: 1,
    status: 'completed',
    latest_result: null,
    source_type: 'text_paste',
    input_kind: 'text',
  });
  assert.equal(shell.source_type, 'text_paste');
  assert.equal(shell.input_kind, 'text');
});
