import { t as tr } from './i18n';
import { request } from './api';
export type ImageAsset = {
  id: string;
  sha256: string;
  url: string;
  preview_url?: string;
  mime: string;
  width: number;
  height: number;
  filename: string;
  size: number;
};
export type ImageAnalysis = {
  ocr_text: string;
  description: string;
  uncertainties: string[];
  model?: string;
  prompt_version?: string;
};
export type RichImage = {
  type: 'image';
  id: string;
  number: number;
  asset: ImageAsset | null;
  alt: string;
  caption: string;
  state: 'pending' | 'running' | 'ready' | 'failed';
  analysis?: ImageAnalysis | null;
  analysis_id?: string;
  error?: string;
};
export type RichNode = {
  type?: 'text' | 'image';
  id?: string;
  text?: string;
  tag?: string;
  children?: RichNode[];
  href?: string;
  start?: number;
  colspan?: number;
  rowspan?: number;
};
export type RichDocumentData = {
  schema_version: 1;
  source_id?: string;
  source_kind?: string;
  revision: number;
  analysis_revision: number;
  blocks: RichNode[];
  images: RichImage[];
  markdown: string;
  state: 'processing' | 'ready' | 'partial';
  coverage: { total: number; ready: number; pending: number; failed: number; complete: boolean };
  warnings: { image_id: string; code: string; message: string }[];
  original_filename?: string;
};
export type RichPreview = {
  preview_id: string;
  document: RichDocumentData;
  filename: string;
  expires_at: number;
};
export const documentPath = (id: string) =>
  `/api/asr/recordings/${encodeURIComponent(id)}/document`;
export function plainRichText(document: RichDocumentData) {
  let text = document.markdown;
  for (const image of document.images) {
    const marker = new RegExp(
      '!\\[(?:[^\\]\\\\]|\\\\.)*\\]\\(glean-image:' +
        image.id +
        '(?:\\s+"(?:[^"\\\\]|\\\\.)*")?\\)',
      'g',
    );
    text = text.replace(
      marker,
      tr(
        '[图 {0}{1}]',
        image.number || document.images.indexOf(image) + 1,
        image.caption || image.alt ? ' · ' + (image.caption || image.alt) : '',
      ),
    );
  }
  return text;
}
export async function uploadImage(file: File, signal?: AbortSignal) {
  return request<ImageAsset>(
    '/api/asr/image-assets?' + new URLSearchParams({ filename: file.name }),
    { method: 'POST', body: file, signal },
  );
}
