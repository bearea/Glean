import { t as tr } from './i18n';
import MobileSheet from './MobileSheet';
import { visibleSpeakerName } from './speakerNames';
import { useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { ChevronRight, X } from 'lucide-react';
import { useOutsideDismiss } from './useOutsideDismiss';
import { useRecordingContext } from './RecordingContext';
export default function ParticipantsSheet({
  people,
  close,
}: {
  people: { speaker_id: string; display_name: string }[];
  close: () => void;
}) {
  const root = useRef<HTMLElement>(null),
    context = useRecordingContext();
  useOutsideDismiss(true, root, close);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    root.current?.querySelector<HTMLElement>('button')?.focus({ preventScroll: true });
    const trap = (e: KeyboardEvent) => {
      if (e.key !== 'Tab') return;
      const controls = Array.from(
          root.current?.querySelectorAll<HTMLElement>('button:not(:disabled)') || [],
        ),
        first = controls[0],
        last = controls.at(-1);
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last?.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first?.focus();
      }
    };
    document.addEventListener('keydown', trap, true);
    return () => {
      document.removeEventListener('keydown', trap, true);
      previous?.focus({ preventScroll: true });
    };
  }, []);
  return createPortal(
    <div className="participants-backdrop">
      <MobileSheet dismiss={close}>
        <section
          className="participants-sheet"
          role="dialog"
          aria-modal="true"
          aria-label={tr('参会人名单')}
          ref={root}
        >
          <header>
            <h2>{tr('参会人')}</h2>
            <button className="icon" aria-label={tr('关闭参会人名单')} onClick={close}>
              <X size={20} />
            </button>
          </header>
          <div className="participants-sheet-list ios-scroll">
            {people.length ? (
              people.map((person, index) => (
                <button
                  key={person.speaker_id}
                  aria-label={tr(
                    '编辑参会人 {0}，第{1}位',
                    visibleSpeakerName(person, index),
                    index + 1,
                  )}
                  disabled={!context.editable || context.busy}
                  onClick={() => {
                    close();
                    context.edit(String(person.speaker_id));
                  }}
                >
                  <span>{visibleSpeakerName(person, index)}</span>
                  <ChevronRight size={16} />
                </button>
              ))
            ) : (
              <p>{tr('暂无有效发言人')}</p>
            )}
          </div>
        </section>
      </MobileSheet>
    </div>,
    document.body,
  );
}
