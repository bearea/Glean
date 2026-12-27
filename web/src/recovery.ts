import { t as tr } from './i18n';
import { journalSegments, pcmWav } from './pcmJournal';
import type { RecordingErrorMeta } from './recordingError';
export type PendingAudio = {
  key: string;
  owner: string;
  recordingId: string;
  title: string;
  audio: Blob;
  createdAt: number;
  kind?: 'file' | 'audio';
  incomplete?: boolean;
  synced?: boolean;
  archiveChecked?: boolean;
  error?: string;
  errorMeta?: RecordingErrorMeta;
};
export async function awaitLocalAudioWrite<T>(work: Promise<T>): Promise<T> {
  let timeout: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      work,
      new Promise<never>((_, reject) => {
        timeout = setTimeout(
          () => reject(new Error(tr('本机原音保存未响应，可下载当前原音或重试同步'))),
          15000,
        );
      }),
    ]);
  } finally {
    clearTimeout(timeout);
  }
}
function database(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open('glean-audio-recovery', 1);
    request.onupgradeneeded = () => request.result.createObjectStore('pending', { keyPath: 'key' });
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}
async function operation<T>(
  mode: IDBTransactionMode,
  action: (store: IDBObjectStore) => IDBRequest<T>,
): Promise<T> {
  const db = await database();
  return new Promise((resolve, reject) => {
    const tx = db.transaction('pending', mode),
      request = action(tx.objectStore('pending'));
    tx.oncomplete = () => {
      resolve(request.result);
      db.close();
    };
    tx.onerror = () => {
      reject(tx.error);
      db.close();
    };
    tx.onabort = () => {
      reject(tx.error);
      db.close();
    };
  });
}
export const recovery = {
  key: (owner: string, recordingId: string) => `${owner}:${recordingId}`,
  save: (
    owner: string,
    recordingId: string,
    title: string,
    audio: Blob,
    kind: 'file' | 'audio' = 'audio',
    diagnostic?: Pick<PendingAudio, 'error' | 'errorMeta'>,
  ) =>
    operation('readwrite', (store) =>
      store.put({
        key: recovery.key(owner, recordingId),
        owner,
        recordingId,
        title,
        audio,
        kind,
        error: diagnostic?.error,
        errorMeta: diagnostic?.errorMeta,
        createdAt: Date.now(),
      } satisfies PendingAudio),
    ),
  annotate: (
    owner: string,
    recordingId: string,
    diagnostic: Pick<PendingAudio, 'error' | 'errorMeta'>,
  ) =>
    operation('readwrite', (store) => {
      const request = store.get(recovery.key(owner, recordingId));
      request.onsuccess = () => {
        if (request.result)
          store.put({
            ...request.result,
            error: diagnostic.error,
            errorMeta: diagnostic.errorMeta,
          });
      };
      return request;
    }),
  markSynced: async (owner: string, recordingId: string) => {
    const item = (await recovery.list(owner, true)).find((row) => row.recordingId === recordingId);
    if (item) await operation('readwrite', (store) => store.put({ ...item, synced: true }));
  },
  markArchiveChecked: (item: PendingAudio) =>
    operation('readwrite', (store) => store.put({ ...item, archiveChecked: true })),
  list: async (owner: string, includeSynced = false) => {
    const pending = (await operation<PendingAudio[]>('readonly', (store) => store.getAll())).filter(
      (item) => item.owner === owner && item.audio instanceof Blob,
    );
    const groups = new Map<string, Awaited<ReturnType<typeof journalSegments>>>();
    for (const row of await journalSegments(owner)) {
      if (pending.some((item) => item.recordingId === row.recordingId)) continue;
      const parts = groups.get(row.recordingId) || [];
      parts.push(row);
      groups.set(row.recordingId, parts);
    }
    for (const [recordingId, parts] of groups) {
      pending.push({
        key: recovery.key(owner, recordingId),
        owner,
        recordingId,
        title: parts[0].title,
        audio: pcmWav(parts.map((row) => row.pcm)),
        kind: 'audio',
        incomplete: parts.some((part, index) => part.sequence !== index + 1),
        createdAt: parts[0].createdAt,
        error: tr('录音未正常结束；已恢复本机原音分块，已有文字为暂稿'),
      });
    }
    return includeSynced ? pending : pending.filter((item) => !item.synced);
  },
};
