import { t as tr } from './i18n';
import { useEffect, useRef, useState } from 'react';
import { FileAudio, Captions, LoaderCircle, Play } from 'lucide-react';
import { api, request, ApiError } from './api';
import type { Recording } from './api';
import { installation } from './installation';
import './CaptionImport.css';

type Props = {
  folderId?: string;
  imported: (record: Recording) => void;
  onError: (error: unknown) => void;
  busyChanged?: (busy: boolean) => void;
  sample?: boolean;
};

const formats: Record<string, string> = {
  mp3: 'audio/mpeg',
  m4a: 'audio/mp4',
  wav: 'audio/wav',
  ogg: 'audio/ogg',
};

export default function CaptionImport({
  folderId,
  imported,
  onError,
  busyChanged,
  sample = false,
}: Props) {
  const [audio, setAudio] = useState<File>();
  const [file, setFile] = useState<File>();
  const [stage, setStage] = useState('');
  const [error, setError] = useState('');
  const controller = useRef<AbortController | null>(null);
  const uploaded = useRef<{ id: string; audio: File } | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  const busy = !!stage;

  async function start() {
    if (controller.current) return;
    const abort = (controller.current = new AbortController());
    const { signal } = abort;
    setError('');
    setStage(tr('正在读取文件…'));
    busyChanged?.(true);
    try {
      let source = audio,
        captions = file;
      if (sample) {
        const [sound, subtitle] = await Promise.all(
          ['mp3', 'vtt'].map((ext) => fetch('/examples/release.' + ext, { signal })),
        );
        if (!sound.ok || !subtitle.ok) throw Error(tr('示例文件未找到，请重新构建网页。'));
        source = new File([await sound.blob()], tr('测试版为什么延期了？.mp3'), {
          type: 'audio/mpeg',
        });
        captions = new File([await subtitle.blob()], 'release.vtt');
      }
      if (!source) throw Error(tr('请选择 MP3、M4A、WAV 或 OGG 音频。'));
      if (!source.size || source.size > 512 * 1024 * 1024)
        throw Error(tr('音频不能为空，且不能超过 512 MiB。'));
      const mime = formats[source.name.split('.').at(-1)?.toLowerCase() || ''];
      if (!mime) throw Error(tr('请选择 MP3、M4A、WAV 或 OGG 音频。'));
      if (captions) await checkCaptions(captions);
      if (uploaded.current?.audio !== source) {
        setStage(tr('正在保存音频…'));
        const row = await api.create(
          source.name.replace(/\.[^.]+$/, '').slice(0, 200),
          folderId,
          'audio_import',
          signal,
        );
        await request('/api/asr/recordings/' + row.recording_id + '/file', {
          method: 'PUT',
          signal,
          headers: { 'Content-Type': mime },
          body: source,
        });
        uploaded.current = { id: row.recording_id, audio: source };
      }
      if (!captions) {
        const row = await api.get(uploaded.current.id, signal);
        if (!signal.aborted) imported(row);
        return;
      }
      setStage(tr('正在对齐字幕…'));
      const row = await request<Recording>(
        '/api/asr/recordings/' + uploaded.current.id + '/captions',
        {
          method: 'PUT',
          signal,
          body: captions,
        },
      );
      if (!signal.aborted) imported(row);
    } catch (cause) {
      if (signal.aborted) return;
      if (cause instanceof ApiError && cause.status === 401) onError(cause);
      if (cause instanceof ApiError && cause.status === 422) {
        setError(
          uploaded.current
            ? tr('音频已保存。请检查字幕编码、顺序和时长，再选择修正后的文件。')
            : tr('无法读取音频。请检查文件格式和服务端的 FFmpeg。'),
        );
      } else {
        setError(cause instanceof Error ? cause.message : tr('导入未完成，请重试。'));
      }
    } finally {
      if (!signal.aborted) {
        controller.current = null;
        setStage('');
        busyChanged?.(false);
      }
    }
  }
  return (
    <div className={sample ? 'caption-example' : 'caption-import'}>
      {!sample && (
        <>
          <p>{tr('先保存原音，随时能听。可以现在添加字幕，也可以稍后添加。无需语音识别服务。')}</p>
          <label>
            <FileAudio size={19} />
            {tr('音频')}
            <input
              disabled={busy}
              type="file"
              accept=".mp3,.wav,.m4a,.ogg"
              onChange={(e) => {
                setAudio(e.target.files?.[0]);
                uploaded.current = null;
                setError('');
              }}
            />
          </label>
          <label>
            <Captions size={19} />
            {tr('字幕（可选）')}
            <input
              disabled={busy}
              type="file"
              accept=".srt,.vtt"
              onChange={(e) => {
                setFile(e.target.files?.[0]);
                setError('');
              }}
            />
          </label>
          <small>{tr('音频支持 MP3、M4A、WAV、OGG。字幕支持 UTF-8 编码的 SRT 和 WebVTT。')}</small>
        </>
      )}
      <button className="button" disabled={busy || (!sample && !audio)} onClick={start}>
        {busy ? (
          <LoaderCircle size={17} className="spin" />
        ) : sample ? (
          <Play size={16} fill="currentColor" />
        ) : (
          <Captions size={18} />
        )}
        {stage || (sample ? tr('载入示例录音') : file ? tr('保存并查看') : tr('仅保存音频'))}
      </button>
      {error && <p role="alert">{error}</p>}
      {installation.ai && (sample || file) && (
        <small>{tr('保存后，已配置的模型将收到文稿以生成纪要。')}</small>
      )}
    </div>
  );
}

async function checkCaptions(captions: File) {
  if (!captions.size || captions.size > 1024 * 1024)
    throw Error(tr('字幕不能为空，且不能超过 1 MiB。'));
  try {
    const text = new TextDecoder('utf-8', { fatal: true }).decode(await captions.arrayBuffer());
    if (text.includes('-->')) return;
  } catch {
    /* Use the same human-readable hint for invalid text or timestamps. */
  }
  throw Error(tr('没有读到字幕时间，请选择 UTF-8 的 SRT 或 WebVTT 文件。'));
}

export function AttachCaptions({
  id,
  refresh,
  onError,
}: {
  id: string;
  refresh: () => void;
  onError: (e: unknown) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const requestRef = useRef<AbortController | null>(null);
  useEffect(() => () => requestRef.current?.abort(), []);
  async function save(file?: File) {
    if (requestRef.current) return;
    const abort = (requestRef.current = new AbortController());
    const { signal } = abort;
    setBusy(true);
    setError('');
    try {
      const root = '/api/asr/recordings/' + encodeURIComponent(id);
      if (file) {
        await checkCaptions(file);
        await request(root + '/captions', { method: 'PUT', signal, body: file });
      } else {
        await request(root + '/file-transcription', { method: 'POST', signal });
      }
      if (!signal.aborted) refresh();
    } catch (e) {
      if (signal.aborted) return;
      if (e instanceof ApiError && e.status === 401) onError(e);
      else if (e instanceof ApiError && e.status === 422)
        setError(tr('音频已保存。请检查字幕编码、顺序和时长，再选择修正后的文件。'));
      else setError(e instanceof Error ? e.message : tr('操作未完成，请重试'));
    } finally {
      requestRef.current = null;
      if (!signal.aborted) setBusy(false);
    }
  }
  return (
    <div className="transcript-empty audio-only-empty">
      <span>
        <FileAudio size={32} />
      </span>
      <h3>{tr('原音已保存')}</h3>
      <p>{tr('录音不会自动转写。可以直接回听，或添加 UTF-8 编码的 SRT 或 VTT 字幕。')}</p>
      <div className="audio-only-actions">
        <input
          type="file"
          hidden
          ref={input}
          aria-label={tr('选择字幕文件')}
          accept=".srt,.vtt"
          disabled={busy}
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = '';
            if (file) void save(file);
          }}
        />
        <button
          type="button"
          className="button"
          disabled={busy}
          onClick={() => input.current?.click()}
        >
          {busy ? <LoaderCircle className="spin" size={16} /> : <Captions size={18} />}{' '}
          {tr('导入字幕')}
        </button>
        {installation.file_asr && (
          <button
            className="button audio-transcribe"
            type="button"
            disabled={busy}
            onClick={() => void save()}
          >
            {tr('转写音频')}
          </button>
        )}
      </div>
      {installation.file_asr && <p>{tr('将音频发给设置中的文件转写服务。')}</p>}
      {installation.ai && <p>{tr('添加字幕后，已配置的文本服务会收到文稿。')}</p>}
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
