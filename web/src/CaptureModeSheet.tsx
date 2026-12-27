import { t as tr } from './i18n';
import MobileSheet from './MobileSheet';
import { useEffect, useRef } from 'react';
import { Mic, Monitor, AudioLines, Check, X } from 'lucide-react';
import { captureLabels, systemCaptureReason } from './captureSources';
import type { CaptureMode } from './captureSources';
export function CaptureIcon({ mode, size = 24 }: { mode: CaptureMode; size?: number }) {
  return mode === 'mic' ? (
    <Mic size={size} />
  ) : mode === 'system' ? (
    <span className="capture-source-icon">
      <Monitor size={size} />
      <AudioLines size={size * 0.46} />
    </span>
  ) : (
    <span className="capture-source-icon mixed">
      <Monitor size={size} />
      <Mic size={size * 0.63} />
    </span>
  );
}
export default function CaptureModeSheet({
  mode,
  choose,
  close,
  start,
}: {
  mode: CaptureMode;
  choose: (mode: CaptureMode) => void;
  close: () => void;
  start: () => void;
}) {
  const root = useRef<HTMLElement>(null),
    reason = systemCaptureReason();
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    root.current?.querySelector<HTMLElement>('button')?.focus({ preventScroll: true });
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') close();
      if (e.key === 'Tab') {
        const buttons = Array.from(
          root.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') || [],
        );
        const first = buttons[0],
          last = buttons.at(-1);
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last?.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first?.focus();
        }
      }
    };
    document.addEventListener('keydown', key);
    return () => {
      document.body.style.overflow = overflow;
      document.removeEventListener('keydown', key);
      previous?.focus({ preventScroll: true });
    };
  }, [close]);
  return (
    <div
      className="capture-mode-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <MobileSheet dismiss={close}>
        <section
          ref={root}
          className="capture-mode-sheet"
          role="dialog"
          aria-modal="true"
          aria-label={tr('选择录音模式')}
        >
          <div className="sheet-grab">
            <i />
          </div>
          <header>
            <h2>{tr('录音模式')}</h2>
            <button className="icon" aria-label={tr('关闭录音模式')} onClick={close}>
              <X size={20} />
            </button>
          </header>
          <p>{tr('选择这次需要记录的声音来源。')}</p>
          <div
            role="radiogroup"
            aria-label={tr('声音来源')}
            onKeyDown={(event) => {
              if (
                !['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(
                  event.key,
                )
              )
                return;
              event.preventDefault();
              const options = Array.from(
                event.currentTarget.querySelectorAll<HTMLButtonElement>('button:not(:disabled)'),
              );
              const index = options.indexOf(document.activeElement as HTMLButtonElement);
              const next =
                event.key === 'Home'
                  ? 0
                  : event.key === 'End'
                    ? options.length - 1
                    : (index +
                        (['ArrowUp', 'ArrowLeft'].includes(event.key) ? -1 : 1) +
                        options.length) %
                      options.length;
              options[next]?.focus({ preventScroll: true });
              options[next]?.click();
            }}
          >
            {(['mic', 'system', 'mix'] as const).map((value) => (
              <button
                className={'capture-mode-option ' + (mode === value ? 'selected' : '')}
                key={value}
                role="radio"
                aria-checked={mode === value}
                disabled={value !== 'mic' && !!reason}
                onClick={() => choose(value)}
              >
                <span className="capture-option-icon">
                  <CaptureIcon mode={value} />
                </span>
                <span>
                  <strong>{captureLabels[value]}</strong>
                  <small>
                    {value !== 'mic' && reason
                      ? reason
                      : value === 'mic'
                        ? tr('记录你说话的声音，默认录音方式。')
                        : value === 'system'
                          ? tr('需选择共享来源，并勾选共享音频。')
                          : tr('同时记录讲话与共享声音，建议佩戴耳机。')}
                  </small>
                </span>
                <span className="capture-radio">{mode === value && <Check size={13} />}</span>
              </button>
            ))}
          </div>
          <p className="capture-permission-note">
            {mode === 'mic'
              ? tr('点击开始后，由浏览器申请麦克风权限。')
              : tr(
                  '浏览器可能要求共享屏幕，仅处理音频，不保存画面。声音范围由共享来源决定，选择窗口不保证仅录该应用。没有音频选项时请返回使用麦克风。',
                )}
          </p>
          <div className="capture-mode-actions">
            <button
              className="button light capture-save"
              disabled={mode !== 'mic' && !!reason}
              onClick={close}
            >
              {tr('保存录音模式')}
            </button>
            <button
              className="button capture-start"
              disabled={mode !== 'mic' && !!reason}
              onClick={start}
            >
              {tr('开始录音 ·')} {captureLabels[mode]}
            </button>
          </div>
        </section>
      </MobileSheet>
    </div>
  );
}
