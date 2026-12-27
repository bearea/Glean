import { t as tr } from './i18n';
import { api, request, ApiError } from './api';
import type { Recording } from './api';
import { awaitLocalAudioWrite, recovery } from './recovery';
export type ImportProgress = {
  phase:
    | 'preparing'
    | 'checking'
    | 'saving'
    | 'uploading'
    | 'queued'
    | 'submitting'
    | 'processing'
    | 'completed'
    | 'failed';
  progress: number;
  recordingId: string | null;
  title: string;
  error: string;
  file: Blob;
  uploaded: boolean;
};
export class FileImport {
  state: ImportProgress;
  private abort = new AbortController();
  private xhr: XMLHttpRequest | null = null;
  private preserved = false;
  private starting = false;
  private timer?: ReturnType<typeof setTimeout>;
  constructor(
    file: Blob,
    title: string,
    private owner: string,
    private update: (state: ImportProgress) => void,
    private completed: (record: Recording) => void,
    private unauthorized: () => void,
    recordingId: string | null = null,
  ) {
    this.state = {
      phase: 'preparing',
      progress: 0,
      recordingId,
      title,
      error: '',
      file,
      uploaded: false,
    };
    this.preserved = !!recordingId;
  }
  private publish(value: Partial<ImportProgress>) {
    this.state = { ...this.state, ...value };
    this.update(this.state);
  }
  async start() {
    if (this.starting || this.abort.signal.aborted) return;
    this.starting = true;
    try {
      this.publish({ phase: 'preparing', error: '' });
      if (this.state.file.size > 512 * 1024 * 1024)
        throw new Error(tr('请选择 512MB 以内的音频文件'));
      if (!this.state.recordingId) {
        const record = await api.create(
          this.state.title,
          undefined,
          'audio_import',
          AbortSignal.any([this.abort.signal, AbortSignal.timeout(15000)]),
        );
        if (this.abort.signal.aborted) return;
        this.publish({ recordingId: record.recording_id });
      }
      const id = this.state.recordingId!;
      if (!this.preserved) {
        let timeout: ReturnType<typeof setTimeout> | undefined;
        try {
          await Promise.race([
            recovery.save(this.owner, id, this.state.title, this.state.file, 'file'),
            new Promise<never>((_, reject) => {
              timeout = setTimeout(
                () => reject(new Error(tr('本机原音保存未响应；请保留原文件后重试'))),
                15000,
              );
            }),
          ]);
          this.preserved = true;
        } finally {
          clearTimeout(timeout);
        }
      }
      if (this.abort.signal.aborted) return;
      {
        this.publish({ phase: 'checking' });
        const record = await api.get(
          id,
          AbortSignal.any([this.abort.signal, AbortSignal.timeout(10000)]),
        );
        if (this.abort.signal.aborted) return;
        if (!record.audio_stored && !record.has_audio) this.publish({ uploaded: false });
        if (record.audio_stored || record.has_audio) {
          this.publish({ uploaded: true, progress: 1 });
          await awaitLocalAudioWrite(recovery.markSynced(this.owner, id));
          if (record.status === 'completed') {
            this.publish({ phase: 'completed' });
            this.completed(record);
            return;
          }
          if (record.status === 'file_processing') {
            this.publish({ phase: 'processing' });
            void this.poll();
            return;
          }
        }
      }
      if (this.abort.signal.aborted) return;
      if (!this.state.uploaded) {
        this.publish({ phase: 'uploading', progress: 0, error: '' });
        await new Promise<void>((resolve, reject) => {
          const xhr = (this.xhr = new XMLHttpRequest());
          xhr.open('PUT', `/api/asr/recordings/${encodeURIComponent(id)}/file`);
          xhr.setRequestHeader('Content-Type', this.state.file.type || 'application/octet-stream');
          let stalled: ReturnType<typeof setTimeout>;
          const arm = (ms: number) => {
            clearTimeout(stalled);
            stalled = setTimeout(() => {
              reject(new Error(tr('上传长时间没有响应，本机原音保留，请检查网络后重试')));
              xhr.abort();
            }, ms);
          };
          const done = (error?: unknown) => {
            clearTimeout(stalled);
            error ? reject(error) : resolve();
          };
          arm(60000);
          xhr.upload.onprogress = (event) => {
            arm(60000);
            if (event.lengthComputable && event.total > 0)
              this.publish({ progress: event.loaded / event.total });
          };
          xhr.upload.onload = () => {
            this.publish({ phase: 'saving', progress: 1 });
            arm(120000);
          };
          xhr.onload = () => {
            if (xhr.status >= 200 && xhr.status < 300) done();
            else {
              let body;
              try {
                body = JSON.parse(xhr.responseText);
              } catch {}
              done(
                new ApiError(
                  xhr.status,
                  body?.error?.message ||
                    body?.error?.code ||
                    tr('文件上传失败，请保留原文件后重试'),
                ),
              );
            }
          };
          xhr.onerror = () => done(new Error(tr('文件上传连接中断，请重试')));
          xhr.onabort = () => done(new DOMException(tr('已停止上传'), 'AbortError'));
          try {
            xhr.send(this.state.file);
          } catch (error) {
            done(error);
          }
        });
        this.publish({ uploaded: true, progress: 1 });
        await awaitLocalAudioWrite(recovery.markSynced(this.owner, id));
      }
      if (this.abort.signal.aborted) return;
      this.publish({ phase: 'submitting' });
      await request(`/api/asr/recordings/${encodeURIComponent(id)}/file-transcription`, {
        method: 'POST',
        signal: AbortSignal.any([this.abort.signal, AbortSignal.timeout(15000)]),
      });
      this.publish({ phase: 'queued', error: '' });
      void this.poll();
    } catch (e) {
      if (this.abort.signal.aborted) return;
      this.publish({
        phase: 'failed',
        error: e instanceof Error ? e.message : tr('导入未完成，请重试'),
      });
      if (e instanceof ApiError && e.status === 401) this.unauthorized();
    } finally {
      this.starting = false;
    }
  }
  private async poll() {
    if (this.abort.signal.aborted || !this.state.recordingId) return;
    try {
      const value = await request<{
        status: ImportProgress['phase'];
        error?: { code?: string; stage?: string } | null;
      }>(`/api/asr/recordings/${encodeURIComponent(this.state.recordingId)}/file-transcription`, {
        signal: AbortSignal.any([this.abort.signal, AbortSignal.timeout(15000)]),
      });
      if (this.abort.signal.aborted) return;
      this.publish({
        phase: value.status,
        error: value.error ? tr('识别未完成（{0}）', value.error.code || 'file_asr_failed') : '',
      });
      if (value.status === 'completed') {
        const record = await api.get(
          this.state.recordingId,
          AbortSignal.any([this.abort.signal, AbortSignal.timeout(10000)]),
        );
        if (!this.abort.signal.aborted) this.completed(record);
      } else if (value.status !== 'failed') this.timer = setTimeout(() => void this.poll(), 2500);
    } catch (e) {
      if (!this.abort.signal.aborted) {
        this.publish({
          phase: 'failed',
          error: e instanceof Error ? e.message : tr('无法读取识别状态，可稍后刷新'),
        });
        if (e instanceof ApiError && e.status === 401) this.unauthorized();
      }
    }
  }
  dispose() {
    this.abort.abort();
    this.xhr?.abort();
    clearTimeout(this.timer);
  }
}
