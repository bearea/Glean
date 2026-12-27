export const STREAM_AUDIO_PROTOCOL = 'pcm-seq-v1';
export type AudioReceipt = {
  protocol: string;
  packets: number;
  samples: number;
  bytes: number;
  sha256: string;
};
export type AudioStatus = {
  stored: boolean;
  samples?: number;
  bytes?: number;
  sha256?: string;
  manifest?: AudioReceipt | null;
};
export function audioPacket(pcm: ArrayBuffer, sequence: number, start: number): ArrayBuffer {
  const data = new Uint8Array(12 + pcm.byteLength);
  data.set([83, 80, 67, 77]);
  const view = new DataView(data.buffer);
  view.setUint32(4, sequence);
  view.setUint32(8, start);
  data.set(new Uint8Array(pcm), 12);
  return data.buffer;
}
// Allow a small tail difference: at most three seconds and 5% of the recording.
export function audioSampleTolerance(samples: number) {
  return Math.min(48000, Math.floor(samples * 0.05));
}
export function matchesReceipt(
  value: unknown,
  packets: number,
  samples: number,
): value is AudioReceipt {
  const r = value as AudioReceipt | null;
  return (
    !!r &&
    r.protocol === STREAM_AUDIO_PROTOCOL &&
    r.packets === packets &&
    Number.isSafeInteger(r.samples) &&
    r.samples > 0 &&
    Math.abs(r.samples - samples) <= audioSampleTolerance(samples) &&
    r.bytes === 44 + r.samples * 2 &&
    typeof r.sha256 === 'string' &&
    /^[a-f0-9]{64}$/.test(r.sha256)
  );
}
export async function identicalAudio(audio: Blob, status: AudioStatus) {
  if (!status.stored || status.bytes !== audio.size || !status.sha256 || !globalThis.crypto?.subtle)
    return false;
  const bytes = await audio.arrayBuffer(),
    digest = await crypto.subtle.digest('SHA-256', bytes);
  return (
    [...new Uint8Array(digest)].map((v) => v.toString(16).padStart(2, '0')).join('') ===
    status.sha256
  );
}

// Only canonical 16 kHz mono PCM WAVs with a durable stream manifest qualify.
export async function archivedAudio(audio: Blob, status: AudioStatus) {
  if (await identicalAudio(audio, status)) return true;
  if (
    !status.stored ||
    !status.manifest ||
    !status.samples ||
    status.bytes !== 44 + status.samples * 2 ||
    status.sha256 !== status.manifest.sha256
  )
    return false;
  const bytes = await audio.slice(0, 44).arrayBuffer();
  if (bytes.byteLength !== 44) return false;
  const v = new DataView(bytes),
    tag = (at: number, n: number) => String.fromCharCode(...new Uint8Array(bytes, at, n));
  if (
    tag(0, 4) !== 'RIFF' ||
    tag(8, 4) !== 'WAVE' ||
    tag(12, 4) !== 'fmt ' ||
    v.getUint32(16, true) !== 16 ||
    v.getUint16(20, true) !== 1 ||
    v.getUint16(22, true) !== 1 ||
    v.getUint32(24, true) !== 16000 ||
    v.getUint16(34, true) !== 16 ||
    tag(36, 4) !== 'data' ||
    v.getUint32(40, true) !== audio.size - 44
  )
    return false;
  const samples = (audio.size - 44) / 2;
  return (
    matchesReceipt(status.manifest, status.manifest.packets, samples) &&
    status.manifest.packets > 0 &&
    status.manifest.samples === status.samples &&
    status.manifest.bytes === status.bytes
  );
}
