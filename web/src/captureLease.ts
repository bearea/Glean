import { t as tr } from './i18n';
let current: { owner: string; token: symbol } | null = null;
export function captureOwner() {
  return current?.owner || null;
}
export function claimCapture(owner: string) {
  if (current)
    throw new Error(
      current.owner === 'dictation'
        ? tr('语音输入正在使用麦克风，请先停止')
        : tr('录音正在进行，暂时不能再开启麦克风'),
    );
  const token = Symbol(owner);
  current = { owner, token };
  return () => {
    if (current?.token === token) current = null;
  };
}
