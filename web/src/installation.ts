import { t as tr } from './i18n';
/** Non-secret server capabilities, loaded before mounting the private workspace. */
export type Installation = {
  first_run: boolean;
  live_asr: boolean;
  file_asr: boolean;
  ai: boolean;
  voiceprint: boolean;
  vision: boolean;
  /** Whether a new report can run. Existing reports never need a provider. */
  echo: boolean;
  echo_paused: boolean;
};
export const installation: Installation = {
  first_run: false,
  live_asr: false,
  file_asr: false,
  ai: false,
  vision: false,
  voiceprint: false,
  echo: false,
  echo_paused: false,
};

export async function loadInstallation() {
  const response = await fetch('/api/setup', {
    cache: 'no-store',
    signal: AbortSignal.timeout(10000),
  });
  if (!response.ok) throw Error(tr('无法连接 Glean'));
  const data = await response.json();
  for (const key of Object.keys(installation) as (keyof Installation)[]) {
    installation[key] = data[key] === true;
  }
}
