import { t as tr } from './i18n';
import { installation } from './installation';
import { availableZones, deviceZone } from './libraryTime';
import { language } from './i18n';
import LanguageSwitch from './LanguageSwitch';
import { readLastAccount } from './accountPreference';
import { usernameRule, passwordRule, newPasswordError } from './accountPolicy';
import BrandMark from './BrandMark';
import { useState } from 'react';
import type { FormEvent } from 'react';
import {
  AudioLines,
  ChevronRight,
  Headphones,
  ShieldCheck,
  CircleAlert,
  LoaderCircle,
} from 'lucide-react';
import { api, request } from './api';
import type { User } from './api';
import { errorMessage } from './session';

export default function Login({
  onLogin,
  outerError,
}: {
  onLogin: (user: User) => void;
  outerError: string;
}) {
  const [username, setUsername] = useState(readLastAccount),
    [password, setPassword] = useState(''),
    [confirmation, setConfirmation] = useState(''),
    registering = installation.first_run,
    [zone, setZone] = useState(deviceZone),
    [zones] = useState(() => (registering ? availableZones() : [])),
    [pending, setPending] = useState(false),
    [error, setError] = useState('');
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (pending) return;
    setError('');
    if (registering) {
      if (!/^[A-Za-z][A-Za-z0-9_]{2,23}$/.test(username.trim())) {
        setError(tr('账号需为') + usernameRule);
        return;
      }
      const problem = newPasswordError(password, confirmation);
      if (problem) {
        setError(problem);
        return;
      }
    }
    setPending(true);
    try {
      const value = registering
        ? await api.register(username.trim(), password, confirmation, zone)
        : await api.login(username.trim(), password);
      if (
        document.activeElement instanceof HTMLElement &&
        document.activeElement.closest('.login-form')
      )
        document.activeElement.blur();
      setPassword('');
      setConfirmation('');
      if (registering) {
        installation.first_run = false;
        await request('/api/settings/language', {
          method: 'PUT',
          body: JSON.stringify({ language }),
        }).catch(() => undefined);
      }
      onLogin(value.user);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setPending(false);
    }
  }
  return (
    <div className="login-page">
      <div className="login-story">
        <div className="story-copy">
          <h1>
            {tr('拾起日常，')}
            <br />
            {tr('慢慢成为自己')}
            <span className="title-hazelnut" aria-hidden="true">
              <svg viewBox="0 0 32 36" fill="none">
                <path
                  d="M7 10C9 7 13 7 16 6C19 5 20 1 23 3C25 4 24 7 27 10C31 14 32 19 29 25C26 31 20 35 14 33C7 31 3 26 3 20C3 16 4 13 7 10Z"
                  fill="var(--brand-gold)"
                />
                <path
                  d="M7 12C15 10 24 15 29 23"
                  stroke="var(--brand-gold-stroke)"
                  strokeWidth="2.8"
                  strokeLinecap="round"
                />
                <path
                  d="M9 9C12 8 16 8 19 6"
                  stroke="var(--brand-gold-highlight)"
                  strokeWidth="1.6"
                  strokeLinecap="round"
                />
              </svg>
            </span>
          </h1>
          <p>
            {tr('一段声音，一点灵感，')}
            <br />
            {tr('那些想留下的，随手收好。')}
          </p>
          <div className="story-memory" aria-hidden="true">
            <BrandMark size={100} />
            <span>{tr('拾起点滴，臻藏所思。')}</span>
          </div>
          <div className="story-caption">
            <span>
              <AudioLines size={18} />
              {installation.live_asr ? tr('实时转写') : tr('全文检索')}
            </span>
            <span>
              <Headphones size={18} />
              {tr('词句回放')}
            </span>
            <span>
              <ShieldCheck size={18} />
              {tr('账户私有')}
            </span>
          </div>
        </div>
        <small>{tr('拾臻 · Glean')}</small>
      </div>
      <div className="login-form-wrap">
        <form className="login-form" onSubmit={(event) => void submit(event)}>
          <div className="login-welcome">
            <BrandMark size={72} />
            <div>
              <span>{tr('拾臻 · Glean')}</span>
              <h2>{registering ? tr('创建账号') : tr('欢迎回来')}</h2>
            </div>
          </div>
          <p>{registering ? tr('为这个资料库创建唯一的登录账户。') : tr('拾起点滴，臻藏所思。')}</p>
          <label htmlFor="username">{tr('账户')}</label>
          <input
            id="username"
            name="username"
            autoComplete="username"
            autoCapitalize="none"
            autoCorrect="off"
            required
            maxLength={registering ? 24 : 128}
            value={username}
            placeholder={registering ? tr('设置你的账户名称') : tr('请输入账户名称')}
            onChange={(e) => setUsername(e.target.value)}
            disabled={pending}
          />
          {registering && <p className="auth-field-hint">{usernameRule}</p>}
          <label htmlFor="password">{tr('密码')}</label>
          <input
            id="password"
            name="password"
            type="password"
            autoComplete={registering ? 'new-password' : 'current-password'}
            required
            maxLength={registering ? 64 : 256}
            value={password}
            placeholder={registering ? tr('设置登录密码') : tr('请输入密码')}
            onChange={(e) => setPassword(e.target.value)}
            disabled={pending}
          />
          {registering && (
            <>
              <p className="auth-field-hint">{passwordRule}</p>
              <label htmlFor="password-confirmation">{tr('确认密码')}</label>
              <input
                id="password-confirmation"
                name="password-confirmation"
                type="password"
                autoComplete="new-password"
                required
                maxLength={64}
                value={confirmation}
                placeholder={tr('再次输入密码')}
                onChange={(e) => setConfirmation(e.target.value)}
                disabled={pending}
              />
              <label htmlFor="library-zone">{tr('资料库时区')}</label>
              <select
                id="library-zone"
                value={zone}
                disabled={pending}
                aria-describedby="zone-hint"
                onChange={(e) => setZone(e.target.value)}
              >
                {zones.map((item) => (
                  <option value={item} key={item}>
                    {item.replaceAll('_', ' ')}
                  </option>
                ))}
              </select>
              <p id="zone-hint" className="auth-field-hint">
                {tr('用于日期筛选和每日回响，建库后固定。')}
              </p>
            </>
          )}
          {(error || outerError) && (
            <div className="login-error" role="alert">
              <CircleAlert size={16} />
              {error || outerError}
            </div>
          )}
          <button className="button login-submit" disabled={pending}>
            {pending ? <LoaderCircle size={18} className="spin" /> : null}
            {pending
              ? registering
                ? tr('正在注册')
                : tr('正在登录')
              : registering
                ? tr('注册并进入')
                : tr('登录')}
            {!pending && <ChevronRight size={18} />}
          </button>
          <LanguageSwitch disabled={pending} />
          <p className="login-security">
            <ShieldCheck size={15} />
            {tr('默认仅你可见。分享和模型服务可按需开启。')}
          </p>
        </form>
        <small className="login-bottom">{tr('拾臻')}</small>
      </div>
    </div>
  );
}
