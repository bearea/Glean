import { libraryZone } from '../libraryTime';
import { t as tr } from '../i18n';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { EchoCalendarDate } from './echoTypes';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import {
  calendarSelected,
  dateLabel,
  monthLabel,
  shiftDay,
  weekDays,
  weekStart,
} from './echoPresentation';
const origin = '1900-01-01',
  weekMs = 7 * 86400000;
const weekNumber = (day: string) =>
  Math.round(
    (Date.parse(weekStart(day) + 'T12:00:00Z') - Date.parse(origin + 'T12:00:00Z')) / weekMs,
  );
export default function EchoCalendar({
  active,
  initialDate,
  followLatest,
  today,
  selected,
  date,
  navigate,
  index,
  indexError,
  onToday,
  onMonthsChange,
}: {
  active: boolean;
  initialDate: string;
  followLatest: boolean;
  today: string;
  selected: string;
  date: string;
  navigate: (date: string) => void;
  index: EchoCalendarDate[] | null;
  indexError: string;
  onToday: () => void;
  onMonthsChange?: (months: string[]) => void;
}) {
  const last = weekNumber(today);
  const start = Math.min(
    last,
    ...(index || []).filter((item) => item.has_echo).map((item) => weekNumber(item.local_date)),
    ...(date ? [weekNumber(date)] : []),
  );
  const [page, setPage] = useState(() => Math.max(0, Math.min(last, weekNumber(date || today)))),
    [width, setWidth] = useState(0);
  const initialized = useRef(false),
    initialSeen = useRef('');
  const viewport = useRef<HTMLDivElement>(null),
    pageRef = useRef(page),
    frame = useRef(0),
    clickTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  pageRef.current = page;
  const drag = useRef<{ x: number; left: number; moved: boolean } | null>(null),
    suppressClick = useRef(false);
  const first = shiftDay(origin, page * 7),
    lastDay = shiftDay(first, 6),
    monthKey = first.slice(0, 7) + ',' + lastDay.slice(0, 7);
  const available = useMemo(
    () => new Set((index || []).filter((item) => item.has_echo).map((item) => item.local_date)),
    [index],
  );
  const pages = width
    ? Array.from({ length: 5 }, (_, i) => page + i - 2).filter((i) => i >= start && i <= last)
    : [page];
  useLayoutEffect(() => {
    const element = viewport.current;
    if (!element) return;
    const measure = () => {
      if (element.clientWidth) setWidth(element.clientWidth);
    };
    measure();
    const resize = new ResizeObserver(measure);
    resize.observe(element);
    return () => {
      resize.disconnect();
      cancelAnimationFrame(frame.current);
      if (clickTimer.current) clearTimeout(clickTimer.current);
    };
  }, []);
  // Width changes preserve the visible week; ordinary scrolling never rebases the track.
  useLayoutEffect(() => {
    if (width && viewport.current) viewport.current.scrollLeft = (pageRef.current - start) * width;
  }, [width, start]);
  useEffect(() => {
    if (!date) return;
    const target = Math.max(start, Math.min(last, weekNumber(date)));
    setPage(target);
    if (viewport.current?.clientWidth)
      viewport.current.scrollLeft = (target - start) * viewport.current.clientWidth;
  }, [date, today, last, start]);
  useEffect(() => {
    onMonthsChange?.([...new Set(monthKey.split(','))]);
  }, [monthKey, onMonthsChange]);
  // Align once when the latest report is known; manual clicks never snap a partial week.
  useEffect(() => {
    initialized.current = false;
    initialSeen.current = '';
  }, [active]);
  useEffect(() => {
    if (!active) return;
    if (date) {
      initialized.current = true;
      initialSeen.current = initialDate;
      return;
    }
    if (
      !initialDate ||
      (initialized.current && (!followLatest || initialSeen.current === initialDate))
    )
      return;
    initialized.current = true;
    initialSeen.current = initialDate;
    const target = Math.max(start, Math.min(last, weekNumber(initialDate)));
    setPage(target);
    if (viewport.current?.clientWidth)
      viewport.current.scrollLeft = (target - start) * viewport.current.clientWidth;
  }, [active, initialDate, followLatest, date, last, start]);
  function move(target: number, instant = false) {
    const element = viewport.current;
    if (!element) return;
    const bounded = Math.max(start, Math.min(last, target));
    element.scrollTo({
      left: element.clientWidth * (bounded - start),
      behavior:
        instant || matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
    });
  }
  function scroll() {
    if (frame.current) return;
    frame.current = requestAnimationFrame(() => {
      frame.current = 0;
      const element = viewport.current;
      if (!element?.clientWidth) return;
      const max = (last - start) * element.clientWidth,
        bounded = Math.max(0, Math.min(max, element.scrollLeft));
      if (element.scrollLeft < 0 || element.scrollLeft > max) element.scrollLeft = bounded;
      const next = Math.max(
        start,
        Math.min(last, start + Math.round(bounded / element.clientWidth)),
      );
      if (next !== pageRef.current) {
        pageRef.current = next;
        setPage(next);
      }
    });
  }
  function release(element: HTMLDivElement, pointerId?: number) {
    const gesture = drag.current;
    drag.current = null;
    if (!gesture?.moved) return;
    if (pointerId !== undefined && element.hasPointerCapture(pointerId))
      element.releasePointerCapture(pointerId);
    element.style.removeProperty('scroll-snap-type');
    move(start + Math.round(element.scrollLeft / element.clientWidth));
    clickTimer.current = setTimeout(() => {
      suppressClick.current = false;
    }, 0);
  }
  return (
    <section className="echo-calendar-block" aria-label={tr('按收录日期选择回响')}>
      <div className="echo-month">
        <div className="echo-month-title">
          <button
            className="icon"
            aria-label={tr('上一周')}
            disabled={page <= start}
            onClick={() => move(page - 1)}
          >
            <ChevronLeft size={15} />
          </button>
          <strong title={dateLabel(first) + ' — ' + dateLabel(lastDay)}>{monthLabel(first)}</strong>
          <button
            className="icon"
            aria-label={tr('下一周')}
            disabled={page >= last}
            onClick={() => move(page + 1)}
          >
            <ChevronRight size={15} />
          </button>
        </div>
        <button
          className="echo-today"
          title={tr('今天 · {0} · {1}', today, libraryZone)}
          onClick={() => {
            move(last, true);
            onToday();
          }}
        >
          {tr('本周')}
        </button>
        <span>{tr('按收录日期')}</span>
      </div>
      <div
        className="echo-calendar-viewport"
        ref={viewport}
        aria-label={tr('左右滑动切换周')}
        onScroll={scroll}
        onPointerDown={(event) => {
          if (event.pointerType !== 'mouse' || event.button !== 0) return;
          drag.current = { x: event.clientX, left: event.currentTarget.scrollLeft, moved: false };
          suppressClick.current = false;
        }}
        onPointerMove={(event) => {
          const start = drag.current;
          if (!start) return;
          const delta = event.clientX - start.x;
          if (Math.abs(delta) > 5) {
            start.moved = true;
            suppressClick.current = true;
            event.currentTarget.style.scrollSnapType = 'none';
            event.currentTarget.setPointerCapture(event.pointerId);
            event.currentTarget.scrollLeft = start.left - delta;
          }
        }}
        onPointerUp={(event) => release(event.currentTarget, event.pointerId)}
        onPointerCancel={(event) => release(event.currentTarget, event.pointerId)}
        onClickCapture={(event) => {
          if (suppressClick.current) {
            event.preventDefault();
            event.stopPropagation();
            suppressClick.current = false;
          }
        }}
      >
        <div
          className="echo-calendar-track"
          style={{ width: width ? (last - start + 1) * width : '100%' }}
        >
          {pages.map((number) => (
            <div
              className="echo-calendar"
              key={number}
              style={{ left: width ? (number - start) * width : 0, width: width || '100%' }}
              role="group"
              aria-label={number === page ? tr('当周七日') : tr('相邻周')}
            >
              {weekDays(shiftDay(origin, number * 7)).map((day, weekday) => (
                <button
                  key={day}
                  className={
                    calendarSelected(day, selected, today, available, index !== null)
                      ? 'selected'
                      : ''
                  }
                  aria-label={dateLabel(day, true)}
                  aria-pressed={calendarSelected(day, selected, today, available, index !== null)}
                  aria-current={day === today ? 'date' : undefined}
                  disabled={day > today || !available.has(day)}
                  onClick={() => navigate(day)}
                >
                  <small>
                    {
                      [tr('一'), tr('二'), tr('三'), tr('四'), tr('五'), tr('六'), tr('日')][
                        weekday
                      ]
                    }
                  </small>
                  <b>{Number(day.slice(-2))}</b>
                </button>
              ))}
            </div>
          ))}
        </div>
      </div>
      {(indexError || !index) && (
        <span className="echo-calendar-status" role="status">
          {indexError || tr('正在读取日期状态')}
        </span>
      )}
    </section>
  );
}
