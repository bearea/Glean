import { libraryZone } from '../libraryTime';
import { installation } from '../installation';
import { t as tr } from '../i18n';
import { Check, ChevronRight } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import EchoDialog from './EchoDialog';
import StableSlot from '../StableSlot';
import { request, ApiError } from '../api';
import { echoApi } from './echoApi';
import type { EchoSettings as Settings, EchoSource } from './echoTypes';
export default function EchoSettings({
  value,
  saved,
  scopeChanged,
  close,
  onError,
}: {
  value: Settings | null;
  saved: (s: Settings) => void;
  scopeChanged: () => void;
  close: () => void;
  onError: (e: unknown) => void;
}) {
  const [draft, setDraft] = useState(value),
    [error, setError] = useState(''),
    [pending, setPending] = useState(false),
    [scope, setScope] = useState<EchoSource[]>([]),
    [cursor, setCursor] = useState<string | null>(null),
    [scopeOpen, setScopeOpen] = useState(false),
    [scopeLoading, setScopeLoading] = useState(false);
  const [folders, setFolders] = useState<{ id: string; name: string }[]>([]),
    [folderMode, setFolderMode] = useState(value?.scope.folder_ids.length ? 'selected' : 'all'),
    [folderLoading, setFolderLoading] = useState(true);
  const abort = useRef(new AbortController()),
    requestId = useRef(crypto.randomUUID());
  useEffect(() => {
    const controller = (abort.current = new AbortController());
    request<{ items: { id: string; name: string }[] }>('/api/folders', {
      signal: controller.signal,
    })
      .then((value) => {
        if (!controller.signal.aborted) setFolders(value.items);
      })
      .catch(fail)
      .finally(() => {
        if (!controller.signal.aborted) setFolderLoading(false);
      });
    if (!value)
      echoApi
        .settings(controller.signal)
        .then((settings) => {
          if (controller.signal.aborted) return;
          setDraft(settings);
          setFolderMode(settings.scope.folder_ids.length ? 'selected' : 'all');
        })
        .catch(fail);
    return () => controller.abort();
  }, []);
  function fail(e: unknown) {
    if (e instanceof DOMException && e.name === 'AbortError') return;
    if (!abort.current.signal.aborted) {
      setError(e instanceof Error ? e.message : tr('读取未完成'));
      onError(e);
    }
  }
  function edit(change: Partial<Settings>) {
    setDraft((previous) => (previous ? { ...previous, ...change } : previous));
    requestId.current = crypto.randomUUID();
  }
  async function save() {
    if (!draft || pending) return;
    const controller = abort.current;
    setPending(true);
    setError('');
    try {
      const result = await echoApi.saveSettings(draft, requestId.current, controller.signal);
      if (!controller.signal.aborted) {
        saved(result);
        close();
      }
    } catch (e) {
      if (e instanceof ApiError && e.code === 'echo_disabled')
        setError(tr('回响生成已暂停，请检查文本模型与服务器设置。'));
      else fail(e);
      if (e instanceof ApiError && e.status === 409) {
        try {
          const latest = await echoApi.settings(controller.signal);
          if (!controller.signal.aborted) {
            setDraft(latest);
            setFolderMode(latest.scope.folder_ids.length ? 'selected' : 'all');
            setError(tr('设置已发生变化，请核对最新内容后重新保存'));
            requestId.current = crypto.randomUUID();
          }
        } catch (error) {
          fail(error);
        }
      }
    } finally {
      if (!controller.signal.aborted) setPending(false);
    }
  }
  async function loadScope(more = false) {
    const controller = abort.current;
    setScopeOpen(true);
    setScopeLoading(true);
    try {
      const result = await echoApi.scope(more ? cursor || undefined : undefined, controller.signal);
      if (!controller.signal.aborted) {
        setScope((previous) => (more ? [...previous, ...result.items] : result.items));
        setCursor(result.next_cursor);
      }
    } catch (e) {
      fail(e);
    } finally {
      if (!controller.signal.aborted) setScopeLoading(false);
    }
  }
  const form: Pick<
      Settings,
      | 'tracking_enabled'
      | 'enabled'
      | 'generate_time'
      | 'include_suggestions'
      | 'auto_late_days'
      | 'scope'
    > = draft || {
      enabled: false,
      generate_time: '',
      include_suggestions: false,
      auto_late_days: 7,
      scope: { source_kinds: [], folder_ids: [], excluded_source_ids: [] },
    },
    disabled = !draft || pending;
  const toggle = (
    label: string,
    checked: boolean,
    change: (checked: boolean) => void,
    needsModel = false,
  ) => (
    <button
      className="echo-ios-switch"
      type="button"
      role="switch"
      aria-label={label}
      aria-checked={checked}
      disabled={disabled || (needsModel && !installation.echo && !checked)}
      onClick={() => change(!checked)}
    >
      <span />
    </button>
  );
  return (
    <EchoDialog sheet back className="echo-settings-panel" title={tr('回响设置')} close={close}>
      <div className="echo-ios-settings" aria-busy={!draft || undefined}>
        {!installation.echo && (
          <p className="echo-settings-note echo-requirement">
            {installation.echo_paused
              ? tr('服务器已暂停生成，仍可查看已有回响。')
              : tr('请先在「模型与服务」中配置文本生成。可以先选择资料范围，已有回响仍可查看。')}
            {(form.enabled || form.tracking_enabled) && (
              <> {tr('恢复服务后将沿用已保存的开关。')}</>
            )}
          </p>
        )}
        <h3>{tr('自动整理')}</h3>
        <div className="echo-settings-group">
          <div className="echo-settings-row">
            <span>{tr('自动整理回响')}</span>
            {toggle(tr('自动整理回响'), form.enabled, (enabled) => edit({ enabled }), true)}
          </div>
          <label className="echo-settings-row">
            <span>{tr('每天开始时间')}</span>
            <input
              aria-label={tr('每天开始时间')}
              type="time"
              disabled={disabled}
              value={form.generate_time}
              onChange={(e) => edit({ generate_time: e.target.value })}
            />
          </label>
        </div>
        <p className="echo-settings-note">
          {tr(
            '默认关闭。保存并启用后，每天按 {0} 时区整理前一天的资料，从启用当天开始。',
            libraryZone,
          )}
        </p>
        <h3>{tr('跨日跟进')}</h3>
        <div className="echo-settings-group">
          <div className="echo-settings-row">
            <span>
              {tr('自动发现后续进展')}
              <small>{tr('将新资料与先前未完成的事项一同分析')}</small>
            </span>
            {toggle(
              tr('自动跨日跟进'),
              !!form.tracking_enabled,
              (tracking_enabled) => edit({ tracking_enabled }),
              true,
            )}
          </div>
        </div>
        <p className="echo-settings-note">
          {tr(
            '默认关闭。开启后，每次生成回响会核对前 7 天的未完成事项，前 8 至 14 天的事项最多每周核对一次。有新证据才会更新进展。',
          )}
        </p>
        <h3>{tr('回响内容')}</h3>
        <div className="echo-settings-group">
          <div className="echo-settings-row">
            <span>
              {tr('可以试试')}
              <small>{tr('在有依据的进展与跟进之外，提供一点建议')}</small>
            </span>
            {toggle(tr('可以试试'), form.include_suggestions, (include_suggestions) =>
              edit({ include_suggestions }),
            )}
          </div>
        </div>
        <h3>{tr('纳入资料')}</h3>
        <div className="echo-settings-group" role="group" aria-label={tr('纳入资料类型')}>
          {[
            ['recording', tr('录音、文本稿及对应纪要')],
            ['document', tr('独立文稿')],
          ].map(([kind, label]) => (
            <button
              type="button"
              className="echo-settings-row echo-choice-row"
              role="checkbox"
              key={kind}
              aria-checked={form.scope.source_kinds.includes(kind)}
              disabled={disabled}
              onClick={() =>
                edit({
                  scope: {
                    ...form.scope,
                    source_kinds: form.scope.source_kinds.includes(kind)
                      ? form.scope.source_kinds.filter((value) => value !== kind)
                      : [...form.scope.source_kinds, kind],
                  },
                })
              }
            >
              <span>{label}</span>
              <Check
                size={19}
                aria-hidden="true"
                style={{
                  visibility: form.scope.source_kinds.includes(kind) ? 'visible' : 'hidden',
                }}
              />
            </button>
          ))}
        </div>
        <h3>{tr('文件夹范围')}</h3>
        <div className="echo-settings-group" role="radiogroup" aria-label={tr('录音文件夹范围')}>
          {[
            ['all', tr('所有文件夹')],
            ['selected', tr('仅选择的文件夹')],
          ].map(([mode, label]) => (
            <button
              className="echo-settings-row echo-choice-row"
              type="button"
              role="radio"
              aria-checked={folderMode === mode}
              disabled={disabled}
              key={mode}
              onClick={() => {
                setFolderMode(mode);
                if (mode === 'all') edit({ scope: { ...form.scope, folder_ids: [] } });
              }}
            >
              <span>{label}</span>
              <Check
                size={19}
                aria-hidden="true"
                style={{ visibility: folderMode === mode ? 'visible' : 'hidden' }}
              />
            </button>
          ))}
        </div>
        {folderMode === 'selected' && (
          <div className="echo-settings-folder-options">
            <StableSlot height={48} loading={folderLoading} />
            <div className="echo-settings-group" role="group" aria-label={tr('选择文件夹')}>
              {[{ id: 'unfiled', name: tr('未分类') }, ...folders].map((folder) => (
                <button
                  type="button"
                  role="checkbox"
                  className="echo-settings-row echo-choice-row"
                  key={folder.id}
                  title={folder.name}
                  aria-checked={form.scope.folder_ids.includes(folder.id)}
                  disabled={disabled || folderLoading}
                  onClick={() =>
                    edit({
                      scope: {
                        ...form.scope,
                        folder_ids: form.scope.folder_ids.includes(folder.id)
                          ? form.scope.folder_ids.filter((id) => id !== folder.id)
                          : [...form.scope.folder_ids, folder.id],
                      },
                    })
                  }
                >
                  <span className="echo-folder-name">{folder.name}</span>
                  <Check
                    size={19}
                    style={{
                      visibility: form.scope.folder_ids.includes(folder.id) ? 'visible' : 'hidden',
                    }}
                    aria-hidden="true"
                  />
                </button>
              ))}
            </div>
            {!form.scope.folder_ids.length && (
              <p className="echo-settings-note">{tr('请选择至少一个文件夹，或选择所有文件夹。')}</p>
            )}
          </div>
        )}
        <div className="echo-settings-group echo-scope-entry">
          <button
            className="echo-settings-row"
            type="button"
            disabled={disabled}
            onClick={() => void loadScope()}
          >
            <span>{tr('查看与调整资料范围')}</span>
            <ChevronRight size={17} />
          </button>
        </div>
        <p className="echo-settings-note">
          {tr(
            '调整范围会撤回受影响的旧内容，之后可手动重新整理。关闭自动整理后，仍可单次生成回响。',
          )}
        </p>
        {scopeOpen && (
          <>
            <h3>{tr('逐份资料')}</h3>
            <StableSlot height={48} loading={scopeLoading} />
            <div className="echo-settings-group">
              {scope.map((source) => (
                <div className="echo-settings-row" key={source.source_kind + source.source_id}>
                  <span>
                    {source.title || tr('未命名资料')}
                    <small>
                      {source.source_kind === 'document' ? tr('文稿') : tr('录音或文本稿')} ·{' '}
                      {source.ingestion_day}
                    </small>
                  </span>
                  {toggle(
                    tr('纳入') + (source.title || tr('资料')),
                    !source.excluded,
                    async (checked) => {
                      setPending(true);
                      try {
                        await echoApi.exclude(source, !checked, abort.current.signal);
                        scopeChanged();
                        await loadScope();
                      } catch (err) {
                        fail(err);
                      } finally {
                        if (!abort.current.signal.aborted) setPending(false);
                      }
                    },
                  )}
                </div>
              ))}
            </div>
            {cursor && (
              <button
                className="text-button"
                disabled={scopeLoading}
                onClick={() => void loadScope(true)}
              >
                {tr('更多资料')}
              </button>
            )}
          </>
        )}
        <p className="echo-settings-note">
          {tr('近')} {form.auto_late_days} {tr('天迟到资料就绪后可自动补充。生成会在服务器继续。')}
        </p>
        <StableSlot
          height={48}
          loading={!draft && !error}
          error={error}
          retry={() => {
            setError('');
            void echoApi
              .settings(abort.current.signal)
              .then((value) => {
                if (!abort.current.signal.aborted) {
                  setDraft(value);
                  setFolderMode(value.scope.folder_ids.length ? 'selected' : 'all');
                }
              })
              .catch(fail);
          }}
        />
        <button
          className="button echo-settings-save"
          disabled={
            disabled ||
            !form.generate_time ||
            !form.scope.source_kinds.length ||
            (folderMode === 'selected' && !form.scope.folder_ids.length)
          }
          onClick={() => void save()}
        >
          {pending ? tr('正在保存') : tr('保存设置')}
        </button>
      </div>
    </EchoDialog>
  );
}
