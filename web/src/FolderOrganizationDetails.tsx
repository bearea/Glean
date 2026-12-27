import { t as tr } from './i18n';
import { LoaderCircle, Sparkles, X } from 'lucide-react';
import { organizationActive } from './useFolderOrganization';
import type { FolderRun } from './useFolderOrganization';
const reasons: Record<string, string> = {
  content_not_ready: tr('等待摘要生成'),
  classification_failed: tr('归类未完成'),
  processing: tr('正在归类'),
  awaiting_organization: tr('等待整理'),
};
export default function FolderOrganizationDetails({
  run,
  checking,
  close,
}: {
  run: FolderRun | null;
  checking: boolean;
  close: () => void;
}) {
  const active = organizationActive(run),
    total = run?.total || 0,
    done = run?.completed || 0;
  const label =
    checking && !run
      ? tr('读取整理状态')
      : active
        ? tr('正在整理文件夹')
        : run?.status === 'failed'
          ? tr('部分整理未完成')
          : run?.run_id
            ? total === 0
              ? tr('本次没有新增待整理录音')
              : tr('本次整理已结束')
            : tr('尚未开始整理');
  return (
    <div className="folder-ai-popover" role="region" aria-label={tr('AI整理详情')}>
      <header>
        <div className="organization-card-title">
          <span>
            {active ? <LoaderCircle className="spin" size={18} /> : <Sparkles size={18} />}
          </span>
          <div>
            <strong>{tr('AI 整理')}</strong>
            <small>{label}</small>
          </div>
        </div>
        <button className="icon" aria-label={tr('关闭AI整理详情')} onClick={close}>
          <X size={16} />
        </button>
      </header>
      <div className="organization-card-body">
        <div className="organization-progress">
          <span>{tr('本次进度')}</span>
          <strong>
            {total ? `${done} / ${total}` : run?.status === 'completed' ? tr('无需重复处理') : '—'}
          </strong>
        </div>
        <div
          className="organization-progress-track"
          role="progressbar"
          aria-label={tr('整理进度')}
          aria-valuemin={0}
          aria-valuemax={Math.max(1, total)}
          aria-valuenow={Math.min(done, total)}
        >
          <i style={{ width: `${total ? Math.min(100, (done / total) * 100) : 0}%` }} />
        </div>
        <div className="organization-stat-grid">
          {[
            [tr('已归档'), run?.archived],
            [tr('未分类'), run?.unclassified],
            [tr('待处理'), run?.pending],
          ].map(([name, count]) => (
            <div key={name}>
              <strong>{count ?? '—'}</strong>
              <span>{name}</span>
            </div>
          ))}
        </div>
        {run?.pending_reasons &&
          Object.entries(run.pending_reasons)
            .filter(([, count]) => count > 0)
            .map(([reason, count]) => (
              <div className="organization-reason" key={reason}>
                <span>{reasons[reason] || tr('其他待处理')}</span>
                <strong>{count}</strong>
              </div>
            ))}
        <p>
          {tr(
            '优先使用已有文件夹，手动放入自定义文件夹的录音保持不变。未分类录音在摘要生成后必须归入已有或新建的主题文件夹；文件夹已满时选择最接近的已有分类。',
          )}
        </p>
      </div>
    </div>
  );
}
