/* Server profiles: the implicit local backend (this page's origin) + user-added remote ones.
 *
 * Profiles are persisted in localStorage (tokens included — same trust boundary as the existing
 * `salfa.token` key; the GUI talks to the backend directly over LAN/VPN with the access token). */

import { uid } from './format';

export type ServerStatus = 'unknown' | 'online' | 'offline';

export interface ServerProfile {
  id: string;
  name: string;
  /** '' = the server that served this page (same origin). */
  baseUrl: string;
  token: string;
  isLocal: boolean;
  status: ServerStatus;
  version?: string;
  error?: string;
}

export const LOCAL_SERVER_ID = 'local';
const LS_SERVERS = 'salfa.servers.v1';
export const LS_TOKEN = 'salfa.token';
export const LS_BASE = 'salfa.baseUrl';
export const LS_ACTIVE = 'salfa.activeTask';

export interface StoredServer {
  id: string;
  name: string;
  baseUrl: string;
  token: string;
  isLocal: boolean;
}

export function normalizeBaseUrl(raw: string): string {
  const v = (raw || '').trim().replace(/\/+$/, '');
  if (!v) return '';
  try {
    const u = new URL(v);
    if (u.origin === window.location.origin) return '';
  } catch {
    /* not a full URL: keep it as typed; verify() will report the error */
  }
  return v;
}

export function serverUrl(profile: Pick<ServerProfile, 'baseUrl'>): string {
  return profile.baseUrl || window.location.origin;
}

export function serverHost(profile: Pick<ServerProfile, 'baseUrl'>): string {
  try {
    return new URL(serverUrl(profile)).host;
  } catch {
    return profile.baseUrl || 'local';
  }
}

export function defaultServerName(baseUrl: string): string {
  try {
    return new URL(baseUrl).host;
  } catch {
    return baseUrl || 'Remote';
  }
}

export function localProfile(token: string, name = 'Local'): ServerProfile {
  return { id: LOCAL_SERVER_ID, name, baseUrl: '', token: token || '', isLocal: true, status: 'unknown' };
}

export function remoteProfile(name: string, baseUrl: string, token: string): ServerProfile {
  return {
    id: uid('srv'),
    name: (name || '').trim() || defaultServerName(baseUrl),
    baseUrl: normalizeBaseUrl(baseUrl),
    token: token || '',
    isLocal: false,
    status: 'unknown',
  };
}

export function loadSavedServers(): { activeId: string; profiles: StoredServer[] } | null {
  try {
    const raw = localStorage.getItem(LS_SERVERS);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { activeId?: string; profiles?: StoredServer[] };
    if (!parsed || !Array.isArray(parsed.profiles)) return null;
    const profiles = parsed.profiles.filter((p) => p && typeof p.id === 'string' && typeof p.baseUrl === 'string');
    if (!profiles.length) return null;
    return { activeId: parsed.activeId || LOCAL_SERVER_ID, profiles };
  } catch {
    return null;
  }
}

export function saveServers(activeId: string, profiles: ServerProfile[]): void {
  try {
    const stored: StoredServer[] = profiles.map((p) => ({
      id: p.id, name: p.name, baseUrl: p.baseUrl, token: p.token, isLocal: p.isLocal,
    }));
    localStorage.setItem(LS_SERVERS, JSON.stringify({ activeId, profiles: stored }));
  } catch {
    /* private mode / quota */
  }
}

export function publicServers(profiles: ServerProfile[]): ServerProfile[] {
  return profiles.map((p) => ({ ...p }));
}
