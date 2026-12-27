import { t as tr } from './i18n';
export type NamedSpeaker = {
  speaker_id: string;
  display_name: string;
  utterance_count?: number;
  sourceLabel?: string;
};
export const normalizeSpeakerName = (value: string) => value.trim().normalize('NFC');
export function visibleSpeakerName(person: NamedSpeaker, index = 0) {
  const name =
    normalizeSpeakerName(person.display_name) ||
    (/^\d+$/.test(person.speaker_id) ? person.speaker_id : '');
  if (/^\d+$/.test(name)) return tr('说话人{0}', name);
  return !name ||
    /^local_/i.test(name) ||
    /[a-f0-9]{24,}/i.test(name) ||
    (name === person.speaker_id && !/^说话人/.test(name))
    ? tr('说话人{0}', index + 1)
    : name;
}
export function resolveSpeakerName(value: string, people: NamedSpeaker[], chosenId?: string) {
  const name = normalizeSpeakerName(value),
    matches = people.filter(
      (person, index) => normalizeSpeakerName(visibleSpeakerName(person, index)) === name,
    );
  const chosen = matches.find((person) => person.speaker_id === chosenId);
  return {
    name,
    target: chosen || (matches.length === 1 ? matches[0] : undefined),
    ambiguous: matches.length > 1 && !chosen,
    valid: !!name && Array.from(name).length <= 32 && !/[<>\p{C}]/u.test(name),
  };
}
