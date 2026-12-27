import { libraryDay, setLibraryZone } from './libraryTime';
import { t as tr, serverMessage } from './i18n';
import type { RichDocumentData } from './illustratedDocument';
import type { AudioStatus } from './streamAudio';
import type { SourceType, DocumentTime } from './material';
export type User = { id?: string; user_id?: string; username: string };
export type Word = {
  text: string;
  start_ms: number | null;
  end_ms: number | null;
};
export type Utterance = Word & {
  id?: string | null;
  speaker_id: string | null;
  definite: boolean;
  words: Word[];
};
export type Snapshot = {
  rich_document?: RichDocumentData;
  input_kind?: 'audio' | 'text';
  final_source?: 'file' | 'captions';
  type: 'result';
  recording_id: string;
  version: number;
  text: string;
  utterances: Utterance[];
  is_final: boolean;
};
export type Recording = {
  source_url?: string | null;
  source_type?: SourceType;
  text_length?: number;
  original_filename?: string | null;
  input_kind?: 'text' | 'audio';
  input_state?: 'ready' | 'pending';
  document_time?: DocumentTime;
  capabilities?: {
    audio_source: boolean;
    audio_playback: boolean;
    speaker_attribution: boolean;
    timed_transcript: boolean;
  };
  recording_id: string;
  title: string;
  created_at: number;
  status: string;
  latest_result: Snapshot | null;
  audio_url?: string | null;
  audio_stored?: boolean;
  has_audio?: boolean;
  duration_ms?: number;
  error?: { message?: string } | null;
  summary?: string | null;
  summary_status?: Summary['summary_status'];
  title_status?: Summary['summary_status'];
  minutes_version?: number;
  edited_text?: string | null;
  folder_id?: string | null;
  folder_name?: string | null;
  folder_source?: string;
  folder_locked?: boolean;
};
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public code?: string,
  ) {
    super(message);
  }
}
const audioUploadErrors: Record<string, string> = {
  audio_too_large: tr('原音超过单次补传上限（512 MiB），可下载本机原音'),
  audio_quota_exceeded: tr('账号原音空间不足，原音已保留在本机'),
  file_audio_immutable: tr('此资料的原音已由文件导入流程保存'),
};

function uploadOriginal(
  id: string,
  audio: Blob,
  signal?: AbortSignal,
): Promise<{ audio_url: string }> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('PUT', `/api/asr/recordings/${encodeURIComponent(id)}/audio`);
    xhr.setRequestHeader('Content-Type', 'audio/wav');
    let timer: ReturnType<typeof setTimeout> | undefined;
    const abort = () => xhr.abort();
    const clear = () => {
      clearTimeout(timer);
      signal?.removeEventListener('abort', abort);
    };
    const fail = (error: unknown) => {
      clear();
      reject(error);
    };
    const arm = (ms: number) => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        fail(new Error(tr('原音上传长时间没有响应，原音已保留在本机，可重试同步')));
        xhr.abort();
      }, ms);
    };
    if (signal?.aborted) {
      fail(signal.reason);
      return;
    }
    signal?.addEventListener('abort', abort, { once: true });
    xhr.upload.onprogress = () => arm(60000);
    xhr.upload.onload = () => arm(120000);
    xhr.onerror = () => fail(new Error(tr('原音上传连接中断，原音已保留在本机，可重试同步')));
    xhr.onabort = () => fail(new DOMException(tr('已停止上传'), 'AbortError'));
    xhr.responseType = 'json';
    xhr.onload = () => {
      const result = xhr.response;
      if (xhr.status >= 200 && xhr.status < 300 && typeof result?.audio_url === 'string') {
        clear();
        resolve(result);
        return;
      }
      const code = result?.error?.code;
      fail(
        new ApiError(
          xhr.status,
          serverMessage(result?.error?.message) ||
            audioUploadErrors[code] ||
            (xhr.status === 401
              ? tr('登录已过期，请重新登录')
              : xhr.status === 413
                ? audioUploadErrors.audio_too_large
                : tr('原音上传未完成，可重试同步')),
          code,
        ),
      );
    };
    arm(60000);
    try {
      xhr.send(audio);
    } catch (error) {
      fail(error);
    }
  });
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    credentials: 'same-origin',
    headers: {
      ...(init?.body && typeof init.body === 'string'
        ? { 'Content-Type': 'application/json' }
        : {}),
      ...init?.headers,
    },
  });
  const value = await response.json().catch(() => ({}));
  if (!response.ok)
    throw new ApiError(
      response.status,
      serverMessage(value.error?.message) ||
        (
          {
            registration_disabled: tr('暂不支持注册'),
            invalid_registration: tr('请确认用户名和密码符合要求。'),
            invalid_timezone: tr('服务器不支持这个时区。请选择其他城市或 UTC。'),
            weak_registration_password: tr('请确认用户名和密码符合要求。'),
            invalid_old_password: tr('旧密码不正确'),
            password_change_rate_limited: tr('尝试过于频繁，请稍后再试'),
            password_confirmation_mismatch: tr('两次输入的密码不一致'),
            password_changed_concurrently: tr('密码已发生变化，请重新登录后再试'),
            invalid_credentials: tr('账户或密码不正确'),
            invalid_login: tr('账户或密码不正确'),
            login_failed: tr('账户或密码不正确'),
            rate_limited: tr('尝试过于频繁，请稍后再试'),
            invalid_hotwords: tr('请检查热词格式，每行一个词，最多100个词'),
          } as Record<string, string>
        )[value.error?.code] ||
        (typeof value.detail === 'string' &&
          !/^[a-z_]+$/.test(value.detail) &&
          serverMessage(value.detail)) ||
        (response.status === 401 ? tr('登录已过期，请重新登录') : tr('请求未完成，请稍后重试')),
      value.error?.code ?? (typeof value.detail === 'string' ? value.detail : undefined),
    );
  return value as T;
}
type SessionInfo = { user: User; library_timezone?: string };
function useCalendar(value: SessionInfo) {
  setLibraryZone(value.library_timezone);
  return value;
}
export const api = {
  createApiKey: <T>(name: string, expiresInDays: number, permissions?: string[]) =>
    request<T>('/api/account/api-keys', {
      method: 'POST',
      body: JSON.stringify({
        name,
        expires_in_days: expiresInDays || null,
        ...(permissions ? { permissions } : {}),
      }),
    }),
  me: () => request<SessionInfo>('/api/auth/me').then(useCalendar),
  login: async (username: string, password: string) => {
    const embedded = typeof window !== 'undefined' && window.parent !== window;
    const value = await request<{ user: User }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({
        username,
        password,
        ...(embedded ? { client: 'web_embedded' } : {}),
      }),
    });
    // A successful password check does not prove the browser kept its cookie.
    // Verify it before entering the workspace or exposing another account's data.
    let current: SessionInfo;
    try {
      current = await request<SessionInfo>('/api/auth/me');
    } catch (error) {
      if (error instanceof ApiError && error.status === 401)
        throw new ApiError(
          401,
          tr('浏览器未保存登录状态，请刷新页面后重试'),
          'browser_session_unavailable',
        );
      throw error;
    }
    const identity = (user: User) => user.id || user.user_id || user.username;
    if (identity(current.user) !== identity(value.user))
      throw new ApiError(
        401,
        tr('登录账号未能确认，请刷新页面后重新登录'),
        'browser_session_mismatch',
      );
    return useCalendar(current);
  },
  register: (username: string, password: string, passwordConfirmation: string, timezone: string) =>
    request<SessionInfo>('/api/auth/register', {
      method: 'POST',
      body: JSON.stringify({
        username,
        password,
        password_confirmation: passwordConfirmation,
        timezone,
      }),
    }).then(useCalendar),
  changePassword: (oldPassword: string, password: string, passwordConfirmation: string) =>
    request<{ user: User }>('/api/auth/password', {
      method: 'POST',
      body: JSON.stringify({
        old_password: oldPassword,
        password,
        password_confirmation: passwordConfirmation,
      }),
    }),
  logout: () => request('/api/auth/logout', { method: 'POST' }),
  list: (
    cursor?: string,
    folder = 'all',
    query = '',
    dates?: { date_from?: string; date_to?: string; folder_ids?: string[] },
    signal?: AbortSignal,
  ) => {
    const params = new URLSearchParams({ limit: '20', folder, q: query });
    if (cursor) params.set('cursor', cursor);
    if (dates?.date_from) params.set('date_from', dates.date_from);
    if (dates?.date_to) params.set('date_to', dates.date_to);
    dates?.folder_ids?.forEach((id) => params.append('folder_ids', id));
    return request<{ items: Recording[]; next_cursor: string | null }>(
      '/api/asr/recordings?' + params.toString(),
      { signal },
    );
  },
  get: (id: string, signal?: AbortSignal) =>
    request<Recording>(`/api/asr/recordings/${encodeURIComponent(id)}`, {
      signal,
    }),
  create: (
    title: string,
    folderId?: string,
    sourceType: 'live_recording' | 'audio_import' = 'live_recording',
    signal?: AbortSignal,
    recordOnly = false,
  ) =>
    request<{
      recording_id: string;
      stream_url: string;
      result_url: string;
      folder_id?: string | null;
    }>('/api/asr/recordings', {
      method: 'POST',
      signal,
      body: JSON.stringify({
        client_recording_id: crypto.randomUUID(),
        title,
        source_type: sourceType,
        ...(recordOnly ? { record_only: true } : {}),
        ...(folderId ? { folder_id: folderId } : {}),
      }),
    }),
  audioStatus: (id: string) =>
    request<AudioStatus>(`/api/asr/recordings/${encodeURIComponent(id)}/audio-status`, {
      signal: AbortSignal.timeout(10000),
    }),
  upload: uploadOriginal,
};
export function newer(previous: Snapshot | null, next: Snapshot): Snapshot {
  if (
    previous &&
    (next.recording_id !== previous.recording_id ||
      next.version <= previous.version ||
      previous.is_final)
  )
    return previous;
  return next;
}
export function clock(seconds: number) {
  const n = Math.max(0, Math.floor(Number.isFinite(seconds) ? seconds : 0));
  return n >= 3600
    ? `${Math.floor(n / 3600)}:${String(Math.floor(n / 60) % 60).padStart(2, '0')}:${String(n % 60).padStart(2, '0')}`
    : `${String(Math.floor(n / 60)).padStart(2, '0')}:${String(n % 60).padStart(2, '0')}`;
}
export type MindNode = { label: string; children?: MindNode[] };
export type Summary = {
  summary_origin?: string;
  summary_blocks?: {
    speaker_ids: string[];
    text: string;
    speakers?: { speaker_id: string; display_name: string }[];
    attribution_stale?: boolean;
  }[];
  summary_quality_issue?: string | null;
  title_quality_issue?: string | null;
  title: string;
  title_status?: 'pending' | 'queued' | 'generating' | 'ready' | 'failed';
  minutes_version?: number;
  summary: string | null;
  summary_status: 'pending' | 'queued' | 'generating' | 'ready' | 'failed';
  meeting_info?: {
    participants: string[];
    date: string | null;
    location: string | null;
  };
  minutes?: {
    sections: { heading: string; content: string }[];
    decisions: string[];
    action_items: { task: string; owner: string | null; due: string | null }[];
    open_questions: string[];
  };
  mindmap?: MindNode;
  error?: { message?: string } | string | null;
};
export type Message = {
  id: string;
  role: string;
  content: string;
  status: string;
  created_at: number;
};
export async function consumeSSE(
  reader: ReadableStreamDefaultReader<Uint8Array>,
  onEvent: (event: string, data: Record<string, unknown>) => void,
) {
  const decoder = new TextDecoder();
  let buffer = '';
  const parse = () => {
    let match: RegExpExecArray | null;
    while ((match = /\r?\n\r?\n/.exec(buffer))) {
      const block = buffer.slice(0, match.index);
      buffer = buffer.slice(match.index + match[0].length);
      let type = 'message';
      const lines: string[] = [];
      for (const line of block.split(/\r?\n/)) {
        if (line.startsWith('event:')) type = line.slice(6).trim();
        else if (line.startsWith('data:')) lines.push(line.slice(5).trimStart());
      }
      if (lines.length) onEvent(type, JSON.parse(lines.join('\n')));
    }
  };
  while (true) {
    const { done, value } = await reader.read();
    if (done) {
      buffer += decoder.decode();
      parse();
      return;
    }
    buffer += decoder.decode(value, { stream: true });
    parse();
  }
}
/** Align only literal provider words; punctuation remains in its original position. */
export function alignWords(text: string, words: Word[]): (Word & { timed: boolean })[] | null {
  const segments: (Word & { timed: boolean })[] = [];
  let offset = 0;
  for (const word of words) {
    if (!word.text) continue;
    const at = text.indexOf(word.text, offset);
    if (at < 0) return null;
    if (at > offset)
      segments.push({
        text: text.slice(offset, at),
        start_ms: null,
        end_ms: null,
        timed: false,
      });
    segments.push({ ...word, timed: true });
    offset = at + word.text.length;
  }
  if (offset < text.length)
    segments.push({
      text: text.slice(offset),
      start_ms: null,
      end_ms: null,
      timed: false,
    });
  return segments;
}
export function dateBucket(timestamp: number, now = Date.now()): string {
  const day = (ms: number) => Date.parse(libraryDay(ms) + 'T00:00:00Z') / 86400000;
  const difference = day(now) - day(timestamp * 1000);
  return difference <= 0
    ? tr('今天')
    : difference < 3
      ? tr('近3天')
      : difference < 7
        ? tr('近7天')
        : difference < 30
          ? tr('近30天')
          : tr('30天前');
}
export function mergeRecordings(previous: Recording[], incoming: Recording[]) {
  const ids = new Set(previous.map((item) => item.recording_id));
  return [
    ...previous,
    ...incoming.filter((item) => {
      if (ids.has(item.recording_id)) return false;
      ids.add(item.recording_id);
      return true;
    }),
  ];
}

export function countLabel(value: number) {
  return value > 99 ? '99+' : String(value);
}
export function hasUsableMinutes(
  value: Pick<Summary, 'summary_status' | 'minutes' | 'summary_quality_issue'> | null | undefined,
) {
  const minutes = value?.minutes;
  return (
    value?.summary_status === 'ready' &&
    !value.summary_quality_issue &&
    !!minutes &&
    (minutes.sections.some((item) => !!item.content.trim()) ||
      minutes.decisions.some((item) => !!item.trim()) ||
      minutes.action_items.some((item) => !!item.task.trim()) ||
      minutes.open_questions.some((item) => !!item.trim()))
  );
}
