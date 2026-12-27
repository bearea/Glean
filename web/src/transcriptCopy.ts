import { t as tr } from './i18n';
import type { Snapshot } from './api';
import type { SpeakerData } from './RecordingContext';
import { projectTranscript, transcriptBody } from './transcriptRender';
import { plainRichText } from './illustratedDocument';
import { visibleSpeakerName } from './speakerNames';

export function transcriptCopyText(
  snapshot: Snapshot | null,
  data: SpeakerData | null,
  plainText?: string,
): string {
  if (snapshot?.rich_document) return plainRichText(snapshot.rich_document);
  if (plainText !== undefined) return plainText;
  const rows = projectTranscript(snapshot).rows;
  if (snapshot?.input_kind === 'text' || !rows.some((row) => row.sourceIndex !== null))
    return transcriptBody(snapshot);
  const turns = new Map(data?.utterances?.map((turn) => [turn.utterance_index, turn]));
  const people = new Map(
    data?.speakers.map((person, index) => [person.speaker_id, { person, index }]),
  );
  const fallbackIndexes = new Map<string, number>();
  const blocks: string[] = [];
  let previous: string | null = null;
  for (const row of rows) {
    const turn = row.sourceIndex === null ? undefined : turns.get(row.sourceIndex);
    const id = turn ? turn.speaker_id : row.u.speaker_id;
    const person = id === null ? undefined : people.get(id);
    if (id !== null && !fallbackIndexes.has(id)) fallbackIndexes.set(id, fallbackIndexes.size);
    const name =
      id === null
        ? tr('说话人未提供')
        : visibleSpeakerName(
            {
              speaker_id: id,
              display_name: turn?.display_name || person?.person.display_name || '',
            },
            person?.index ?? fallbackIndexes.get(id) ?? 0,
          );
    const text = row.u.text.trim();
    if (id !== null && id === previous && blocks.length) blocks[blocks.length - 1] += '\n' + text;
    else blocks.push(name + ':\n' + text);
    previous = id;
  }
  return blocks.join('\n\n');
}

/** Shared clipboard and TXT document format. Keep an empty transcript unavailable. */
export function transcriptDocumentText(
  title: string,
  snapshot: Snapshot | null,
  data: SpeakerData | null,
  plainText?: string,
): string {
  const body = transcriptCopyText(snapshot, data, plainText);
  return body.trim() ? `${title.trim() || tr('未命名录音')}\n\n${body}` : '';
}
