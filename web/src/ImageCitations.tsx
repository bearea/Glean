import { t as tr } from './i18n';
import { Image as ImageIcon } from 'lucide-react';
export type ImageSourceBinding = {
  document_revision?: number;
  image_manifest?: Record<string, string>;
};
export default function ImageCitations({
  text,
  recordingId,
  source,
}: {
  text: string;
  recordingId: string;
  source?: ImageSourceBinding;
}) {
  return (
    <>
      {text.split(/([\[［]图\s*\d+[\]］])/g).map((part, index) => {
        const match = /^[\[［]图\s*(\d+)[\]］]$/.exec(part);
        return match ? (
          <button
            key={index}
            className="image-source-citation"
            aria-label={tr('查看图{0}来源', match[1])}
            onClick={() =>
              window.dispatchEvent(
                new CustomEvent('glean:open-image', {
                  detail: {
                    recordingId,
                    number: Number(match[1]),
                    revision: source?.document_revision,
                    analysisIds: source?.image_manifest,
                  },
                }),
              )
            }
          >
            <ImageIcon size={12} />
            {tr('图')} {match[1]}
          </button>
        ) : (
          part
        );
      })}
    </>
  );
}
