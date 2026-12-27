import { t as tr } from './i18n';
export function audioFilename(
  title: string,
  id: string,
  createdAt: number,
  contentType = 'audio/wav',
) {
  const ext: Record<string, string> = {
    'audio/wav': 'wav',
    'audio/x-wav': 'wav',
    'audio/mpeg': 'mp3',
    'audio/mp4': 'm4a',
    'audio/x-m4a': 'm4a',
    'audio/ogg': 'ogg',
    'audio/webm': 'webm',
  };
  const name =
    (/^recording(?:\.(wav|mp3|m4a|ogg|webm))?$/i.test(title.trim())
      ? tr('录音')
      : title || tr('录音')
    )
      .replace(/[\\/:*?"<>|\u0000-\u001f]/g, '_')
      .replace(/\.(wav|mp3|m4a|ogg|webm)$/i, '')
      .trim()
      .slice(0, 80) || tr('录音');
  const key = id.replace(/[^a-zA-Z0-9_-]/g, '_');
  const date = Number.isFinite(createdAt)
    ? new Date(createdAt).toISOString().replace(/[:.]/g, '-')
    : '';
  return `${name}_${date}_${key}.${ext[contentType.split(';')[0]] || 'bin'}`;
}
