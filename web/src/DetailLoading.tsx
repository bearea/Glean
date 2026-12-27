import { t as tr } from './i18n';
import type { ReactNode } from 'react';
import './DetailLoading.css';
import { Headphones } from 'lucide-react';
import StableSlot from './StableSlot';
import type { DetailRead } from './detailNavigation';
export function DetailLoadStatus({
  read,
  retry,
  children,
}: {
  read: DetailRead;
  retry: () => void;
  children?: ReactNode;
}) {
  return (
    <div className="detail-load-status">
      <StableSlot
        height={44}
        loading={read.phase === 'loading'}
        error={read.error || undefined}
        retry={retry}
        label={tr('正在读取详情')}
      >
        {children || (
          <span className="detail-read-complete" role="status">
            {tr('详情已读取')}
          </span>
        )}
      </StableSlot>
    </div>
  );
}
export function DetailTranscriptLoading({ failed }: { failed: boolean }) {
  return (
    <div className="transcript-body detail-transcript-placeholder" aria-busy={!failed}>
      <p role="status">
        {failed ? tr('文本稿暂未加载，可在文本稿标题旁重试') : tr('正在读取文本稿…')}
      </p>
      <div className="detail-skeleton-lines" aria-hidden="true">
        {[92, 100, 82, 96, 62].map((width, index) => (
          <i key={index} style={{ width: width + '%' }} />
        ))}
      </div>
    </div>
  );
}
export function DetailAudioLoading({ failed }: { failed: boolean }) {
  return (
    <div className="no-audio detail-audio-placeholder" role="status">
      <Headphones size={20} />
      {failed ? tr('原音状态尚未确认') : tr('正在读取原音状态…')}
    </div>
  );
}
