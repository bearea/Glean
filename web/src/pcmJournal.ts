import { t as tr } from './i18n';
/** Durable original PCM. Upload/recovery never starts another ASR session. */
export type Segment = {
  key: string;
  owner: string;
  recordingId: string;
  title: string;
  sequence: number;
  pcm: Blob;
  createdAt: number;
};
function db(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const r = indexedDB.open('glean-pcm-journal', 2);
    r.onupgradeneeded = () => {
      const store = r.result.objectStoreNames.contains('segments')
        ? r.transaction!.objectStore('segments')
        : r.result.createObjectStore('segments', { keyPath: 'key' });
      if (!store.indexNames.contains('owner')) store.createIndex('owner', 'owner');
      if (!store.indexNames.contains('recording'))
        store.createIndex('recording', ['owner', 'recordingId']);
    };
    r.onsuccess = () => resolve(r.result);
    r.onerror = () => reject(r.error);
  });
}
async function op<T>(
  mode: IDBTransactionMode,
  action: (s: IDBObjectStore) => IDBRequest<T>,
): Promise<T> {
  const d = await db();
  return new Promise((resolve, reject) => {
    const tx = d.transaction('segments', mode),
      r = action(tx.objectStore('segments'));
    tx.oncomplete = () => {
      d.close();
      resolve(r.result);
    };
    tx.onerror = tx.onabort = () => {
      d.close();
      reject(tx.error || new Error(tr('原音本地保存失败')));
    };
  });
}
export function pcmWav(parts: Blob[]): Blob {
  const size = parts.reduce((n, p) => n + p.size, 0),
    header = new ArrayBuffer(44),
    v = new DataView(header);
  const str = (at: number, s: string) =>
    [...s].forEach((c, i) => v.setUint8(at + i, c.charCodeAt(0)));
  str(0, 'RIFF');
  v.setUint32(4, 36 + size, true);
  str(8, 'WAVE');
  str(12, 'fmt ');
  v.setUint32(16, 16, true);
  v.setUint16(20, 1, true);
  v.setUint16(22, 1, true);
  v.setUint32(24, 16000, true);
  v.setUint32(28, 32000, true);
  v.setUint16(32, 2, true);
  v.setUint16(34, 16, true);
  str(36, 'data');
  v.setUint32(40, size, true);
  return new Blob([header, ...parts], { type: 'audio/wav' });
}
export const journalSegments = async (owner: string, recordingId?: string) =>
  (
    await op<Segment[]>('readonly', (s) =>
      typeof s.index === 'function'
        ? recordingId
          ? s.index('recording').getAll([owner, recordingId])
          : s.index('owner').getAll(owner)
        : s.getAll(),
    )
  )
    .filter(
      (r) =>
        r.owner === owner &&
        (!recordingId || r.recordingId === recordingId) &&
        r.pcm instanceof Blob,
    )
    .sort((a, b) => a.sequence - b.sequence);
export async function removeJournal(owner: string, recordingId: string) {
  const rows = await journalSegments(owner, recordingId);
  if (rows.length)
    await op('readwrite', (s) => {
      let last!: IDBRequest;
      for (const row of rows) last = s.delete(row.key);
      return last;
    });
}
export class PcmJournal {
  private sequence = 0;
  private tail: Promise<void> = Promise.resolve();
  private pendingBytes = 0;
  private failure: unknown = null;
  private pending = new Map<number, Blob>();
  private totalBytes = 0;
  audioComplete = true;
  // A storage stall can retain at most 4 MiB of queued PCM in JS (~131s).
  // This is a memory budget, never an ASR duration or network timeout.
  readonly pendingLimit = 4 * 1024 * 1024;
  constructor(
    readonly owner: string,
    readonly recordingId: string,
    private title: string,
  ) {}
  append(pcm: ArrayBuffer): number {
    const sequence = ++this.sequence,
      key = JSON.stringify([this.owner, this.recordingId, sequence]),
      blob = new Blob([pcm]);
    this.totalBytes += pcm.byteLength;
    this.pendingBytes += pcm.byteLength;
    this.pending.set(sequence, blob);
    if (this.pendingBytes > this.pendingLimit && !this.failure)
      this.failure = new Error(tr('本地原音保存持续阻塞，已停止采集以保留现有原音，请下载原音'));
    if (this.failure) return sequence;
    this.tail = this.tail.then(async () => {
      try {
        await op('readwrite', (s) =>
          s.put({
            key,
            owner: this.owner,
            recordingId: this.recordingId,
            title: this.title,
            sequence,
            pcm: blob,
            createdAt: Date.now(),
          } satisfies Segment),
        );
        this.pending.delete(sequence);
      } catch (error) {
        this.failure = error;
        throw error;
      } finally {
        this.pendingBytes -= pcm.byteLength;
      }
    });
    // The owning session observes settled() and handles storage failure explicitly.
    void this.tail.catch(() => {});
    return sequence;
  }
  async settled() {
    if (this.failure) throw this.failure;
    await this.tail;
    if (this.failure) throw this.failure;
  }
  async packet(sequence: number) {
    // The pending blob remains available until its backup transaction commits.
    const pending = this.pending.get(sequence);
    if (pending) return pending.arrayBuffer();
    const key = JSON.stringify([this.owner, this.recordingId, sequence]);
    const row = await op<Segment | undefined>('readonly', (s) => s.get(key));
    if (!row) throw new Error(tr('原音分块缺失，请保留本地录音'));
    return row.pcm.arrayBuffer();
  }
  async audio() {
    // Snapshot pending blobs before the read. A write committed during the read
    // appears in one or both sets, and merging by sequence includes it once.
    const pending = new Map(this.pending);
    let rows: Segment[] = [];
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      rows = await Promise.race([
        journalSegments(this.owner, this.recordingId),
        new Promise<never>((_, reject) => {
          timer = setTimeout(() => reject(new Error(tr('本地分块读取未响应'))), 3000);
        }),
      ]);
    } catch {
      /* Preserve the available in-memory tail; the session labels incompleteness. */
    } finally {
      clearTimeout(timer);
    }
    const all = new Map(rows.map((r) => [r.sequence, r.pcm]));
    for (const [seq, blob] of pending) all.set(seq, blob);
    const audio = pcmWav([...all].sort((a, b) => a[0] - b[0]).map((entry) => entry[1]));
    this.audioComplete = audio.size === this.totalBytes + 44;
    return audio;
  }

  get count() {
    return this.sequence;
  }
}
