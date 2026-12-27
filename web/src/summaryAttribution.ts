import { t as tr } from './i18n';
export function summaryAttribution(text: string, speakers?: { display_name: string }[]) {
  const names = [...new Set((speakers || []).map((s) => s.display_name.trim()).filter(Boolean))];
  if (!names.length) return text;
  const start = text.trimStart();
  const alreadyNamed = names.some((name) => {
    const variants = /^\d+$/.test(name)
      ? [name, tr('说话人{0}', name), tr('说话人 {0}', name)]
      : [name];
    return variants.some(
      (value) =>
        start.startsWith(value) &&
        (!/^[A-Za-z0-9]+$/.test(name) ||
          !/[A-Za-z0-9.]/.test(start.slice(value.length, value.length + 1))),
    );
  });
  return alreadyNamed ? text : `${names.join('、')}：${text}`;
}
