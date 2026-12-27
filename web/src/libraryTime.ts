/** Civil dates are a property of the library. The interface locale is per device. */
const legacyZone = 'Asia/Shanghai';
export let libraryZone = legacyZone;

export function deviceZone() {
  const name = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return name?.includes('/') ? name : 'UTC';
}

export function availableZones() {
  const zones = Intl.supportedValuesOf?.('timeZone') ?? [];
  return [...new Set(['UTC', deviceZone(), ...zones.filter((zone) => zone.includes('/'))])];
}

export function supportedZone(candidate: string | undefined, fallback = libraryZone) {
  if (candidate) {
    try {
      new Intl.DateTimeFormat('en', { timeZone: candidate });
      return candidate;
    } catch {
      // An older browser can lack a newly added IANA identifier.
    }
  }
  return fallback;
}

export function setLibraryZone(name?: string) {
  // Older servers omitted this field and used Shanghai civil dates.
  libraryZone = name ? supportedZone(name, 'UTC') : legacyZone;
  dayFormatter = formatter(libraryZone);
}

function formatter(timeZone: string) {
  return new Intl.DateTimeFormat('en-CA', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  });
}

let dayFormatter = formatter(libraryZone);
export function libraryDay(now = Date.now(), offset = 0) {
  const parts = dayFormatter.formatToParts(now);
  const read = (key: string) => Number(parts.find((p) => p.type === key)?.value);
  // Offset the civil date, not the elapsed hours across a DST transition.
  return new Date(Date.UTC(read('year'), read('month') - 1, read('day') + offset))
    .toISOString()
    .slice(0, 10);
}
