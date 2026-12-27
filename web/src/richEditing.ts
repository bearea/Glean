import { t as tr } from './i18n';
import type { RichDocumentData } from './illustratedDocument';
type EditableImage = {
  number: number;
  reference: string;
  caption: string;
  alt: string;
  url?: string;
};
export function imageMarker(number: number) {
  return tr('[[图片 {0}]]', number);
}
export function editableDocument(initial: RichDocumentData) {
  let text = initial.markdown;
  const images: EditableImage[] = initial.images.map((image, index) => ({
    number: index + 1,
    reference: 'glean-image:' + image.id,
    caption: image.caption || '',
    alt: image.alt || '',
    url: image.asset?.preview_url || image.asset?.url,
  }));
  for (const image of images)
    text = text.replace(
      new RegExp(
        '!\\[(?:[^\\]\\\\]|\\\\.)*\\]\\(glean-image:' +
          initial.images[image.number - 1].id +
          '(?:\\s+"(?:[^"\\\\]|\\\\.)*")?\\)',
        'g',
      ),
      imageMarker(image.number),
    );
  return { text, images };
}
export function expandImageMarkers(text: string, images: EditableImage[]) {
  return text.replace(/\[\[(?:图片|Image) (\d+)\]\]/g, (_, number) => {
    const image = images.find((i) => i.number === Number(number));
    if (!image) throw Error(tr('有图片标记未找到原图，请删除该标记或重新插入图片'));
    return (
      '![' +
      image.alt.replace(/\\/g, '\\\\').replace(/\]/g, '\\]') +
      '](' +
      image.reference +
      (image.caption
        ? ' "' + image.caption.replace(/\\/g, '\\\\').replace(/"/g, '\\"').replace(/\n/g, ' ') + '"'
        : '') +
      ')'
    );
  });
}
