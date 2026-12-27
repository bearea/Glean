import type { Utterance } from './api';
/** Live rows display these fields; words remain in the full snapshot and render at playback. */
export function sameLiveUtterance(previous: Utterance, next: Utterance) {
  return (
    previous.id === next.id &&
    previous.text === next.text &&
    previous.speaker_id === next.speaker_id &&
    previous.start_ms === next.start_ms &&
    previous.end_ms === next.end_ms &&
    previous.definite === next.definite
  );
}

export type DisplayUtterance = { key: string; sourceIndex: number | null; u: Utterance };
export type TranscriptProjection = { rows: DisplayUtterance[]; fullText: string };
type TranscriptSnapshot = {
  text?: unknown;
  utterances?: unknown;
  is_final?: unknown;
  input_kind?: unknown;
};
/** Latest ASR rows are authoritative: empty/deleted turns never recover from words or full text. */
export function projectTranscript(snapshot: TranscriptSnapshot | null): TranscriptProjection {
  const fullText = typeof snapshot?.text === 'string' ? snapshot.text : '';
  const hasTurns = Array.isArray(snapshot?.utterances);
  if (snapshot?.input_kind === 'text' || !hasTurns) {
    const rows: DisplayUtterance[] = fullText.trim()
      ? [
          {
            key: 'plain-text',
            sourceIndex: null,
            u: {
              id: null,
              text: fullText,
              speaker_id: null,
              start_ms: null,
              end_ms: null,
              definite: true,
              words: [],
            },
          },
        ]
      : [];
    return { rows, fullText };
  }
  const source = snapshot!.utterances as unknown[];
  const rows: DisplayUtterance[] = source.flatMap((value: unknown, index: number) => {
    if (!value || typeof value !== 'object') return [];
    const row = value as Utterance;
    if (typeof row.text !== 'string' || !row.text.trim()) return [];
    const inputWords = Array.isArray(row.words) ? row.words : [];
    const words = inputWords.every((word) => word && typeof word === 'object')
      ? inputWords
      : inputWords.filter((word) => word && typeof word === 'object');
    return [
      {
        key: `source:${index}`,
        sourceIndex: index,
        u: {
          ...row,
          words,
          definite: snapshot?.is_final === true || row.definite === true,
          speaker_id: row.speaker_id ?? null,
          start_ms:
            typeof row.start_ms === 'number' && Number.isFinite(row.start_ms) && row.start_ms >= 0
              ? row.start_ms
              : null,
          end_ms:
            typeof row.end_ms === 'number' && Number.isFinite(row.end_ms) && row.end_ms >= 0
              ? row.end_ms
              : null,
        },
      },
    ];
  });
  return { rows, fullText };
}
/** Respect explicit empty full text too; only an absent field uses current rows. */
export function transcriptBody(snapshot: { text?: unknown; utterances?: unknown } | null): string {
  if (typeof snapshot?.text === 'string') return snapshot.text;
  return projectTranscript(snapshot)
    .rows.map((row) => row.u.text)
    .join('');
}
