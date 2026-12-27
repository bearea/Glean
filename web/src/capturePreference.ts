import type { CaptureMode } from './captureSources';
const key = 'glean.capture-mode';
export function readCaptureMode(): CaptureMode {
  try {
    const value = localStorage.getItem(key);
    if (value === 'mic' || value === 'system' || value === 'mix') return value;
  } catch {
    /* Storage may be unavailable in private or restricted browsers. */
  }
  return 'mic';
}
export function saveCaptureMode(mode: CaptureMode) {
  try {
    localStorage.setItem(key, mode);
  } catch {
    /* Recording does not depend on preference storage. */
  }
}
