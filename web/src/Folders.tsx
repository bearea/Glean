import { t as tr } from './i18n';
import MobileSheet from './MobileSheet';
import { organizationFeedback } from './folderOrganizationFeedback';
import { organizationActive } from './useFolderOrganization';
import type { FolderRun } from './useFolderOrganization';
import FolderOrganizationDetails from './FolderOrganizationDetails';
import { useOutsideDismiss } from './useOutsideDismiss';
import { useEffect, useState, useRef } from 'react';
import {
  Folder,
  FolderPlus,
  Files,
  Inbox,
  Pencil,
  Trash2,
  X,
  Sparkles,
  LoaderCircle,
  ChevronRight,
} from 'lucide-react';
import { useNativeDialog } from './NativeDialog';
import { request, countLabel } from './api';
import { errorMessage } from './session';
import type { Recording } from './api';
export type FolderItem = {
  id: string;
  name: string;
  kind: 'manual' | 'ai';
  count: number;
  created_at: number;
};
export type FolderData = {
  items: FolderItem[];
  system: { all_count: number; unfiled_count: number };
  auto_enabled: boolean;
  folder_limit?: number;
  remaining?: number;
};

export function FolderSheet({
  data,
  current,
  choose,
  close,
  refresh,
  onError,
  run,
  checking,
  refreshOrganization,
  onRun,
}: {
  run: FolderRun | null;
  checking: boolean;
  refreshOrganization: () => void;
  onRun: (run: FolderRun) => void;
  data: FolderData | null;
  current: string;
  choose: (id: string) => void;
  close: () => void;
  refresh: () => void;
  onError: (e: unknown) => void;
}) {
  const dialogs = useNativeDialog();
  const listRef = useRef<HTMLDivElement>(null),
    [edges, setEdges] = useState({ top: false, bottom: false });
  const measureEdges = () => {
    const el = listRef.current;
    if (el)
      setEdges({
        top: el.scrollTop > 1,
        bottom: el.scrollHeight - el.scrollTop - el.clientHeight > 1,
      });
  };
  useEffect(() => {
    const el = listRef.current;
    if (!el) return;
    const observer = new ResizeObserver(measureEdges);
    observer.observe(el);
    measureEdges();
    return () => observer.disconnect();
  }, [data?.items.length]);
  const [name, setName] = useState(''),
    [busy, setBusy] = useState(false),
    [error, setError] = useState('');
  useEffect(() => refreshOrganization(), [refreshOrganization]);
  const organizing = organizationActive(run);
  const [notice, setNotice] = useState<string | null>(null),
    [starting, setStarting] = useState(false);
  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(null), 4500);
    return () => clearTimeout(timer);
  }, [notice]);
  async function action(task: () => Promise<unknown>) {
    setBusy(true);
    setError('');
    try {
      await task();
      refresh();
    } catch (e) {
      setNotice(null);
      setError(errorMessage(e));
      onError(e);
    } finally {
      setBusy(false);
    }
  }
  const select = (id: string) => {
    choose(id);
    close();
  };
  const [aiDetails, setAiDetails] = useState(false);
  const aiPane = useRef<HTMLDivElement>(null);
  useOutsideDismiss(
    aiDetails,
    aiPane,
    () => setAiDetails(false),
    () =>
      aiPane.current
        ?.querySelector<HTMLButtonElement>('.folder-ai-detail-button')
        ?.focus({ preventScroll: true }),
  );
  const atLimit = (data?.items.length || 0) >= (data?.folder_limit || 20);
  return (
    <div className="sheet-backdrop">
      <MobileSheet dismiss={close} blocked={busy || starting} dirty={!!name.trim()}>
        <section
          className="native-sheet folders-sheet"
          role="dialog"
          aria-modal="true"
          aria-label={tr('录音文件夹')}
        >
          <header>
            <button className="text-button" onClick={close}>
              {tr('关闭')}
            </button>
            <h2>{tr('录音文件夹')}</h2>
            <span className="sheet-header-space" />
          </header>
          <div className="sheet-content">
            {notice && (
              <div className="organization-notice" role="status">
                {notice}
              </div>
            )}
            <div
              className="folder-items ios-scroll"
              ref={listRef}
              tabIndex={0}
              aria-label={tr('文件夹列表')}
              onScroll={measureEdges}
              style={{
                maskImage: `linear-gradient(to bottom, ${edges.top ? 'transparent' : 'black'} 0, black 8px, black calc(100% - 8px), ${edges.bottom ? 'transparent' : 'black'} 100%)`,
              }}
            >
              {[
                { id: 'all', name: tr('全部'), count: data?.system.all_count || 0, Icon: Files },
                {
                  id: 'unfiled',
                  name: tr('未分类'),
                  count: data?.system.unfiled_count || 0,
                  Icon: Inbox,
                },
              ].map(({ id, name, count, Icon }) => (
                <div
                  key={id}
                  className={'folder-fixed-row ' + (id === 'unfiled' ? 'folder-fixed-last' : '')}
                  data-selected={current === id}
                >
                  <button
                    aria-current={current === id ? 'true' : undefined}
                    onClick={() => select(id)}
                  >
                    <Icon size={21} />
                    <span>{name}</span>
                    <small>{countLabel(count)}</small>
                  </button>
                  <button
                    className="folder-fixed-actions"
                    aria-label={tr('选择') + name}
                    onClick={() => select(id)}
                  >
                    <ChevronRight size={16} />
                  </button>
                </div>
              ))}
              {data?.items.map((folder) => (
                <div key={folder.id} data-selected={current === folder.id}>
                  <button
                    aria-current={current === folder.id ? 'true' : undefined}
                    onClick={() => select(folder.id)}
                  >
                    <Folder size={21} />
                    <span>{folder.name}</span>
                    <small>{countLabel(folder.count)}</small>
                  </button>
                  <button
                    className="icon"
                    aria-label={tr('重命名文件夹 {0}', folder.name)}
                    disabled={busy}
                    onClick={async () => {
                      const value = await dialogs.prompt({
                        title: tr('文件夹名称'),
                        value: folder.name,
                        maxLength: 60,
                        confirmText: tr('保存'),
                      });
                      if (value?.trim())
                        void action(() =>
                          request(`/api/folders/${encodeURIComponent(folder.id)}`, {
                            method: 'PATCH',
                            body: JSON.stringify({ name: value.trim() }),
                          }),
                        );
                    }}
                  >
                    <Pencil size={15} />
                  </button>
                  <button
                    className="icon"
                    aria-label={tr('删除文件夹 {0}', folder.name)}
                    disabled={busy}
                    onClick={async () => {
                      if (
                        await dialogs.confirm({
                          title: tr('删除文件夹？'),
                          body: tr('“{0}”中的录音和原音会保留，并移到未分类。', folder.name),
                          confirmText: tr('删除'),
                          danger: true,
                        })
                      )
                        void action(async () => {
                          await request(`/api/folders/${encodeURIComponent(folder.id)}`, {
                            method: 'DELETE',
                          });
                          if (current === folder.id) choose('unfiled');
                        });
                    }}
                  >
                    <Trash2 size={15} />
                  </button>
                </div>
              ))}
            </div>
            <form
              className="folder-create"
              onSubmit={(event) => {
                event.preventDefault();
                if (name.trim() && !atLimit)
                  void action(async () => {
                    await request('/api/folders', {
                      method: 'POST',
                      body: JSON.stringify({ name: name.trim() }),
                    });
                    setName('');
                  });
              }}
            >
              <FolderPlus size={19} />
              <input
                aria-label={tr('新文件夹名称')}
                placeholder={atLimit ? tr('文件夹已达20个上限') : tr('新建文件夹')}
                disabled={atLimit}
                value={name}
                onChange={(event) => setName(event.target.value)}
                maxLength={60}
              />
              <button className="text-button" disabled={busy || !name.trim() || atLimit}>
                {tr('创建')}
              </button>
            </form>
            <div className="folder-ai compact-folder-ai" ref={aiPane}>
              <div className="folder-ai-row">
                <label>
                  <input
                    type="checkbox"
                    aria-label={tr('自动整理新录音')}
                    checked={data?.auto_enabled || false}
                    disabled={busy}
                    onChange={(event) => {
                      const enabled = event.target.checked;
                      void action(async () => {
                        await request('/api/folders/settings', {
                          method: 'PATCH',
                          body: JSON.stringify({ auto_enabled: enabled }),
                        });
                        refreshOrganization();
                      });
                    }}
                  />
                  <span>{tr('AI自动整理')}</span>
                </label>
                <button
                  className="text-button folder-ai-detail-button"
                  aria-label={tr('查看AI整理详情')}
                  aria-expanded={aiDetails}
                  onClick={() => setAiDetails(!aiDetails)}
                >
                  {organizing ? `${run?.completed || 0}/${run?.total || 0}` : tr('详情')}
                </button>
                <button
                  className="button light"
                  aria-label={tr('整理现有录音')}
                  aria-busy={busy || checking || organizing}
                  disabled={busy || checking || organizing}
                  onClick={() => {
                    setStarting(true);
                    setNotice(tr('正在提交整理任务…'));
                    void action(async () => {
                      const value = await request<FolderRun>('/api/folders/organize', {
                        method: 'POST',
                        body: JSON.stringify({ auto_enabled: data?.auto_enabled || false }),
                      });
                      onRun(value);
                      setNotice(organizationFeedback(value));
                      setAiDetails(true);
                    }).finally(() => setStarting(false));
                  }}
                >
                  {busy || checking || organizing ? (
                    <LoaderCircle size={14} className="spin" />
                  ) : (
                    <Sparkles size={14} />
                  )}
                  <span>
                    {organizing
                      ? tr('整理中')
                      : checking
                        ? tr('读取中')
                        : starting
                          ? tr('提交中')
                          : tr('立即整理')}
                  </span>
                </button>
              </div>
              {aiDetails && (
                <FolderOrganizationDetails
                  run={run}
                  checking={checking}
                  close={() => setAiDetails(false)}
                />
              )}
            </div>
            {error && (
              <div className="alert" role="alert">
                {error}
                <button className="icon" aria-label={tr('关闭提示')} onClick={() => setError('')}>
                  <X size={15} />
                </button>
              </div>
            )}
          </div>
          {dialogs.dialog}
        </section>
      </MobileSheet>
    </div>
  );
}
export function MoveSheet({
  recordingId,
  currentFolder,
  data,
  close,
  saved,
}: {
  recordingId: string;
  currentFolder?: string | null;
  data: FolderData | null;
  close: () => void;
  saved: (record: Recording) => void;
}) {
  const [busy, setBusy] = useState(false),
    [error, setError] = useState('');
  const mounted = useRef(true),
    controller = useRef<AbortController | null>(null);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      controller.current?.abort();
    };
  }, []);
  async function move(id: string | null) {
    if (currentFolder !== undefined && id === currentFolder) {
      close();
      return;
    }
    setBusy(true);
    setError('');
    const abort = (controller.current = new AbortController());
    try {
      const record = await request<Recording>(
        `/api/asr/recordings/${encodeURIComponent(recordingId)}/folder`,
        { method: 'PATCH', body: JSON.stringify({ folder_id: id }), signal: abort.signal },
      );
      if (mounted.current && !abort.signal.aborted) saved(record);
    } catch (e) {
      if (mounted.current && !abort.signal.aborted) setError(errorMessage(e));
    } finally {
      if (mounted.current && !abort.signal.aborted) setBusy(false);
    }
  }
  return (
    <div className="sheet-backdrop">
      <MobileSheet dismiss={close} blocked={busy}>
        <section
          className="native-sheet folders-sheet move-folders-sheet"
          role="dialog"
          aria-modal="true"
          aria-label={tr('移动录音')}
        >
          <header>
            <button className="text-button" onClick={close}>
              {tr('取消')}
            </button>
            <h2>{tr('移动到')}</h2>
            <span className="sheet-header-space" />
          </header>
          <div className="sheet-content">
            <p className="hotword-description">
              {tr('手动移入自定义文件夹后，AI不会自动更改；未分类仍可参与自动整理。')}
            </p>
            <div className="folder-system">
              <button
                aria-current={currentFolder === null ? 'true' : undefined}
                disabled={busy}
                onClick={() => void move(null)}
              >
                <Inbox size={20} />
                <span>{tr('未分类')}</span>
                <small>{countLabel(data?.system.unfiled_count || 0)}</small>
                <ChevronRight size={16} />
              </button>
              {data?.items.map((folder) => (
                <button
                  key={folder.id}
                  aria-current={currentFolder === folder.id ? 'true' : undefined}
                  disabled={busy}
                  onClick={() => void move(folder.id)}
                >
                  <Folder size={20} />
                  <span>{folder.name}</span>
                  <small>{countLabel(folder.count)}</small>
                  <ChevronRight size={16} />
                </button>
              ))}
            </div>
            {error && (
              <div className="alert" role="alert">
                {error}
              </div>
            )}
          </div>
        </section>
      </MobileSheet>
    </div>
  );
}
