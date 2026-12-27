import { t as tr } from './i18n';
import type { Snapshot } from './api';
import { Download } from 'lucide-react';
import CopyTextButton from './CopyTextButton';
import { useRecordingContext } from './RecordingContext';
import { transcriptDocumentText } from './transcriptCopy';

type Props = {
  title: string;
  snapshot: Snapshot | null;
  plainText?: string;
  disabled: boolean;
  onExport?: (title: string, text: string) => void;
};
export default function TranscriptCopyButton({
  title,
  snapshot,
  plainText,
  disabled,
  onExport,
}: Props) {
  const { data } = useRecordingContext();
  const text = transcriptDocumentText(title, snapshot, data, plainText);
  return onExport ? (
    <button disabled={disabled || !text} onClick={() => onExport(title, text)}>
      <Download size={16} />
      {tr('导出文本稿')}
    </button>
  ) : (
    <CopyTextButton text={text} disabled={disabled || !text} label={tr('复制文本稿')} />
  );
}
