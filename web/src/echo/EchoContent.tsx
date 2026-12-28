import { installation } from '../installation';
import { t as tr, locale as uiLocale } from '../i18n';
import {
  ChevronLeft,
  ChevronRight,
  RefreshCw,
  FileText,
  Check,
  Clock,
  Sparkles,
  Sprout,
  Radio,
  ArrowUpRight,
  ArrowUp,
  ListChecks,
  CheckCheck,
  Settings2,
  KeyRound,
  Trash2,
} from 'lucide-react';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { RefObject } from 'react';
import { useNativeDialog } from '../NativeDialog';
import StableSlot from '../StableSlot';
import CopyTextButton from '../CopyTextButton';
import PullToRefresh from '../PullToRefresh';
import EchoCalendar from './EchoCalendar';
import EchoFollowUps from './EchoFollowUps';
import { useEchoReadSelection } from './useEchoReadSelection';
import { libraryDay, libraryZone } from '../libraryTime';
import { stateLabel, unreadDay } from './echoApi';
import {
  echoJobStatus,
  echoMarkdown,
  latestEchoDate,
  mergeCalendarDates,
  echoHeadline,
  shortEchoOverview,
  coverageRatio,
  coverageText,
  dateLabel,
  displayDayState,
  groupEchoItems,
  relativeDay,
} from './echoPresentation';
import { useEcho } from './useEcho';
import type { EchoDay, EchoItem, EchoFollowUp } from './echoTypes';
export type EchoPanel = 'coverage' | 'document' | 'documents' | 'future' | null;
type Props = {
  visible: boolean;
  model: ReturnType<typeof useEcho>;
  date: string;
  navigate: (date: string) => void;
  openSettings: () => void;
  setupText: () => void;
  pending: boolean;
  actionError: string;
  generate: (yesterday?: boolean) => Promise<void>;
  setDialog: (value: EchoPanel) => void;
  setReference: (value: string) => void;
  setFollowReference: (event: EchoFollowUp, ref: string) => void;
  setFeedback: (value: EchoItem) => void;
  setTrackingEvent: (value: EchoFollowUp) => void;
  bodyRef: RefObject<HTMLDivElement | null>;
};
export default function EchoContent({
  visible,
  model,
  date,
  navigate,
  openSettings,
  setupText,
  pending,
  actionError,
  generate,
  setDialog,
  setReference,
  setFollowReference,
  setFeedback,
  setTrackingEvent,
  bodyRef,
}: Props) {
  const [locatedDate, setLocatedDate] = useState(''),
    [locating, setLocating] = useState(false),
    [locateVersion] = useState(0);
  const [showTop, setShowTop] = useState(false);
  const loadMoreAnchor = useRef<HTMLDivElement>(null),
    autoLoad = useRef('');
  const history = useRef<HTMLElement>(null),
    pendingLocate = useRef<string | null>(null),
    locateAbort = useRef<AbortController | null>(null);
  const selection = useEchoReadSelection(model, visible, date),
    native = useNativeDialog();
  useEffect(() => {
    native.cancel();
  }, [model.owner, visible, date]);
  async function confirmSelectedRead(unread = false) {
    const owner = model.owner;
    if (
      (await native.confirm({
        title: unread ? tr('将所选回响标为未读？') : tr('将所选回响标为已读？'),
        body: tr(
          '将把选中的 {0} 份回响标为{1}。',
          selection.count,
          unread ? tr('未读') : tr('已读'),
        ),
        confirmText: unread ? tr('标为未读') : tr('标为已读'),
      })) &&
      owner === model.owner
    )
      await (unread ? selection.markUnread() : selection.markRead());
  }
  async function reviewYesterday() {
    const owner = model.owner;
    if (
      (await native.confirm({
        title: tr('整理昨天的资料？'),
        body: tr('将把范围内的资料发送给文本模型，可能产生费用。本次操作不会更改自动整理设置。'),
        confirmText: tr('整理昨天'),
      })) &&
      owner === model.owner &&
      installation.echo
    )
      await generate(true);
  }
  async function confirmHistory(trash = false) {
    const owner = model.owner;
    if (
      (await native.confirm({
        title: trash ? tr('删除所选回响？') : tr('将全部回响标为已读？'),
        body: trash
          ? tr('将删除所选的 {0} 份回响，原始录音与文稿会保留。', selection.count)
          : tr('包括尚未加载到列表中的所有历史回响。'),
        confirmText: trash ? tr('删除') : tr('全部已读'),
        danger: trash,
      })) &&
      owner === model.owner
    ) {
      if (trash) await selection.trash();
      else await selection.readAll();
    }
  }

  const [desktop, setDesktop] = useState(() => matchMedia('(min-width:761px)').matches),
    detailPane = useRef<HTMLElement>(null);
  useEffect(() => {
    const media = matchMedia('(min-width:761px)'),
      update = () => setDesktop(media.matches);
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, []);
  function scrollHistory(top = 0) {
    const behavior = matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth';
    if (desktop) history.current?.scrollTo({ top, behavior });
    else window.scrollTo({ top, behavior });
  }
  useLayoutEffect(() => {
    if (desktop) detailPane.current?.scrollTo({ top: 0, behavior: 'instant' });
  }, [date, desktop]);
  const [today, setToday] = useState(() => libraryDay());
  useEffect(() => {
    const update = () => setToday(libraryDay());
    update();
    const timer = setInterval(update, 30000);
    window.addEventListener('focus', update);
    document.addEventListener('visibilitychange', update);
    return () => {
      clearInterval(timer);
      window.removeEventListener('focus', update);
      document.removeEventListener('visibilitychange', update);
    };
  }, [visible]);
  const { items, cursor, day, settings, loading, error, listLoading, listError, refresh } = model,
    calendarDates = useMemo(
      () => mergeCalendarDates(model.calendarIndex, items),
      [model.calendarIndex, items],
    ),
    latestDate = latestEchoDate(calendarDates, today),
    selected = locatedDate || date || latestDate,
    current = day?.local_date || selected || today,
    firstEntry = items[0],
    running = !!day?.job && ['queued', 'leased', 'running', 'retry_wait'].includes(day.job.state),
    ratio = coverageRatio(day?.coverage || null),
    groups = groupEchoItems(day?.body?.items || []);
  useEffect(() => {
    if (visible && date && model.isDeleted(date)) navigate('');
  }, [visible, desktop, date, items, model.historyVersion]);
  useEffect(() => {
    if (locatedDate && model.isDeleted(locatedDate)) setLocatedDate('');
  }, [model.historyVersion, items]);
  const overview = day?.body?.overview || '',
    shortOverview = shortEchoOverview(overview);
  const jobStatus = echoJobStatus(day, pending);

  useEffect(() => {
    if (date) setLocatedDate(date);
  }, [date]);
  useEffect(() => {
    if (visible && !date) {
      setLocatedDate('');
      autoLoad.current = '';
      pendingLocate.current = null;
      if (history.current) history.current.style.paddingBottom = '';
      window.scrollTo({ top: 0, behavior: 'instant' });
    }
  }, [visible]);
  useEffect(() => {
    const target = desktop ? history.current : window;
    if (!target) return;
    const update = () =>
      setShowTop((desktop ? history.current?.scrollTop || 0 : window.scrollY) > 300);
    update();
    target.addEventListener('scroll', update, { passive: true });
    return () => target.removeEventListener('scroll', update);
  }, [desktop]);
  useEffect(() => {
    const anchor = loadMoreAnchor.current;
    if (!visible || (date && !desktop) || !cursor || listLoading || listError || !anchor) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting) || autoLoad.current === cursor) return;
        autoLoad.current = cursor;
        void model.load(true);
      },
      { root: desktop ? history.current : null, rootMargin: '0px 0px 500px 0px' },
    );
    observer.observe(anchor);
    return () => observer.disconnect();
  }, [visible, date, desktop, cursor, listLoading, listError, model.load]);
  useEffect(() => {
    if (!visible) {
      pendingLocate.current = null;
      setLocating(false);
    }
    return () => {
      locateAbort.current?.abort();
      pendingLocate.current = null;
    };
  }, [visible, desktop ? '' : date]);
  function locate(value: string) {
    locateAbort.current?.abort();
    setLocating(false);
    setLocatedDate(value);
    model.setReadState('all');
    navigate(value);
  }
  useLayoutEffect(() => {
    const root = history.current,
      target = pendingLocate.current;
    if (!visible || !root || !target) return;
    const card = Array.from(root.querySelectorAll<HTMLElement>('[data-echo-date]')).find(
      (element) => element.dataset.echoDate === target,
    );
    if (!card) return;
    root.style.paddingBottom = '';
    const calendar = root.querySelector<HTMLElement>('.echo-calendar-block');
    const height = calendar?.getBoundingClientRect().height || 0,
      topInset = parseFloat(calendar ? getComputedStyle(calendar).top : '0') || 0;
    const top = Math.max(
        0,
        (desktop ? root.scrollTop : window.scrollY) +
          card.getBoundingClientRect().top -
          (desktop ? root.getBoundingClientRect().top : 0) -
          height -
          topInset -
          8,
      ),
      max = Math.max(
        0,
        desktop
          ? root.scrollHeight - root.clientHeight
          : document.documentElement.scrollHeight - innerHeight,
      );
    if (top > max) root.style.paddingBottom = top - max + 'px';
    pendingLocate.current = null;
    (desktop ? root : window).scrollTo({
      top,
      behavior:
        matchMedia('(prefers-reduced-motion: reduce)').matches ||
        Math.abs(top - window.scrollY) > innerHeight
          ? 'instant'
          : 'smooth',
    });
  }, [locateVersion, items, visible, desktop]);
  return (
    <>
      <div className="echo-heading">
        <div className="echo-desktop-title">
          <h1>{tr('每日回响')}</h1>
          <p>{tr('从录音和文稿里回顾决定，跟进还没做完的事。')}</p>
        </div>
        <div className="echo-review-actions">
          {installation.echo ? (
            <button
              className="button"
              disabled={pending || selection.busy}
              onClick={() => void reviewYesterday()}
            >
              <Sparkles size={16} />
              {tr('整理昨天')}
            </button>
          ) : installation.echo_paused ? (
            <span className="echo-paused">{tr('服务器已暂停生成，仍可查看已有回响。')}</span>
          ) : (
            <button className="button" onClick={setupText}>
              <KeyRound size={16} />
              {tr('配置文本模型')}
            </button>
          )}
          <button className="button light" onClick={openSettings}>
            <Settings2 size={16} />
            {tr('回响设置')}
          </button>
        </div>
      </div>
      <div className="echo-workspace">
        {native.dialog}
        <aside
          ref={history}
          className={'echo-history' + (selection.active ? ' echo-selection-mode' : '')}
          aria-label={tr('回响列表')}
        >
          <PullToRefresh
            label={tr('回响列表')}
            disabled={!visible || !!date || listLoading || selection.busy}
            refresh={async () => {
              if (!(await model.load())) throw new Error(tr('刷新失败'));
              model.refreshIndex();
            }}
          >
            <EchoCalendar
              active={visible}
              initialDate={latestDate}
              followLatest={!locatedDate && !date}
              today={today}
              selected={selected}
              date={date}
              navigate={locate}
              index={calendarDates}
              indexError={locating ? tr('正在定位回响…') : model.calendarIndexError}
              onToday={() => {
                setLocatedDate('');
                pendingLocate.current = null;
                if (history.current) history.current.style.paddingBottom = '';
                scrollHistory();
              }}
            />
            <div className="echo-read-tabs" role="tablist" aria-label={tr('按阅读状态筛选')}>
              {(
                [
                  ['all', tr('全部')],
                  ['unread', tr('未读')],
                  ['read', tr('已读')],
                ] as const
              ).map(([value, label]) => (
                <button
                  key={value}
                  role="tab"
                  aria-selected={model.readState === value}
                  disabled={selection.busy}
                  onClick={() => {
                    selection.cancel();
                    model.setReadState(value);
                  }}
                >
                  {label}
                </button>
              ))}
            </div>
            <div className="echo-list-tools">
              {selection.active ? (
                <>
                  <strong aria-live="polite">
                    {selection.count ? tr('已选 {0} 项', selection.count) : tr('选择回响')}
                  </strong>
                  <button
                    className="text-button"
                    disabled={selection.busy || !items.length}
                    aria-pressed={selection.all}
                    title={tr('选择已加载的回响')}
                    onClick={selection.toggleAll}
                  >
                    {selection.all ? tr('取消全选') : tr('全选')}
                  </button>
                  <button
                    className="text-button"
                    disabled={selection.busy}
                    onClick={selection.cancel}
                  >
                    {tr('取消')}
                  </button>
                </>
              ) : (
                <>
                  <button
                    className="text-button echo-read-all"
                    disabled={selection.busy}
                    onClick={() => void confirmHistory()}
                  >
                    {tr('全部已读')}
                  </button>
                  <button
                    className="icon"
                    disabled={selection.busy}
                    aria-label={tr('批量管理回响')}
                    title={tr('批量管理')}
                    onClick={selection.begin}
                  >
                    <ListChecks size={19} />
                  </button>
                </>
              )}
            </div>
            {selection.message && (
              <p className="echo-selection-message" role="status">
                {selection.message}
              </p>
            )}
            {((listLoading && !items.length) || (!date && (listError || actionError))) && (
              <StableSlot
                height={48}
                loading={listLoading && !items.length}
                error={!date ? listError || actionError : undefined}
                retry={refresh}
              />
            )}
            {!items.length && !listLoading && (
              <div className="echo-list-empty">
                <h3>
                  {model.readState === 'unread'
                    ? tr('没有未读回响')
                    : model.readState === 'read'
                      ? tr('没有已读回响')
                      : tr('还没有已生成的回响')}
                </h3>
                <p>
                  {model.readState === 'all'
                    ? installation.echo_paused
                      ? tr('生成已由服务器停用。')
                      : installation.echo
                        ? tr('有资料时，可单次整理昨天，或在回响设置中开启自动整理。')
                        : tr('配置文本模型后，就能从录音和文稿生成回响。自动整理默认关闭。')
                    : tr('可切换筛选查看其他回响。')}
                </p>
              </div>
            )}
            {items.map((item) => (
              <div className="echo-select-shell" key={item.id}>
                {selection.active && (
                  <label className="echo-select-checkbox">
                    <input
                      type="checkbox"
                      aria-label={tr('选择 ') + item.local_date + tr(' 的回响')}
                      checked={selection.selected.has(item.id)}
                      disabled={selection.busy || !selection.canSelect(item.id)}
                      onChange={() => selection.toggle(item.id)}
                    />
                  </label>
                )}
                <button
                  className={
                    'echo-day-card' +
                    ((
                      selection.active
                        ? selection.selected.has(item.id)
                        : selected === item.local_date
                    )
                      ? ' selected'
                      : '')
                  }
                  data-echo-date={item.local_date}
                  disabled={selection.active && (selection.busy || !selection.canSelect(item.id))}
                  onClick={() =>
                    selection.active ? selection.toggle(item.id) : navigate(item.local_date)
                  }
                >
                  <span className="echo-day-meta">
                    <span>{dateLabel(item.local_date)}</span>
                    {unreadDay(item) && <i className="echo-dot" aria-label={tr('未读或有补充')} />}
                    <time dateTime={item.local_date}>
                      {item.has_follow_up
                        ? followUpTime(item)
                        : relativeDay(item.local_date, today)}
                    </time>
                  </span>
                  <h3>
                    {['invalidated', 'revoked'].includes(item.state)
                      ? tr('资料已变更，等待重新整理')
                      : echoHeadline(item.headline)}
                  </h3>
                  <span className="echo-day-footer">
                    {item.has_follow_up && unreadDay(item) ? (
                      <span className="echo-pill echo-state-updated">{tr('有后续更新')}</span>
                    ) : (
                      <EchoPill state={displayDayState(item)} />
                    )}
                    <span>{coverageText(item.coverage)}</span>
                  </span>
                </button>
              </div>
            ))}
            {cursor && (
              <div ref={loadMoreAnchor} className="echo-load-more" role="status">
                {listLoading ? (
                  <>
                    <RefreshCw size={14} className="spin" />
                    {tr('正在加载更早回响…')}
                  </>
                ) : listError ? (
                  <button
                    className="text-button"
                    onClick={() => {
                      autoLoad.current = '';
                      void model.load(true);
                    }}
                  >
                    {tr('重试加载')}
                  </button>
                ) : null}
              </div>
            )}
            {visible && (!date || desktop) && showTop && (
              <button
                className="echo-scroll-top"
                aria-label={tr('回到顶部')}
                title={tr('回到顶部')}
                onClick={() => scrollHistory()}
              >
                <ArrowUp size={21} />
              </button>
            )}
            {visible && (!date || desktop) && selection.active && (
              <div className="record-batch-bar native-batch-actions echo-read-batch">
                <button
                  className="button light"
                  disabled={selection.busy || !selection.count}
                  onClick={() => void confirmSelectedRead()}
                >
                  {selection.busy ? (
                    <RefreshCw className="spin" size={17} />
                  ) : (
                    <CheckCheck size={17} />
                  )}
                  <span>
                    {selection.busy
                      ? tr('正在标记…')
                      : tr('标为已读') + (selection.count ? `（${selection.count}）` : '')}
                  </span>
                </button>
                <button
                  className="button light"
                  disabled={selection.busy || !selection.count}
                  onClick={() => void confirmSelectedRead(true)}
                >
                  <Clock size={17} />
                  <span>{tr('标为未读')}</span>
                </button>
                <button
                  className="button light echo-trash-action"
                  disabled={selection.busy || !selection.count}
                  onClick={() => void confirmHistory(true)}
                >
                  <Trash2 size={17} />
                  <span>
                    {tr('删除')}
                    {selection.count ? `（${selection.count}）` : ''}
                  </span>
                </button>
              </div>
            )}
          </PullToRefresh>
        </aside>
        {!date ? (
          <article className="echo-detail" aria-label={tr('每日回响详情')}>
            <div className="echo-intro">
              <span className="echo-intro-icon">
                <Radio size={28} />
              </span>
              {error || actionError ? (
                <>
                  <p role="alert">{error || actionError}</p>
                  <button className="text-button" onClick={refresh}>
                    {tr('重试读取')}
                  </button>
                </>
              ) : firstEntry ? (
                <>
                  <span>{dateLabel(firstEntry.local_date, true)}</span>
                  <h2>
                    {['invalidated', 'revoked'].includes(firstEntry.state)
                      ? tr('资料已变更，等待重新整理')
                      : echoHeadline(firstEntry.headline)}
                  </h2>
                  <p>{tr('选择一天，查看当时的决定、对应的原文和后来有依据的进展。')}</p>
                  <button
                    className="button light"
                    disabled={selection.active}
                    onClick={() => navigate(firstEntry.local_date)}
                  >
                    {tr('打开这份回响')} <ChevronRight size={16} />
                  </button>
                </>
              ) : listLoading ? (
                <p role="status">{tr('正在读取…')}</p>
              ) : (
                <>
                  <h2>{tr('昨天决定了什么？')}</h2>
                  <p>
                    {tr(
                      '按收录日整理录音和文稿，点开来源就能核对原文。开启跨日跟进后，后续进展会显示在原来的计划旁。',
                    )}
                  </p>
                  <button className="button light" onClick={openSettings}>
                    <Settings2 size={16} /> {tr('选择资料范围')}
                  </button>
                </>
              )}
            </div>
          </article>
        ) : (
          <article
            ref={detailPane}
            tabIndex={desktop ? 0 : undefined}
            className="echo-detail"
            aria-label={tr('每日回响详情')}
          >
            <header className="echo-detail-top">
              <button
                className="icon echo-back"
                aria-label={tr('返回回响列表')}
                onClick={() => navigate('')}
              >
                <ChevronLeft size={21} />
              </button>
              <span className="echo-toolbar-label" title={error || actionError} aria-live="polite">
                {error ||
                  actionError ||
                  jobStatus?.label ||
                  (loading && date ? tr('正在读取…') : tr('每日回响'))}
              </span>
              <CopyTextButton
                text={echoMarkdown(day)}
                iconOnly
                label={tr('复制回响 Markdown')}
                iconSize={18}
                className="echo-report-copy"
                disabled={!day?.body}
              />
            </header>
            <div className="echo-hero">
              <div className="echo-collection-date">
                <span>
                  {dateLabel(current, true)} {tr('· 收录日')}
                </span>
              </div>
              <h2>
                {day && ['invalidated', 'revoked'].includes(day.state)
                  ? tr('资料已变更，等待重新整理')
                  : echoHeadline(day?.body?.headline || day?.headline)}
              </h2>
              {shortOverview && <p>{shortOverview}</p>}
              {(error || actionError) && (
                <div className="echo-read-status" role="alert">
                  <span title={error || actionError}>{error || actionError}</span>
                  <button className="text-button" onClick={refresh}>
                    {tr('重试读取')}
                  </button>
                </div>
              )}
            </div>
            {day && (
              <EchoFollowUps
                key={model.owner + ':' + day.id}
                events={day.follow_ups || []}
                dayId={day.id}
                navigate={navigate}
                setReference={setFollowReference}
                adjust={setTrackingEvent}
              />
            )}
            {day?.has_update && day?.body && (
              <div className="echo-update-notice">
                <span>{tr('资料或版本有补充。当前保留可读内容，整理后再核对更新。')}</span>
                {installation.echo && (
                  <button
                    className="text-button"
                    disabled={pending || running}
                    onClick={() => void generate()}
                  >
                    {tr('补充更新')}
                    <ChevronRight size={14} />
                  </button>
                )}
              </div>
            )}
            {day?.body ? (
              <div ref={bodyRef} className="echo-body">
                {groups.map((group) => (
                  <section className={'echo-section echo-' + group.kind} key={group.kind}>
                    <div className="echo-section-title">
                      <span className="echo-section-icon">
                        {group.kind === 'progress' ? (
                          <Check size={16} />
                        ) : group.kind === 'follow_up' ? (
                          <Clock size={16} />
                        ) : group.kind === 'suggestion' ? (
                          <Sparkles size={16} />
                        ) : (
                          <FileText size={16} />
                        )}
                      </span>
                      <h3>{group.title}</h3>
                      <small>{group.caption}</small>
                    </div>
                    {group.items.map((item) => (
                      <article
                        className={
                          'echo-item ' +
                          (group.kind === 'follow_up'
                            ? 'echo-follow-card'
                            : group.kind === 'suggestion'
                              ? 'echo-suggestion-card'
                              : 'echo-fact')
                        }
                        key={item.item_id}
                      >
                        {group.kind === 'suggestion' && (
                          <small className="echo-suggestion-note">
                            {tr('来自纳入资料的可选建议')}
                          </small>
                        )}
                        <h4>
                          {item.ignored ? tr('已忽略此项') : item.corrected_value || item.text}
                        </h4>
                        {item.subject && (
                          <p className="echo-item-context">
                            {item.subject.label}
                            {item.subject.identity_basis === 'unconfirmed'
                              ? tr(' · 身份未确认为账号本人')
                              : ''}
                          </p>
                        )}
                        <footer className="echo-item-actions">
                          <div>
                            {item.evidence_refs?.map((ref, index) => (
                              <button
                                className="echo-source-chip"
                                key={ref}
                                onClick={() => setReference(ref)}
                              >
                                <FileText size={13} />
                                {tr('来源 {0}', index + 1)}
                              </button>
                            ))}
                          </div>
                          <button className="echo-quiet" onClick={() => setFeedback(item)}>
                            {item.ignored
                              ? tr('撤销忽略')
                              : group.kind === 'suggestion'
                                ? tr('调整建议')
                                : group.kind === 'follow_up'
                                  ? tr('纠正 / 忽略')
                                  : item.corrected
                                    ? tr('已纠正 · 再修改')
                                    : tr('内容有误')}
                          </button>
                        </footer>
                      </article>
                    ))}
                  </section>
                ))}
              </div>
            ) : (
              <div className="echo-state-panel" role="status">
                <Sprout size={38} />
                <h3>{stateHeading(day)}</h3>
                <p>{stateDescription(day)}</p>
                {installation.echo &&
                  day &&
                  ['failed', 'invalidated', 'revoked'].includes(day.state) && (
                    <button
                      className="button"
                      disabled={pending || running}
                      onClick={() => void generate()}
                    >
                      {day.state === 'failed' ? tr('重试整理') : tr('重新整理此日')}
                    </button>
                  )}
                {!installation.echo && (
                  <p>
                    {installation.echo_paused
                      ? tr('服务器已暂停生成，仍可查看已有回响。')
                      : tr('生成新回响需要文本模型。已有回响不受影响。')}
                  </p>
                )}
                {installation.echo && !settings?.enabled && (
                  <button className="text-button" onClick={openSettings}>
                    {tr('设置自动整理')}
                  </button>
                )}
              </div>
            )}
            {day && (
              <button className="echo-coverage" onClick={() => setDialog('coverage')}>
                <span>
                  <strong>{coverageText(day.coverage)}</strong>
                  <span>
                    {tr('查看范围')}
                    <ArrowUpRight size={14} />
                  </span>
                </span>
                <span className="echo-coverage-track" aria-hidden="true">
                  <span style={{ width: ratio === null ? '0%' : ratio + '%' }} />
                </span>
                <small>
                  {day.coverage?.enumeration_complete === false
                    ? tr('正在统计，尚不能确认覆盖总数')
                    : day.coverage?.complete
                      ? tr('本次可用资料已纳入；点击查看逐份范围')
                      : tr('仅对实际纳入资料形成结论；等待或失败资料不计入已纳入')}
                </small>
              </button>
            )}
            {day?.body && (
              <div className="echo-detail-foot">
                <span
                  className="echo-report-meta"
                  role="status"
                  aria-live="polite"
                  title={jobStatus?.detail || updatedLabel(day)}
                >
                  {updatedLabel(day)}
                  {day?.current_revision && <> {tr('· 第 {0} 版', day.current_revision)}</>}
                </span>
                <div className="echo-detail-foot-actions">
                  <span>{tr('仅依据纳入资料 · 不代替原始记录')}</span>
                  {installation.echo ? (
                    <button
                      className="echo-quiet"
                      disabled={pending || running}
                      onClick={() => void generate()}
                    >
                      {pending
                        ? tr('正在提交')
                        : jobStatus?.busy
                          ? jobStatus.label
                          : tr('重新整理此日')}
                    </button>
                  ) : (
                    <span>
                      {installation.echo_paused ? tr('服务器已暂停') : tr('待配置文本模型')}
                    </span>
                  )}
                </div>
              </div>
            )}
          </article>
        )}
      </div>
    </>
  );
}
function EchoPill({ state }: { state: string }) {
  return <span className={'echo-pill echo-state-' + state}>{stateLabel(state)}</span>;
}
function updatedLabel(day: EchoDay | null) {
  if (!day?.updated_at) return tr('整理时间未提供');
  const time = new Date(
    typeof day.updated_at === 'number' ? day.updated_at * 1000 : day.updated_at,
  );
  if (!Number.isFinite(time.getTime())) return tr('整理时间未提供');
  return (
    new Intl.DateTimeFormat(uiLocale, {
      timeZone: libraryZone,
      year: 'numeric',
      month: 'numeric',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
    }).format(time) + (day.has_follow_up ? tr(' 更新') : tr(' 整理'))
  );
}

function stateHeading(day: EchoDay | null) {
  if (!day) return tr('每一份回顾，都有来处');
  return (
    {
      empty: tr('这一天没有可整理的资料'),
      no_material: tr('这一天没有可整理的资料'),
      not_generated: tr('这一天尚未生成回响'),
      failed: tr('这次整理没有完成'),
      waiting_sources: tr('资料还在准备中'),
      waiting: tr('资料还在准备中'),
      revoked: tr('来源已撤回'),
      invalidated: tr('资料已变化，等待重新核对'),
    }[day.state] || stateLabel(day.state)
  );
}
function stateDescription(day: EchoDay | null) {
  if (!day) return tr('从录音与文稿中回看有依据的记录，不把计划当作完成。');
  if (['revoked', 'invalidated'].includes(day.state))
    return tr('受影响的正文已隐藏，重新核对后才会发布。');
  if (day.state === 'failed')
    return (
      day.job?.error?.message ||
      (day.job?.state === 'retry_wait'
        ? tr('资料保留，服务器将按退避计划重试。')
        : tr('资料保留，可根据错误提示显式重试。'))
    );
  if (['empty', 'no_material'].includes(day.state))
    return tr('没有有效资料或资料均已排除，不生成空泛评价。');
  if (['waiting', 'waiting_sources'].includes(day.state))
    return tr('来源处理完成后再形成结论，可查看覆盖范围。');
  return tr('离开此页不会中断服务器任务。刷新只读取最新状态；生成与补充可能产生模型用量。');
}

function followUpTime(day: EchoDay) {
  const raw = day.updated_at;
  if (!raw) return tr('有后续更新');
  const time = new Date(typeof raw === 'number' ? raw * 1000 : raw);
  return Number.isFinite(time.getTime())
    ? new Intl.DateTimeFormat(uiLocale, {
        timeZone: libraryZone,
        month: 'numeric',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
        hourCycle: 'h23',
      }).format(time) + tr(' 更新')
    : tr('有后续更新');
}
