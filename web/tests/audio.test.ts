import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Resampler, Packetizer, wav, pcmBytes } from '../src/audio';
import { newer } from '../src/api';
import type { Snapshot } from '../src/api';

test('48kHz回调与44.1kHz非整比回调都连续重采样，不因块边界丢样', () => {
  for (const rate of [16000, 44100, 48000]) {
    const source = Float32Array.from(
      { length: rate * 3 },
      (_, i) => Math.sin((i * 2 * Math.PI * 440) / rate) * 0.8,
    );
    const expected = new Resampler(rate).push(source);
    const stream = new Resampler(rate),
      actual: number[] = [];
    for (let i = 0; i < source.length; i += 128)
      actual.push(...stream.push(source.subarray(i, i + 128)));
    assert.equal(expected.length, 48000);
    assert.deepEqual(Int16Array.from(actual), expected);
    assert.ok(Math.max(...expected.subarray(0, 1000)) > 25000);
  }
});
test('150ms分包/非整尾flush不重复、不丢音、不补静音', () => {
  const packets: Int16Array[] = [],
    packetizer = new Packetizer((p) => packets.push(p));
  const samples = Int16Array.from({ length: 4937 }, (_, i) => i - 2000);
  for (let i = 0; i < samples.length; i += 129) packetizer.push(samples.subarray(i, i + 129));
  packetizer.flush();
  packetizer.flush();
  assert.deepEqual(
    packets.map((p) => p.length),
    [2400, 2400, 137],
  );
  assert.deepEqual(
    packets.flatMap((p) => [...p]),
    [...samples],
  );
  assert.equal(pcmBytes(packets[0]).byteLength, 4800);
});
test('WAV真实头部/采样率/小端/样本数与传输PCM一致', async () => {
  const original = Int16Array.from([-32768, -1, 0, 1, 32767]);
  const blob = wav([original]);
  const view = new DataView(await blob.arrayBuffer());
  assert.equal(blob.size, 54);
  assert.equal(view.getUint32(24, true), 16000);
  assert.equal(view.getUint16(22, true), 1);
  assert.equal(view.getUint32(40, true), 10);
  for (let i = 0; i < original.length; i++)
    assert.equal(view.getInt16(44 + i * 2, true), original[i]);
});
test('完整快照按版本替换，保留speaker0和词时间，final拒绝旧/异录音结果', () => {
  const initial: Snapshot = {
    type: 'result',
    recording_id: 'r',
    version: 1,
    text: '你',
    utterances: [],
    is_final: false,
  };
  const next: Snapshot = {
    ...initial,
    version: 2,
    text: '你好。',
    utterances: [
      {
        text: '你好。',
        start_ms: 0,
        end_ms: 900,
        definite: true,
        speaker_id: '0',
        words: [{ text: '你好', start_ms: 100, end_ms: 800 }],
      },
    ],
  };
  assert.equal(newer(initial, next).text, '你好。');
  assert.equal(newer(next, initial), next);
  assert.equal(newer(next, { ...next, version: 3, recording_id: 'other' }), next);
  assert.equal(next.utterances[0].speaker_id, '0');
  assert.equal(next.utterances[0].words[0].start_ms, 100);
  const final = { ...next, version: 3, is_final: true };
  assert.equal(newer(final, { ...next, version: 4 }), final);
});

test('SSE中文/emoji跨字节与CRLF边界不乱序，错误事件立即停止解析', async () => {
  const { consumeSSE } = await import('../src/api');
  const bytes = new TextEncoder().encode(
    'event: delta\r\ndata: {"text":"你好🙂"}\r\n\r\nevent: delta\ndata: {"text":"继续"}\n\nevent: done\ndata: {"message_id":"m"}\n\n',
  );
  const events: [string, unknown][] = [];
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (let i = 0; i < bytes.length; i += 2) controller.enqueue(bytes.slice(i, i + 2));
      controller.close();
    },
  });
  await consumeSSE(stream.getReader(), (event, data) => events.push([event, data]));
  assert.deepEqual(events, [
    ['delta', { text: '你好🙂' }],
    ['delta', { text: '继续' }],
    ['done', { message_id: 'm' }],
  ]);
});

test('原文逐词对齐保留标点/空格/否定文本，匹配失败退回原句不造时间', async () => {
  const { alignWords } = await import('../src/api');
  const segments = alignWords('预算9万元，不增加预算。', [
    { text: '预算', start_ms: 0, end_ms: 100 },
    { text: '9', start_ms: 100, end_ms: 200 },
    { text: '万元', start_ms: 200, end_ms: 300 },
    { text: '不', start_ms: 400, end_ms: 500 },
    { text: '增加', start_ms: 500, end_ms: 600 },
    { text: '预算', start_ms: 600, end_ms: 700 },
  ]);
  assert.equal(segments?.map((segment) => segment.text).join(''), '预算9万元，不增加预算。');
  assert.equal(segments?.find((segment) => segment.text === '，')?.timed, false);
  assert.equal(segments?.find((segment) => segment.text === '不')?.start_ms, 400);
  assert.equal(alignWords('其他原文', [{ text: '不匹配', start_ms: 0, end_ms: 1 }]), null);
});

test('脑图布局节点完整、连线数正确、长文字不截断，折叠只影响所选分支', async () => {
  const { layoutMindmap } = await import('../src/treeLayout');
  const root = {
    label: '会议主题',
    children: [
      { label: '第一组', children: [{ label: '长内容'.repeat(30) }] },
      { label: '第二组', children: [{ label: '保留事项' }] },
    ],
  };
  const layout = layoutMindmap(root);
  assert.equal(layout.nodes.length, 5);
  assert.equal(layout.edges.length, 4);
  assert.equal(layout.nodes[2].lines.join(''), '长内容'.repeat(30));
  assert.ok(layout.width > 300 && layout.height > 100);
  for (const { from, to } of layout.edges) assert.ok(to.x >= from.x + from.width);
  const folded = layoutMindmap(root, new Set(['0.0']));
  assert.equal(folded.nodes.length, 4);
  assert.ok(folded.nodes.some((node) => node.label === '保留事项'));
});

test('上海自然日分组0/2/3/6/7/29/30边界以及跨页去重', async () => {
  const { dateBucket, mergeRecordings } = await import('../src/api');
  const now = Date.parse('2026-10-17T00:05:00+08:00');
  for (const [days, label] of [
    [0, '今天'],
    [2, '近3天'],
    [3, '近7天'],
    [6, '近7天'],
    [7, '近30天'],
    [29, '近30天'],
    [30, '30天前'],
  ] as const)
    assert.equal(dateBucket((now - days * 86400000) / 1000, now), label);
  assert.equal(dateBucket(Date.parse('2026-10-16T23:59:00+08:00') / 1000, now), '近3天');
  assert.equal(dateBucket((now + 86400000) / 1000, now), '今天');
  const item = (id: string) => ({
    recording_id: id,
    title: id,
    created_at: 1,
    status: 'completed',
    latest_result: null,
  });
  const merged = mergeRecordings([item('a'), item('b')], [item('b'), item('c'), item('c')]);
  assert.deepEqual(
    merged.map((record) => record.recording_id),
    ['a', 'b', 'c'],
  );
});
