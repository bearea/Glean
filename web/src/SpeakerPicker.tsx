import { t as tr } from './i18n';
import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronDown } from 'lucide-react';
import { visibleSpeakerName } from './speakerNames';
import type { NamedSpeaker } from './speakerNames';
export default function SpeakerPicker({
  people,
  value,
  displayOverride,
  disabled,
  onChange,
}: {
  people: NamedSpeaker[];
  value?: string;
  displayOverride?: string;
  disabled: boolean;
  onChange: (id: string) => void;
}) {
  const id = useId(),
    trigger = useRef<HTMLButtonElement>(null),
    list = useRef<HTMLDivElement>(null),
    [open, setOpen] = useState(false),
    [position, setPosition] = useState<{
      left: number;
      top: number;
      width: number;
      maxHeight: number;
    } | null>(null);
  const selected = people.findIndex((person) => person.speaker_id === value),
    label =
      displayOverride ||
      (selected >= 0 ? visibleSpeakerName(people[selected], selected) : tr('请选择说话人'));
  const close = () => {
    setOpen(false);
    trigger.current?.focus({ preventScroll: true });
  };
  const tabOut = (event: { preventDefault: () => void; shiftKey: boolean }) => {
    event.preventDefault();
    close();
    if (!event.shiftKey) {
      const restore = trigger.current?.parentElement?.querySelector<HTMLButtonElement>(
          '.speaker-restore-action:not(:disabled)',
        ),
        fallback = trigger.current
          ?.closest('[role=dialog]')
          ?.querySelector<HTMLButtonElement>('footer button:not(:disabled)');
      (restore || fallback)?.focus({ preventScroll: true });
    }
  };
  useLayoutEffect(() => {
    if (!open) return;
    const measure = () => {
      const r = trigger.current?.getBoundingClientRect();
      if (!r) return;
      const offset = visualViewport?.offsetTop || 0,
        bottom = (visualViewport?.height || innerHeight) + offset,
        below = bottom - r.bottom - 16,
        above = r.top - offset - 16,
        height = Math.max(80, Math.min(220, below >= 140 ? below : above));
      setPosition({
        left: r.left,
        width: r.width,
        top: Math.max(offset + 8, below >= 140 ? r.bottom + 6 : r.top - height - 6),
        maxHeight: height,
      });
    };
    measure();
    window.addEventListener('resize', measure);
    document.addEventListener('scroll', measure, true);
    visualViewport?.addEventListener('resize', measure);
    visualViewport?.addEventListener('scroll', measure);
    return () => {
      window.removeEventListener('resize', measure);
      document.removeEventListener('scroll', measure, true);
      visualViewport?.removeEventListener('resize', measure);
      visualViewport?.removeEventListener('scroll', measure);
    };
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const pointer = (event: PointerEvent) => {
      if (
        !trigger.current?.contains(event.target as Node) &&
        !list.current?.contains(event.target as Node)
      )
        setOpen(false);
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !event.isComposing) {
        event.preventDefault();
        event.stopImmediatePropagation();
        close();
      }
    };
    document.addEventListener('pointerdown', pointer, true);
    document.addEventListener('keydown', key, true);
    return () => {
      document.removeEventListener('pointerdown', pointer, true);
      document.removeEventListener('keydown', key, true);
    };
  }, [open]);
  useEffect(() => {
    if (open && position) {
      const buttons = list.current?.querySelectorAll<HTMLButtonElement>('button');
      buttons?.[Math.max(0, selected)]?.focus({ preventScroll: true });
    }
  }, [open, !!position]);
  return (
    <>
      <button
        type="button"
        className="speaker-picker-trigger"
        ref={trigger}
        aria-label={tr('选择已有说话人')}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={id}
        disabled={disabled}
        onClick={() => {
          if (open) close();
          else setOpen(true);
        }}
        onKeyDown={(event) => {
          if (event.key === 'Tab' && open) {
            tabOut(event);
            return;
          }
          if (['ArrowDown', 'ArrowUp'].includes(event.key)) {
            event.preventDefault();
            setOpen(true);
          }
        }}
      >
        <span title={label}>{label}</span>
        <ChevronDown size={16} aria-hidden="true" />
      </button>
      {open &&
        position &&
        createPortal(
          <div
            className="speaker-choice-options ios-scroll"
            id={id}
            role="listbox"
            aria-label={tr('录音说话人和声纹库姓名')}
            style={position}
            ref={list}
            onKeyDown={(event) => {
              if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
                event.preventDefault();
                const buttons = Array.from(
                    event.currentTarget.querySelectorAll<HTMLButtonElement>('button'),
                  ),
                  at = buttons.indexOf(document.activeElement as HTMLButtonElement);
                buttons[
                  event.key === 'Home'
                    ? 0
                    : event.key === 'End'
                      ? buttons.length - 1
                      : (at + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) %
                        buttons.length
                ]?.focus({ preventScroll: true });
              }
              if (event.key === 'Tab') tabOut(event);
            }}
          >
            {people.length ? (
              people.map((person, index) => {
                const name = visibleSpeakerName(person, index),
                  duplicates =
                    people.filter((p, i) => visibleSpeakerName(p, i) === name).length > 1,
                  order = people
                    .slice(0, index + 1)
                    .filter((p, i) => visibleSpeakerName(p, i) === name).length;
                return (
                  <button
                    type="button"
                    role="option"
                    aria-selected={person.speaker_id === value && !displayOverride}
                    key={person.speaker_id}
                    onClick={() => {
                      onChange(person.speaker_id);
                      close();
                    }}
                  >
                    <span>
                      {name}
                      {person.sourceLabel && <small>{person.sourceLabel}</small>}
                      {duplicates && (
                        <small>
                          {tr('同名第')}
                          {order}
                          {tr('位 ·')} {person.utterance_count ?? 0}
                          {tr('段发言')}
                        </small>
                      )}
                    </span>
                    {person.speaker_id === value && !displayOverride && (
                      <Check size={16} aria-hidden="true" />
                    )}
                  </button>
                );
              })
            ) : (
              <p role="status">{tr('暂无已有说话人')}</p>
            )}
          </div>,
          document.body,
        )}
    </>
  );
}
