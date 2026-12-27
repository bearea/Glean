import { t as tr } from './i18n';
import { Mic, MicOff, Monitor, Volume2, VolumeX } from 'lucide-react';
import type { MixedCapturePreparation } from './captureSources';

const preparationMessage: Record<MixedCapturePreparation['stage'], string> = {
  microphone: tr('正在接通麦克风，请确认授权'),
  ready: tr('麦克风已接通，尚未保存或上传声音'),
  sharing: tr('麦克风已接通，请选择共享来源。声音尚未保存或上传'),
};

export function MixedCaptureControls({
  stage,
  share,
  cancel,
}: {
  stage: MixedCapturePreparation['stage'];
  share: () => void;
  cancel: () => void;
}) {
  return (
    <div className="mixed-capture-controls">
      <p role="status">{preparationMessage[stage]}</p>
      <button type="button" className="button" disabled={stage !== 'ready'} onClick={share}>
        {tr('选择共享来源并开始')}
      </button>
      <button type="button" className="button light" onClick={cancel}>
        {tr('取消准备')}
      </button>
    </div>
  );
}

export default function RecordingSources({
  muted = [],
  levels = [],
  phase,
  toggle,
}: {
  muted?: boolean[];
  levels?: number[];
  phase: string;
  toggle: (index: number) => void;
}) {
  const note =
    phase === 'paused'
      ? tr('已暂停录音 · 保留各音源开关状态')
      : phase === 'preparing'
        ? tr('正在连接声音来源')
        : phase === 'finishing'
          ? tr('正在保存录音')
          : muted[0] && muted[1]
            ? tr('两路输入均已关闭 · 录音计时继续')
            : muted[1]
              ? tr('麦克风已关闭 · 仅录入电脑音频')
              : muted[0]
                ? tr('电脑音频已关闭 · 仅录入麦克风')
                : tr('两路声音正在录入');
  return (
    <div className="recording-sources" aria-label={tr('声音输入')}>
      <div className="recording-source-row">
        {[tr('电脑音频'), tr('麦克风')].map((label, index) => {
          const off = !!muted[index];
          const Icon = index === 0 ? Monitor : Mic;
          const Status = index === 0 ? (off ? VolumeX : Volume2) : off ? MicOff : Mic;
          const level =
            off || phase !== 'recording' ? 0 : Math.max(0, Math.min(1, levels[index] || 0));
          return (
            <button
              key={label}
              type="button"
              className="recording-source"
              aria-label={(off ? tr('恢复') : tr('关闭')) + label + tr('输入')}
              aria-pressed={off}
              disabled={!['recording', 'paused'].includes(phase)}
              onClick={() => toggle(index)}
            >
              <Icon size={18} aria-hidden="true" />
              <span>{label}</span>
              <span
                className="recording-source-meter"
                role="meter"
                aria-label={label + tr('输入音量')}
                aria-valuemin={0}
                aria-valuemax={1}
                aria-valuenow={level}
              >
                <i style={{ transform: `scaleX(${level})` }} />
              </span>
              <span className="recording-source-state">
                {off
                  ? tr('已关闭')
                  : phase === 'paused'
                    ? tr('已暂停')
                    : phase === 'preparing'
                      ? tr('连接中')
                      : phase === 'finishing'
                        ? tr('保存中')
                        : tr('输入中')}
              </span>
              <Status className="recording-source-status" size={18} aria-hidden="true" />
            </button>
          );
        })}
      </div>
      <div className="recording-source-note" role="status">
        {note}
      </div>
    </div>
  );
}
