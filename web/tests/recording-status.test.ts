import test from 'node:test';
import assert from 'node:assert/strict';
import { recordingStatus } from '../src/recordingStatus';
test('录音状态优先于纪要，ASR完成不能冒称整理完成', () => {
  assert.equal(recordingStatus({ status: 'completed', summary_status: 'pending' }).tone, 'ai');
  assert.equal(
    recordingStatus({ status: 'completed', summary_status: 'ready', title_status: 'generating' })
      .tone,
    'ai',
  );
  assert.equal(
    recordingStatus({ status: 'completed', summary_status: 'ready', title_status: 'ready' }).tone,
    'ready',
  );
  assert.equal(
    recordingStatus({ status: 'completed', summary_status: 'ready', title_status: 'failed' }).tone,
    'warning',
  );
  assert.equal(recordingStatus({ status: 'file_processing', summary_status: 'ready' }).tone, 'asr');
  assert.equal(recordingStatus({ status: 'failed', summary_status: 'ready' }).tone, 'warning');
  assert.equal(recordingStatus({ status: 'streaming' }, 'recording').tone, 'recording');
  assert.equal(recordingStatus({ status: 'streaming' }, 'paused').tone, 'neutral');
});
