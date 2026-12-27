import { t as tr } from './i18n';
const graphemes = new Intl.Segmenter(undefined, { granularity: 'grapheme' });
/** Display only; the server value remains available in title, aria and editor. */
export function shortChatTitle(title: string, limit = 8) {
  const value = title.trim() || tr('新对话'),
    parts = Array.from(graphemes.segment(value), (part) => part.segment);
  return parts.length > limit ? parts.slice(0, limit).join('') + '…' : value;
}
