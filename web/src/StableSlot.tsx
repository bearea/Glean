import { t as tr } from './i18n';
import type { ReactNode } from 'react';
import { LoaderCircle } from 'lucide-react';
export default function StableSlot({
  height,
  loading,
  error,
  retry,
  children,
  label = tr('正在读取'),
}: {
  height: number;
  loading?: boolean;
  error?: string;
  retry?: () => void;
  children?: ReactNode;
  label?: string;
}) {
  return (
    <div
      className="stable-slot"
      style={{ height, minHeight: height, maxHeight: height }}
      aria-busy={loading || undefined}
    >
      {loading ? (
        <span className="stable-slot-loading" role="status">
          <LoaderCircle className="spin" size={14} />
          {label}…
        </span>
      ) : error ? (
        <div className="stable-slot-error" role="alert">
          <span title={error}>{error}</span>
          {retry && (
            <button className="text-button" onClick={retry}>
              {tr('重试')}
            </button>
          )}
        </div>
      ) : (
        children
      )}
    </div>
  );
}
