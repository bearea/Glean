import { t as tr } from './i18n';
import type { Summary } from './api';
export type SourceRevision = {
  document_revision?: number;
  image_analysis_revision?: number;
  image_manifest?: Record<string, string>;
  asr_version: number;
  mapping_revision: number;
  assignment_revision: number;
  context_metadata_revision: number;
  edited_text_revision: number;
};
export type AIProduct = {
  state: 'missing' | 'current' | 'stale' | 'queued' | 'generating' | 'failed';
  update_required: boolean;
  stale_reasons: string[];
  has_published: boolean;
  current_source: SourceRevision;
  published: null | { revision: number; source: SourceRevision; quality_issue: string | null };
  job: {
    operation_id: string | null;
    state: 'pending' | 'queued' | 'generating' | 'ready' | 'failed';
    captured_source: SourceRevision | null;
    started_at: number | null;
    finished_at: number | null;
    error: string | null;
    published_revision: number | null;
  };
};
export type Intelligence = Summary & {
  ai_state_revision?: number;
  ai_products?: { minutes_map: AIProduct; title_summary: AIProduct };
  minutes_update_required?: boolean;
  minutes_update_reason?: string | null;
  summary_operation_id?: string | null;
  title_operation_id?: string | null;
  recording_context?: import('./recordingTime').RecordingBackground;
  chat_ready?: boolean;
};
export type GenerationKind = 'summary' | 'title';
export const isGenerating = (value?: string) => value === 'queued' || value === 'generating';
export function generationView(data: Intelligence | null, kind: GenerationKind) {
  const product =
    kind === 'summary' ? data?.ai_products?.minutes_map : data?.ai_products?.title_summary;
  const state = product?.job.state,
    running = isGenerating(state),
    changedDuringRun =
      !!product?.job.captured_source &&
      !!product.current_source &&
      Object.keys(product.current_source).some(
        (key) =>
          JSON.stringify(product.current_source[key as keyof SourceRevision]) !==
          JSON.stringify(product.job.captured_source![key as keyof SourceRevision]),
      );
  const reasonNames: Record<string, string> = {
    asr_version_changed: tr('原文版本'),
    mapping_revision_changed: tr('说话人名称'),
    assignment_revision_changed: tr('发言归属'),
    context_metadata_revision_changed: tr('会议时间背景'),
    edited_text_revision_changed: tr('编辑稿'),
    document_revision_changed: tr('图文正文'),
    image_analysis_revision_changed: tr('图片理解'),
    image_manifest_changed: tr('图片依据'),
    quality_issue: tr('生成结果质量'),
  };
  const reasons =
    product?.stale_reasons
      .map((reason) => reasonNames[reason] || tr('资料版本'))
      .filter((value, index, items) => items.indexOf(value) === index)
      .join('、') || '';
  return {
    product,
    state,
    reasons,
    known: !!product,
    running,
    hasPublished: product?.has_published === true,
    required: product?.update_required === true,
    failed: state === 'failed',
    changedDuringRun,
    label: running
      ? tr('更新中')
      : product?.update_required
        ? tr('待更新')
        : state === 'failed'
          ? tr('更新失败')
          : '',
  };
}
export function acceptIntelligence(current: Intelligence | null, next: Intelligence) {
  return !(
    typeof current?.ai_state_revision === 'number' &&
    (typeof next.ai_state_revision !== 'number' ||
      next.ai_state_revision < current.ai_state_revision)
  );
}
export function generationPollDelay(value: Intelligence) {
  return isGenerating(value.ai_products?.minutes_map.job.state) ||
    isGenerating(value.ai_products?.title_summary.job.state)
    ? 1000
    : 15000;
}
