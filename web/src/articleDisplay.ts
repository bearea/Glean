import { t as tr } from './i18n';
export function compactArticleLink(href: string, label: string, prefix = ''): string | undefined {
  if (!/^https?:\/\/\S+$/i.test(label.trim())) return;
  if (/(?:原图|图片|配图)(?:来源|地址|链接)\s*[:：]\s*$/.test(prefix)) return tr('打开原图');
  if (/(?:原文|文章)(?:来源|地址|链接)\s*[:：]\s*$/.test(prefix)) return tr('查看原文');
  try {
    return new URL(href).hostname || tr('查看链接');
  } catch {
    return tr('查看链接');
  }
}

function normalizedTitle(value: string) {
  return value.normalize('NFKC').replace(/\s+/g, ' ').trim();
}

export function matchesArticleTitle(heading: string, title: string) {
  return normalizedTitle(heading) === normalizedTitle(title);
}

export function headingLevel(tag: string) {
  return /^h[1-6]$/.test(tag) ? Number(tag[1]) : 0;
}

export function articleHeading(tag: string, firstLevel: number) {
  const level = headingLevel(tag);
  return level ? 'h' + Math.max(2, Math.min(6, level - firstLevel + 2)) : tag;
}
