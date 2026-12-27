import { t as tr } from './i18n';
import type { Recording } from './api';
export type StatusTone = 'recording' | 'asr' | 'ai' | 'ready' | 'warning' | 'neutral';
export function recordingStatus(
  record: Pick<Recording, 'status' | 'summary_status' | 'title_status'>,
  phase?: string,
): { tone: StatusTone; label: string } {
  if (phase === 'recording') return { tone: 'recording', label: tr('录音中') };
  if (phase === 'paused') return { tone: 'neutral', label: tr('已暂停') };
  if (phase === 'preparing') return { tone: 'neutral', label: tr('正在连接') };
  if (phase === 'finishing') return { tone: 'asr', label: tr('正在保存') };
  if (['failed', 'disconnected', 'cancelled'].includes(record.status))
    return {
      tone: 'warning',
      label:
        record.status === 'cancelled'
          ? tr('已取消')
          : record.status === 'disconnected'
            ? tr('连接中断')
            : tr('识别中断'),
    };
  if (record.status === 'file_processing' || record.status === 'streaming')
    return {
      tone: 'asr',
      label: record.status === 'file_processing' ? tr('文件识别中') : tr('转写中'),
    };
  if (record.status === 'capture_only') return { tone: 'neutral', label: tr('等待同步') };
  if (record.status === 'file_uploaded' || record.status === 'created')
    return {
      tone: 'neutral',
      label: record.status === 'file_uploaded' ? tr('原音已保存') : tr('待录音'),
    };
  if (record.summary_status === 'failed' || record.title_status === 'failed')
    return { tone: 'warning', label: tr('需要处理') };
  if (
    record.summary_status === 'ready' &&
    (!record.title_status || record.title_status === 'ready')
  )
    return { tone: 'ready', label: tr('整理完成') };
  if (record.status === 'completed') return { tone: 'ai', label: tr('整理中') };
  return { tone: 'neutral', label: tr('已保存') };
}
