import { libraryZone } from './libraryTime';
import { t as tr, locale as uiLocale } from './i18n';
import Providers from './Providers';
import LanguageSwitch from './LanguageSwitch';
import { installation } from './installation';
import MobileSheet from './MobileSheet';
import VoiceprintsSheet from './VoiceprintsSheet';
import ApiKeysSheet from './ApiKeysSheet';
import { passwordRule, newPasswordError } from './accountPolicy';
import FontSizeControl from './FontSizeControl';
import StableSlot from './StableSlot';
import { useEffect, useState } from 'react';
import {
  X,
  UserCircle,
  LogOut,
  AudioLines,
  ShieldCheck,
  LoaderCircle,
  ChevronRight,
  KeyRound,
  Radio,
  RefreshCw,
} from 'lucide-react';
import { request, ApiError, api } from './api';
import type { User } from './api';
import { errorMessage } from './session';
export function SettingsSheet({
  showProviders = false,
  startWithText = false,
  user,
  close,
  logout,
  busy,
  hotwords,
  changePassword,
  onError,
  echoSettings,
  echoEnabled,
}: {
  showProviders?: boolean;
  startWithText?: boolean;
  user: User;
  close: () => void;
  logout: () => void;
  busy: boolean;
  hotwords: () => void;
  changePassword: () => void;
  onError: (error: unknown) => void;
  echoSettings: () => void;
  echoEnabled?: boolean;
}) {
  const [services, setServices] = useState(showProviders);
  const [keysOpen, setKeysOpen] = useState(false),
    [voiceprintsOpen, setVoiceprintsOpen] = useState(false);
  const [expiry, setExpiry] = useState<number | null>(null),
    [loading, setLoading] = useState(true),
    [error, setError] = useState(''),
    [retry, setRetry] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    setLoading(true);
    setError('');
    request<{ expires_at?: number }>('/api/auth/me', { signal: abort.signal })
      .then((value) => {
        if (!abort.signal.aborted) setExpiry(value.expires_at || null);
      })
      .catch((e) => {
        if (abort.signal.aborted) return;
        if (e instanceof ApiError && e.status === 401) {
          onError(e);
          return;
        }
        setError(tr('会话资料暂未读取'));
      })
      .finally(() => {
        if (!abort.signal.aborted) setLoading(false);
      });
    return () => abort.abort();
  }, [retry]);
  if (services)
    return (
      <Providers
        startWithText={startWithText}
        close={showProviders ? close : () => setServices(false)}
        onError={onError}
      />
    );
  if (voiceprintsOpen)
    return (
      <VoiceprintsSheet
        close={() => setVoiceprintsOpen(false)}
        onError={onError}
        microphoneBlocked={busy}
      />
    );
  if (keysOpen) return <ApiKeysSheet close={() => setKeysOpen(false)} onError={onError} />;
  return (
    <div className="sheet-backdrop">
      <MobileSheet dismiss={close} active={!keysOpen}>
        <section
          className="native-sheet settings-sheet"
          role="dialog"
          aria-modal="true"
          aria-label={tr('账号与设置')}
        >
          <header>
            <button className="text-button" onClick={close}>
              {tr('关闭')}
            </button>
            <h2>{tr('账号与设置')}</h2>
            <span className="sheet-header-space" />
          </header>
          <div className="sheet-content ios-scroll">
            <h3>{tr('账号')}</h3>
            <div className="settings-group">
              <div>
                <UserCircle size={20} />
                <strong className="settings-username" title={user.username}>
                  {user.username}
                </strong>
              </div>
              <StableSlot
                height={46}
                loading={loading}
                error={error}
                retry={() => setRetry((value) => value + 1)}
                label={tr('正在读取会话')}
              >
                <p className="settings-session-expiry">
                  {expiry
                    ? tr('有效期至 ') +
                      new Date(expiry * 1000).toLocaleString(uiLocale, {
                        timeZone: libraryZone,
                        year: 'numeric',
                        month: '2-digit',
                        day: '2-digit',
                        hour: '2-digit',
                        minute: '2-digit',
                        hour12: false,
                      })
                    : tr('有效期由服务端管理')}
                </p>
              </StableSlot>
            </div>
            <h3>{tr('偏好设置')}</h3>
            <div className="settings-group">
              <button className="settings-row" onClick={() => setServices(true)}>
                <KeyRound size={19} />
                <span>{tr('模型与服务')}</span>
                <ChevronRight size={17} />
              </button>
              <div className="settings-row">
                <span>{tr('界面语言')}</span>
                <LanguageSwitch disabled={busy} />
              </div>
              <div className="settings-row">
                <span>{tr('资料库时区')}</span>
                <bdi className="library-zone">{libraryZone}</bdi>
              </div>
            </div>
            <h3>{tr('显示')}</h3>
            <FontSizeControl />
            {(installation.live_asr || installation.file_asr || installation.voiceprint) && (
              <>
                <h3>{tr('识别')}</h3>
                <div className="settings-group">
                  <button className="settings-row" onClick={hotwords}>
                    <AudioLines size={19} />
                    <span>{tr('识别热词')}</span>
                    <ChevronRight size={17} />
                  </button>
                  {installation.voiceprint && (
                    <button className="settings-row" onClick={() => setVoiceprintsOpen(true)}>
                      <UserCircle size={19} />
                      <span>{tr('声纹库')}</span>
                      <ChevronRight size={17} />
                    </button>
                  )}
                </div>
              </>
            )}
            <h3>{tr('每日回响')}</h3>
            <div className="settings-group">
              <button className="settings-row" onClick={echoSettings}>
                <Radio size={19} />
                <span>{tr('回响设置')}</span>
                <small>
                  {installation.echo_paused
                    ? tr('服务器已暂停')
                    : !installation.echo
                      ? tr('待配置文本模型')
                      : echoEnabled === undefined
                        ? tr('读取中')
                        : echoEnabled
                          ? tr('已开启')
                          : tr('未开启')}
                </small>
                <ChevronRight size={17} />
              </button>
            </div>
            <h3>{tr('连接与保存')}</h3>
            <div className="settings-group">
              <div>
                <ShieldCheck size={19} />
                <strong>{window.location.host}</strong>
              </div>
              <p>
                {tr(
                  '录音与文字按账号隔离，原音同步后可跨设备回放。登录使用安全会话，不在浏览器保存密码。',
                )}
              </p>
              <p>
                {tr(
                  '未同步的原音保留在此浏览器，仅同一账户登录后可恢复。清除浏览器站点数据会移除这些本机副本。',
                )}
              </p>
            </div>
            <h3>{tr('账号安全')}</h3>
            <div className="settings-group">
              <button
                className="settings-row settings-change-password"
                disabled={busy}
                onClick={changePassword}
              >
                <KeyRound size={18} />
                <span>{tr('修改密码')}</span>
                <ChevronRight size={17} />
              </button>
              <button className="settings-row" onClick={() => setKeysOpen(true)}>
                <KeyRound size={18} />
                <span>{tr('Glean 访问密钥')}</span>
                <ChevronRight size={17} />
              </button>
            </div>
            <div className="settings-actions">
              <button
                type="button"
                className="settings-action"
                disabled={busy}
                onClick={() => window.location.reload()}
              >
                <RefreshCw size={17} aria-hidden="true" />
                {tr('刷新')}
              </button>
              <button
                type="button"
                className="settings-action settings-logout"
                disabled={busy}
                onClick={logout}
              >
                <LogOut size={17} aria-hidden="true" />
                {tr('退出登录')}
              </button>
              <div className="settings-busy-slot">
                <p style={{ visibility: busy ? 'visible' : 'hidden' }}>
                  {tr('请先结束并保存录音，再刷新或退出。')}
                </p>
              </div>
            </div>
          </div>
        </section>
      </MobileSheet>
    </div>
  );
}
export function PasswordSheet({
  close,
  onError,
}: {
  close: () => void;
  onError: (error: unknown) => void;
}) {
  const [oldPassword, setOldPassword] = useState(''),
    [password, setPassword] = useState(''),
    [confirmation, setConfirmation] = useState(''),
    [pending, setPending] = useState(false),
    [error, setError] = useState(''),
    [finished, setFinished] = useState(false);
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (pending) return;
    const problem = newPasswordError(password, confirmation);
    if (problem) {
      setError(problem);
      return;
    }
    setPending(true);
    setError('');
    try {
      await api.changePassword(oldPassword, password, confirmation);
      setOldPassword('');
      setPassword('');
      setConfirmation('');
      setFinished(true);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onError(e);
      else setError(errorMessage(e));
    } finally {
      setPending(false);
    }
  }
  return (
    <div className="sheet-backdrop">
      <MobileSheet
        dismiss={close}
        blocked={pending}
        dirty={!!(oldPassword || password || confirmation)}
      >
        <section
          className="native-sheet password-sheet"
          aria-busy={pending}
          role="dialog"
          aria-modal="true"
          aria-label={tr('修改密码')}
        >
          <header>
            <button className="text-button" disabled={pending} onClick={close}>
              {tr('返回')}
            </button>
            <h2>{tr('修改密码')}</h2>
            <span className="sheet-header-space" />
          </header>
          <div className="sheet-content ios-scroll">
            {finished ? (
              <div className="password-success">
                <ShieldCheck size={34} />
                <h3>{tr('密码已修改')}</h3>
                <p>{tr('当前登录已更新，其他设备需要使用新密码重新登录。')}</p>
                <button className="button light" onClick={close}>
                  {tr('返回设置')}
                </button>
              </div>
            ) : (
              <form className="account-password-form" onSubmit={(event) => void submit(event)}>
                <h3 className="account-group-label">{tr('当前密码')}</h3>
                <div className="account-fields-group">
                  <label className="account-field-row" htmlFor="old-password">
                    <span>{tr('旧密码')}</span>
                    <input
                      id="old-password"
                      type="password"
                      autoComplete="current-password"
                      required
                      maxLength={1024}
                      value={oldPassword}
                      disabled={pending}
                      placeholder={tr('请输入当前密码')}
                      onChange={(event) => setOldPassword(event.target.value)}
                    />
                  </label>
                </div>
                <h3 className="account-group-label">{tr('设置新密码')}</h3>
                <div className="account-fields-group">
                  <label className="account-field-row" htmlFor="new-password">
                    <span>{tr('新密码')}</span>
                    <input
                      id="new-password"
                      type="password"
                      autoComplete="new-password"
                      required
                      maxLength={64}
                      value={password}
                      disabled={pending}
                      placeholder={tr('设置新的登录密码')}
                      onChange={(event) => setPassword(event.target.value)}
                    />
                  </label>
                  <label className="account-field-row" htmlFor="confirm-new-password">
                    <span>{tr('确认密码')}</span>
                    <input
                      id="confirm-new-password"
                      type="password"
                      autoComplete="new-password"
                      required
                      maxLength={64}
                      value={confirmation}
                      disabled={pending}
                      placeholder={tr('再次输入新密码')}
                      onChange={(event) => setConfirmation(event.target.value)}
                    />
                  </label>
                </div>
                <p className="auth-field-hint">{passwordRule}</p>
                <div className="password-error-slot">
                  {error && (
                    <p className="login-error" role="alert">
                      {error}
                    </p>
                  )}
                </div>
                <button className="button" disabled={pending}>
                  {pending && <LoaderCircle size={17} className="spin" />}
                  {pending ? tr('正在更新') : tr('确认修改')}
                </button>
              </form>
            )}
          </div>
        </section>
      </MobileSheet>
    </div>
  );
}
export function HotwordsSheet({ close, back = false }: { close: () => void; back?: boolean }) {
  const [initial, setInitial] = useState('');
  const [value, setValue] = useState(''),
    [loading, setLoading] = useState(true),
    [saving, setSaving] = useState(false),
    [error, setError] = useState('');
  useEffect(() => {
    let mounted = true;
    request<{ items: string[] }>('/api/asr/hotwords')
      .then((data) => {
        if (mounted) {
          setValue(data.items.join('\n'));
          setInitial(data.items.join('\n'));
        }
      })
      .catch((e) => {
        if (mounted) setError(errorMessage(e));
      })
      .finally(() => {
        if (mounted) setLoading(false);
      });
    return () => {
      mounted = false;
    };
  }, []);
  const words = [
    ...new Set(
      value
        .split(/\r?\n/)
        .map((word) => word.trim())
        .filter(Boolean),
    ),
  ];
  async function save() {
    if (words.length > 100 || words.some((word) => [...word].length > 50)) {
      setError(tr('最多 100 个热词，每个热词不超过 50 字。'));
      return;
    }
    setSaving(true);
    setError('');
    try {
      await request('/api/asr/hotwords', {
        method: 'PUT',
        body: JSON.stringify({ items: words }),
      });
      close();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }
  return (
    <div className="sheet-backdrop">
      <MobileSheet dismiss={close} blocked={saving} dirty={value !== initial}>
        <section
          className="native-sheet hotwords-sheet"
          role="dialog"
          aria-modal="true"
          aria-label={tr('识别热词')}
        >
          <header>
            <button className="text-button" onClick={close}>
              {back ? tr('返回') : tr('关闭')}
            </button>
            <h2>{tr('识别热词')}</h2>
            <button
              className="text-button"
              disabled={loading || saving}
              onClick={() => void save()}
            >
              {saving ? <LoaderCircle size={17} className="spin" /> : tr('保存热词')}
            </button>
          </header>
          <div className="sheet-content">
            <h3 className="hotword-heading">{tr('让名字和专有词更容易被识别')}</h3>
            <p className="hotword-description">
              {tr('一行一个词。热词是识别提示，不保证强制命中；新录音和新导入会使用保存后的词表。')}
            </p>
            <div className="hotword-editor" aria-busy={loading}>
              <textarea
                aria-label={tr('识别热词列表')}
                disabled={loading}
                style={{ visibility: loading ? 'hidden' : undefined }}
                value={value}
                onChange={(event) => setValue(event.target.value)}
                placeholder={tr('人名、公司名、产品或行业专有词')}
                spellCheck={false}
                maxLength={5200}
              />
              {loading && (
                <div className="hotword-loading" role="status" aria-label={tr('正在读取热词')}>
                  <LoaderCircle className="spin" />
                </div>
              )}
            </div>
            <div className="hotword-count">
              {words.length} {tr('/ 100 个热词')}
            </div>
            <div className="hotword-feedback">
              {error && (
                <div className="alert" role="alert">
                  <span title={error}>{error}</span>
                  <button
                    className="icon"
                    aria-label={tr('关闭错误提示')}
                    onClick={() => setError('')}
                  >
                    <X size={15} />
                  </button>
                </div>
              )}
            </div>
          </div>
        </section>
      </MobileSheet>
    </div>
  );
}
