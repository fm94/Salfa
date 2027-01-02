/* Settings helpers: patch settings through the API and keep store + DOM in sync. */

import { api } from './api';
import { useStore } from './store';
import { unloadStt } from './stt';
import type { SettingsData } from './types';

export async function applySettingsPatch(patch: Record<string, unknown>): Promise<SettingsData> {
  const res = await api.patchSettings(patch);
  useStore.setState({ settings: res });
  useStore.getState().applyUi(res);
  // Turning dictation off releases the offline speech worker/model memory immediately,
  // even when the patch comes from Settings while no chat composer is mounted.
  if (res.stt && !res.stt.enabled) unloadStt();
  return res;
}
