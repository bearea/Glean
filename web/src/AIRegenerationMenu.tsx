import { t as tr } from './i18n';
import { useEffect, useRef } from 'react';
import { LoaderCircle } from 'lucide-react';
import { useRecordingContext } from './RecordingContext';
import { reportUpdateState } from './reportUpdateState';
export default function AIRegenerationMenu({
  enabled,
  visible = true,
}: {
  enabled: boolean;
  visible?: boolean;
}) {
  const context = useRecordingContext();
  const spinner = useRef<HTMLSpanElement>(null);
  const report = reportUpdateState(context.intelligence),
    running = context.requesting === 'report' || report.running,
    show = running || report.required;
  useEffect(() => {
    const resume = () => {
      if (!visible || !running || document.visibilityState !== 'visible') return;
      // CSS owns reduced-motion: no animations are created when motion is disabled.
      for (const animation of spinner.current?.getAnimations() || []) animation.play();
    };
    resume();
    window.addEventListener('pageshow', resume);
    document.addEventListener('visibilitychange', resume);
    return () => {
      window.removeEventListener('pageshow', resume);
      document.removeEventListener('visibilitychange', resume);
    };
  }, [visible, running]);
  return (
    <div className="ai-header-actions">
      <button
        className="report-update-button"
        aria-label={
          running ? tr('报告更新中') : report.failed.length ? tr('重试更新报告') : tr('更新报告')
        }
        title={report.message}
        aria-busy={running}
        aria-hidden={!show}
        style={{ visibility: show ? 'visible' : 'hidden' }}
        disabled={!enabled || !!context.requesting || running || !report.known || !show}
        onClick={() => void context.updateReport()}
      >
        <span>
          {running ? (
            <span ref={spinner} className="report-update-spinner" aria-hidden="true">
              <LoaderCircle size={12} />
            </span>
          ) : (
            <i />
          )}
          <span className="report-update-label">
            {running ? tr('更新中') : report.failed.length ? tr('重试报告') : tr('更新报告')}
          </span>
        </span>
      </button>
    </div>
  );
}
