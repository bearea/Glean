import { t as tr } from './i18n';
import type { Intelligence } from './generationState';
import { generationView } from './generationState';
export function reportUpdateState(data: Intelligence | null) {
  const minutes = generationView(data, 'summary'),
    title = generationView(data, 'title'),
    known = minutes.known && title.known;
  const pending = [
    ...(minutes.required ? [tr('纪要与导图')] : []),
    ...(title.required ? [tr('标题与摘要')] : []),
  ];
  const failed = [
    ...(minutes.required && minutes.failed ? [tr('纪要与导图')] : []),
    ...(title.required && title.failed ? [tr('标题与摘要')] : []),
  ];
  const running = minutes.running || title.running,
    required = pending.length > 0,
    current = known && !running && !required;
  const short = running
    ? tr('正在更新报告')
    : failed.length === 2
      ? tr('两项更新失败')
      : failed.length === 1
        ? failed[0] === tr('标题与摘要')
          ? tr('摘要失败')
          : tr('纪要失败')
        : pending.length === 2
          ? tr('报告待更新')
          : pending[0] === tr('标题与摘要')
            ? tr('摘要待更新')
            : tr('纪要待更新');
  const message = running
    ? tr('报告更新中，原有内容仍可阅读。')
    : failed.length
      ? tr('{0}更新失败；重试只处理未完成的部分。', failed.join('、'))
      : required
        ? tr('{0}尚未覆盖最新标注，请更新报告。', pending.join('、'))
        : '';
  return { known, running, required, current, failed, pending, short, message };
}
