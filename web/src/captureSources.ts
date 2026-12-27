import { t as tr } from './i18n';
export type CaptureMode = 'mic' | 'system' | 'mix';
export const captureLabels: Record<CaptureMode, string> = {
  mic: tr('麦克风'),
  system: tr('本机音频'),
  mix: tr('麦克风 + 本机音频'),
};
export function systemCaptureReason(devices = navigator.mediaDevices, ua = navigator.userAgent) {
  if (!devices?.getDisplayMedia)
    return tr('当前浏览器没有共享音频入口，请使用桌面版 Chrome 或 Edge');
  if (/Android|iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1))
    return tr('手机和平板暂不支持本机音频采集');
  if (!/Chrome\/|Chromium\/|Edg\//.test(ua))
    return tr('当前浏览器暂不提供本机音频录音，请使用桌面版 Chrome 或 Edge');
  return '';
}
export type CaptureSources = {
  streams: MediaStream[];
  mode: CaptureMode;
  stop: () => void;
  surface: string;
};
export type MixedCapturePreparation =
  | { stage: 'microphone' | 'sharing' }
  | { stage: 'ready'; share: () => void };

export function requiresMixedPreparation(ua = navigator.userAgent) {
  return /\bElectron\//.test(ua);
}

const cancelled = () => new Error(tr('已取消录音准备'));
const stopStream = (stream: MediaStream) => stream.getTracks().forEach((track) => track.stop());
function hasLiveAudio(stream: MediaStream) {
  const tracks = stream.getAudioTracks();
  return tracks.length > 0 && tracks.every((track) => track.readyState === 'live');
}

function untilCancelled(request: Promise<MediaStream>, signal?: AbortSignal) {
  if (!signal) return request;
  return new Promise<MediaStream>((resolve, reject) => {
    const abort = () => reject(cancelled());
    signal.addEventListener('abort', abort, { once: true });
    if (signal.aborted) {
      signal.removeEventListener('abort', abort);
      abort();
    }
    void request.then(
      (stream) => {
        signal.removeEventListener('abort', abort);
        if (signal.aborted) stopStream(stream);
        else resolve(stream);
      },
      (error) => {
        signal.removeEventListener('abort', abort);
        reject(error);
      },
    );
  });
}

async function requestMicrophone(mixed: boolean, signal?: AbortSignal) {
  if (!navigator.mediaDevices?.getUserMedia)
    throw new Error(tr('当前浏览器无法录音，请使用 HTTPS 下的 Safari 或 Chrome'));
  try {
    return await untilCancelled(
      navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      }),
      signal,
    );
  } catch (error) {
    if (!mixed || signal?.aborted) throw error;
    if (error instanceof DOMException) {
      if (['NotAllowedError', 'PermissionDeniedError'].includes(error.name))
        throw new Error(tr('麦克风接通请求未获允许，请在录音所在窗口确认麦克风授权后重试'), {
          cause: error,
        });
      if (error.name === 'NotFoundError')
        throw new Error(tr('未找到可用麦克风，请连接设备后重试'), { cause: error });
    }
    throw new Error(tr('无法接通麦克风，请检查输入设备后重试'), { cause: error });
  }
}

async function requestDisplay(mixed: boolean) {
  try {
    const options: DisplayMediaStreamOptions & { systemAudio: string; selfBrowserSurface: string } =
      {
        video: true,
        audio: { suppressLocalAudioPlayback: false } as MediaTrackConstraints,
        systemAudio: 'include',
        selfBrowserSurface: 'exclude',
      };
    return await navigator.mediaDevices.getDisplayMedia(options);
  } catch (error) {
    if (error instanceof DOMException) {
      if (error.name === 'NotAllowedError')
        throw new Error(tr('已取消共享或共享权限未开启，未开始录音'));
      if (error.name === 'NotReadableError')
        throw new Error(tr('系统暂时无法共享声音，请检查浏览器的屏幕与系统音频录制权限后重试'));
      if (error.name === 'InvalidStateError')
        throw new Error(
          mixed
            ? tr('本机音频共享未打开，请回到录音窗口后重试')
            : tr('请保持页面在前台，并直接点击开始录音以选择共享来源'),
        );
      if (error.name === 'NotFoundError')
        throw new Error(tr('没有可共享的声音来源，请返回选择麦克风'));
    }
    if (mixed) throw new Error(tr('本机音频共享未完成，未开始混录'), { cause: error });
    throw error;
  }
}

function waitForMixedDisplay(
  mic: MediaStream,
  prepare: (state: MixedCapturePreparation) => void,
  signal?: AbortSignal,
) {
  return new Promise<MediaStream>((resolve, reject) => {
    const tracks = mic.getAudioTracks();
    // The session attaches its worklet only after both sources are ready.
    let settled = false;
    let sharing = false;
    function finish() {
      if (settled) return false;
      settled = true;
      signal?.removeEventListener('abort', abort);
      tracks.forEach((track) => track.removeEventListener('ended', disconnected));
      return true;
    }
    function fail(error: unknown) {
      if (finish()) reject(error);
    }
    function abort() {
      fail(cancelled());
    }
    function disconnected() {
      fail(new Error(tr('麦克风已断开，未开始混录')));
    }
    signal?.addEventListener('abort', abort, { once: true });
    tracks.forEach((track) => track.addEventListener('ended', disconnected, { once: true }));
    if (signal?.aborted) {
      abort();
      return;
    }
    if (!hasLiveAudio(mic)) {
      disconnected();
      return;
    }
    prepare({
      stage: 'ready',
      share: () => {
        if (settled || sharing) return;
        if (!hasLiveAudio(mic)) {
          disconnected();
          return;
        }
        sharing = true;
        // The second click calls getDisplayMedia synchronously, with fresh user activation.
        prepare({ stage: 'sharing' });
        if (settled) return;
        void requestDisplay(true).then((stream) => {
          if (finish()) resolve(stream);
          else stopStream(stream);
        }, fail);
      },
    });
  });
}

/** Mute without ending the track or its permission lifetime. Mix order is display, mic. */
export function setCaptureSourceMuted(
  sources: CaptureSources,
  index: number,
  muted: boolean,
): boolean {
  if (sources.mode !== 'mix' || (index !== 0 && index !== 1)) return false;
  const tracks = sources.streams[index]?.getAudioTracks();
  if (!tracks?.length || tracks.some((track) => track.readyState !== 'live')) return false;
  tracks.forEach((track) => {
    track.enabled = !muted;
  });
  return true;
}
export async function acquireCapture(
  mode: CaptureMode,
  signal?: AbortSignal,
  prepareMix?: (state: MixedCapturePreparation) => void,
): Promise<CaptureSources> {
  const streams: MediaStream[] = [];
  const stop = () => streams.forEach(stopStream);
  const check = () => {
    if (signal?.aborted) throw cancelled();
  };
  signal?.addEventListener('abort', stop, { once: true });
  let surface = '';
  try {
    check();
    if (mode !== 'mic') {
      const reason = systemCaptureReason();
      if (reason) throw new Error(reason);
    }
    let display: MediaStream | undefined;
    if (mode === 'mix' && prepareMix) {
      prepareMix({ stage: 'microphone' });
      const mic = await requestMicrophone(true, signal);
      streams.push(mic);
      check();
      display = await waitForMixedDisplay(mic, prepareMix, signal);
    } else if (mode !== 'mic') {
      // Open the picker directly from the click for one-step capture.
      display = await untilCancelled(requestDisplay(false), signal);
    } else {
      streams.push(await requestMicrophone(false, signal));
    }
    if (display) {
      streams.unshift(display);
      check();
      if (!hasLiveAudio(display))
        throw new Error(tr('未共享音频，请重新选择并勾选“共享音频”；不会自动改用麦克风'));
      surface = display.getVideoTracks()[0]?.getSettings().displaySurface || tr('未知共享来源');
      // Keep the permission lifetime paired with audio without rendering or uploading video.
      display.getVideoTracks().forEach((track) => {
        track.enabled = false;
      });
    }
    if (mode === 'mix' && !prepareMix) streams.push(await requestMicrophone(false, signal));
    check();
    if (streams.some((stream) => !hasLiveAudio(stream)))
      throw new Error(tr('音频来源已断开，请重新选择'));
    return {
      streams,
      mode,
      stop: () => {
        signal?.removeEventListener('abort', stop);
        stop();
      },
      surface,
    };
  } catch (error) {
    signal?.removeEventListener('abort', stop);
    stop();
    throw error;
  }
}
