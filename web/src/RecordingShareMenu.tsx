import { t as tr } from './i18n';
import { createPortal } from 'react-dom';
import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { FileText, Link2, NotebookPen, Share } from 'lucide-react';
import { useRecordingContext } from './RecordingContext';
import { meetingReportText } from './meetingReportText';
import { useOutsideDismiss } from './useOutsideDismiss';
import ShareLinkDialog from './ShareLinkDialog';
import './RecordingShareMenu.css';

export default function RecordingShareMenu({
  recordingId,
  transcriptAvailable,
  onTranscript,
  onShare,
}: {
  recordingId?: string;
  transcriptAvailable: boolean;
  onTranscript: () => void;
  onShare: (title: string, text: string) => void;
}) {
  const context = useRecordingContext(),
    [open, setOpen] = useState(false),
    [linkOpen, setLinkOpen] = useState(false),
    pane = useRef<HTMLDivElement>(null),
    [origin, setOrigin] = useState({ left: 0, top: 0 }),
    trigger = useRef<HTMLButtonElement>(null),
    id = useId();
  const report = useMemo(
    () => meetingReportText(context.intelligence, context.background, context.data?.participants),
    [context.intelligence, context.background, context.data?.participants],
  );
  const close = () => setOpen(false);
  function show() {
    const rect = trigger.current?.getBoundingClientRect();
    if (!rect) return;
    const width = innerWidth <= 360 ? 224 : 246;
    setOrigin({
      left: Math.max(12, Math.min(innerWidth - width - 12, rect.right + 36 - width)),
      top: rect.bottom + 10,
    });
    setOpen(true);
  }
  useEffect(() => {
    if (!open) return;
    window.addEventListener('resize', close);
    window.addEventListener('scroll', close);
    return () => {
      window.removeEventListener('resize', close);
      window.removeEventListener('scroll', close);
    };
  }, [open]);
  useOutsideDismiss(open, pane, close, () => trigger.current?.focus({ preventScroll: true }));
  function choose(action: () => void) {
    close();
    trigger.current?.focus({ preventScroll: true });
    action();
  }
  function focusFirst() {
    requestAnimationFrame(() =>
      pane.current
        ?.querySelector<HTMLButtonElement>('[role=menuitem]:not(:disabled)')
        ?.focus({ preventScroll: true }),
    );
  }
  return (
    <div className="recording-share">
      <button
        ref={trigger}
        className="icon"
        aria-label={tr('分享')}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => {
          if (open) close();
          else show();
        }}
        onKeyDown={(event) => {
          if (event.key === 'ArrowDown') {
            event.preventDefault();
            show();
            focusFirst();
          }
        }}
      >
        <Share size={20} />
      </button>
      {open &&
        createPortal(
          <div
            ref={pane}
            style={origin}
            id={id}
            className="recording-share-menu ios-glass-menu"
            role="menu"
            aria-label={tr('选择分享内容')}
            onKeyDown={(event) => {
              const buttons = Array.from(
                event.currentTarget.querySelectorAll<HTMLButtonElement>(
                  '[role=menuitem]:not(:disabled)',
                ),
              );
              const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
              if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
                event.preventDefault();
                const next =
                  event.key === 'Home'
                    ? 0
                    : event.key === 'End'
                      ? buttons.length - 1
                      : event.key === 'ArrowDown'
                        ? (index + 1) % buttons.length
                        : (index - 1 + buttons.length) % buttons.length;
                buttons[next]?.focus({ preventScroll: true });
              }
              if (event.key === 'Tab') close();
            }}
          >
            <button
              role="menuitem"
              disabled={!transcriptAvailable}
              onClick={() => choose(onTranscript)}
            >
              <FileText size={22} />
              <span>
                {tr('分享文本稿')}
                {!transcriptAvailable && <small>{tr('暂无文本稿')}</small>}
              </span>
            </button>
            <button
              role="menuitem"
              disabled={!report}
              onClick={() =>
                choose(() => onShare(context.intelligence?.title || tr('会议纪要'), report))
              }
            >
              <NotebookPen size={22} />
              <span>
                {tr('分享会议纪要')}
                {!report && <small>{tr('尚未生成')}</small>}
              </span>
            </button>
            {recordingId && (
              <button role="menuitem" onClick={() => choose(() => setLinkOpen(true))}>
                <Link2 size={22} />
                <span>{tr('分享文章')}</span>
              </button>
            )}
          </div>,
          document.body,
        )}
      {linkOpen &&
        recordingId &&
        createPortal(
          <ShareLinkDialog
            recordingId={recordingId}
            close={() => {
              setLinkOpen(false);
              trigger.current?.focus({ preventScroll: true });
            }}
          />,
          document.body,
        )}
    </div>
  );
}
