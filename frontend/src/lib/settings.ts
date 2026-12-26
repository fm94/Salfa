/* Settings helpers: patch settings through the API and keep store + DOM in sync. */

import { api } from './api';
import { useStore } from './store';
import type { SettingsData } from './types';

export async function applySettingsPatch(patch: Record<string, unknown>): Promise<SettingsData> {
  const res = await api.patchSettings(patch);
  useStore.setState({ settings: res });
  useStore.getState().applyUi(res);
  return res;
}
