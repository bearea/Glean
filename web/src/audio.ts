import { t as tr } from './i18n';
import { acquireCapture } from './captureSources';
import type { CaptureSources } from './captureSources';
import { claimCapture } from './captureLease';
export const RATE = 16000;
export const PACKET_SAMPLES = 2400;

/** Area-average resampling preserves a continuous phase across callback boundaries. */
export class Resampler {
  private area = 0;
  private filled = 0;
  private readonly width: number;
  constructor(inputRate: number) {
    if (!Number.isFinite(inputRate) || inputRate < RATE) throw new Error(tr('不支持此采样率'));
    this.width = inputRate / RATE;
  }
  push(input: Float32Array): Int16Array {
    const output: number[] = [];
    for (const sample of input) {
      let remaining = 1;
      while (remaining > 1e-9) {
        const n = Math.min(remaining, this.width - this.filled);
        this.area += sample * n;
        this.filled += n;
        remaining -= n;
        if (this.filled >= this.width - 1e-9) {
          output.push(Math.round(Math.max(-1, Math.min(1, this.area / this.width)) * 32767));
          this.area = 0;
          this.filled = 0;
        }
      }
    }
    return Int16Array.from(output);
  }
}
export class Packetizer {
  private pending = new Int16Array(PACKET_SAMPLES);
  private used = 0;
  constructor(private emit: (pcm: Int16Array) => void) {}
  push(samples: Int16Array) {
    let offset = 0;
    while (offset < samples.length) {
      const n = Math.min(samples.length - offset, PACKET_SAMPLES - this.used);
      this.pending.set(samples.subarray(offset, offset + n), this.used);
      offset += n;
      this.used += n;
      if (this.used === PACKET_SAMPLES) {
        this.emit(this.pending);
        this.pending = new Int16Array(PACKET_SAMPLES);
        this.used = 0;
      }
    }
  }
  flush() {
    if (this.used) {
      this.emit(this.pending.slice(0, this.used));
      this.used = 0;
    }
  }
}
export function pcmBytes(pcm: Int16Array): ArrayBuffer {
  const buffer = new ArrayBuffer(pcm.length * 2),
    view = new DataView(buffer);
  for (let i = 0; i < pcm.length; i++) view.setInt16(i * 2, pcm[i], true);
  return buffer;
}
export function wav(chunks: Int16Array[]): Blob {
  const samples = chunks.reduce((sum, chunk) => sum + chunk.length, 0);
  const header = new ArrayBuffer(44),
    v = new DataView(header);
  const str = (at: number, s: string) =>
    [...s].forEach((c, i) => v.setUint8(at + i, c.charCodeAt(0)));
  str(0, 'RIFF');
  v.setUint32(4, 36 + samples * 2, true);
  str(8, 'WAVE');
  str(12, 'fmt ');
  v.setUint32(16, 16, true);
  v.setUint16(20, 1, true);
  v.setUint16(22, 1, true);
  v.setUint32(24, RATE, true);
  v.setUint32(28, RATE * 2, true);
  v.setUint16(32, 2, true);
  v.setUint16(34, 16, true);
  str(36, 'data');
  v.setUint32(40, samples * 2, true);
  return new Blob([header, ...chunks.map(pcmBytes)], { type: 'audio/wav' });
}
export async function decodeAudio(file: File, context: AudioContext): Promise<Int16Array> {
  if (file.size > 160 * 1024 * 1024) throw new Error(tr('请选择小于 160MB 的音频文件'));
  const audio = await context.decodeAudioData(await file.arrayBuffer());
  if (audio.duration > 3600) throw new Error(tr('当前支持 1 小时以内的音频，请先分割文件'));
  const mono = new Float32Array(audio.length);
  for (let c = 0; c < audio.numberOfChannels; c++) {
    const channel = audio.getChannelData(c);
    for (let i = 0; i < mono.length; i++) mono[i] += channel[i] / audio.numberOfChannels;
  }
  return new Resampler(audio.sampleRate).push(mono);
}
export type Microphone = {
  pause: () => Promise<void>;
  resume: () => Promise<void>;
  stop: () => Promise<void>;
};
export type CaptureWaitOptions = {
  signal?: AbortSignal;
  onWarning?: (message: string) => void;
  onInterrupted?: () => void;
};
export async function microphone(
  context: AudioContext,
  onSamples: (samples: Float32Array) => void,
  onEnded: () => void,
  purpose = 'recording',
  prepared?: CaptureSources,
  onLevels?: (levels: number[]) => void,
  options: CaptureWaitOptions = {},
) {
  if (!navigator.mediaDevices?.getUserMedia)
    throw new Error(tr('当前浏览器无法录音，请使用 HTTPS 下的 Safari 或 Chrome'));
  const release = prepared ? () => {} : claimCapture(purpose);
  let allocated: CaptureSources | undefined;
  const nodes: AudioNode[] = [];
  try {
    const inputs = (allocated = prepared || (await acquireCapture('mic', options.signal)));
    if (
      inputs.streams.some((stream) =>
        stream.getAudioTracks().some((track) => track.readyState !== 'live'),
      )
    )
      throw new Error(tr('音频来源已断开，请重新选择'));
    await context.audioWorklet.addModule('/capture-worklet.js');
    if (options.signal?.aborted) throw new DOMException(tr('音频采集已取消'), 'AbortError');
    if (
      inputs.streams.some((stream) =>
        stream.getAudioTracks().some((track) => track.readyState !== 'live'),
      )
    )
      throw new Error(tr('音频来源已断开，请重新选择'));

    const capture = new AudioWorkletNode(context, 'glean-capture');
    const silent = context.createGain();
    silent.gain.value = 0;
    type Command = 'pause' | 'resume' | 'stop';
    type Pending = {
      type: Command;
      warned: boolean;
      promise: Promise<void>;
      resolve: () => void;
      reject: (error: Error) => void;
      timer: ReturnType<typeof setTimeout>;
    };
    const acknowledgements = new Map<number, Pending>();
    let sequence = 0,
      closed = false;
    let terminalFailure: Error | undefined;
    let levelsTimer: ReturnType<typeof setInterval> | undefined;
    const cleanup = (error = new Error(tr('音频采集已关闭'))) => {
      if (closed) return;
      closed = true;
      for (const pending of acknowledgements.values()) {
        clearTimeout(pending.timer);
        pending.reject(error);
      }
      acknowledgements.clear();
      capture.port.onmessage = null;
      capture.port.close?.();
      clearInterval(levelsTimer);
      context.removeEventListener?.('statechange', contextChanged);
      capture.removeEventListener?.('processorerror', processorFailed);
      options.signal?.removeEventListener('abort', cancelled);
      for (const stream of inputs.streams)
        for (const track of stream.getTracks()) track.onended = null;
      nodes.forEach((node) => node.disconnect());
      capture.disconnect();
      silent.disconnect();
      inputs.stop();
      release();
    };
    const cancelled = () => cleanup(new DOMException(tr('音频采集已取消'), 'AbortError'));
    const contextChanged = () => {
      if (context.state !== 'running' && context.state !== 'closed') options.onInterrupted?.();
      if (context.state === 'closed') {
        terminalFailure = new Error(tr('音频上下文已关闭，请保留已采集原音'));
        cleanup(terminalFailure);
        onEnded();
      }
    };
    const trackEnded = () => {
      terminalFailure = new Error(tr('音频来源已断开，请保留已采集原音'));
      cleanup(terminalFailure);
      onEnded();
    };
    const processorFailed = () => {
      terminalFailure = new Error(tr('音频采集处理器已失败，请保留已采集原音'));
      cleanup(terminalFailure);
      onEnded();
    };
    capture.port.onmessage = (event) => {
      if (closed) return;
      if (event.data instanceof ArrayBuffer) onSamples(new Float32Array(event.data));
      else if (event.data?.type === 'drained') {
        const pending = acknowledgements.get(event.data.id);
        if (pending) {
          clearTimeout(pending.timer);
          acknowledgements.delete(event.data.id);
          pending.resolve();
          if (pending.warned && ![...acknowledgements.values()].some((value) => value.warned))
            options.onWarning?.('');
        }
      }
    };
    const command = (type: Command): Promise<void> => {
      if (closed) return Promise.reject(new Error(tr('音频采集已关闭，请重新开启麦克风')));
      if (context.state === 'closed') {
        contextChanged();
        return Promise.reject(new Error(tr('音频上下文已关闭，请保留已采集原音')));
      }
      if (
        inputs.streams.some((stream) =>
          stream.getAudioTracks().some((track) => track.readyState === 'ended'),
        )
      ) {
        trackEnded();
        return Promise.reject(new Error(tr('音频来源已断开，请保留已采集原音')));
      }
      // Repeated UI requests share a barrier, bounding pending commands to three.
      for (const pending of acknowledgements.values())
        if (pending.type === type) return pending.promise;
      const id = ++sequence;
      let resolve!: () => void, reject!: (error: Error) => void;
      const promise = new Promise<void>((yes, no) => {
        resolve = yes;
        reject = no;
      });
      const timer = setTimeout(() => {
        if (!acknowledgements.has(id) || closed) return;
        if (context.state === 'closed') {
          contextChanged();
          return;
        }
        if (
          inputs.streams.some((stream) =>
            stream.getAudioTracks().some((track) => track.readyState === 'ended'),
          )
        ) {
          trackEnded();
          return;
        }
        // Wall-clock lateness cannot distinguish a busy UI thread from failed
        // capture. Keep the PCM handler and barrier alive until ack or explicit
        // cancellation/source closure; never manufacture a successful drain.
        acknowledgements.get(id)!.warned = true;
        options.onWarning?.(tr('正在等待音频采集确认，已采集原音保留；可继续等待或取消'));
      }, 3000);
      acknowledgements.set(id, { type, warned: false, promise, resolve, reject, timer });
      try {
        capture.port.postMessage({ type, id });
      } catch (error) {
        cleanup(error instanceof Error ? error : new Error(tr('音频采集通道已关闭')));
      }
      return promise;
    };
    const analysers: AnalyserNode[] = [];
    for (const stream of inputs.streams) {
      const source = context.createMediaStreamSource(stream);
      const gain = context.createGain();
      gain.gain.value = inputs.mode === 'mix' ? 0.5 : 1;
      source.connect(gain);
      gain.connect(capture);
      nodes.push(source, gain);
      if (onLevels) {
        const analyser = context.createAnalyser();
        analyser.fftSize = 256;
        source.connect(analyser);
        nodes.push(analyser);
        analysers.push(analyser);
      }
    }
    levelsTimer = onLevels
      ? setInterval(
          () =>
            onLevels(
              analysers.map((analyser) => {
                const samples = new Float32Array(analyser.fftSize);
                analyser.getFloatTimeDomainData(samples);
                return Math.min(
                  1,
                  Math.sqrt(samples.reduce((sum, v) => sum + v * v, 0) / samples.length) * 4,
                );
              }),
            ),
          150,
        )
      : undefined;
    capture.connect(silent);
    silent.connect(context.destination);
    for (const stream of inputs.streams)
      for (const track of stream.getTracks()) track.onended = trackEnded;
    context.addEventListener?.('statechange', contextChanged);
    capture.addEventListener?.('processorerror', processorFailed);
    options.signal?.addEventListener('abort', cancelled, { once: true });
    if (options.signal?.aborted) cancelled();
    return {
      pause: () => command('pause'),
      resume: async () => {
        // Start resume in the user's gesture, before awaiting the Worklet barrier.
        await context.resume();
        if (context.state !== 'running')
          throw new Error(tr('麦克风尚未恢复，请保持前台后重试继续'));
        await command('resume');
      },
      stop: async () => {
        if (closed) {
          if (terminalFailure) throw terminalFailure;
          return;
        }
        try {
          const barrier = command('stop');
          if (['suspended', 'interrupted'].includes(context.state)) {
            void context.resume().catch(() => {});
          }
          await barrier;
        } finally {
          cleanup();
        }
      },
    } satisfies Microphone;
  } catch (e) {
    nodes.forEach((node) => node.disconnect());
    allocated?.stop();
    release();
    throw e;
  }
}
