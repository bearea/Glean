import { t as tr } from './i18n';
import { WaveEnvelope } from './waveform';
import { microphone, Resampler, Packetizer, pcmBytes, wav, RATE } from './audio';
import type { Microphone } from './audio';
export type DictationState = {
  phase: 'connecting' | 'listening' | 'finishing' | 'done' | 'error' | 'cancelled';
  text: string;
  seconds: number;
  level: number;
  wave: number[];
  error: string;
  version: number;
  requestId?: string;
  logId?: string;
  asrState?: 'live' | 'delayed' | 'interrupted' | 'waiting';
  audio?: Blob;
  captureWarning?: string;
  captureDrain?: 'confirmed' | 'unconfirmed';
};
export class DictationSession {
  state: DictationState = {
    phase: 'connecting',
    text: '',
    seconds: 0,
    level: 0,
    wave: Array(90).fill(0),
    error: '',
    version: 0,
  };
  private context: AudioContext | null = null;
  private mic: Microphone | null = null;
  private socket: WebSocket | null = null;
  private draining = false;
  private networkFailed = false;
  private original: Int16Array[] = [];
  private pumping = false;
  private pumpTimer?: ReturnType<typeof setTimeout>;
  private upstreamReady = false;
  private abort = new AbortController();
  private closed = false;
  private stopping = false;
  private packets: ArrayBuffer[] = [];
  private packetizer: Packetizer | null = null;
  private samples = 0;
  private timer?: ReturnType<typeof setTimeout>;
  private cleaned: Promise<void> | null = null;
  constructor(
    private update: (state: DictationState) => void,
    private limitSeconds = 60,
    context?: AudioContext,
  ) {
    this.context = context || null;
  }
  private publish(value: Partial<DictationState>) {
    this.state = { ...this.state, ...value };
    this.update(this.state);
  }
  async start() {
    try {
      this.context = this.context || new AudioContext();
      await this.context.resume();
      if (this.closed) return;
      const resampler = new Resampler(this.context.sampleRate),
        wave = new WaveEnvelope(this.context.sampleRate, 90);
      this.packetizer = new Packetizer((pcm) => {
        if (!this.networkFailed) {
          this.packets.push(pcmBytes(pcm));
          this.pump();
        }
      });
      const mic = await microphone(
        this.context,
        (block) => {
          if (this.closed && !this.draining) return;
          try {
            let pcm = resampler.push(block);
            const remaining = Math.max(0, this.limitSeconds * RATE - this.samples);
            if (pcm.length > remaining) pcm = pcm.slice(0, remaining);
            this.samples += pcm.length;
            this.original.push(pcm);
            this.packetizer?.push(pcm);
            if (wave.push(block))
              this.publish({
                seconds: this.samples / RATE,
                wave: [...wave.history],
                level: wave.history.at(-1) || 0,
              });
            if (this.samples >= this.limitSeconds * RATE && this.state.phase === 'listening')
              void this.finish();
          } catch (e) {
            void this.fail(e);
          }
        },
        () => void this.fail(new Error(tr('麦克风已中断，已识别文字仍可保留'))),
        'dictation',
        undefined,
        undefined,
        {
          signal: this.abort.signal,
          onWarning: (message) => this.publish({ captureWarning: message }),
        },
      );
      if (this.closed) {
        await mic.stop();
        return;
      }
      this.mic = mic;
      await mic.pause();
      if (this.closed) return;
      const contextId = crypto.randomUUID();
      const created = {
        dictation_id: contextId,
        stream_url: '/api/asr/dictation/stream?context_id=' + encodeURIComponent(contextId),
        subprotocol: 'glean-dictation-v1',
      };
      if (this.closed) return;
      const url = new URL(created.stream_url, location.origin);
      if (url.host !== location.host) throw new Error(tr('语音连接必须属于当前站点'));
      url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
      const ws = (this.socket = new WebSocket(url, created.subprotocol || 'glean-dictation-v1'));
      ws.binaryType = 'arraybuffer';
      await new Promise<void>((resolve, reject) => {
        const timeout = setTimeout(() => reject(new Error(tr('语音连接超时，请重试'))), 10000);
        ws.onopen = () => {};
        ws.onmessage = (event) => {
          if (this.networkFailed || this.closed) return;
          try {
            const value = JSON.parse(event.data);
            if (value.type === 'open' && value.context_id === created.dictation_id) {
              clearTimeout(timeout);
              resolve();
            } else if (value.type === 'error') {
              clearTimeout(timeout);
              reject(new Error(value.message || tr('语音连接未成功')));
            }
          } catch {
            clearTimeout(timeout);
            reject(new Error(tr('语音连接响应无法读取')));
          }
        };
        ws.onerror = () => {
          clearTimeout(timeout);
          reject(new Error(tr('语音连接未成功，请重试')));
        };
        ws.onclose = () => {
          clearTimeout(timeout);
          reject(new Error(tr('语音连接已关闭，请重试')));
        };
      });
      if (this.closed) return;
      ws.onmessage = (event) => {
        if (this.networkFailed || this.closed) return;
        try {
          const value = JSON.parse(event.data);
          if (value.type === 'waiting') {
            this.publish(
              value.stage === 'final'
                ? { asrState: 'waiting', error: tr('仍在等待最终文字，可继续等待或取消') }
                : { asrState: 'delayed', error: tr('音频发送较慢，原音仍在采集') },
            );
            return;
          }
          if (value.type === 'error') {
            if (value.code === 'session_expired')
              void this.fail(new Error(value.message || tr('登录已失效')));
            else this.interrupt(value.message || value.error?.message || tr('语音识别暂不可用'));
            return;
          }
          if (
            value.type !== 'result' ||
            typeof value.text !== 'string' ||
            (value.context_id && value.context_id !== created.dictation_id)
          )
            return;
          this.publish({
            text: value.text,
            version: this.state.version + 1,
            requestId: value.request_id,
            logId: value.logid,
          });
          if (value.is_final && value.native_final === true) {
            this.closed = true;
            clearTimeout(this.timer);
            void this.cleanup().then(() => this.publish({ phase: 'done', level: 0 }));
          }
        } catch {
          this.publish({ error: tr('收到一条无法读取的结果，已忽略该条，语音识别继续') });
        }
      };
      ws.onclose = () => {
        if (!this.closed) this.interrupt(tr('语音连接中断，已识别文字仍可保留'));
      };
      ws.onerror = () => {
        if (!this.closed) this.interrupt(tr('语音网络异常，已识别文字仍可保留'));
      };
      this.upstreamReady = true;
      this.pump();
      await this.mic?.resume();
      if (!this.closed) this.publish({ phase: 'listening', asrState: 'live' });
    } catch (e) {
      if (!this.closed) await this.fail(e);
    }
  }
  private pump() {
    if (this.pumping || this.networkFailed || !this.upstreamReady) return;
    if (this.socket?.readyState !== WebSocket.OPEN) {
      this.interrupt(tr('语音连接已中断'));
      return;
    }
    clearTimeout(this.pumpTimer);
    this.pumpTimer = undefined;
    this.pumping = true;
    try {
      while (this.packets.length) {
        if (this.socket.bufferedAmount > 256 * 1024) {
          this.publish({ asrState: 'delayed' });
          this.pumpTimer = setTimeout(() => this.pump(), 100);
          return;
        }
        this.socket.send(this.packets[0]);
        this.packets.shift();
      }
      if (this.state.asrState === 'delayed') this.publish({ asrState: 'live' });
    } catch {
      this.interrupt(tr('语音发送失败'));
    } finally {
      this.pumping = false;
    }
  }
  private interrupt(message: string) {
    if (this.networkFailed || this.closed) return;
    this.networkFailed = true;
    clearTimeout(this.pumpTimer);
    clearTimeout(this.timer);
    this.socket?.close();
    this.packets = [];
    this.publish({ asrState: 'interrupted', error: message + tr('；原音继续录制，文字为暂稿') });
    if (this.stopping) void this.fail(new Error(message + tr('；可下载原音并保留暂稿')));
  }
  async finish() {
    if (this.closed || this.stopping) return;
    if (this.state.phase !== 'listening') {
      this.cancel();
      return;
    }
    this.stopping = true;
    this.publish({ phase: 'finishing', level: 0 });
    try {
      await this.mic?.stop();
      this.mic = null;
      this.packetizer?.flush();
      this.publish({ audio: wav(this.original) });
      if (this.networkFailed) {
        await this.fail(new Error(tr('实时识别已中断，可下载临时原音；文字为暂稿')));
        return;
      }
      while (this.packets.length && !this.networkFailed && !this.closed) {
        this.pump();
        await new Promise((resolve) => setTimeout(resolve, 25));
      }
      if (this.closed) return;
      if (this.networkFailed || this.socket?.readyState !== WebSocket.OPEN)
        throw new Error(tr('语音连接已中断'));
      this.socket.send(JSON.stringify({ type: 'finish' }));
      this.timer = setTimeout(
        () =>
          this.publish({
            asrState: 'waiting',
            error: tr('仍在等待真实最终文字，可继续等待或取消'),
          }),
        30000,
      );
    } catch (e) {
      await this.fail(e);
    }
  }

  cancel() {
    if (this.closed) {
      this.original = [];
      this.publish({ phase: 'cancelled', audio: undefined });
      return;
    }
    this.closed = true;
    this.abort.abort();
    clearTimeout(this.timer);
    if (this.socket?.readyState === WebSocket.OPEN)
      this.socket.send(JSON.stringify({ type: 'cancel' }));
    void this.cleanup();
    this.original = [];
    this.publish({ phase: 'cancelled', level: 0, audio: undefined });
  }
  async cancelCaptureWait() {
    if (!this.state.captureWarning) return;
    this.publish({ captureWarning: '', captureDrain: 'unconfirmed' });
    await this.fail(new Error(tr('已取消采集等待，仅保留已交付页面的临时原音；采集端未确认排空')));
  }
  private async fail(error: unknown) {
    if (this.closed) return;
    this.draining = true;
    this.closed = true;
    this.abort.abort();
    clearTimeout(this.timer);
    await this.cleanup();
    this.draining = false;
    if (this.original.length) this.publish({ audio: wav(this.original) });
    this.publish({
      phase: 'error',
      level: 0,
      error: error instanceof Error ? error.message : tr('语音输入未完成'),
    });
  }
  private cleanup() {
    clearTimeout(this.pumpTimer);
    if (this.cleaned) return this.cleaned;
    this.cleaned = (async () => {
      try {
        await this.mic?.stop();
      } catch {}
      this.mic = null;
      this.socket?.close();
      this.socket = null;
      try {
        await this.context?.close();
      } catch {}
      this.context = null;
      this.packets = [];
    })();
    return this.cleaned;
  }
}
