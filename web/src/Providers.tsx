import { t as tr } from './i18n';
import { useEffect, useRef, useState } from 'react';
import {
  AudioLines,
  Brain,
  Image,
  FileAudio,
  ScanFace,
  ChevronLeft,
  ChevronRight,
  LoaderCircle,
  Check,
  KeyRound,
  X,
} from 'lucide-react';
import { ApiError, request } from './api';
import { installation } from './installation';
import type { Installation } from './installation';
import { language } from './i18n';
import MobileSheet from './MobileSheet';
import './Providers.css';

type Slot = 'text' | 'vision' | 'file' | 'live' | 'voiceprint';
type Provider = 'openai' | 'doubao';
type Service = {
  choices: Provider[];
  provider?: Provider;
  model?: string;
  report_model?: string;
  base_url?: string;
  resource?: string;
  configured: boolean;
  locked: boolean;
};
type Overview = {
  slots: Record<Slot, Service>;
  public_origin: boolean;
  output_language: 'zh' | 'en';
  capabilities: Partial<Installation>;
};
const rows = [
  ['text', Brain, tr('文本生成'), tr('摘要、纪要、问答与每日回响')],
  ['vision', Image, tr('图片理解'), tr('图文资料中的原图与上下文')],
  ['file', FileAudio, tr('文件转写'), tr('导入录音，生成带时间的文字')],
  ['live', AudioLines, tr('实时语音'), tr('边录边转写与语音输入')],
  ['voiceprint', ScanFace, tr('声纹识别'), tr('自愿录入的声纹与说话人匹配')],
] as const;
const providerLabels = { openai: tr('OpenAI 兼容接口'), doubao: tr('豆包语音') };
const url = '/api/settings/providers';
function label(slot: Slot) {
  return rows.find((row) => row[0] === slot)![2];
}
const explanations: Record<string, string> = {
  new_key_required: tr('请填写新的 API Key。更换地址或服务商后不能复用旧密钥。'),
  invalid_provider_url: tr('请填写完整的 HTTPS 地址，不含账号、密码或查询参数。'),
  model_required: tr('请填写服务商提供的模型名称。'),
  provider_in_use: tr('正在处理录音或生成内容，请在完成后保存。'),
  provider_storage_failed: tr('密钥无法保存，请检查服务器数据目录权限。'),
  environment_managed: tr('此项由服务器环境变量管理。'),
  invalid_request: tr('请检查各项内容和长度。'),
};

export default function Providers({
  startWithText = false,
  close,
  onError,
}: {
  startWithText?: boolean;
  close: () => void;
  onError: (e: unknown) => void;
}) {
  const [overview, setOverview] = useState<Overview>();
  const [slot, setSlot] = useState<Slot>();
  const [provider, setProvider] = useState<Provider>('openai');
  const [base, setBase] = useState(''),
    [model, setModel] = useState(''),
    [report, setReport] = useState('');
  const [resource, setResource] = useState('volc.seedasr.sauc.duration');
  const [error, setError] = useState(''),
    [note, setNote] = useState('');
  const [busy, setBusy] = useState(false),
    [confirm, setConfirm] = useState(false);
  const key = useRef<HTMLInputElement>(null);
  const controller = useRef<AbortController | null>(null);
  const active = slot && overview?.slots[slot];
  const needsOrigin = provider === 'doubao' && slot !== 'live' && !overview?.public_origin;
  const isSwitch =
    !!active?.configured &&
    (active.provider !== provider ||
      (provider === 'openai' && active.base_url !== base.trim().replace(/\/+$/, '')));
  const submitLabel = active?.configured ? tr('保存更改') : tr('保存并启用');

  function back() {
    if (key.current) key.current.value = '';
    setSlot(undefined);
    setConfirm(false);
    setNote('');
    setError('');
  }
  function edit(id: Slot, data = overview) {
    if (!data) return;
    const value = data.slots[id];
    setSlot(id);
    setProvider(value.provider || value.choices[0]);
    setBase(value.base_url || 'https://api.openai.com/v1');
    setModel(value.model || (id === 'file' ? 'whisper-1' : ''));
    setReport(value.report_model || '');
    setResource(value.resource || 'volc.seedasr.sauc.duration');
    setError('');
    setNote('');
    setConfirm(false);
  }
  async function run(method: 'GET' | 'PUT' | 'DELETE', output?: 'zh' | 'en') {
    if (busy) return;
    const abort = new AbortController();
    controller.current = abort;
    setBusy(true);
    setError('');
    setNote('');
    const path = output ? '/api/settings/language' : method === 'GET' ? url : url + '/' + slot;
    const payload =
      method !== 'PUT'
        ? undefined
        : output
          ? { language: output }
          : {
              provider,
              api_key: key.current?.value || null,
              resource,
              ...(provider === 'openai'
                ? { base_url: base.trim(), model: model.trim(), report_model: report.trim() }
                : {}),
            };
    try {
      const result = await request<Overview>(path, {
        method,
        signal: abort.signal,
        body: payload ? JSON.stringify(payload) : undefined,
      });
      if (abort.signal.aborted) return;
      setOverview(result);
      if (method === 'GET' && startWithText) edit('text', result);
      Object.assign(installation, result.capabilities);
      if (method !== 'GET') {
        back();
        window.dispatchEvent(new Event('glean:providers'));
        setNote(
          method === 'DELETE'
            ? tr('已清除凭据并关闭服务。')
            : output
              ? tr('已更新生成语言。')
              : tr('已保存。服务商会在首次使用时验证密钥。'),
        );
      }
    } catch (e) {
      if (abort.signal.aborted) return;
      if (e instanceof ApiError && e.status === 401) return onError(e);
      setError(
        e instanceof ApiError
          ? explanations[e.code || e.message] || tr('操作未完成，请检查配置。')
          : tr('连接失败，请重试。'),
      );
    } finally {
      if (!abort.signal.aborted) setBusy(false);
    }
  }
  useEffect(() => {
    void run('GET');
    return () => controller.current?.abort();
  }, []);
  return (
    <div className="sheet-backdrop">
      <MobileSheet dismiss={slot ? back : close} blocked={busy}>
        <section
          className="native-sheet providers-sheet"
          role="dialog"
          aria-modal="true"
          aria-label={tr('模型与服务')}
        >
          <header>
            <button
              type="button"
              className="icon"
              disabled={busy}
              aria-label={tr('返回')}
              onClick={slot ? back : close}
            >
              <ChevronLeft size={20} />
            </button>
            <h2>{slot ? label(slot) : tr('模型与服务')}</h2>
            <button
              type="button"
              className="icon"
              disabled={busy}
              aria-label={tr('关闭')}
              onClick={close}
            >
              <X size={19} />
            </button>
          </header>
          <div className="provider-body">
            {note && (
              <p role="status" className="provider-success">
                <Check size={17} />
                {note}
              </p>
            )}
            {error && <p role="alert">{error}</p>}
            {!overview ? (
              busy ? (
                <p>
                  <LoaderCircle className="spin" size={19} /> {tr('正在读取设置…')}
                </p>
              ) : (
                <button className="text-button" onClick={() => void run('GET')}>
                  {tr('重试')}
                </button>
              )
            ) : !slot || !active ? (
              <>
                <p>
                  {tr(
                    '每项服务独立启用。密钥加密保存在服务器，浏览器无法读回。仅向已配置的服务发送对应内容。',
                  )}
                </p>
                <div className="provider-list">
                  {rows.map(([id, Icon, title, copy]) => {
                    const service = overview.slots[id],
                      needsUrl =
                        service.provider === 'doubao' && id !== 'live' && !overview.public_origin;
                    return (
                      <button key={id} disabled={busy} onClick={() => edit(id)}>
                        <span className="provider-symbol">
                          <Icon size={20} />
                        </span>
                        <span>
                          <strong>{title}</strong>
                          <small>{service.model || copy}</small>
                        </span>
                        <small className={service.configured && !needsUrl ? 'is-configured' : ''}>
                          {service.locked
                            ? tr('环境变量')
                            : needsUrl
                              ? tr('待设置域名')
                              : service.configured
                                ? tr('已配置')
                                : id === 'text'
                                  ? tr('本地摘录')
                                  : tr('未启用')}
                        </small>
                        <ChevronRight size={16} />
                      </button>
                    );
                  })}
                </div>
                <label className="output-language">
                  {tr('生成内容的语言')}
                  <select
                    value={overview.output_language}
                    disabled={busy}
                    onChange={(e) => void run('PUT', e.target.value as 'zh' | 'en')}
                  >
                    <option value="en">English</option>
                    <option value="zh">{language === 'zh' ? '简体中文' : 'Chinese'}</option>
                  </select>
                </label>
                <p>{tr('仅影响后续生成。录音原文和已有资料保持不变。')}</p>
              </>
            ) : active.locked ? (
              <p>{tr('此项由服务器环境变量管理。')}</p>
            ) : (
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  if (!busy && !confirm) void run('PUT');
                }}
                autoComplete="off"
              >
                <label>
                  {tr('服务商')}
                  <select
                    value={provider}
                    disabled={busy}
                    onChange={(e) => {
                      setProvider(e.target.value as Provider);
                      if (key.current) key.current.value = '';
                      setConfirm(false);
                      setError('');
                    }}
                  >
                    {active.choices.map((choice) => (
                      <option key={choice} value={choice}>
                        {providerLabels[choice]}
                      </option>
                    ))}
                  </select>
                </label>
                {provider === 'openai' && (
                  <>
                    <label>
                      {tr('API 地址')}
                      <input
                        placeholder="https://api.openai.com/v1"
                        type="url"
                        required
                        maxLength={512}
                        disabled={busy}
                        value={base}
                        onChange={(e) => {
                          setBase(e.target.value);
                          if (key.current) key.current.value = '';
                        }}
                      />
                    </label>
                    <p>
                      {slot === 'file'
                        ? tr('将音频直接上传至 /audio/transcriptions。单个文件上限为 25 MB。')
                        : tr(
                            '使用 /chat/completions 流式接口。请填基础地址，包含服务商要求的版本路径。',
                          )}
                    </p>
                    <label>
                      {tr('模型名称')}
                      <input
                        required
                        maxLength={200}
                        autoCapitalize="off"
                        spellCheck="false"
                        disabled={busy}
                        value={model}
                        onChange={(e) => setModel(e.target.value)}
                      />
                    </label>
                    {slot === 'text' && (
                      <label>
                        {tr('纪要与回响模型（选填）')}
                        <input
                          maxLength={200}
                          disabled={busy}
                          placeholder={tr('留空使用上方模型')}
                          value={report}
                          onChange={(e) => setReport(e.target.value)}
                        />
                      </label>
                    )}
                  </>
                )}
                {slot === 'live' && (
                  <label>
                    {tr('语音资源')}
                    <select
                      value={resource}
                      disabled={busy}
                      onChange={(e) => setResource(e.target.value)}
                    >
                      <option value="volc.seedasr.sauc.duration">volc.seedasr.sauc.duration</option>
                      <option value="volc.seedasr.sauc.concurrent">
                        volc.seedasr.sauc.concurrent
                      </option>
                    </select>
                  </label>
                )}
                {slot === 'voiceprint' && (
                  <p>
                    {tr(
                      '录入前请征得说话人同意。声纹样本将发送给豆包，只用于你主动创建的声纹和豆包文件识别。清除密钥前请先在声纹库删除需要移除的云端声纹。',
                    )}
                  </p>
                )}
                {slot === 'vision' && (
                  <p>{tr('此服务会收到原图、附近文字，以及需要核对图片时的问答上下文。')}</p>
                )}
                {slot === 'text' && (
                  <p>{tr('启用后，后续整理的文稿、问答和选定资料将发送给此服务。')}</p>
                )}
                {slot === 'live' && <p>{tr('开始录音或口述后，麦克风音频会实时发送给豆包。')}</p>}
                {needsOrigin && (
                  <p className="provider-warning">
                    {tr(
                      '此功能还需要服务商读取临时音频链接。请在服务器设置 GLEAN_PUBLIC_ORIGIN，使用自己的 HTTPS 域名。',
                    )}
                  </p>
                )}
                <label>
                  <span>
                    <KeyRound size={15} /> API Key
                  </span>
                  <input
                    ref={key}
                    type="password"
                    maxLength={4096}
                    required={!active.configured || isSwitch}
                    autoComplete="new-password"
                    disabled={busy}
                    placeholder={
                      active.configured && !isSwitch
                        ? tr('已保存，留空保持原密钥')
                        : tr('输入此服务的密钥')
                    }
                  />
                </label>
                <button className="button" type="submit" disabled={busy || confirm}>
                  {busy ? <LoaderCircle size={18} className="spin" /> : null}
                  {needsOrigin ? tr('保存配置') : submitLabel}
                </button>
                {active.configured &&
                  (confirm ? (
                    <div className="provider-remove">
                      <span>{tr('清除这项服务的密钥并停用？')}</span>
                      <button type="button" disabled={busy} onClick={() => setConfirm(false)}>
                        {tr('取消')}
                      </button>
                      <button type="button" disabled={busy} onClick={() => void run('DELETE')}>
                        {tr('确认清除')}
                      </button>
                    </div>
                  ) : (
                    <button
                      className="provider-clear"
                      type="button"
                      disabled={busy}
                      onClick={() => setConfirm(true)}
                    >
                      {tr('清除密钥并停用')}
                    </button>
                  ))}
              </form>
            )}
          </div>
        </section>
      </MobileSheet>
    </div>
  );
}
