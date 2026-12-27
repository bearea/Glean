import { t as tr } from './i18n';
import { useSyncExternalStore } from 'react';

type FontSize = 'small' | 'medium' | 'large';
const key = 'glean.font-size.v2';
const legacyKey = 'glean.font-size';
const scales = { small: 0.9, medium: 1, large: 1.24 };
const choices: { value: FontSize; label: string }[] = [
  { value: 'small', label: tr('小') },
  { value: 'medium', label: tr('中') },
  { value: 'large', label: tr('大') },
];
const valid = (value: string | null): FontSize =>
  value === 'small' || value === 'large' ? value : 'medium';
let current: FontSize = 'medium';
const listeners = new Set<() => void>();
function apply(value: FontSize) {
  current = value;
  document.documentElement.style.setProperty('--app-font-scale', String(scales[value]));
  document.documentElement.dataset.fontSize = value;
  listeners.forEach((listener) => listener());
}
export function initializeFontSize() {
  let value: string | null = null;
  try {
    value = localStorage.getItem(key);
    if (value === null) {
      const legacy = localStorage.getItem(legacyKey);
      value = legacy === 'large' ? 'large' : 'medium';
      localStorage.setItem(key, value);
    }
  } catch {
    /* Use the current default if storage is unavailable. */
  }
  apply(valid(value));
  window.addEventListener('storage', (event) => {
    if (event.key === key || event.key === null) apply(valid(event.newValue));
  });
}
function choose(value: FontSize) {
  apply(value);
  try {
    localStorage.setItem(key, value);
  } catch {
    /* The choice still applies for this page session. */
  }
}
const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};
export default function FontSizeControl() {
  const value = useSyncExternalStore(subscribe, () => current);
  return (
    <div className="settings-group font-size-settings">
      <div className="font-size-row">
        <span id="font-size-label">{tr('字体大小')}</span>
        <div className="font-size-segment" role="group" aria-labelledby="font-size-label">
          {choices.map((choice) => (
            <button
              type="button"
              key={choice.value}
              aria-pressed={value === choice.value}
              onClick={() => choose(choice.value)}
            >
              {choice.label}
            </button>
          ))}
        </div>
      </div>
      <p className="font-size-preview">{tr('拾起点滴，臻藏所思。')}</p>
    </div>
  );
}
