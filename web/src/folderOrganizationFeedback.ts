import { t as tr } from './i18n';
import { organizationActive } from './useFolderOrganization';
import type { FolderRun } from './useFolderOrganization';
export function organizationFeedback(run: FolderRun): string {
  if (organizationActive(run))
    return run.total > 0
      ? tr('整理已开始，共 {0} 条录音', run.total)
      : tr('整理任务已提交，正在准备');
  if (run.status === 'failed') return tr('本次整理未全部完成，请查看详情');
  if (run.total > 0) return tr('本次已处理 {0} 条录音', run.completed);
  if (run.total_recordings === 0) return tr('暂无录音可整理');
  const waiting = run.pending_reasons?.content_not_ready || 0;
  if (waiting) return tr('暂无可整理的新内容，{0} 条录音等待摘要生成', waiting);
  if (run.pending) return tr('暂无可整理的新内容，{0} 条录音尚未满足整理条件', run.pending);
  return tr('录音已整理，无需重复处理');
}
