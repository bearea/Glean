import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { Snapshot } from '../src/api';
import type { SpeakerData } from '../src/RecordingContext';
import { transcriptCopyText, transcriptDocumentText } from '../src/transcriptCopy';
const snapshot = {
  text: '旧的无分段文本',
  utterances: [
    ['1', '你好呀你是谁？'],
    ['1', '我想知道你找我有什么事？'],
    ['2', '你好你好，我是小李。'],
    ['2', '我想咨询你一些问题。'],
    ['1', '好的，你问吧。'],
  ].map(([speaker_id, text]) => ({
    speaker_id,
    text,
    words: [],
    start_ms: null,
    end_ms: null,
    definite: true,
    id: null,
  })),
  is_final: true,
} as Snapshot;
test('连续发言换行，切换说话人空行，重复出现保留身份', () => {
  assert.equal(
    transcriptCopyText(snapshot, null),
    '说话人1:\n你好呀你是谁？\n我想知道你找我有什么事？\n\n说话人2:\n你好你好，我是小李。\n我想咨询你一些问题。\n\n说话人1:\n好的，你问吧。',
  );
});
test('纯文本及编辑稿保持原有换行和空行', () => {
  const text = '第一段\n第二行\n\n第二段';
  assert.equal(transcriptCopyText({ ...snapshot, input_kind: 'text', text }, null), text);
  assert.equal(transcriptCopyText(snapshot, null, text), text);
  assert.equal(transcriptCopyText(snapshot, null, ''), '');
});
test('使用修改后的说话人名称和逐段归属，不恢复已删除片段', () => {
  const data = {
    speakers: [{ speaker_id: 'alice', display_name: '小李' }],
    utterances: [
      { utterance_index: 0, speaker_id: 'alice', display_name: '小李' },
      { utterance_index: 1, speaker_id: 'alice', display_name: '小李' },
    ],
  } as SpeakerData;
  const edited = {
    ...snapshot,
    utterances: snapshot.utterances.map((row, i) => (i > 1 ? { ...row, text: '' } : row)),
  };
  assert.equal(transcriptCopyText(edited, data), '小李:\n你好呀你是谁？\n我想知道你找我有什么事？');
});
test('没有身份的片段明确标注，空片段不复制', () => {
  const unknown = {
    ...snapshot,
    utterances: [
      { ...snapshot.utterances[0], speaker_id: null, text: '无身份内容' },
      { ...snapshot.utterances[0], text: ' ' },
    ],
  };
  assert.equal(transcriptCopyText(unknown, null), '说话人未提供:\n无身份内容');
});

test('复制和TXT共用标题、空行及说话人正文', () => {
  assert.equal(
    transcriptDocumentText('咨询记录', snapshot, null),
    '咨询记录\n\n' + transcriptCopyText(snapshot, null),
  );
});
test('纯文本和编辑稿也带标题且保留正文格式', () => {
  const text = '第一行\n第二行\n\n下一段';
  assert.equal(
    transcriptDocumentText('文稿标题', { ...snapshot, input_kind: 'text', text }, null),
    '文稿标题\n\n' + text,
  );
  assert.equal(transcriptDocumentText('编辑稿', snapshot, null, text), '编辑稿\n\n' + text);
  assert.equal(transcriptDocumentText('', snapshot, null, text), '未命名录音\n\n' + text);
  assert.equal(transcriptDocumentText('空稿', snapshot, null, ''), '');
});
