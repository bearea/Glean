const KEY = 'glean.last-login-account';
/** Convenience only: never persist passwords or session tokens. */
export function readLastAccount(): string {
  try {
    const value = localStorage.getItem(KEY) || '';
    return value.length <= 128 ? value : '';
  } catch {
    return '';
  }
}
export function rememberAccount(username: string): void {
  try {
    const value = username.trim();
    if (value && value.length <= 128) localStorage.setItem(KEY, value);
  } catch {
    /* Storage restrictions must not block authentication. */
  }
}
