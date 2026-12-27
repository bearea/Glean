import { t as tr } from './i18n';
export const usernameRule = tr('3–24 位，字母开头，仅含英文字母、数字和下划线，不区分大小写');
export const passwordRule = tr('8–64 位，至少包含英文字母和数字，可使用英文符号，不含空格');
export function newPasswordError(password: string, confirmation: string): string {
  if (!/^[!-~]{8,64}$/.test(password) || !/[A-Za-z]/.test(password) || !/[0-9]/.test(password))
    return tr('密码需为') + passwordRule;
  return password !== confirmation ? tr('两次输入的密码不一致') : '';
}
