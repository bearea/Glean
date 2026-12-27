import { t as tr } from './i18n';
/** Screen wake lock is an optional enhancement. It never owns capture or transport. */
export type ScreenAwakeStatus =
  | 'off'
  | 'idle'
  | 'requesting'
  | 'active'
  | 'unavailable'
  | 'unsupported';
export type ScreenAwakeState = { enabled: boolean; status: ScreenAwakeStatus };
export interface ScreenSentinel {
  readonly released: boolean;
  release(): Promise<void>;
  addEventListener(type: 'release', listener: () => void): void;
  removeEventListener(type: 'release', listener: () => void): void;
}
export interface ScreenAwakeEnvironment {
  request?: () => Promise<ScreenSentinel>;
  visible: () => boolean;
  listen: (listener: (hidden?: boolean) => void) => () => void;
}
const preferenceKey = 'glean.recording-screen-awake';
export function readScreenAwakePreference(): boolean {
  try {
    const saved = localStorage.getItem(preferenceKey);
    if (saved !== null) return saved === 'on';
  } catch {}
  // Touch/coarse input defaults on, including tablets; API support decides capability.
  return (
    typeof navigator !== 'undefined' &&
    (navigator.maxTouchPoints > 0 ||
      (typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches))
  );
}
export function saveScreenAwakePreference(enabled: boolean) {
  try {
    localStorage.setItem(preferenceKey, enabled ? 'on' : 'off');
  } catch {}
}
export function browserScreenAwakeEnvironment(): ScreenAwakeEnvironment {
  const supported =
    typeof navigator !== 'undefined' && typeof navigator.wakeLock?.request === 'function';
  return {
    request: supported ? () => navigator.wakeLock.request('screen') : undefined,
    visible: () => typeof document !== 'undefined' && document.visibilityState === 'visible',
    listen: (listener) => {
      if (
        typeof document === 'undefined' ||
        typeof document.addEventListener !== 'function' ||
        typeof window === 'undefined'
      )
        return () => {};
      const changed = () => listener(),
        hide = () => listener(true);
      document.addEventListener('visibilitychange', changed);
      window.addEventListener('pageshow', changed);
      window.addEventListener('pagehide', hide);
      return () => {
        document.removeEventListener('visibilitychange', changed);
        window.removeEventListener('pageshow', changed);
        window.removeEventListener('pagehide', hide);
      };
    },
  };
}
export class ScreenAwakeController {
  private recording = false;
  private pageHidden = false;
  private disposed = false;
  private epoch = 0;
  private pending = false;
  private held: { sentinel: ScreenSentinel; listener: () => void } | null = null;
  private unlisten: () => void;
  state: ScreenAwakeState;
  constructor(
    private environment: ScreenAwakeEnvironment,
    enabled: boolean,
    private changed: (state: ScreenAwakeState) => void,
  ) {
    this.state = {
      enabled,
      status: enabled ? (environment.request ? 'idle' : 'unsupported') : 'off',
    };
    this.unlisten = environment.listen((hidden) => {
      if (this.disposed) return;
      if (hidden || !environment.visible()) {
        this.pageHidden = true;
        this.invalidate();
        this.report(this.state.enabled ? (environment.request ? 'idle' : 'unsupported') : 'off');
      } else {
        this.pageHidden = false;
        this.ensure();
      }
    });
  }
  private report(status: ScreenAwakeStatus) {
    if (this.state.status === status) return;
    this.state = { ...this.state, status };
    this.changed(this.state);
  }
  private wanted() {
    return (
      !this.disposed &&
      !this.pageHidden &&
      this.recording &&
      this.state.enabled &&
      this.environment.visible()
    );
  }
  private release(sentinel: ScreenSentinel) {
    try {
      void sentinel.release().catch(() => {});
    } catch {}
  }
  private invalidate() {
    this.epoch++;
    const held = this.held;
    this.held = null;
    if (held) {
      held.sentinel.removeEventListener('release', held.listener);
      this.release(held.sentinel);
    }
  }
  setEnabled(enabled: boolean) {
    if (this.disposed) return;
    this.state = { ...this.state, enabled };
    this.changed(this.state);
    if (!enabled) {
      this.invalidate();
      this.report('off');
    } else {
      if (!this.wanted()) this.report(this.environment.request ? 'idle' : 'unsupported');
      this.ensure();
    }
  }
  setRecording(recording: boolean) {
    if (this.disposed) return;
    this.recording = recording;
    if (!recording) {
      this.invalidate();
      this.report(this.state.enabled ? (this.environment.request ? 'idle' : 'unsupported') : 'off');
    } else this.ensure();
  }
  private ensure() {
    if (!this.wanted()) return;
    if (!this.environment.request) {
      this.report('unsupported');
      return;
    }
    if (this.held || this.pending) return;
    const epoch = this.epoch;
    this.pending = true;
    this.report('requesting');
    // Invoke synchronously in the click stack. Promise settlement must never block audio.
    let request: Promise<ScreenSentinel>;
    try {
      request = this.environment.request();
    } catch {
      request = Promise.reject(new Error('wake lock refused'));
    }
    void request
      .then(
        (sentinel) => {
          if (epoch !== this.epoch || !this.wanted()) {
            this.release(sentinel);
            return;
          }
          if (sentinel.released) {
            this.report('unavailable');
            return;
          }
          const listener = () => {
            if (this.held?.sentinel !== sentinel) return;
            sentinel.removeEventListener('release', listener);
            this.held = null;
            this.report(this.wanted() ? 'unavailable' : this.state.enabled ? 'idle' : 'off');
            // System revocation is not a retry loop. Next visible event/user action may retry.
          };
          this.held = { sentinel, listener };
          sentinel.addEventListener('release', listener);
          this.report('active');
        },
        () => {
          if (epoch === this.epoch && this.wanted()) this.report('unavailable');
        },
      )
      .finally(() => {
        this.pending = false;
        // A pause/resume or hide/show may have superseded the single in-flight request.
        if (epoch !== this.epoch && this.wanted()) this.ensure();
      });
  }
  dispose() {
    if (this.disposed) return;
    this.disposed = true;
    this.recording = false;
    this.invalidate();
    this.unlisten();
  }
}
export function screenAwakeLabel(status: ScreenAwakeStatus) {
  return {
    off: tr('已关闭'),
    idle: tr('录音时自动开启'),
    requesting: tr('正在申请常亮'),
    active: tr('屏幕常亮已开启'),
    unavailable: tr('系统暂未允许常亮'),
    unsupported: tr('此浏览器不支持常亮'),
  }[status];
}
