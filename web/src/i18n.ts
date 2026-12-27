import { en } from './locales/en';

export type Language = 'zh' | 'en';
type Message = keyof typeof en;
const preference = 'glean.language';

export function resolveLanguage(saved: string | null, browser: string): Language {
  if (saved === 'en' || saved === 'zh') return saved;
  return /^zh(?:-|$)/i.test(browser) ? 'zh' : 'en';
}

export function detectLanguage(): Language {
  // Pure library consumers without a browser use the source locale.
  if (typeof window === 'undefined') return 'zh';
  let value = null;
  try {
    value = localStorage.getItem(preference);
  } catch {
    /* Optional storage. */
  }
  return resolveLanguage(value, navigator.language);
}

export const language = detectLanguage();
export const locale = language === 'en' ? 'en-US' : 'zh-CN';
export function chooseLanguage(value: Language) {
  try {
    localStorage.setItem(preference, value);
  } catch {
    return false;
  }
  location.reload();
  return true;
}

export function formatMessage(target: Language, key: Message, ...values: unknown[]) {
  const translated = target === 'en' ? en[key] : key;
  return values.length === 0
    ? translated
    : translated.replace(/\{(\d+)\}/g, (_, i) => String(values[Number(i)] ?? ''));
}
export function t(key: Message, ...values: unknown[]) {
  return formatMessage(language, key, ...values);
}

/** Only control/status strings emitted by the server. Never process document or user text. */
export function serverMessage(value?: unknown): string {
  if (typeof value !== 'string') return '';
  if (language === 'zh') return value;
  if (Object.hasOwn(en, value)) return en[value as Message];
  return /\p{Script=Han}/u.test(value) ? '' : value;
}
