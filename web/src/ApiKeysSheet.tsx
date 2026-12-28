import { libraryZone } from './libraryTime';
import { t as tr, locale as uiLocale } from './i18n';
import MobileSheet from './MobileSheet';
import { useEffect, useRef, useState } from 'react';
import { KeyRound, LoaderCircle, Plus, ShieldCheck, Trash2 } from 'lucide-react';
import { api, request, ApiError } from './api';
import { errorMessage } from './session';
import CopyTextButton from './CopyTextButton';
import { useNativeDialog } from './NativeDialog';
import './ApiKeysSheet.css';
type Key = {
  permissions?: string[];
  id: string;
  name: string;
  prefix: string;
  created_at: number;
  expires_at: number | null;
  last_used_at: number | null;
  revoked_at: number | null;
};
type Created = Key & { key: string };
const date = (n: number) =>
  new Date(n * 1000).toLocaleString(uiLocale, {
    timeZone: libraryZone,
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
export default function ApiKeysSheet({
  close,
  onError,
}: {
  close: () => void;
  onError: (error: unknown) => void;
}) {
  const [keys, setKeys] = useState<Key[]>([]),
    [loading, setLoading] = useState(true),
    [name, setName] = useState('Glean CLI'),
    [days, setDays] = useState(30),
    [importAllowed, setImportAllowed] = useState(false),
    [pending, setPending] = useState(false),
    [created, setCreated] = useState<Created | null>(null),
    [error, setError] = useState(''),
    [retry, setRetry] = useState(0),
    alive = useRef(true),
    dialogs = useNativeDialog();
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  useEffect(() => {
    const abort = new AbortController();
    setLoading(true);
    request<{ items: Key[] }>('/api/account/api-keys', { signal: abort.signal })
      .then((v) => {
        if (!abort.signal.aborted) setKeys(v.items);
      })
      .catch((e) => {
        if (!abort.signal.aborted) {
          setError(errorMessage(e));
          if (e instanceof ApiError && e.status === 401) onError(e);
        }
      })
      .finally(() => {
        if (!abort.signal.aborted) setLoading(false);
      });
    return () => abort.abort();
  }, [retry]);
  async function create(event: React.FormEvent) {
    event.preventDefault();
    if (pending || !name.trim()) return;
    setPending(true);
    setError('');
    try {
      const value = await api.createApiKey<Created>(
        name.trim(),
        days,
        importAllowed ? ['knowledge:read', 'imports:write'] : ['knowledge:read'],
      );
      if (alive.current) {
        setCreated(value);
        setKeys((previous) => [
          {
            id: value.id,
            name: value.name,
            prefix: value.prefix,
            created_at: value.created_at,
            expires_at: value.expires_at,
            last_used_at: null,
            revoked_at: null,
            permissions: value.permissions,
          },
          ...previous,
        ]);
      }
    } catch (e) {
      if (alive.current) {
        setError(errorMessage(e));
        if (e instanceof ApiError && e.status === 401) onError(e);
      }
    } finally {
      if (alive.current) setPending(false);
    }
  }
  async function revoke(key: Key) {
    if (
      pending ||
      !(await dialogs.confirm({
        title: tr('撤销这把 API Key？'),
        body: tr('使用它的 Skill 和其他工具将无法继续读取或导入资料。'),
        confirmText: tr('撤销'),
        danger: true,
      }))
    )
      return;
    setPending(true);
    setError('');
    try {
      await request('/api/account/api-keys/' + encodeURIComponent(key.id), { method: 'DELETE' });
      if (alive.current) {
        setKeys((previous) =>
          previous.map((k) => (k.id === key.id ? { ...k, revoked_at: Date.now() / 1000 } : k)),
        );
        if (created?.id === key.id) setCreated(null);
      }
    } catch (e) {
      if (alive.current) {
        setError(errorMessage(e));
        if (e instanceof ApiError && e.status === 401) onError(e);
      }
    } finally {
      if (alive.current) setPending(false);
    }
  }
  return (
    <div className="sheet-backdrop">
      <MobileSheet
        dismiss={close}
        blocked={pending}
        dirty={!!created}
        warning={tr('完整 API Key 只显示一次。请确认已经保存，或明确放弃这把 Key 的完整内容。')}
      >
        <section
          className="native-sheet api-keys-sheet"
          role="dialog"
          aria-modal="true"
          aria-label={tr('Glean 访问密钥')}
        >
          <header>
            <button className="text-button" disabled={pending} onClick={close}>
              {tr('返回')}
            </button>
            <h2>{tr('Glean 访问密钥')}</h2>
            <span className="sheet-header-space" />
          </header>
          <div className="sheet-content ios-scroll">
            <div className="api-key-intro">
              <p>
                {tr(
                  '授权命令行和其他工具访问 Glean。默认可读取资料和每日回响，允许导入后还可写入资料。第三方服务的密钥请在「模型与服务」中设置。',
                )}
              </p>
              <details className="api-key-skills">
                <summary>{tr('连接 Codex 或 Claude Code')}</summary>
                <p>
                  {tr('在 Agent 所在电脑运行安装命令。先用只读密钥查资料，写入时另开导入权限。')}
                </p>
                <code>
                  npx -y skills@1.12.2 add bearea/Glean -g -a codex claude-code --skill
                  glean-notebook glean-sync -y
                </code>
                <CopyTextButton
                  text="npx -y skills@1.12.2 add bearea/Glean -g -a codex claude-code --skill glean-notebook glean-sync -y"
                  label={tr('复制安装命令')}
                />
                <a
                  href={`https://github.com/bearea/Glean/blob/main/docs/agents${uiLocale === 'zh-CN' ? '.zh-CN' : ''}.md`}
                  target="_blank"
                  rel="noreferrer"
                >
                  {tr('查看技能使用示例')}
                </a>
              </details>
            </div>
            {created ? (
              <div className="api-key-created">
                <strong>
                  <ShieldCheck size={17} />
                  {tr('请保存这把 Key')}
                </strong>
                <p>{tr('完整 Key 只在这里显示一次。关闭后可撤销并重新创建。')}</p>
                <input
                  aria-label={tr('新建 API Key')}
                  readOnly
                  value={created.key}
                  autoComplete="off"
                  spellCheck={false}
                />
                <CopyTextButton text={created.key} label={tr('复制 API Key')} />
                <button className="text-button" onClick={() => setCreated(null)}>
                  {tr('我已保存')}
                </button>
              </div>
            ) : (
              <form className="api-key-form" onSubmit={create}>
                <h3 className="account-group-label">{tr('创建 Key')}</h3>
                <div className="account-fields-group">
                  <label className="account-field-row">
                    <span>{tr('名称')}</span>
                    <input
                      aria-label={tr('API Key 名称')}
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      maxLength={64}
                      disabled={pending}
                    />
                  </label>
                  <label className="account-field-row">
                    <span>{tr('有效期')}</span>
                    <select
                      aria-label={tr('API Key 有效期')}
                      value={days}
                      onChange={(e) => setDays(Number(e.target.value))}
                      disabled={pending}
                    >
                      <option value={0}>{tr('永久有效')}</option>
                      <option value={7}>{tr('7 天')}</option>
                      <option value={30}>{tr('30 天')}</option>
                      <option value={90}>{tr('90 天')}</option>
                    </select>
                  </label>
                  <label className="account-field-row">
                    <span>{tr('权限')}</span>
                    <select
                      aria-label={tr('API Key 权限')}
                      value={importAllowed ? 'import' : 'read'}
                      onChange={(e) => setImportAllowed(e.target.value === 'import')}
                      disabled={pending}
                    >
                      <option value="read">{tr('资料与每日回响只读')}</option>
                      <option value="import">{tr('资料读取与导入')}</option>
                    </select>
                  </label>
                </div>
                <button className="button" disabled={pending || !name.trim()}>
                  {pending ? <LoaderCircle className="spin" size={16} /> : <Plus size={16} />}
                  {tr('新建 API Key')}
                </button>
              </form>
            )}
            <h3 className="api-key-list-heading">{tr('我的 Key')}</h3>
            <div className="api-key-list" aria-busy={loading}>
              {loading ? (
                <p className="api-key-placeholder">
                  <LoaderCircle size={16} className="spin" />
                  {tr('正在读取')}
                </p>
              ) : keys.length ? (
                keys.map((key) => (
                  <div className="api-key-row" key={key.id}>
                    <KeyRound size={17} />
                    <div>
                      <strong>{key.name}</strong>
                      <code>{key.prefix}…</code>
                      <small>
                        {key.revoked_at
                          ? tr('已撤销')
                          : key.expires_at === null
                            ? tr('永久有效')
                            : key.expires_at < Date.now() / 1000
                              ? tr('已过期')
                              : tr('有效期至 ') + date(key.expires_at)}
                      </small>
                      <small>
                        {key.permissions?.includes('imports:write')
                          ? tr('资料读取与导入')
                          : tr('资料与每日回响只读')}
                      </small>
                      <small>
                        {tr('最近使用：')}
                        {key.last_used_at ? date(key.last_used_at) : tr('尚未使用')}
                      </small>
                    </div>
                    {!key.revoked_at &&
                      (key.expires_at === null || key.expires_at > Date.now() / 1000) && (
                        <button
                          className="icon"
                          aria-label={tr('撤销 ') + key.name}
                          disabled={pending}
                          onClick={() => void revoke(key)}
                        >
                          <Trash2 size={17} />
                        </button>
                      )}
                  </div>
                ))
              ) : (
                <p className="api-key-placeholder">{tr('还没有 API Key')}</p>
              )}
            </div>
            {error && (
              <div className="alert" role="alert">
                <span>{error}</span>
                <button
                  className="text-button"
                  disabled={loading}
                  onClick={() => {
                    setError('');
                    setRetry((v) => v + 1);
                  }}
                >
                  {tr('重新读取')}
                </button>
              </div>
            )}
          </div>
        </section>
      </MobileSheet>
      {dialogs.dialog}
    </div>
  );
}
