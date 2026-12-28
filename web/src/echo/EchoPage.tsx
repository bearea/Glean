import { t as tr } from '../i18n';
import { installation, loadInstallation } from '../installation';
import { useEffect, useRef, useState } from 'react';
import StableSlot from '../StableSlot';
import { ApiError } from '../api';
import EchoDialog from './EchoDialog';
import EchoTrackingDialog from './EchoTrackingDialog';
import EchoContent from './EchoContent';
import type { EchoPanel } from './EchoContent';
import EchoEvidence from './EchoEvidence';
import DocumentImport from './DocumentImport';
import Documents from './Documents';
import { echoApi, acknowledgeDay } from './echoApi';
import { useEcho } from './useEcho';
import type { EchoDay, EchoItem, EchoFollowUp } from './echoTypes';
import './echo.css';
type Model = ReturnType<typeof useEcho>;
export default function EchoPage({
  model,
  date,
  navigate,
  openSettings,
  setupText,
  onRecording,
  onError,
  visible,
}: {
  model: Model;
  date: string;
  navigate: (date: string) => void;
  openSettings: () => void;
  setupText: () => void;
  onRecording: (id: string, version?: number) => void | Promise<void>;
  onError: (e: unknown) => void;
  visible: boolean;
}) {
  const { day, refresh } = model;
  const [trackingEvent, setTrackingEvent] = useState<EchoFollowUp | null>(null);
  const [referenceDay, setReferenceDay] = useState<EchoDay | null>(null);
  const [dialog, setDialog] = useState<EchoPanel>(null),
    [reference, setReference] = useState<string | null>(null),
    [feedback, setFeedback] = useState<EchoItem | null>(null),
    [pending, setPending] = useState(false),
    [actionError, setActionError] = useState('');
  const readSent = useRef(new Set<string>()),
    actionId = useRef<{ key: string; id: string } | null>(null),
    actionAbort = useRef(new AbortController()),
    body = useRef<HTMLDivElement>(null);
  useEffect(() => {
    actionAbort.current.abort();
    actionAbort.current = new AbortController();
    setPending(false);
    setActionError('');
    return () => actionAbort.current.abort();
  }, [visible, date]);
  useEffect(() => {
    setDialog(null);
    setReference(null);
    setReferenceDay(null);
    setFeedback(null);
    setTrackingEvent(null);
  }, [visible, date]);
  useEffect(() => {
    if (!visible || !day?.body || !day.current_revision || document.visibilityState !== 'visible')
      return;
    let alive = true;
    const key = day.id + ':' + day.current_revision + ':' + day.change_seq;
    const mark = () => {
      if (
        !alive ||
        document.visibilityState !== 'visible' ||
        readSent.current.has(key) ||
        !body.current
      )
        return;
      readSent.current.add(key);
      echoApi
        .read(day, actionAbort.current.signal)
        .then((result) => {
          if (alive) {
            model.setDay((previous) =>
              previous?.id === day.id && previous.current_revision === day.current_revision
                ? acknowledgeDay(previous, result.read_revision, result.read_change_seq)
                : previous,
            );
            model.setItems((previous) =>
              previous.map((item) =>
                item.id === day.id && item.current_revision === day.current_revision
                  ? acknowledgeDay(item, result.read_revision, result.read_change_seq)
                  : item,
              ),
            );
            void echoApi.unread(actionAbort.current.signal).then((result) => {
              if (alive) model.setUnread(result.count);
            });
          }
        })
        .catch((e) => {
          readSent.current.delete(key);
          if (alive && e instanceof ApiError && e.status === 401) onError(e);
        });
    };
    const frame = requestAnimationFrame(mark);
    document.addEventListener('visibilitychange', mark);
    return () => {
      alive = false;
      cancelAnimationFrame(frame);
      document.removeEventListener('visibilitychange', mark);
    };
  }, [visible, day?.id, day?.current_revision, day?.change_seq, !!day?.body]);
  async function generate(yesterday = false) {
    if (pending || !installation.echo) return;
    const signal = actionAbort.current.signal;
    const key = yesterday ? 'yesterday' : day?.id + ':' + day?.current_revision;
    if (!actionId.current || actionId.current.key !== key)
      actionId.current = { key, id: crypto.randomUUID() };
    setPending(true);
    setActionError('');
    try {
      if (yesterday) {
        const result = await echoApi.yesterday(actionId.current.id, signal);
        if (signal.aborted) return;
        navigate(result.id);
      } else if (day) {
        const result = await echoApi.refresh(day, actionId.current.id, signal);
        if (signal.aborted) return;
        if (
          result.job_id &&
          result.state &&
          ['queued', 'leased', 'running', 'retry_wait'].includes(result.state)
        ) {
          const job = { job_id: result.job_id, state: result.state, stage: 'enumerate' };
          model.setDay((previous) => (previous?.id === day.id ? { ...previous, job } : previous));
          model.setItems((previous) =>
            previous.map((item) => (item.id === day.id ? { ...item, job } : item)),
          );
        }
      }
      if (signal.aborted) return;
      refresh();
      actionId.current = null;
    } catch (e) {
      if (!signal.aborted) {
        if (e instanceof ApiError && e.code === 'echo_disabled') {
          await loadInstallation().catch(() => {});
          if (signal.aborted) return;
          window.dispatchEvent(new Event('glean:providers'));
          setActionError(tr('回响生成已暂停，请检查文本模型与服务器设置。'));
        } else setActionError(e instanceof Error ? e.message : tr('整理未提交'));
        onError(e);
        if (e instanceof ApiError && e.status === 409) {
          refresh();
          actionId.current = null;
        }
      }
    } finally {
      if (!signal.aborted) setPending(false);
    }
  }
  return (
    <section className={'echo-page' + (date ? ' echo-detail-open' : '')} hidden={!visible}>
      <EchoContent
        visible={visible}
        model={model}
        date={date}
        navigate={navigate}
        openSettings={openSettings}
        setupText={setupText}
        pending={pending}
        actionError={actionError}
        generate={generate}
        setDialog={setDialog}
        setReference={(ref) => {
          setReferenceDay(null);
          setReference(ref);
        }}
        setFollowReference={(event, ref) => {
          if (day) {
            setReferenceDay({
              ...day,
              id: event.new_day,
              local_date: event.new_day,
              current_revision: event.new_revision,
            });
            setReference(ref);
          }
        }}
        setTrackingEvent={setTrackingEvent}
        setFeedback={setFeedback}
        bodyRef={body}
      />
      {trackingEvent && (
        <EchoTrackingDialog
          key={trackingEvent.id}
          event={trackingEvent}
          close={() => setTrackingEvent(null)}
          saved={refresh}
          onError={onError}
        />
      )}{' '}
      {dialog === 'future' && (
        <EchoDialog title={tr('让后来，回应从前')} close={() => setDialog(null)}>
          <p className="echo-fine">{tr('自动跨日跟进')}</p>
          <h3>{tr('让后来的记录，为从前提供新线索')}</h3>
          <p>
            {tr(
              '在设置中主动开启后，整理昨日回响时会自动核对先前事项的新进展，不会仅凭计划、沉默或时间流逝判定完成。',
            )}
          </p>
          <p>{tr('旧回响保留原文；有证据的新进展会显示在“后来的消息”中，并再次提醒。')}</p>
        </EchoDialog>
      )}{' '}
      {dialog === 'documents' && (
        <Documents
          close={() => {
            setDialog(null);
            model.setDay(null);
            refresh();
          }}
          onError={onError}
        />
      )}{' '}
      {dialog === 'document' && <DocumentImport close={() => setDialog(null)} onError={onError} />}{' '}
      {day && (dialog === 'coverage' || reference) && (
        <EchoEvidence
          key={(referenceDay || day).id + ':' + (reference || 'coverage')}
          day={referenceDay || day}
          reference={reference}
          close={() => {
            setDialog(null);
            setReference(null);
            setReferenceDay(null);
          }}
          onError={onError}
          onRecording={onRecording}
        />
      )}{' '}
      {day && feedback && (
        <Feedback
          key={day.id + ':' + feedback.item_id}
          day={day}
          item={feedback}
          close={() => setFeedback(null)}
          saved={(value) => {
            model.setDay(value);
            refresh();
          }}
          onError={onError}
        />
      )}
    </section>
  );
}
function Feedback({
  day,
  item,
  close,
  saved,
  onError,
}: {
  day: EchoDay;
  item: EchoItem;
  close: () => void;
  saved: (value: EchoDay) => void;
  onError: (e: unknown) => void;
}) {
  const [reason, setReason] = useState('correct'),
    [text, setText] = useState(''),
    [pending, setPending] = useState(false),
    [error, setError] = useState('');
  const abort = useRef(new AbortController()),
    id = useRef(crypto.randomUUID());
  useEffect(() => {
    const controller = (abort.current = new AbortController());
    return () => controller.abort();
  }, []);
  async function submit(action = reason) {
    if (pending) return;
    const controller = abort.current;
    setPending(true);
    setError('');
    try {
      const value = await echoApi.feedback(
        day,
        item.item_id,
        action === 'ignore' || action === 'restore' ? action : 'correct',
        action === 'correct'
          ? text
          : action === 'ignore' || action === 'restore'
            ? text
            : (
                {
                  plan_not_completed: tr('计划未完成'),
                  wrong_identity: tr('身份归属'),
                  wrong_date: tr('事情日期'),
                  unsupported: tr('来源不支持'),
                } as Record<string, string>
              )[action] +
              '：' +
              text,
        id.current,
        controller.signal,
      );
      if (!controller.signal.aborted) {
        saved(value);
        close();
      }
    } catch (e) {
      if (!controller.signal.aborted) {
        setError(e instanceof Error ? e.message : tr('保存失败'));
        onError(e);
      }
    } finally {
      if (!controller.signal.aborted) setPending(false);
    }
  }
  return (
    <EchoDialog sheet title={tr('纠正这份回响')} close={close}>
      <p>{tr('默认仅影响当前回响，原文不会被改写。')}</p>
      <blockquote>{item.text}</blockquote>
      <label className="echo-field">
        {tr('调整类型')}
        <select
          value={reason}
          onChange={(e) => {
            setReason(e.target.value);
            id.current = crypto.randomUUID();
          }}
        >
          <option value="correct">{tr('内容更正')}</option>
          <option value="plan_not_completed">{tr('计划被写成已完成')}</option>
          <option value="wrong_identity">{tr('身份归属不对')}</option>
          <option value="wrong_date">{tr('事情日期不对')}</option>
          <option value="unsupported">{tr('来源不支持')}</option>
        </select>
      </label>
      <label className="echo-field">
        {tr('正确说法')}
        <textarea
          value={text}
          rows={4}
          onChange={(e) => {
            setText(e.target.value);
            id.current = crypto.randomUUID();
          }}
        />
      </label>
      <StableSlot height={48} error={error} />
      <div className="echo-actions">
        <button className="button" disabled={pending || !text.trim()} onClick={() => void submit()}>
          {pending ? tr('正在保存') : tr('保存纠正')}
        </button>
        <button
          className="text-button"
          disabled={pending}
          onClick={() => void submit(item.ignored ? 'restore' : 'ignore')}
        >
          {item.ignored ? tr('撤销忽略') : tr('忽略此项')}
        </button>
      </div>
    </EchoDialog>
  );
}
