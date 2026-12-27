import { t as tr, serverMessage } from './i18n';
import {
  STREAM_AUDIO_PROTOCOL,
  archivedAudio,
  audioPacket,
  matchesReceipt,
  type AudioReceipt,
} from './streamAudio';
import { LatestFrame } from './latestFrame';
import {
  ScreenAwakeController,
  browserScreenAwakeEnvironment,
  readScreenAwakePreference,
  saveScreenAwakePreference,
} from './screenAwake';
import type { ScreenAwakeState } from './screenAwake';
import { WaveEnvelope } from './waveform';
import { PcmJournal } from './pcmJournal';
import { claimCapture } from './captureLease';
import { acquireCapture, requiresMixedPreparation, setCaptureSourceMuted } from './captureSources';
import type { CaptureMode, CaptureSources, MixedCapturePreparation } from './captureSources';
import { awaitLocalAudioWrite, recovery } from './recovery';
import { recordingErrorMeta, RecordingTransportError } from './recordingError';
import type { RecordingErrorMeta } from './recordingError';
import { api, request, newer, ApiError } from './api';
import type { Snapshot } from './api';
import type { Microphone } from './audio';
import {
  RATE,
  Resampler,
  Packetizer,
  pcmBytes,
  wav,
  decodeAudio,
  microphone,
  PACKET_SAMPLES,
} from './audio';
export type Phase = 'preparing' | 'recording' | 'paused' | 'finishing' | 'completed' | 'error';
const LOCAL_AUDIO_INCOMPLETE = tr(
  '已保存的原音分块暂不可读取；目前仅可下载可用片段，完整原音仍待恢复，请勿关闭页面',
);
export type LiveState = {
  recordOnly?: boolean;
  screenAwake?: ScreenAwakeState;
  wave?: number[];
  mode?: CaptureMode;
  mixedPreparation?: MixedCapturePreparation['stage'];
  sourceLevels?: number[];
  sourceMuted?: boolean[];
  surface?: string;
  folderName?: string;
  phase: Phase;
  id: string | null;
  title: string;
  snapshot: Snapshot | null;
  seconds: number;
  level: number;
  progress: number | null;
  error: string;
  errorMeta?: RecordingErrorMeta;
  audio: Blob | null;
  audioComplete?: boolean;
  pauseReason?: 'background' | 'capture';
  completionNotice?: string;
  recoveryState?: 'uploading' | 'processing' | 'failed' | 'completed';
  captureWarning?: string;
  captureDrain?: 'confirmed' | 'unconfirmed';
  audioSyncStage?: 'checking' | 'uploading' | 'cleanup' | 'failed';
  audioSyncError?: string;
  synced: boolean;
  syncing: boolean;
  asrState?: 'connecting' | 'live' | 'delayed' | 'interrupted' | 'waiting' | 'completed';
};
export class RecordingSession {
  state: LiveState;
  private snapshotFrame = new LatestFrame<Snapshot>((snapshot) => this.publish({ snapshot }));
  private screenAwake: ScreenAwakeController | null = null;
  private captureRelease: (() => void) | null = null;
  private inputAbort = new AbortController();
  private mixedPreparation: {
    controller: AbortController;
    share?: () => void;
  } | null = null;
  private sources: CaptureSources | null = null;
  private context: AudioContext | null = null;
  private socket: WebSocket | null = null;
  private streamUrl = '';
  private socketEpoch = 0;
  private transportReady = true;
  private reconnectTask: Promise<void> | null = null;
  private cancelConnect: (() => void) | null = null;
  private memoryQueue: ArrayBuffer[] = [];
  private mic: Microphone | null = null;
  private draining = false;
  private networkFailed = false;
  private journal: PcmJournal | null = null;
  private sendCursor = 1;
  private pumping = false;
  private pumpTimer?: ReturnType<typeof setTimeout>;
  private storageFailed = false;
  private captureWaitCancelled = false;
  private inputRelease: Promise<void> | null = null;
  private failurePreservation: Promise<void> | null = null;
  private pendingAudioSave: Promise<unknown> | null = null;
  private audioSyncTask: Promise<void> | null = null;
  private cancelled = false;
  private pausePending = false;
  private pauseTask: Promise<void> | null = null;
  private captureUnavailable = false;
  private recoveryAbort = new AbortController();
  private recoveryTask: Promise<void> | null = null;
  private recoveryTimer?: ReturnType<typeof setTimeout>;
  private recoveryWake: (() => void) | null = null;
  private finishRequested = false;
  private chunks: Int16Array[] = [];
  private packetizer: Packetizer;
  private samples = 0;
  private sentPackets = 0;
  private sentSamples = 0;
  private streamArchive = false;
  private archiveEligible = true;
  private archiveFailure?: string;
  private archiveReceipt: AudioReceipt | null = null;
  private archiveWake: (() => void) | null = null;
  private archiveTimer?: ReturnType<typeof setTimeout>;
  private lastMeterPublish = -Infinity;
  private paused = false;
  private stopped = false;
  private finalTimer?: ReturnType<typeof setTimeout>;
  private fileTimer?: ReturnType<typeof setTimeout>;
  private fileWake: (() => void) | null = null;
  private localUrl?: string;
  constructor(
    title: string,
    private owner: string,
    private update: (state: LiveState) => void,
    private expired?: () => void,
    private folder?: { id: string; name: string },
    private readonly recordOnly = false,
  ) {
    for (const name of ['first-audio', 'last-audio', 'first-text', 'final', 'finish', 'first-dom'])
      performance.clearMarks('glean:' + name);
    this.state = {
      folderName: folder?.name,
      recordOnly,
      phase: 'preparing',
      id: null,
      title,
      snapshot: null,
      seconds: 0,
      level: 0,
      progress: null,
      error: '',
      audio: null,
      synced: false,
      syncing: false,
    };
    this.packetizer = new Packetizer((pcm) => {
      if (this.state.id && typeof indexedDB !== 'undefined') {
        this.journal ||= new PcmJournal(this.owner, this.state.id, this.state.title);
        this.journal.append(pcmBytes(pcm));
        void this.journal.settled().catch(() => {
          if (!this.storageFailed) {
            this.storageFailed = true;
            void this.fail(tr('本地原音保存失败，录音已停止；请下载已有原音，勿关闭页面'));
          }
        });
        // A slow backup transaction must not starve the live ASR connection.
        if (!this.recordOnly) void this.pump();
        return;
      }
      if (this.recordOnly || this.networkFailed) return;
      if (!this.transportReady) {
        this.memoryQueue.push(pcmBytes(pcm));
        return;
      }
      this.sendPcm(pcmBytes(pcm));
    });
  }
  private sendPcm(data: ArrayBuffer) {
    if (this.socket?.readyState !== WebSocket.OPEN)
      throw new RecordingTransportError(
        tr('实时识别连接已断开'),
        recordingErrorMeta('socket_closed', {
          code: 'client_socket_closed',
          stage: 'audio_send',
        }),
      );
    if (!this.sentPackets++) performance.mark('glean:first-audio');
    performance.clearMarks('glean:last-audio');
    performance.mark('glean:last-audio');
    this.socket.send(
      this.streamArchive ? audioPacket(data, this.sentPackets, this.sentSamples) : data,
    );
    this.sentSamples += data.byteLength / 2;
  }
  private async pump() {
    if (this.pumping || this.networkFailed || !this.transportReady || !this.journal) return;
    clearTimeout(this.pumpTimer);
    this.pumpTimer = undefined;
    this.pumping = true;
    const epoch = this.socketEpoch;
    try {
      while (
        this.sendCursor <= this.journal.count &&
        !this.networkFailed &&
        this.transportReady &&
        epoch === this.socketEpoch
      ) {
        if (this.socket?.readyState !== WebSocket.OPEN) {
          this.interruptAsr(tr('实时识别连接已断开'));
          break;
        }
        // The browser queue is a pacing watermark, never an interruption limit.
        if (this.socket.bufferedAmount > 256 * 1024) {
          if (this.state.asrState !== 'delayed') this.publish({ asrState: 'delayed' });
          this.pumpTimer = setTimeout(() => void this.pump(), 100);
          break;
        }
        const data = await this.journal.packet(this.sendCursor);
        if (this.networkFailed || this.cancelled || epoch !== this.socketEpoch) break;
        this.sendPcm(data);
        this.sendCursor++;
      }
      if (
        !this.networkFailed &&
        this.sendCursor > this.journal.count &&
        this.state.asrState === 'delayed'
      )
        this.publish({ asrState: 'live' });
    } catch (error) {
      if (epoch === this.socketEpoch && !this.storageFailed) this.interruptAsr(errorMessage(error));
    } finally {
      this.pumping = false;
      if (epoch !== this.socketEpoch && this.transportReady && !this.networkFailed)
        void this.pump();
    }
  }
  private interruptAsr(message: string, errorMeta = recordingErrorMeta('socket_closed')) {
    this.snapshotFrame.flush();
    if (this.networkFailed || this.cancelled || this.state.phase === 'completed') return;
    this.networkFailed = true;
    clearTimeout(this.finalTimer);
    clearTimeout(this.pumpTimer);
    this.socket?.close();
    this.publish({
      asrState: 'interrupted',
      error: message + tr('；实时识别已中断，原音录制继续，已有文字为暂稿'),
      errorMeta,
    });
    if (this.stopped && this.finishRequested) void this.completeInterrupted();
  }
  private async drainTransport() {
    if (!this.journal) return;
    while (
      !this.networkFailed &&
      !this.cancelled &&
      !this.storageFailed &&
      this.sendCursor <= this.journal.count
    ) {
      await this.pump();
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
  }
  private publish(value: Partial<LiveState>) {
    if (value.phase && ['paused', 'finishing', 'completed', 'error'].includes(value.phase))
      this.screenAwake?.setRecording(false);
    this.state = { ...this.state, ...value };
    this.update(this.state);
  }
  private accept(pcm: Int16Array, level = this.state.level) {
    if (!this.state.id || typeof indexedDB === 'undefined') this.chunks.push(pcm);
    this.samples += pcm.length;
    if (
      this.state.id &&
      typeof indexedDB === 'undefined' &&
      this.samples * 2 > 4 * 1024 * 1024 &&
      !this.storageFailed
    ) {
      this.storageFailed = true;
      void this.fail(
        tr('当前浏览器无法持久保存原音，内存保全空间已用尽；录音已停止，请下载已有原音'),
      );
    }
    // Keep capture/transport synchronous. Only meter-driven React updates are
    // limited; snapshots and lifecycle/error publications remain immediate.
    this.state = { ...this.state, seconds: this.samples / RATE, level };
    const now = performance.now();
    if (now - this.lastMeterPublish >= 1000 / 15) {
      this.lastMeterPublish = now;
      this.publish({});
    }
    this.packetizer.push(pcm);
  }
  shareMixedCapture() {
    this.mixedPreparation?.share?.();
  }
  cancelMixedPreparation() {
    this.mixedPreparation?.controller.abort();
  }
  cancelPreparation() {
    if (this.state.phase !== 'preparing') return;
    this.cancel();
    this.publish({ phase: 'error', error: tr('已取消录音准备') });
  }
  private async prepareCapture(mode: CaptureMode, audioReady: Promise<void>) {
    const twoSteps = mode === 'mix' && requiresMixedPreparation();
    const preparation: NonNullable<RecordingSession['mixedPreparation']> = {
      controller: new AbortController(),
    };
    if (twoSteps) this.mixedPreparation = preparation;
    const abort = () => preparation.controller.abort();
    this.inputAbort.signal.addEventListener('abort', abort, { once: true });
    if (this.inputAbort.signal.aborted) abort();
    const prepare = twoSteps
      ? (state: MixedCapturePreparation) => {
          preparation.share = state.stage === 'ready' ? state.share : undefined;
          this.publish({ mixedPreparation: state.stage });
        }
      : undefined;
    try {
      const [sources] = await Promise.all([
        acquireCapture(mode, preparation.controller.signal, prepare),
        audioReady,
      ]);
      return sources;
    } catch (error) {
      abort();
      throw error;
    } finally {
      this.inputAbort.signal.removeEventListener('abort', abort);
      if (twoSteps) {
        this.mixedPreparation = null;
        this.publish({ mixedPreparation: undefined });
      }
    }
  }
  async start(file?: File, mode: CaptureMode = 'mic') {
    try {
      // AudioContext.resume is initiated in the user's click gesture (Safari requirement).
      if (!file) {
        this.captureRelease = claimCapture('recording');
        this.publish({ mode });
      }
      this.context = new AudioContext();
      const resumed = this.context.resume();
      if (!file) {
        this.screenAwake = new ScreenAwakeController(
          browserScreenAwakeEnvironment(),
          readScreenAwakePreference(),
          (screenAwake) => this.publish({ screenAwake }),
        );
        this.publish({ screenAwake: this.screenAwake.state });
        this.screenAwake.setRecording(true);
      }
      if (!file) {
        const sources = await this.prepareCapture(mode, resumed);
        if (this.stopped) {
          sources.stop();
          return;
        }
        this.sources = sources;
        this.publish({ surface: sources.surface });
        if (this.paused) this.pauseForBackground();
      } else await resumed;
      if (this.stopped) {
        this.sources?.stop();
        return;
      }
      let filePcm: Int16Array | null = null;
      if (file) {
        this.publish({ progress: 0 });
        filePcm = await decodeAudio(file, this.context);
      }
      if (this.stopped) return;
      const record = await api.create(
        this.state.title,
        file ? undefined : this.folder?.id,
        'live_recording',
        undefined,
        this.recordOnly,
      );
      if (!file && this.folder && record.folder_id !== this.folder.id)
        throw new Error(tr('目标文件夹未能确认，尚未开始采集。请稍后重试，或选择未分类重试。'));
      if (this.stopped) return;
      this.publish({ id: record.recording_id });
      if (this.recordOnly) {
        this.publish({ phase: this.paused ? 'paused' : 'recording' });
        if (this.paused) {
          this.sources?.stop();
          this.sources = null;
          this.captureUnavailable = true;
          return;
        }
        await this.openMicrophone(mode);
        if (this.paused && !this.stopped) await this.mic?.pause();
        if (this.stopped) await this.releaseInput();
        return;
      }
      const url = new URL(record.stream_url, location.origin);
      url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
      if (url.host !== location.host) throw new Error(tr('录音连接地址必须与当前站点一致'));
      // Opt in to full normalized snapshots without duplicated provider history.
      // Legacy servers may ignore this query and return the compatible full result.
      const capabilities = await request<{
        stream_result_views?: string[];
        stream_audio_protocols?: string[];
      }>('/api/asr/capabilities').catch((error) => {
        if (error instanceof ApiError && error.status === 401) throw error;
        return {} as {
          stream_result_views?: string[];
          stream_audio_protocols?: string[];
        };
      });
      if (this.stopped) return;
      url.searchParams.set(
        'result_view',
        capabilities.stream_result_views?.includes('live_v2') ? 'live_v2' : 'normalized_v1',
      );
      this.streamArchive = !!capabilities.stream_audio_protocols?.includes(STREAM_AUDIO_PROTOCOL);
      if (this.streamArchive) url.searchParams.set('audio_protocol', STREAM_AUDIO_PROTOCOL);
      this.streamUrl = url.toString();
      const ws = (this.socket = new WebSocket(url, 'glean-asr-simple-v1'));
      ws.binaryType = 'arraybuffer';
      await new Promise<void>((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error(tr('连接超时，请检查网络后重试'))), 15000);
        ws.onopen = () => {
          if (!this.streamArchive) {
            clearTimeout(timer);
            resolve();
          }
        };
        if (this.streamArchive)
          ws.onmessage = (event) => {
            try {
              const message = JSON.parse(event.data);
              if (message.type === 'open' && message.recording_id === this.state.id) {
                this.streamArchive = message.audio_protocol === STREAM_AUDIO_PROTOCOL;
                clearTimeout(timer);
                resolve();
              } else if (message.type === 'error') {
                clearTimeout(timer);
                reject(new Error(serverMessage(message.message) || tr('录音服务暂不可用')));
              }
            } catch {}
          };
        ws.onerror = () => {
          clearTimeout(timer);
          reject(new Error(tr('无法连接录音服务，请重新登录或稍后重试')));
        };
      });
      this.attachSocket(ws, this.socketEpoch);
      if (this.stopped) {
        ws.close();
        return;
      }
      this.publish({
        phase: this.paused ? 'paused' : 'recording',
        asrState: 'live',
      });
      if (filePcm) {
        // File decoding succeeded; no live microphone is requested.
        const pcm = filePcm;
        void this.context.close();
        this.context = null;
        let offset = 0,
          next = performance.now();
        while (offset < pcm.length && !this.stopped) {
          await new Promise<void>((resolve) => {
            this.fileWake = resolve;
            this.fileTimer = setTimeout(resolve, Math.max(0, next - performance.now()));
          });
          this.fileWake = null;
          if (this.stopped) break;
          if (this.paused) {
            next = performance.now() + 150;
            continue;
          }
          const chunk = pcm.slice(offset, offset + PACKET_SAMPLES);
          this.accept(chunk);
          offset += chunk.length;
          let square = 0;
          for (const value of chunk) square += (value / 32768) ** 2;
          this.publish({
            progress: offset / pcm.length,
            level: Math.min(1, Math.sqrt(square / chunk.length) * 4),
          });
          next = Math.max(next + (chunk.length / RATE) * 1000, performance.now());
        }
        if (!this.stopped) this.finish();
      } else {
        // An actual capture interruption while preparing remains paused.
        // Visibility alone never interrupts recording.
        if (this.paused) {
          this.sources?.stop();
          this.sources = null;
          this.captureUnavailable = true;
          return;
        }
        await this.openMicrophone(mode);
        if (this.paused && !this.stopped) await this.mic?.pause();
        if (this.stopped) await this.releaseInput();
      }
    } catch (e) {
      void this.fail(errorMessage(e), e instanceof RecordingTransportError ? e.meta : undefined);
      if (e instanceof ApiError && e.status === 401) this.expired?.();
    }
  }
  private attachSocket(ws: WebSocket, epoch: number) {
    ws.onmessage = (event) => {
      if (
        epoch !== this.socketEpoch ||
        this.cancelled ||
        this.networkFailed ||
        this.state.phase === 'error'
      )
        return;
      try {
        const message = JSON.parse(event.data);
        if (message.type === 'audio_saved' && message.recording_id === this.state.id) {
          if (matchesReceipt(message, this.sentPackets, this.samples) && this.archiveEligible)
            this.archiveReceipt = message;
          this.archiveWake?.();
          return;
        }
        if (message.type === 'audio_pending' && message.recording_id === this.state.id) {
          this.archiveEligible = false;
          this.archiveFailure = message.code;
          this.archiveWake?.();
          return;
        }
        if (message.type === 'warning') {
          this.publish({
            error: serverMessage(message.message) || tr('文字保存暂不可用，识别仍继续，请保留原音'),
          });
          return;
        }
        if (message.type === 'result') {
          if (
            message.recording_id !== this.state.id ||
            !Number.isSafeInteger(message.version) ||
            message.version < 1 ||
            typeof message.text !== 'string' ||
            !Array.isArray(message.utterances) ||
            typeof message.is_final !== 'boolean'
          ) {
            this.publish({
              error: tr('收到一条无效结果，已忽略该条，实时识别继续'),
            });
            return;
          }
          const snapshot = newer(this.snapshotFrame.pending || this.state.snapshot, message);
          if (snapshot.is_final && !this.stopped) {
            this.interruptAsr(tr('识别在用户结束录音前意外结束'));
            return;
          }
          if (snapshot.text && !performance.getEntriesByName('glean:first-text').length)
            performance.mark('glean:first-text');
          if (snapshot.is_final) performance.mark('glean:final');
          this.state = { ...this.state, snapshot };
          this.snapshotFrame.push(snapshot, snapshot.is_final);
          if (snapshot.is_final) {
            clearTimeout(this.finalTimer);
            void this.releaseInput().catch(() => {});
            this.stopped = true;
            this.publish({
              phase: 'completed',
              asrState: 'completed',
              error: '',
              completionNotice:
                this.state.captureDrain === 'unconfirmed'
                  ? this.coverageNotice(tr('录音已结束，原音保留'))
                  : '',
              level: 0,
            });
            void this.syncAudio();
          }
        } else if (message.type === 'waiting')
          this.publish(
            message.stage === 'final'
              ? {
                  asrState: 'waiting',
                  error: tr('仍在等待真实最终结果，可继续等待或保留暂稿后结束等待'),
                }
              : { asrState: 'delayed' },
          );
        else if (message.type === 'error') {
          if (message.code === 'session_expired') {
            void this.fail(message.message, recordingErrorMeta('server', message));
            this.expired?.();
          } else
            this.interruptAsr(
              serverMessage(message.message) || tr('识别中断'),
              recordingErrorMeta('server', message),
            );
        }
      } catch {
        this.publish({
          error: tr('收到一条无法读取的结果，已忽略该条，实时识别继续'),
        });
      }
    };
    ws.onerror = () => {
      if (epoch !== this.socketEpoch) return;
      this.interruptAsr(
        tr('网络连接中断，已有文字保留'),
        recordingErrorMeta('socket_error', {
          code: 'client_socket_error',
          stage: 'transport',
        }),
      );
    };
    ws.onclose = () => {
      if (epoch === this.socketEpoch) this.archiveWake?.();
      if (
        epoch === this.socketEpoch &&
        !this.cancelled &&
        !['completed', 'error'].includes(this.state.phase) &&
        !this.state.snapshot?.is_final
      )
        this.interruptAsr(
          tr('识别连接已结束，尚未收到最终结果'),
          recordingErrorMeta('socket_closed', {
            code: 'client_socket_closed',
            stage: 'transport',
          }),
        );
    };
  }

  private async openMicrophone(mode: CaptureMode) {
    const context = this.context!;
    const resampler = new Resampler(context.sampleRate),
      wave = new WaveEnvelope(context.sampleRate, 90);
    this.mic = await microphone(
      context,
      (input) => {
        if ((this.paused && !this.draining) || (this.stopped && !this.draining)) return;
        try {
          if (wave.push(input)) this.state = { ...this.state, wave: [...wave.history] };
          let square = 0;
          for (const value of input) square += value * value;
          this.accept(resampler.push(input), Math.min(1, Math.sqrt(square / input.length) * 4));
        } catch (e) {
          void this.fail(
            errorMessage(e),
            e instanceof RecordingTransportError ? e.meta : undefined,
          );
        }
      },
      () => {
        if (this.stopped || this.cancelled) return;
        if (mode !== 'mic') {
          this.publish({ error: tr('共享音频来源已中断，正在保存已有原音和文字') });
          void this.finish();
          return;
        }
        this.captureUnavailable = true;
        this.paused = true;
        this.publish({
          phase: 'paused',
          pauseReason: 'capture',
          captureDrain: 'unconfirmed',
          level: 0,
          error: tr('音频来源已中断，已采集原音保留；可点击继续重新开启麦克风，或结束并保存'),
        });
      },
      'recording',
      this.sources || undefined,
      (sourceLevels) => {
        if (!this.stopped) this.publish({ sourceLevels });
      },
      {
        signal: this.inputAbort.signal,
        onWarning: (message) => this.publish({ captureWarning: message }),
        onInterrupted: () => this.pauseForBackground('capture'),
      },
    );
  }
  setScreenAwakeEnabled(enabled: boolean) {
    saveScreenAwakePreference(enabled);
    this.screenAwake?.setEnabled(enabled);
  }
  pauseForBackground(reason: 'background' | 'capture' = 'capture') {
    if (this.stopped || this.cancelled) return;
    this.screenAwake?.setRecording(false);
    if (this.state.phase === 'preparing') {
      this.paused = true;
      this.sources?.stop();
      this.sources = null;
      this.captureUnavailable = true;
      this.publish({
        pauseReason: reason,
        level: 0,
        completionNotice: tr('已暂停，请保持页面在前台并点击继续；仅保留实际采集到的内容'),
      });
      return;
    }
    if (this.state.phase === 'paused' && this.paused && !this.pausePending) {
      this.publish({ pauseReason: reason });
      return;
    }
    if (this.state.phase !== 'recording' && !(this.pausePending && this.state.phase === 'paused'))
      return;
    // Publish the intent immediately. Browser freezing may delay the actual ACK.
    this.paused = true;
    this.draining = true;
    this.publish({
      phase: 'paused',
      pauseReason: reason,
      level: 0,
      completionNotice: tr('已暂停，请保持页面在前台并点击继续；仅保留实际采集到的内容'),
    });
    const task = (async () => {
      try {
        await this.mic?.pause();
        this.packetizer.flush();
      } catch (e) {
        if (!this.stopped) this.publish({ error: errorMessage(e) });
      } finally {
        if (!this.stopped) this.draining = false;
      }
    })();
    this.pauseTask = task;
    void task.finally(() => {
      if (this.pauseTask === task) this.pauseTask = null;
    });
  }
  /** Explicit user retry only. Every new upstream gets a fresh identity; original PCM is never replayed. */
  retryRealtime() {
    if (this.stopped || this.cancelled || this.paused || this.reconnectTask) return;
    void this.reconnectRealtime();
  }
  private reconnectRealtime() {
    if (this.recordOnly) return;
    if (this.reconnectTask) return this.reconnectTask;
    this.packetizer.flush();
    const offset = (this.samples / RATE) * 1000;
    // ASR recovery skips missing PCM by design; preserve the whole local original.
    this.archiveEligible = false;
    this.streamArchive = false;
    const epoch = ++this.socketEpoch;
    this.cancelConnect?.();
    this.transportReady = false;
    this.networkFailed = false;
    clearTimeout(this.pumpTimer);
    clearTimeout(this.finalTimer);
    this.sendCursor = (this.journal?.count || 0) + 1;
    this.memoryQueue = [];
    const previous = this.socket;
    this.socket = null;
    previous?.close();
    this.publish({
      asrState: 'connecting',
      error: '',
      completionNotice: tr('正在恢复实时转写'),
    });
    const task = (async () => {
      try {
        if (!this.streamUrl) throw new Error(tr('录音连接地址暂不可用'));
        const url = new URL(this.streamUrl);
        url.searchParams.delete('audio_protocol');
        const segment = crypto.randomUUID();
        url.searchParams.set('resume', '1');
        url.searchParams.set('segment_id', segment);
        url.searchParams.set('offset_ms', String(offset));
        const ws = (this.socket = new WebSocket(url, 'glean-asr-simple-v1'));
        ws.binaryType = 'arraybuffer';
        await new Promise<void>((resolve, reject) => {
          let settled = false;
          const finish = (error?: Error) => {
            if (settled) return;
            settled = true;
            clearTimeout(timer);
            if (this.cancelConnect === abort) this.cancelConnect = null;
            error ? reject(error) : resolve();
          };
          const abort = () => finish(new Error(tr('恢复已取消')));
          const timer = setTimeout(() => finish(new Error(tr('实时连接暂未恢复'))), 15000);
          this.cancelConnect = abort;
          ws.onmessage = (event) => {
            if (epoch !== this.socketEpoch || this.cancelled) return;
            try {
              const m = JSON.parse(event.data);
              if (
                m.type === 'ready' &&
                m.recording_id === this.state.id &&
                m.segment_id === segment
              )
                finish();
              else if (m.type === 'error') {
                if (m.code === 'session_expired') {
                  void this.fail(
                    serverMessage(m.message) || tr('登录已失效'),
                    recordingErrorMeta('server', m),
                  );
                  this.expired?.();
                }
                finish(new Error(serverMessage(m.message) || tr('实时连接暂未恢复')));
              }
            } catch {}
          };
          ws.onerror = () => finish(new Error(tr('实时连接暂未恢复')));
          ws.onclose = () => finish(new Error(tr('实时连接暂未恢复')));
        });
        if (epoch !== this.socketEpoch || this.cancelled) return;
        this.attachSocket(ws, epoch);
        this.transportReady = true;
        this.publish({ asrState: 'live', error: '', completionNotice: '' });
        const queued = this.memoryQueue;
        this.memoryQueue = [];
        for (const pcm of queued) this.sendPcm(pcm);
        void this.pump();
      } catch (e) {
        if (epoch !== this.socketEpoch || this.cancelled) return;
        this.networkFailed = true;
        this.transportReady = false;
        this.socket?.close();
        this.publish({
          asrState: 'interrupted',
          error: '',
          completionNotice: tr('实时连接暂未恢复，原音继续保存；可点击重试实时连接'),
        });
      }
    })();
    this.reconnectTask = task;
    void task.finally(() => {
      if (this.reconnectTask === task) this.reconnectTask = null;
    });
    return task;
  }
  toggleSourceMute(index: number) {
    if (
      this.stopped ||
      this.cancelled ||
      this.captureUnavailable ||
      !['recording', 'paused'].includes(this.state.phase) ||
      !this.sources
    )
      return;
    const muted = [...(this.state.sourceMuted || [false, false])];
    if (!setCaptureSourceMuted(this.sources, index, !muted[index])) return;
    muted[index] = !muted[index];
    const sourceLevels = [...(this.state.sourceLevels || [0, 0])];
    sourceLevels[index] = 0;
    this.publish({ sourceMuted: muted, sourceLevels });
  }
  async togglePause() {
    if (!['recording', 'paused'].includes(this.state.phase) || this.pausePending || this.stopped)
      return;
    this.pausePending = true;
    try {
      if (!this.paused) {
        this.screenAwake?.setRecording(false);
        await this.mic?.pause();
        if (this.stopped) return;
        this.paused = true;
        this.packetizer.flush();
        this.publish({ phase: 'paused', level: 0 });
      } else {
        // Initiate AudioContext.resume before any await to preserve user activation.
        const needsInput =
          this.captureUnavailable || !this.context || this.context.state === 'closed';
        if (!this.context || this.context.state === 'closed') this.context = new AudioContext();
        const resumed = this.context.resume();
        this.screenAwake?.setRecording(true);
        if (needsInput) {
          this.captureUnavailable = true;
          this.sources?.stop();
          this.sources = null;
          this.mic = null;
          const sources = await this.prepareCapture(this.state.mode || 'mic', resumed);
          if (this.stopped) {
            sources.stop();
            return;
          }
          this.sources = sources;
          await this.openMicrophone(this.state.mode || 'mic');
          this.captureUnavailable = false;
        } else await resumed;
        await this.pauseTask;
        if (this.stopped) return;
        // Hidden pages may still capture normally. Renew only a failed/closed transport.
        if (this.networkFailed || this.socket?.readyState !== WebSocket.OPEN)
          void this.reconnectRealtime();
        await this.mic?.resume();
        if (this.stopped) return;
        this.paused = false;
        this.draining = false;
        this.publish({
          phase: 'recording',
          pauseReason: undefined,
          completionNotice:
            this.state.asrState === 'connecting'
              ? tr('正在恢复实时转写')
              : this.networkFailed
                ? tr('原音继续保存，可重试实时连接')
                : this.state.captureDrain === 'unconfirmed'
                  ? tr('正在继续录制；此前采集曾中断，可能缺少尚未交付的尾音，仅覆盖实际采集内容')
                  : '',
          error: '',
        });
      }
    } catch (e) {
      if (!this.stopped) {
        if (this.captureUnavailable) {
          this.sources?.stop();
          this.sources = null;
        }
        this.paused = true;
        this.publish({
          phase: 'paused',
          error: errorMessage(e) + tr('；已有原音保留，可重试继续或结束并保存'),
        });
      }
    } finally {
      this.pausePending = false;
    }
  }
  async finish() {
    if (this.stopped || !['recording', 'paused'].includes(this.state.phase)) return;
    this.cancelMixedPreparation();
    this.finishRequested = true;
    if (this.reconnectTask) {
      this.socketEpoch++;
      this.cancelConnect?.();
      this.networkFailed = true;
      this.transportReady = false;
      this.socket?.close();
    }
    this.stopped = true;
    this.draining = true;
    this.publish({ phase: 'finishing', level: 0 });
    try {
      try {
        await this.releaseInput();
      } catch (e) {
        this.networkFailed = true;
        this.publish({
          captureDrain: 'unconfirmed',
          completionNotice: tr('仅保留已交付页面的原音，采集端未确认排空，可能缺少尾音'),
        });
      }
      this.draining = false;
      if (this.state.phase === 'error' || this.cancelled) return;
      this.packetizer.flush();
      if (this.recordOnly) {
        if (!this.samples) throw Error(tr('未检测到音频。请检查设备，再试一次。'));
        if (this.journal) await this.journal.settled();
        if (this.cancelled || this.storageFailed) return;
        await this.syncAudio();
        if (!this.cancelled) this.publish({ phase: 'completed', level: 0 });
        return;
      }
      await this.drainTransport();
      if (this.cancelled || this.storageFailed) return;
      if (this.networkFailed) {
        await this.completeInterrupted();
        return;
      }
      if (this.socket?.readyState !== WebSocket.OPEN) {
        this.interruptAsr(tr('最终结果前连接已断开，已保存现有文字'));
        await this.completeInterrupted();
        return;
      }
      performance.mark('glean:finish');
      this.socket.send(
        JSON.stringify({
          type: 'finish',
          ...(this.streamArchive ? { packets: this.sentPackets, samples: this.samples } : {}),
        }),
      );
      void this.syncAudio();
      this.finalTimer = setTimeout(() => {
        if (!this.state.snapshot?.is_final)
          this.publish({
            asrState: 'waiting',
            error: tr('仍在等待真实最终结果，可继续等待或保留暂稿后结束等待'),
          });
      }, 60000);
    } catch (e) {
      this.draining = false;
      void this.fail(errorMessage(e), e instanceof RecordingTransportError ? e.meta : undefined);
    }
  }
  cancel() {
    this.screenAwake?.dispose();
    this.inputAbort.abort();
    this.archiveWake?.();
    clearTimeout(this.archiveTimer);
    this.snapshotFrame.cancel();
    this.cancelled = true;
    this.socketEpoch++;
    this.cancelConnect?.();
    this.recoveryAbort.abort();
    if (this.recoveryWake && typeof document !== 'undefined')
      document.removeEventListener('visibilitychange', this.recoveryWake);
    this.recoveryWake = null;
    this.stopped = true;
    clearTimeout(this.recoveryTimer);
    clearTimeout(this.finalTimer);
    clearTimeout(this.pumpTimer);
    void this.releaseInput().catch(() => {});
    if (!this.networkFailed && this.socket?.readyState === WebSocket.OPEN)
      this.socket.send(JSON.stringify({ type: 'cancel' }));
    this.socket?.close();
    this.socket = null;
  }
  private releaseInput(): Promise<void> {
    this.screenAwake?.dispose();
    if (this.inputRelease) return this.inputRelease;
    this.inputRelease = this.releaseInputOnce().finally(() => {
      this.inputRelease = null;
    });
    return this.inputRelease;
  }
  private async releaseInputOnce() {
    const mic = this.mic;
    this.mic = null;
    let failure: unknown;
    try {
      if (mic) {
        await mic.stop();
        if (!this.captureWaitCancelled && this.state.captureDrain !== 'unconfirmed')
          this.publish({ captureDrain: 'confirmed' });
      }
    } catch (e) {
      failure = e;
      this.publish({ captureDrain: 'unconfirmed' });
    }
    this.publish({ captureWarning: '' });
    this.sources?.stop();
    this.sources = null;
    this.captureRelease?.();
    this.captureRelease = null;
    clearTimeout(this.fileTimer);
    this.fileWake?.();
    this.fileWake = null;
    if (this.context) {
      void this.context.close().catch(() => {});
      this.context = null;
    }
    if (failure) throw failure;
  }
  private fail(message: string, errorMeta = recordingErrorMeta('capture')): Promise<void> {
    if (this.cancelled || this.state.phase === 'completed') return Promise.resolve();
    if (this.failurePreservation) return this.failurePreservation;
    this.stopped = true;
    this.draining = true;
    this.networkFailed = true;
    this.socketEpoch++;
    this.cancelConnect?.();
    if (!this.mic) this.inputAbort.abort();
    clearTimeout(this.finalTimer);
    const syncInFlight = this.state.syncing;
    const pendingSave = this.pendingAudioSave;
    this.publish({ phase: 'error', error: message, errorMeta, level: 0 });
    clearTimeout(this.pumpTimer);
    this.socket?.close();
    this.failurePreservation = (async () => {
      try {
        await this.releaseInput();
      } catch {
        /* Preserve delivered PCM even if the worklet barrier times out. */
      }
      this.draining = false;
      this.packetizer.flush();
      if (this.samples) {
        if (syncInFlight) await this.annotatePendingAudio(pendingSave);
        else await this.syncAudio();
      }
    })();
    return this.failurePreservation;
  }
  async cancelCaptureWait() {
    if (!this.state.captureWarning) return;
    this.captureWaitCancelled = true;
    this.publish({ captureWarning: '', captureDrain: 'unconfirmed' });
    this.inputAbort.abort();
    this.finishRequested = true;
    this.stopped = true;
    this.networkFailed = true;
    this.publish({
      completionNotice: tr('仅保留已交付页面的原音；采集端未确认排空，可能缺少尾音'),
    });
    try {
      await this.releaseInput();
    } catch {}
    await this.completeInterrupted();
  }
  async endWaiting() {
    this.finishRequested = true;
    this.networkFailed = true;
    this.socket?.close();
    await this.completeInterrupted();
  }
  async completeInterrupted() {
    if (this.recoveryTask || this.cancelled || !this.finishRequested) return this.recoveryTask;
    const task = this.recoverInterruptedOnce();
    this.recoveryTask = task;
    try {
      await task;
    } finally {
      if (this.recoveryTask === task) this.recoveryTask = null;
    }
  }
  private async recoverInterruptedOnce() {
    clearTimeout(this.finalTimer);
    this.networkFailed = true;
    this.socket?.close();
    try {
      if (this.inputRelease)
        try {
          await this.inputRelease;
        } catch {}
      if (this.cancelled) return;
      this.draining = false;
      this.packetizer.flush();
      this.publish({
        phase: 'completed',
        recoveryState: 'uploading',
        completionNotice: this.coverageNotice(tr('录音已结束，正在保存实际采集的原音')),
      });
      await this.syncAudio();
      if (this.cancelled) return;
      if (!this.state.synced) throw new Error(tr('原音尚未同步，请重试保存或下载原音'));
      this.publish({
        recoveryState: 'completed',
        asrState: 'interrupted',
        error: '',
        completionNotice: this.coverageNotice(tr('录音已结束，原音和现有文字已保存')),
      });
    } catch (e) {
      if (this.cancelled) return;
      this.publish({
        phase: 'completed',
        recoveryState: 'failed',
        error: errorMessage(e),
        completionNotice: tr('录音已结束，已有原音和暂稿保留；可重试保存或下载原音'),
      });
      if (e instanceof ApiError && e.status === 401) this.expired?.();
    }
  }
  private coverageNotice(message: string) {
    return (
      message +
      tr('；仅覆盖实际采集内容') +
      (this.state.captureDrain === 'unconfirmed'
        ? tr('，采集端未确认排空，可能缺少尾音')
        : tr('，缺失的后台声音无法补回'))
    );
  }
  private async pollRecovery() {
    if (this.cancelled || !this.state.id) return;
    if (typeof document !== 'undefined' && document.hidden) {
      if (!this.recoveryWake) {
        this.recoveryWake = () => {
          if (document.hidden) return;
          document.removeEventListener('visibilitychange', this.recoveryWake!);
          this.recoveryWake = null;
          void this.pollRecovery();
        };
        document.addEventListener('visibilitychange', this.recoveryWake);
      }
      return;
    }
    try {
      const job = await request<{ status: string }>(
        `/api/asr/recordings/${encodeURIComponent(this.state.id)}/file-transcription`,
      );
      if (this.cancelled) return;
      if (job.status === 'failed')
        throw new Error(tr('文件补全未完成，原音和暂稿保留，请显式重试'));
      if (job.status === 'completed') {
        const record = await api.get(this.state.id);
        if (this.cancelled) return;
        if (!record.latest_result?.is_final)
          throw new Error(tr('文件最终文字尚不可读取，请稍后重试'));
        this.publish({
          snapshot: record.latest_result,
          recoveryState: 'completed',
          asrState: 'completed',
          error: '',
          completionNotice: this.coverageNotice(
            tr('原音已保存，文件转写已完成；纪要状态请查看 AI 纪要'),
          ),
        });
        return;
      }
      this.recoveryTimer = setTimeout(() => void this.pollRecovery(), 2500);
    } catch (e) {
      if (this.cancelled) return;
      this.publish({ recoveryState: 'failed', error: errorMessage(e) });
      if (e instanceof ApiError && e.status === 401) this.expired?.();
    }
  }
  async preserveAndClose() {
    this.screenAwake?.dispose();
    if (this.mic || this.inputRelease) {
      this.captureWaitCancelled = true;
      this.publish({
        captureDrain: 'unconfirmed',
        captureWarning: '',
        error:
          this.state.error ||
          tr('账号或录音上下文已结束，仅保留已交付页面的原音；采集端未确认排空'),
      });
      this.inputAbort.abort();
    }
    this.socketEpoch++;
    this.cancelConnect?.();
    this.networkFailed = true;
    clearTimeout(this.pumpTimer);
    clearTimeout(this.finalTimer);
    this.socket?.close();
    this.stopped = true;
    this.draining = true;
    try {
      await this.releaseInput();
    } catch {
      /* Keep every frame already delivered. */
    }
    this.draining = false;
    this.packetizer.flush();
    if (this.samples && this.state.id && !this.state.synced) {
      const audio = await this.localAudio();
      this.publish({ audio });
      if (this.state.audioComplete === false) {
        this.cancel();
        throw new Error(tr('完整原音暂不可读取，请先下载可用片段并等待本地存储恢复'));
      }
      await recovery.save(this.owner, this.state.id, this.state.title, audio, 'audio', {
        error: this.state.error,
        errorMeta: this.state.errorMeta,
      });
    }
    this.cancel();
  }
  private async localAudio() {
    const audio = this.journal ? await this.journal.audio() : wav(this.chunks);
    const complete = !this.journal || this.journal.audioComplete;
    this.publish({
      audioComplete: complete,
      ...(!complete ? { error: LOCAL_AUDIO_INCOMPLETE } : {}),
    });
    return audio;
  }
  async syncAudio() {
    if (this.audioSyncTask) return this.audioSyncTask;
    const task = this.syncAudioOnce();
    this.audioSyncTask = task;
    try {
      await task;
    } finally {
      if (this.audioSyncTask === task) this.audioSyncTask = null;
    }
  }
  private async syncAudioOnce() {
    // An error can arrive while finish is already awaiting the same barrier.
    // Never freeze a partial WAV while any capture stop is still in flight.
    if (this.inputRelease) {
      try {
        await this.inputRelease;
      } catch {
        /* Keep delivered frames. */
      }
    }
    if (!this.samples || !this.state.id || this.state.synced) return;
    if (this.state.syncing) {
      // A provider failure may arrive after finish saved the audio and started
      // uploading it. Annotate that same pending row, without rebuilding audio
      // or starting another upload. Wait for the original local save first.
      if (this.state.error) {
        await this.annotatePendingAudio(this.pendingAudioSave);
      }
      return;
    }
    const retrying = this.state.audioSyncStage === 'failed';
    this.publish({
      syncing: true,
      audioSyncStage: 'checking',
      audioSyncError: undefined,
    });
    try {
      let saved = false;
      if ((this.streamArchive && this.finishRequested) || retrying) {
        if (
          this.archiveEligible &&
          !this.networkFailed &&
          !this.archiveReceipt &&
          this.socket?.readyState === WebSocket.OPEN
        ) {
          await new Promise<void>((resolve) => {
            const done = () => {
              clearTimeout(this.archiveTimer);
              this.archiveWake = null;
              resolve();
            };
            this.archiveWake = done;
            this.archiveTimer = setTimeout(done, 10000);
          });
        }
        if (this.cancelled) return;
        saved =
          this.archiveEligible &&
          matchesReceipt(this.archiveReceipt, this.sentPackets, this.samples);
        if (!saved) {
          try {
            const status = await api.audioStatus(this.state.id);
            saved =
              status.stored &&
              (matchesReceipt(status.manifest, this.sentPackets, this.samples) ||
                (!!this.state.audio &&
                  this.state.audioComplete !== false &&
                  (await archivedAudio(this.state.audio, status))));
          } catch (e) {
            if (e instanceof ApiError && e.status === 401) throw e;
          }
        }
        if (this.cancelled) return;
      }
      if (!saved) {
        const audio =
          this.state.audio && this.state.audioComplete !== false
            ? this.state.audio
            : await this.localAudio();
        if (this.state.audioComplete === false) {
          this.publish({ audio, audioSyncStage: 'failed' });
          return;
        }
        this.publish({ audio });
        this.pendingAudioSave = recovery.save(
          this.owner,
          this.state.id,
          this.state.title,
          audio,
          'audio',
          { error: this.state.error, errorMeta: this.state.errorMeta },
        );
        await awaitLocalAudioWrite(this.pendingAudioSave);
        if (this.cancelled) return;
        if (this.archiveFailure === 'audio_quota_exceeded') {
          this.archiveFailure = undefined;
          throw new Error(tr('账号原音空间不足，原音已保留在本机'));
        }
        this.publish({ audioSyncStage: 'uploading' });
        await api.upload(this.state.id, audio, this.recoveryAbort.signal);
      }
      if (this.cancelled) return;
      this.publish({
        synced: true,
        audioSyncStage: 'checking',
        ...(this.state.error === LOCAL_AUDIO_INCOMPLETE ? { error: '' } : {}),
      });
      try {
        await awaitLocalAudioWrite(recovery.markSynced(this.owner, this.state.id));
        this.publish({ audioSyncStage: undefined });
      } catch {
        this.publish({
          completionNotice: tr('云端原音已保存，本机备份状态更新待重试'),
        });
      }
    } catch (e) {
      if (this.cancelled) return;
      this.publish({
        audioSyncStage: 'failed',
        audioSyncError: errorMessage(e),
      });
      if (e instanceof ApiError && e.status === 401) this.expired?.();
    } finally {
      this.pendingAudioSave = null;
      this.publish({ syncing: false });
    }
  }
  private async annotatePendingAudio(pendingSave: Promise<unknown> | null) {
    try {
      await pendingSave;
      if (this.state.id)
        await recovery.annotate(this.owner, this.state.id, {
          error: this.state.error,
          errorMeta: this.state.errorMeta,
        });
    } catch {
      /* The existing audio sync path owns persistence failures. */
    }
  }
  setTitle(title: string) {
    if (title !== this.state.title) this.publish({ title });
  }
  ownerId() {
    return this.owner;
  }
  audioUrl() {
    if (this.state.synced && this.state.id)
      return `/api/asr/recordings/${encodeURIComponent(this.state.id)}/audio`;
    if (!this.localUrl && this.state.audio) this.localUrl = URL.createObjectURL(this.state.audio);
    return this.localUrl;
  }
  dispose() {
    this.cancel();
    if (this.localUrl) URL.revokeObjectURL(this.localUrl);
  }
}
export function errorMessage(e: unknown) {
  if (e instanceof DOMException && ['NotAllowedError', 'PermissionDeniedError'].includes(e.name))
    return tr('麦克风权限未开启，请在浏览器地址栏允许麦克风后重试');
  if (e instanceof DOMException && e.name === 'NotFoundError')
    return tr('未找到可用麦克风，请连接设备后重试');
  return e instanceof Error ? e.message : tr('操作未完成，请重试');
}
