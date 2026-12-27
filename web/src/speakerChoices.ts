import { t as tr } from './i18n';
import { normalizeSpeakerName, visibleSpeakerName } from './speakerNames';
import type { NamedSpeaker } from './speakerNames';
import type { Voiceprint } from './voiceprints';

// Voiceprint IDs are not recording speaker IDs. Library-only choices save a name.
export function speakerChoices(
  people: NamedSpeaker[],
  library: Voiceprint[],
): (NamedSpeaker & { libraryName?: string })[] {
  const names = new Set(
    people.map((person, index) => normalizeSpeakerName(visibleSpeakerName(person, index))),
  );
  const options: (NamedSpeaker & { libraryName?: string })[] = [...people];
  for (const person of library) {
    const name = normalizeSpeakerName(person.display_name);
    if (
      person.state === 'deleted' ||
      !name ||
      Array.from(name).length > 32 ||
      /[<>\p{C}]/u.test(name) ||
      names.has(name)
    )
      continue;
    names.add(name);
    options.push({
      speaker_id: `voiceprint:${person.id}`,
      display_name: name,
      libraryName: name,
      sourceLabel: tr('声纹库'),
    });
  }
  return options;
}
