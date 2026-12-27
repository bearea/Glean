import {
  AudioLines,
  LoaderCircle,
  Sparkles,
  CheckCircle2,
  CircleAlert,
  Clock3,
} from 'lucide-react';
import type { Recording } from './api';
import { recordingStatus } from './recordingStatus';
export default function StatusPill({
  record,
  activePhase,
}: {
  record: Recording;
  activePhase?: string;
}) {
  const { tone, label } = recordingStatus(record, activePhase),
    Icon = {
      recording: AudioLines,
      asr: LoaderCircle,
      ai: Sparkles,
      ready: CheckCircle2,
      warning: CircleAlert,
      neutral: Clock3,
    }[tone];
  return (
    <span className={'record-pill status-pill tone-' + tone}>
      <Icon size={12} className={tone === 'asr' ? 'spin' : ''} />
      {label}
    </span>
  );
}
