import { t as tr } from '../i18n';
import { useEffect, useRef, useState } from 'react';
import EchoDialog from './EchoDialog';
import StableSlot from '../StableSlot';
import { echoApi } from './echoApi';
import type { EchoFollowUp } from './echoTypes';
export default function EchoTrackingDialog({
  event,
  close,
  saved,
  onError,
}: {
  event: EchoFollowUp;
  close: () => void;
  saved: () => void;
  onError: (e: unknown) => void;
}) {
  const [pending, setPending] = useState(false),
    [error, setError] = useState('');
  const abort = useRef(new AbortController());
  useEffect(() => {
    const controller = (abort.current = new AbortController());
    return () => controller.abort();
  }, []);
  async function act(action: string) {
    if (pending) return;
    const signal = abort.current.signal;
    setPending(true);
    setError('');
    try {
      await echoApi.tracking(event.tracking_id, action, event.id, signal);
      if (!signal.aborted) {
        saved();
        close();
      }
    } catch (e) {
      if (!signal.aborted) {
        setError(e instanceof Error ? e.message : tr('保存未完成'));
        onError(e);
      }
    } finally {
      if (!signal.aborted) setPending(false);
    }
  }
  return (
    <EchoDialog sheet title={tr('调整跟进')} close={close}>
      <blockquote>{event.original_text}</blockquote>
      <div className="echo-settings-group">
        {[
          ['reject', tr('判断不对'), tr('撤下这条关联，保留原回响')],
          ['stop', tr('不再关注'), tr('停止自动跟进此事项')],
          ['pin', tr('持续关注'), tr('不因长期没有消息进入休眠')],
          ['unpin', tr('恢复普通跟进'), tr('按30天活跃、90天休眠的规则核对')],
          ['resume', tr('恢复关注'), tr('重新允许跟进此事项')],
        ].map(([action, title, caption]) => (
          <button
            className="echo-settings-row"
            key={action}
            disabled={pending}
            onClick={() => void act(action)}
          >
            <span>
              {title}
              <small>{caption}</small>
            </span>
          </button>
        ))}
      </div>
      <StableSlot height={48} error={error} loading={pending} />
    </EchoDialog>
  );
}
