/* Global client state (zustand): connection, tasks, per-task detail, live events. */

import { create } from 'zustand';
import { api, apiFor, configureApi, ApiError } from './api';
import {
  LOCAL_SERVER_ID, LS_ACTIVE, LS_BASE, LS_TOKEN, loadSavedServers, localProfile, normalizeBaseUrl, remoteProfile,
  saveServers, serverHost, type ServerProfile,
} from './servers';
import { connectWs, type WsHandle } from './ws';
import { uid } from './format';
import type {
  Agent, Approval, BranchRoot, ChangesData, Learning, Message, Meta, PageId, ProcessInfo, Question, SettingsData, TabId, Task, UpdateStatus, WsEvent,
} from './types';

type ActiveView = { kind: 'task'; id: string } | { kind: 'page'; page: PageId; param?: string } | { kind: 'home' } | null;

export interface OpenFileTab {
  root: string;
  path: string;
  mode: 'code' | 'diff';
}

export interface DetailState {
  loaded: boolean;
  messages: Message[];
  pendingApprovals: Approval[];
  pendingQuestions: Question[];
  processes: ProcessInfo[];
  changes: ChangesData | null;
  branches: BranchRoot[];
  tab: TabId;
  filePath: string | null;
  fileRoot: string;
  fileMode: 'code' | 'diff';
  openFiles: OpenFileTab[];
  focusChange: { path: string; nonce: number } | null;
  fileRefresh: number;
  unread: boolean;
}

interface Toast {
  id: string;
  kind: 'info' | 'success' | 'error';
  title: string;
  detail?: string;
}

const MAX_CACHED_DETAILS = 6;

export function emptyDetail(): DetailState {
  return {
    loaded: false,
    messages: [],
    pendingApprovals: [],
    pendingQuestions: [],
    processes: [],
    changes: null,
    branches: [],
    tab: 'chat',
    filePath: null,
    fileRoot: '',
    fileMode: 'code',
    openFiles: [],
    focusChange: null,
    fileRefresh: 0,
    unread: false,
  };
}

interface Store {
  booted: boolean;
  conn: 'booting' | 'need_connection' | 'connected';
  connError: string | null;
  wsOpen: boolean;
  token: string;
  baseUrl: string;
  servers: ServerProfile[];
  activeServerId: string;
  meta: Meta | null;
  settings: SettingsData | null;
  updateStatus: UpdateStatus | null;
  agents: Agent[];
  tasks: Record<string, Task>;
  taskOrder: string[];
  active: ActiveView;
  details: Record<string, DetailState>;
  toasts: Toast[];
  learningsVersion: number;
  memoryVersion: number;
  skillsVersion: number;
  mcpVersion: number;
  debugVersion: number;
  sidebarOpen: boolean;

  boot: () => Promise<void>;
  connectTo: (baseUrl: string, token: string) => Promise<boolean>;
  disconnect: () => void;
  addServer: (input: { name?: string; baseUrl: string; token: string }) => Promise<{ ok: boolean; error?: string }>;
  updateServer: (id: string, input: { name?: string; baseUrl: string; token: string }) => Promise<{ ok: boolean; error?: string }>;
  removeServer: (id: string) => Promise<void>;
  switchServer: (id: string) => Promise<boolean>;
  refreshServerStatuses: () => Promise<void>;
  restartServer: (id: string) => Promise<boolean>;
  createTaskOnServer: (serverId: string, body: Record<string, unknown>) => Promise<Task | null>;
  createQuickChat: () => Promise<Task | null>;
  loadEverything: () => Promise<void>;
  refreshTasks: () => Promise<void>;
  refreshSettings: () => Promise<void>;
  refreshAgents: () => Promise<void>;
  openTask: (id: string) => void;
  openPage: (page: PageId, param?: string) => void;
  refreshDetail: (id: string) => Promise<void>;
  refreshBranches: (id: string, force?: boolean) => Promise<void>;
  fetchChanges: (id: string, force?: boolean) => Promise<void>;
  patchDetail: (id: string, patch: Partial<DetailState>) => void;
  toast: (kind: Toast['kind'], title: string, detail?: string) => void;
  dismissToast: (id: string) => void;
  handleEvent: (ev: WsEvent) => void;
  sendMessage: (taskId: string, text: string, mode?: 'queue' | 'steer', attachmentIds?: string[]) => Promise<boolean>;
  createTask: (body: Record<string, unknown>) => Promise<Task | null>;
  deleteTask: (id: string) => Promise<void>;
  resolveApproval: (approval: Approval, decision: 'allow' | 'deny', reason?: string, remember?: boolean) => Promise<void>;
  answerQuestion: (q: Question, answer: string) => Promise<void>;
  applyUi: (settings: SettingsData) => void;
  setSidebarOpen: (open: boolean) => void;
  mobile: boolean;
  setMobile: (mobile: boolean) => void;
  openHome: () => void;
}

let wsHandle: WsHandle | null = null;
let localRegistryToken = '';
let announcedUpdate = '';
const changesInflight = new Map<string, Promise<void>>();

function storedRemoteProfiles(servers: ServerProfile[]): { id: string; name: string; baseUrl: string; token: string; isLocal: boolean }[] {
  return servers
    .filter((s) => !s.isLocal && s.baseUrl)
    .map((s) => ({ id: s.id, name: s.name, baseUrl: s.baseUrl, token: s.token, isLocal: false }));
}

async function syncServerRegistry(activeId: string, servers: ServerProfile[]): Promise<void> {
  if (!localRegistryToken) return;
  try {
    await apiFor({ baseUrl: '', token: localRegistryToken }).putClientServers({
      active_id: activeId === LOCAL_SERVER_ID ? LOCAL_SERVER_ID : activeId,
      profiles: storedRemoteProfiles(servers),
    });
  } catch {
    /* older backend or local server unreachable — localStorage still holds the list */
  }
}

function persistServers(activeId: string, servers: ServerProfile[]): void {
  saveServers(activeId, servers);
  try {
    const active = servers.find((s) => s.id === activeId);
    if (active) {
      localStorage.setItem(LS_TOKEN, active.token);
      localStorage.setItem(LS_BASE, active.baseUrl);
    }
  } catch {
    /* private mode */
  }
  void syncServerRegistry(activeId, servers);
}

function announceUpdate(get: () => Store, st: UpdateStatus | null | undefined): void {
  if (!st || !st.can_update || st.reason !== 'update_available') return;
  const key = st.latest_tag || st.latest_version || '';
  if (!key || announcedUpdate === key) return;
  announcedUpdate = key;
  get().toast('info', `Update available: ${key}`, `v${st.version} → ${key} — open Settings → Update.`);
}

function applyUiToDom(settings: SettingsData | null) {
  const ui = settings?.ui;
  const el = document.documentElement;
  el.dataset.theme = ui?.theme || 'dark';
  el.dataset.accent = ui?.accent || 'indigo';
  el.dataset.density = ui?.density || 'comfortable';
}

function sortTaskOrder(tasks: Record<string, Task>): string[] {
  return Object.values(tasks)
    .sort((a, b) => (b.updated_at || 0) - (a.updated_at || 0))
    .map((t) => t.id);
}

function insertMessage(messages: Message[], msg: Message): Message[] {
  const idx = messages.findIndex((m) => m.seq === msg.seq);
  let next: Message[];
  if (idx >= 0) {
    next = messages.slice();
    next[idx] = msg;
  } else {
    next = [...messages, msg];
  }
  next.sort((a, b) => a.seq - b.seq);
  return next;
}

/* ---- live text deltas -------------------------------------------------------
   WebSocket frames can be tiny and frequent (or arrive in bursts). Buffer them here
   and flush at most every ~20 ms. Live stream text lives in its own tiny store so a token
   flush only re-renders the one LiveMessage slot — not TaskView/ChatTab and the whole
   transcript (which used to happen ~50×/s while streaming). */
export interface LiveState { streamId: string; text: string; reasoning: string }
export const useLiveStore = create<{ streams: Record<string, LiveState> }>(() => ({ streams: {} }));

function setLiveStream(tid: string, live: LiveState): void {
  useLiveStore.setState((s) => ({ streams: { ...s.streams, [tid]: live } }));
}

function clearLiveStream(tid: string): void {
  const cur = useLiveStore.getState().streams;
  if (!(tid in cur)) return;
  const streams = { ...cur };
  delete streams[tid];
  useLiveStore.setState({ streams });
}

interface LiveChunk { streamId: string; text: string; reasoning: string }
const pendingLive: Record<string, LiveChunk> = {};
let liveFlushTimer: ReturnType<typeof setTimeout> | null = null;

function flushPendingLive(): void {
  liveFlushTimer = null;
  const ids = Object.keys(pendingLive);
  if (!ids.length) return;
  const batch: Record<string, LiveChunk> = {};
  for (const id of ids) {
    batch[id] = pendingLive[id];
    delete pendingLive[id];
  }
  const details = useStore.getState().details;
  useLiveStore.setState((s) => {
    const streams = { ...s.streams };
    let changed = false;
    for (const id of ids) {
      const d = details[id];
      if (!d || !d.loaded) continue;
      const b = batch[id];
      const cur = streams[id];
      const base = cur && cur.streamId === b.streamId ? cur : { streamId: b.streamId, text: '', reasoning: '' };
      streams[id] = { streamId: base.streamId, text: base.text + b.text, reasoning: base.reasoning + b.reasoning };
      changed = true;
    }
    return changed ? { streams } : {};
  });
}

function queueLiveDelta(tid: string, streamId: string, channel: string, delta: string): void {
  const cur = pendingLive[tid] || (pendingLive[tid] = { streamId, text: '', reasoning: '' });
  if (cur.streamId !== streamId) {
    cur.streamId = streamId;
    cur.text = '';
    cur.reasoning = '';
  }
  if (channel === 'reasoning') cur.reasoning += delta;
  else cur.text += delta;
  if (liveFlushTimer == null) liveFlushTimer = setTimeout(flushPendingLive, 20);
}

function clearPendingLive(tid: string): void {
  delete pendingLive[tid];
}

/* Drop every buffered stream, pending flush and debounced changes refresh — called when the
 * connection or default server changes so stale timers never hit the new backend. */
function resetLiveState(): void {
  for (const id of Object.keys(pendingLive)) delete pendingLive[id];
  if (liveFlushTimer != null) {
    clearTimeout(liveFlushTimer);
    liveFlushTimer = null;
  }
  for (const timer of changeTimers.values()) window.clearTimeout(timer);
  changeTimers.clear();
  useLiveStore.setState({ streams: {} });
}

export const useStore = create<Store>((set, get) => ({
  booted: false,
  conn: 'booting',
  connError: null,
  wsOpen: false,
  token: '',
  baseUrl: '',
  servers: [],
  activeServerId: LOCAL_SERVER_ID,
  meta: null,
  settings: null,
  updateStatus: null,
  agents: [],
  tasks: {},
  taskOrder: [],
  active: null,
  details: {},
  toasts: [],
  learningsVersion: 0,
  memoryVersion: 0,
  skillsVersion: 0,
  mcpVersion: 0,
  debugVersion: 0,
  sidebarOpen: false,
  mobile: typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia('(max-width: 860px)').matches
    : false,

  setSidebarOpen: (open) => set({ sidebarOpen: open }),

  applyUi: (settings) => {
    applyUiToDom(settings);
  },

  boot: async () => {
    const injected = (window as unknown as { __SALFA_TOKEN__?: string }).__SALFA_TOKEN__ || '';
    let hashToken = '';
    if (window.location.hash.startsWith('#token=')) {
      hashToken = decodeURIComponent(window.location.hash.slice(7));
      window.history.replaceState(null, '', window.location.pathname + window.location.search);
    }
    let savedToken = '';
    let savedBase = '';
    try {
      savedToken = localStorage.getItem(LS_TOKEN) || '';
      savedBase = localStorage.getItem(LS_BASE) || '';
    } catch { /* ignore */ }
    const normSavedBase = normalizeBaseUrl(savedBase);
    const saved = loadSavedServers();
    let servers: ServerProfile[];
    let activeId: string;
    if (saved) {
      servers = saved.profiles.map((p) => ({
        id: p.id,
        name: p.name || (p.isLocal ? 'Local' : p.baseUrl),
        baseUrl: p.isLocal ? '' : normalizeBaseUrl(p.baseUrl),
        token: p.token || '',
        isLocal: !!p.isLocal,
        status: 'unknown' as const,
      }));
      if (!servers.some((s) => s.isLocal)) servers.unshift(localProfile(''));
      const local = servers.find((s) => s.isLocal)!;
      // A token injected by the local backend (desktop shell / localhost) is authoritative.
      if (injected) local.token = injected;
      else if (!local.token && !normSavedBase && (hashToken || savedToken)) local.token = hashToken || savedToken;
      activeId = servers.some((s) => s.id === saved.activeId) ? saved.activeId : LOCAL_SERVER_ID;
      if (!servers.some((s) => s.id === activeId)) activeId = local.id;
    } else {
      const local = localProfile(injected || (!normSavedBase ? (hashToken || savedToken) : ''));
      servers = [local];
      activeId = local.id;
      if (normSavedBase) {
        // migrate the pre-multi-server single remote connection into the server list
        const remote = remoteProfile('', normSavedBase, hashToken || savedToken);
        remote.token = hashToken || savedToken;
        servers.push(remote);
        activeId = remote.id;
      }
    }
    // The desktop shell picks a new local port on every launch (and after updates), which
    // changes the browser origin and wipes localStorage. Remote server profiles therefore also
    // live on the local backend (GET/PUT /api/client-servers); restore/migrate them here.
    const localBefore = servers.find((s) => s.isLocal);
    const candidateLocalToken = injected || hashToken || localBefore?.token || (!normSavedBase ? savedToken : '');
    if (candidateLocalToken) {
      try {
        const registry = await apiFor({ baseUrl: '', token: candidateLocalToken }).getClientServers();
        const regProfiles: ServerProfile[] = [];
        for (const p of (registry?.profiles || [])) {
          if (!p || typeof p.id !== 'string' || typeof p.baseUrl !== 'string' || p.isLocal) continue;
          const baseUrl = normalizeBaseUrl(p.baseUrl);
          if (!baseUrl) continue;
          regProfiles.push({
            id: p.id, name: p.name || p.baseUrl, baseUrl, token: p.token || '', isLocal: false, status: 'unknown',
          });
        }
        if (regProfiles.length) {
          const merged = [...regProfiles];
          for (const p of servers) {
            if (p.isLocal || !p.baseUrl) continue;
            if (!merged.some((m) => m.id === p.id || m.baseUrl === p.baseUrl)) merged.push(p);
          }
          const localKeep = localBefore || localProfile('');
          servers = [localKeep, ...merged];
          if (registry.active_id && registry.active_id !== 'local' && servers.some((s) => s.id === registry.active_id)) {
            activeId = registry.active_id;
          } else if (registry.active_id === 'local') {
            activeId = localKeep.id;
          } else if (!servers.some((s) => s.id === activeId)) {
            activeId = localKeep.id;
          }
        } else if (registry?.active_id === 'local' && servers.some((s) => s.id === LOCAL_SERVER_ID)) {
          activeId = LOCAL_SERVER_ID;
        }
      } catch {
        /* older backend: keep the localStorage copy */
      }
    }
    const localFinal = servers.find((s) => s.isLocal);
    if (localFinal) {
      if (injected) localFinal.token = injected;
      else if (!localFinal.token && !normSavedBase && (hashToken || savedToken)) localFinal.token = hashToken || savedToken;
    }
    localRegistryToken = localFinal?.token || candidateLocalToken;
    const active = servers.find((s) => s.id === activeId) || servers[0];
    if (hashToken) {
      try { localStorage.setItem(LS_TOKEN, hashToken); } catch { /* ignore */ }
    }
    if (!active || !active.token) {
      set({
        booted: true, conn: 'need_connection', token: '', baseUrl: active?.baseUrl || '',
        servers, activeServerId: active?.id || LOCAL_SERVER_ID,
      });
      return;
    }
    configureApi(active.token, active.baseUrl);
    try {
      const v = await api.verify();
      active.status = 'online';
      active.version = v.version;
    } catch (err) {
      set({
        booted: true, conn: 'need_connection',
        connError: err instanceof ApiError && err.status === 401 ? 'The saved token was rejected. Paste a fresh token from ~/.salfa/token.' : (err as Error).message,
        token: '', baseUrl: active.baseUrl, servers, activeServerId: active.id,
      });
      return;
    }
    persistServers(active.id, servers);
    set({ token: active.token, baseUrl: active.baseUrl, servers, activeServerId: active.id });
    await get().loadEverything();
  },

  connectTo: async (baseUrl, token) => {
    const base = normalizeBaseUrl(baseUrl);
    const cleanToken = token.trim();
    const target = apiFor({ baseUrl: base, token: cleanToken });
    let version = '';
    try {
      const v = await target.verify();
      version = v.version;
    } catch (err) {
      set({ connError: err instanceof ApiError ? err.message : (err as Error).message });
      return false;
    }
    const servers = get().servers.map((s) => ({ ...s }));
    if (!servers.some((s) => s.isLocal)) servers.unshift(localProfile(''));
    let profile: ServerProfile | undefined;
    if (base === '') profile = servers.find((s) => s.isLocal)!;
    else profile = servers.find((s) => !s.isLocal && s.baseUrl === base);
    if (profile) {
      profile.token = cleanToken;
      profile.status = 'online';
      profile.version = version;
      profile.error = undefined;
    } else {
      profile = remoteProfile('', base, cleanToken);
      profile.status = 'online';
      profile.version = version;
      servers.push(profile);
    }
    configureApi(profile.token, profile.baseUrl);
    if (profile.isLocal) localRegistryToken = profile.token;
    persistServers(profile.id, servers);
    set({ token: profile.token, baseUrl: profile.baseUrl, servers, activeServerId: profile.id, connError: null });
    await get().loadEverything();
    return true;
  },

  disconnect: () => {
    wsHandle?.close();
    wsHandle = null;
    resetLiveState();
    try {
      localStorage.removeItem(LS_TOKEN);
      localStorage.removeItem(LS_BASE);
      localStorage.removeItem(LS_ACTIVE);
    } catch { /* ignore */ }
    const active = get().servers.find((s) => s.id === get().activeServerId);
    set({
      conn: 'need_connection', token: '', baseUrl: active?.baseUrl || '', tasks: {}, taskOrder: [], details: {}, active: null, wsOpen: false,
    });
  },

  addServer: async (input) => {
    const base = normalizeBaseUrl(input.baseUrl);
    const token = (input.token || '').trim();
    if (!base) return { ok: false, error: 'Enter the remote server URL (e.g. http://192.168.1.20:8788).' };
    if (!token) return { ok: false, error: 'Paste the access token of that server (~/.salfa/token on the server host).' };
    const target = apiFor({ baseUrl: base, token });
    let version = '';
    try {
      const v = await target.verify();
      version = v.version;
    } catch (err) {
      return { ok: false, error: err instanceof ApiError ? err.message : (err as Error).message };
    }
    const servers = get().servers.map((s) => ({ ...s }));
    let profile = servers.find((s) => !s.isLocal && s.baseUrl === base);
    if (profile) {
      profile.name = (input.name || '').trim() || profile.name;
      profile.token = token;
      profile.status = 'online';
      profile.version = version;
      profile.error = undefined;
    } else {
      profile = remoteProfile(input.name || '', base, token);
      profile.status = 'online';
      profile.version = version;
      servers.push(profile);
    }
    const activeId = get().activeServerId;
    persistServers(activeId, servers);
    set({ servers });
    return { ok: true };
  },

  updateServer: async (id, input) => {
    const s = get();
    const existing = s.servers.find((p) => p.id === id);
    if (!existing) return { ok: false, error: 'Server not found.' };
    if (existing.isLocal) return { ok: false, error: 'The local server cannot be modified here.' };
    const base = normalizeBaseUrl(input.baseUrl);
    const token = (input.token || '').trim();
    if (!base) return { ok: false, error: 'Enter the remote server URL (e.g. http://192.168.1.20:8788).' };
    if (!token) return { ok: false, error: 'Paste the access token of that server (~/.salfa/token on the server host).' };
    if (s.servers.some((p) => !p.isLocal && p.id !== id && p.baseUrl === base)) {
      return { ok: false, error: 'Another server already uses that URL.' };
    }
    let version = '';
    try {
      const v = await apiFor({ baseUrl: base, token }).verify();
      version = v.version;
    } catch (err) {
      return { ok: false, error: err instanceof ApiError ? err.message : (err as Error).message };
    }
    let fallbackName = base;
    try { fallbackName = new URL(base).host; } catch { /* keep raw */ }
    const name = (input.name || '').trim() || fallbackName;
    const servers = s.servers.map((p) => (
      p.id === id
        ? { ...p, name, baseUrl: base, token, status: 'online' as const, version, error: undefined }
        : p
    ));
    const updated = servers.find((p) => p.id === id)!;
    if (s.activeServerId === id) {
      wsHandle?.close();
      wsHandle = null;
      resetLiveState();
      configureApi(updated.token, updated.baseUrl);
      try { localStorage.removeItem(LS_ACTIVE); } catch { /* ignore */ }
      persistServers(id, servers);
      set({
        servers, token: updated.token, baseUrl: updated.baseUrl, connError: null,
        tasks: {}, taskOrder: [], details: {}, active: null, wsOpen: false, meta: null, settings: null, agents: [],
      });
      await get().loadEverything();
    } else {
      persistServers(s.activeServerId, servers);
      set({ servers });
    }
    return { ok: true };
  },

  removeServer: async (id) => {
    const target = get().servers.find((s) => s.id === id);
    if (!target || target.isLocal) return;
    const servers = get().servers.filter((s) => s.id !== id);
    const wasActive = get().activeServerId === id;
    if (wasActive) {
      const local = servers.find((s) => s.isLocal);
      persistServers(local?.id || LOCAL_SERVER_ID, servers);
      set({ servers });
      if (local && local.token) {
        await get().switchServer(local.id);
      } else {
        wsHandle?.close();
        wsHandle = null;
        resetLiveState();
        configureApi('', '');
        set({ activeServerId: local?.id || LOCAL_SERVER_ID, token: '', baseUrl: '', conn: 'need_connection', tasks: {}, taskOrder: [], details: {}, active: null, wsOpen: false });
      }
    } else {
      persistServers(get().activeServerId, servers);
      set({ servers });
    }
  },

  switchServer: async (id) => {
    const s = get();
    const profile = s.servers.find((p) => p.id === id);
    if (!profile) return false;
    if (!profile.token) {
      s.toast('error', 'No access token', `Add the access token for ${profile.name} in Settings → Backend.`);
      return false;
    }
    if (s.activeServerId === id && s.conn === 'connected') return true;
    const target = apiFor(profile);
    let version = '';
    try {
      const v = await target.verify();
      version = v.version;
    } catch (err) {
      const msg = (err as Error).message;
      set((st) => ({ servers: st.servers.map((p) => (p.id === id ? { ...p, status: 'offline' as const, error: msg } : p)) }));
      s.toast('error', `Could not connect to ${profile.name}`, msg);
      return false;
    }
    wsHandle?.close();
    wsHandle = null;
    resetLiveState();
    configureApi(profile.token, profile.baseUrl);
    try { localStorage.removeItem(LS_ACTIVE); } catch { /* ignore */ }
    const servers = s.servers.map((p) => (p.id === id ? { ...p, status: 'online' as const, version, error: undefined } : p));
    persistServers(id, servers);
    set({
      activeServerId: id, token: profile.token, baseUrl: profile.baseUrl, servers, connError: null,
      tasks: {}, taskOrder: [], details: {}, active: null, wsOpen: false, meta: null, settings: null, agents: [],
    });
    await get().loadEverything();
    const after = get();
    after.toast('info', `Server: ${profile.name}`, `${serverHost(profile)} — default server switched.`);
    return true;
  },

  refreshServerStatuses: async () => {
    const { servers, activeServerId, meta, conn } = get();
    if (!servers.length) return;
    const results = await Promise.all(servers.map(async (p) => {
      if (p.id === activeServerId && conn === 'connected') {
        return { id: p.id, status: 'online' as const, version: meta?.version || p.version, error: undefined };
      }
      if (!p.token) return { id: p.id, status: 'offline' as const, version: p.version, error: 'No token' };
      try {
        const v = await apiFor(p).verify();
        return { id: p.id, status: 'online' as const, version: v.version, error: undefined };
      } catch (err) {
        return { id: p.id, status: 'offline' as const, version: p.version, error: err instanceof ApiError ? err.message : (err as Error).message };
      }
    }));
    set((st) => ({
      servers: st.servers.map((p) => {
        const r = results.find((x) => x.id === p.id);
        return r ? { ...p, status: r.status, version: r.version, error: r.error } : p;
      }),
    }));
  },

  restartServer: async (id) => {
    const s = get();
    const profile = s.servers.find((p) => p.id === id);
    if (!profile) {
      s.toast('error', 'Server not found', 'Refresh and try again.');
      return false;
    }
    if (!profile.token) {
      s.toast('error', 'No access token', `Add the access token for ${profile.name} first.`);
      return false;
    }
    try {
      const target = apiFor({ baseUrl: profile.baseUrl, token: profile.token });
      await target.restartBackend();
      // The backend answers before it exits; wait for the actual down→up cycle so we never
      // reload or report success against the old process.
      const downDeadline = Date.now() + 12_000;
      let sawDown = false;
      while (Date.now() < downDeadline) {
        await new Promise((r) => window.setTimeout(r, 300));
        try {
          await target.health();
        } catch {
          sawDown = true;
          break;
        }
      }
      if (!sawDown) throw new Error('The backend did not restart in time.');
      const upDeadline = Date.now() + 50_000;
      let up = false;
      while (Date.now() < upDeadline) {
        await new Promise((r) => window.setTimeout(r, 400));
        try {
          const h = await target.health();
          if (h?.ok) { up = true; break; }
        } catch { /* still starting */ }
      }
      if (!up) throw new Error('The restarted backend did not come back in time.');
      if (get().activeServerId === id) {
        get().toast('success', `${profile.name} restarted`, 'Reloading…');
        window.setTimeout(() => window.location.reload(), 400);
        return true;
      }
      await get().refreshServerStatuses();
      get().toast('success', `${profile.name} restarted`);
      return true;
    } catch (err) {
      get().toast('error', `Could not restart ${profile.name}`, (err as Error).message || 'Backend restart failed.');
      return false;
    }
  },

  createTaskOnServer: async (serverId, body) => {
    const s = get();
    if (serverId === s.activeServerId) return get().createTask(body);
    const profile = s.servers.find((p) => p.id === serverId);
    if (!profile) {
      s.toast('error', 'Server not found', 'Pick another server for this task.');
      return null;
    }
    if (!profile.token) {
      s.toast('error', 'No access token', `Add the access token for ${profile.name} in Settings → Backend.`);
      return null;
    }
    let task: Task;
    try {
      const res = await apiFor(profile).createTask(body);
      task = res.task;
    } catch (err) {
      s.toast('error', 'Could not create the task', (err as Error).message);
      return null;
    }
    const ok = await get().switchServer(serverId);
    if (!ok) {
      s.toast('info', 'Task created on another server', `${profile.name} answered, but switching to it failed.`);
      return null;
    }
    set((st) => {
      const tasks = { ...st.tasks, [task.id]: task };
      return { tasks, taskOrder: sortTaskOrder(tasks) };
    });
    get().openTask(task.id);
    return task;
  },

  createQuickChat: async () => {
    const s = get();
    // Quick chats are created on the active server selected in the status bar (local or remote).
    // There is no separate server picker for them; switching the default switches quick chats too.
    const active = s.servers.find((p) => p.id === s.activeServerId) || s.servers.find((p) => p.isLocal) || s.servers[0];
    if (!active) return null;
    if (active.id === s.activeServerId && s.conn === 'connected') {
      return get().createTask({ kind: 'quick' });
    }
    if (!active.token) {
      s.toast('error', `Can’t create a quick chat on ${active.name}`, 'No access token is available for that server. Add it in Settings → Backend or pick another server.');
      return null;
    }
    let task: Task;
    try {
      const res = await apiFor(active).createTask({ kind: 'quick' });
      task = res.task;
    } catch (err) {
      s.toast('error', `Could not start a quick chat on ${active.name}`, (err as Error).message);
      return null;
    }
    const ok = await get().switchServer(active.id);
    if (!ok) return null;
    set((st) => {
      const tasks = { ...st.tasks, [task.id]: task };
      return { tasks, taskOrder: sortTaskOrder(tasks) };
    });
    get().openTask(task.id);
    return task;
  },

  loadEverything: async () => {
    try {
      const [meta, settings, agentsRes, tasksRes, updateStatus] = await Promise.all([
        api.meta(), api.getSettings(), api.agents(), api.tasks(), api.updateStatus(false).catch(() => null),
      ]);
      const tasks: Record<string, Task> = {};
      for (const t of tasksRes.tasks) tasks[t.id] = t;
      applyUiToDom(settings);
      const activeId = get().activeServerId;
      const servers = get().servers.map((p) => (p.id === activeId ? { ...p, status: 'online' as const, version: meta.version, error: undefined } : p));
      const localP = servers.find((p) => p.isLocal);
      if (localP?.token) localRegistryToken = localP.token;
      persistServers(activeId, servers);
      set({ meta, settings, agents: agentsRes.agents, tasks, taskOrder: sortTaskOrder(tasks), conn: 'connected', booted: true, servers, updateStatus });
      announceUpdate(get, updateStatus);
      void get().refreshServerStatuses();
      // websocket
      wsHandle?.close();
      wsHandle = connectWs(
        (ev) => get().handleEvent(ev),
        (open) => set({ wsOpen: open }),
      );
      // restore active view
      let savedActive = '';
      try {
        savedActive = localStorage.getItem(LS_ACTIVE) || '';
      } catch { /* ignore */ }
      const active = get().active;
      if (get().mobile) {
        // Phones land on the task list (home) instead of jumping straight into a task.
        set({ active: { kind: 'home' } });
      } else if (active && active.kind === 'task' && tasks[active.id]) {
        get().openTask(active.id);
      } else if (savedActive && tasks[savedActive]) {
        get().openTask(savedActive);
      } else if (tasksRes.tasks.length > 0) {
        get().openTask(sortTaskOrder(tasks)[0]);
      } else {
        set({ active: { kind: 'home' } });
      }
    } catch (err) {
      set({ booted: true, conn: 'need_connection', connError: (err as Error).message });
    }
  },

  refreshTasks: async () => {
    try {
      const res = await api.tasks();
      const tasks: Record<string, Task> = {};
      for (const t of res.tasks) tasks[t.id] = t;
      set({ tasks, taskOrder: sortTaskOrder(tasks) });
    } catch { /* ignore */ }
  },

  refreshSettings: async () => {
    try {
      const settings = await api.getSettings();
      applyUiToDom(settings);
      set({ settings });
    } catch { /* ignore */ }
  },

  refreshAgents: async () => {
    try {
      const res = await api.agents();
      set({ agents: res.agents });
    } catch { /* ignore */ }
  },

  openTask: (id) => {
    const s = get();
    const prev = s.details[id];
    // Memory bound: keep at most 6 task transcripts/changes in the client cache (the active
    // one plus the 5 most recently opened). Older entries are re-fetched on demand.
    const entries = Object.entries(s.details).filter(([k]) => k !== id);
    const keep = entries.slice(-(MAX_CACHED_DETAILS - 1));
    const keepKeys = new Set(keep.map(([k]) => k));
    const details: Record<string, DetailState> = {};
    for (const [k] of entries) {
      if (!keepKeys.has(k)) {
        clearLiveStream(k);
        clearPendingLive(k);
      }
    }
    for (const [k, v] of keep) details[k] = v;
    details[id] = prev ? { ...prev, unread: false } : emptyDetail();
    set({ active: { kind: 'task', id }, sidebarOpen: false, details });
    try {
      localStorage.setItem(LS_ACTIVE, id);
    } catch { /* ignore */ }
    void get().refreshDetail(id);
  },

  openPage: (page, param) => {
    set({ active: { kind: 'page', page, param }, sidebarOpen: false });
  },

  setMobile: (mobile) => set({ mobile }),

  openHome: () => {
    set({ active: { kind: 'home' }, sidebarOpen: false });
  },

  refreshDetail: async (id) => {
    try {
      const detail = await api.taskDetail(id);
      if (detail.stream) clearPendingLive(id);
      const running = detail.running || detail.task.status === 'running' || detail.task.status === 'awaiting_approval' || detail.task.status === 'awaiting_input';
      const prevLive = useLiveStore.getState().streams[id];
      if (running && detail.stream && (!prevLive || detail.stream.content.length >= prevLive.text.length)) {
        setLiveStream(id, { streamId: detail.stream.stream_id, text: detail.stream.content, reasoning: detail.stream.reasoning || '' });
      } else if (!running) {
        clearLiveStream(id);
      }
      set((s) => {
        const cur = s.details[id] || emptyDetail();
        const tasks = { ...s.tasks, [detail.task.id]: detail.task };
        return {
          tasks,
          taskOrder: sortTaskOrder(tasks),
          details: {
            ...s.details,
            [id]: {
              ...cur,
              loaded: true,
              messages: detail.messages,
              pendingApprovals: detail.pending_approvals,
              pendingQuestions: detail.pending_questions,
              processes: detail.processes || [],
              tab: cur.loaded ? cur.tab : 'chat',
            },
          },
        };
      });
      void get().fetchChanges(id);
      void get().refreshBranches(id);
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        void get().refreshTasks();
      }
    }
  },

  refreshBranches: async (id, force = false) => {
    try {
      const res = await api.taskBranches(id, force);
      set((s) => {
        const cur = s.details[id];
        if (!cur || cur.branches === res.roots) return s;
        return { details: { ...s.details, [id]: { ...cur, branches: res.roots } } };
      });
    } catch { /* branches are best-effort (non-git folder, task deleted, offline) */ }
  },

  fetchChanges: async (id, force = false) => {
    if (!force) {
      const pending = changesInflight.get(id);
      if (pending) return pending;
    }
    const request = (async () => {
      try {
        const changes = await api.changes(id, force);
        set((s) => {
          const cur = s.details[id] || emptyDetail();
          return { details: { ...s.details, [id]: { ...cur, changes } } };
        });
      } catch { /* ignore */ }
    })();
    if (!force) changesInflight.set(id, request);
    try {
      await request;
    } finally {
      if (changesInflight.get(id) === request) changesInflight.delete(id);
    }
  },

  patchDetail: (id, patch) => {
    set((s) => {
      const cur = s.details[id] || emptyDetail();
      return { details: { ...s.details, [id]: { ...cur, ...patch } } };
    });
  },

  toast: (kind, title, detail) => {
    const id = uid('toast');
    set((s) => ({ toasts: [...s.toasts.slice(-4), { id, kind, title, detail }] }));
    window.setTimeout(() => get().dismissToast(id), kind === 'error' ? 9000 : 4500);
  },

  dismissToast: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),

  sendMessage: async (taskId, text, mode, attachmentIds) => {
    try {
      await api.sendMessage(taskId, text, mode, attachmentIds);
      return true;
    } catch (err) {
      get().toast('error', 'Message not sent', (err as Error).message);
      return false;
    }
  },

  createTask: async (body) => {
    try {
      const res = await api.createTask(body);
      const task = res.task;
      set((s) => {
        const tasks = { ...s.tasks, [task.id]: task };
        return { tasks, taskOrder: sortTaskOrder(tasks) };
      });
      get().openTask(task.id);
      return task;
    } catch (err) {
      get().toast('error', 'Could not create the task', (err as Error).message);
      return null;
    }
  },

  deleteTask: async (id) => {
    try {
      await api.deleteTask(id);
      // Apply the same removal the task.deleted WS event does: the UI must never wait on
      // (or break because of) a missed/reordered event. A later WS event is idempotent.
      applyTaskDeleted(id, set, get);
    } catch (err) {
      get().toast('error', 'Could not delete the task', (err as Error).message);
    }
  },

  resolveApproval: async (approval, decision, reason, remember) => {
    try {
      await api.resolveApproval(approval.id, decision, reason, remember);
      set((s) => {
        const cur = s.details[approval.task_id];
        if (!cur) return s;
        return { details: { ...s.details, [approval.task_id]: { ...cur, pendingApprovals: cur.pendingApprovals.filter((a) => a.id !== approval.id) } } };
      });
    } catch (err) {
      get().toast('error', 'Approval failed', (err as Error).message);
      void get().refreshDetail(approval.task_id);
    }
  },

  answerQuestion: async (q, answer) => {
    try {
      await api.resolveQuestion(q.id, answer);
      set((s) => {
        const cur = s.details[q.task_id];
        if (!cur) return s;
        return { details: { ...s.details, [q.task_id]: { ...cur, pendingQuestions: cur.pendingQuestions.filter((x) => x.id !== q.id) } } };
      });
    } catch (err) {
      get().toast('error', 'Could not send the answer', (err as Error).message);
      void get().refreshDetail(q.task_id);
    }
  },

  handleEvent: (ev) => handleEvent(ev, set, get),
}));

/* ------------------------------------------------------------------------- */
/* Event reducer                                                              */
/* ------------------------------------------------------------------------- */

type SetFn = (partial: Partial<Store> | ((s: Store) => Partial<Store>)) => void;
type GetFn = () => Store;

function updateDetail(set: SetFn, get: GetFn, taskId: string, fn: (d: DetailState) => DetailState) {
  const s = get();
  const cur = s.details[taskId] || emptyDetail();
  set({ details: { ...s.details, [taskId]: fn(cur) } });
}

function applyTaskDeleted(tid: string, set: SetFn, get: GetFn) {
  const s = get();
  if (!tid || !s.tasks[tid]) return;
  const tasks = { ...s.tasks };
  delete tasks[tid];
  const details = { ...s.details };
  delete details[tid];
  clearPendingLive(tid);
  clearLiveStream(tid);
  const active = s.active;
  let nextActive = active;
  if (active && active.kind === 'task' && active.id === tid) {
    const first = sortTaskOrder(tasks)[0];
    nextActive = first ? { kind: 'task', id: first } : { kind: 'home' };
  }
  set({ tasks, taskOrder: sortTaskOrder(tasks), details, active: nextActive });
  if (nextActive && nextActive.kind === 'task' && (!active || active.kind !== 'task' || active.id !== nextActive.id)) {
    void get().refreshDetail(nextActive.id);
  }
}

function handleEvent(ev: WsEvent, set: SetFn, get: GetFn) {
  const s = get();
  const tid = ev.task_id;
  const p = ev.payload || {};
  switch (ev.type) {
    case '__reconnected': {
      void get().refreshTasks();
      void get().refreshSettings();
      void get().refreshAgents();
      const act = get().active;
      if (act && act.kind === 'task') {
        void get().refreshDetail(act.id);
      }
      break;
    }
    case 'task.created':
    case 'task.updated': {
      const task = p.task as Task;
      if (!task) break;
      const tasks = { ...s.tasks, [task.id]: task };
      set({ tasks, taskOrder: sortTaskOrder(tasks) });
      if (task.status !== 'running' && task.status !== 'awaiting_approval' && task.status !== 'awaiting_input') {
        clearPendingLive(task.id);
        clearLiveStream(task.id);
      }
      break;
    }
    case 'task.deleted': {
      applyTaskDeleted(tid || '', set, get);
      break;
    }
    case 'message.created':
    case 'message.updated': {
      const msg = p.message as Message;
      if (!msg || !tid) break;
      updateDetail(set, get, tid, (cur) => ({ ...cur, messages: insertMessage(cur.messages, msg) }));
      break;
    }
    case 'message.completed': {
      const msg = p.message as Message;
      if (!msg || !tid) break;
      // the completed message carries the full text — drop any buffered deltas for this stream
      clearPendingLive(tid);
      const live = useLiveStore.getState().streams[tid];
      if (msg.role === 'assistant' && live && p.stream_id && live.streamId === p.stream_id) clearLiveStream(tid);
      updateDetail(set, get, tid, (cur) => ({ ...cur, messages: insertMessage(cur.messages, msg) }));
      break;
    }
    case 'message.deleted': {
      if (!tid) break;
      updateDetail(set, get, tid, (cur) => ({ ...cur, messages: cur.messages.filter((m) => m.seq !== p.seq) }));
      break;
    }
    case 'process.updated': {
      const proc = p.process as ProcessInfo | undefined;
      if (!proc || !tid) break;
      updateDetail(set, get, tid, (cur) => ({
        ...cur,
        processes: [...cur.processes.filter((x) => x.id !== proc.id), proc].sort((a, b) => b.started_at - a.started_at),
      }));
      break;
    }
    case 'message.delta': {
      if (!tid) break;
      const d = get().details[tid];
      if (!d || !d.loaded) break;
      queueLiveDelta(tid, String(p.stream_id || ''), String(p.channel || 'text'), String(p.delta || ''));
      break;
    }
    case 'run.started': {
      if (!tid) break;
      clearPendingLive(tid);
      const active = get().active;
      if (get().details[tid]?.loaded || (active && active.kind === 'task' && active.id === tid)) {
        setLiveStream(tid, { streamId: String(p.stream_id || ''), text: '', reasoning: '' });
      }
      break;
    }
    case 'run.finished': {
      if (!tid) break;
      clearPendingLive(tid);
      clearLiveStream(tid);
      const d = s.details[tid];
      if (d) {
        void get().fetchChanges(tid);
        void get().refreshBranches(tid, true);
      }
      const task = s.tasks[tid];
      const active = s.active;
      if (task && !(active && active.kind === 'task' && active.id === tid) && p.status === 'idle') {
        // finished in the background
        updateDetail(set, get, tid, (cur) => ({ ...cur, unread: true }));
        get().toast('info', 'Task finished', task.title);
      }
      break;
    }
    case 'run.error': {
      if (!tid) break;
      clearPendingLive(tid);
      clearLiveStream(tid);
      get().toast('error', 'The run stopped with an error', String(p.message || 'Unknown error'));
      break;
    }
    case 'run.retrying': {
      // transient provider retry — surface quietly
      break;
    }
    case 'usage.updated': {
      const task = p.task as Task | undefined;
      if (task) {
        const tasks = { ...s.tasks, [task.id]: task };
        set({ tasks, taskOrder: sortTaskOrder(tasks) });
      }
      break;
    }
    case 'approval.requested': {
      const approval = p.approval as Approval;
      if (!approval || !approval.task_id) break;
      updateDetail(set, get, approval.task_id, (cur) => ({
        ...cur,
        pendingApprovals: cur.pendingApprovals.some((a) => a.id === approval.id) ? cur.pendingApprovals : [...cur.pendingApprovals, approval],
      }));
      break;
    }
    case 'approval.resolved': {
      const approval = p.approval as Approval;
      if (!approval || !approval.task_id) break;
      updateDetail(set, get, approval.task_id, (cur) => ({ ...cur, pendingApprovals: cur.pendingApprovals.filter((a) => a.id !== approval.id) }));
      break;
    }
    case 'question.requested': {
      const q = p.question as Question;
      if (!q || !q.task_id) break;
      updateDetail(set, get, q.task_id, (cur) => ({
        ...cur,
        pendingQuestions: cur.pendingQuestions.some((x) => x.id === q.id) ? cur.pendingQuestions : [...cur.pendingQuestions, q],
      }));
      break;
    }
    case 'question.resolved': {
      const q = p.question as Question;
      if (!q || !q.task_id) break;
      updateDetail(set, get, q.task_id, (cur) => ({ ...cur, pendingQuestions: cur.pendingQuestions.filter((x) => x.id !== q.id) }));
      break;
    }
    case 'files.changed': {
      if (!tid) break;
      const d = get().details[tid];
      if (d && d.loaded) {
        // debounce bursts of edits
        scheduleChanges(get, tid);
        void get().refreshBranches(tid);
      }
      break;
    }
    case 'context.compacted': {
      if (!tid) break;
      clearPendingLive(tid);
      clearLiveStream(tid);
      get().toast('info', 'Context compacted', `${p.removed || 0} earlier messages were summarized${p.fallback ? ' (fallback summary)' : ''}. The prompt cache restarts on the next turn.`);
      void get().refreshDetail(tid);
      break;
    }
    case 'learning.updated': {
      const l = p.learning as Learning;
      set({ learningsVersion: s.learningsVersion + 1 });
      if (l) {
        if (l.status === 'applied') get().toast('success', 'Learned something new', l.summary);
        else if (l.status === 'pending') get().toast('info', 'Learning suggestion', l.summary);
      }
      break;
    }
    case 'learning.error': {
      break;
    }
    case 'memory.updated': {
      set({ memoryVersion: s.memoryVersion + 1 });
      break;
    }
    case 'skills.updated': {
      set({ skillsVersion: s.skillsVersion + 1 });
      break;
    }
    case 'mcp.updated': {
      set({ mcpVersion: s.mcpVersion + 1 });
      break;
    }
    case 'agents.updated': {
      void get().refreshAgents();
      break;
    }
    case 'settings.updated': {
      void get().refreshSettings();
      break;
    }
    case 'update.status': {
      const st = p.status as UpdateStatus | undefined;
      if (st) {
        set({ updateStatus: st });
        announceUpdate(get, st);
      }
      break;
    }
    case 'workflow.updated': {
      if (!tid) break;
      const task = p.task as Task | undefined;
      if (task) {
        const tasks = { ...s.tasks, [task.id]: task };
        set({ tasks, taskOrder: sortTaskOrder(tasks) });
      }
      break;
    }
    case 'debug.recorded':
    case 'debug.cleared': {
      set({ debugVersion: s.debugVersion + 1 });
      break;
    }
    case 'tools.updated': {
      break;
    }
    default:
      break;
  }
}

const changeTimers = new Map<string, number>();
function scheduleChanges(get: GetFn, taskId: string) {
  const prev = changeTimers.get(taskId);
  if (prev) window.clearTimeout(prev);
  changeTimers.set(
    taskId,
    window.setTimeout(() => {
      changeTimers.delete(taskId);
      void get().fetchChanges(taskId);
    }, 220),
  );
}

export function useActiveTask(): Task | null {
  return useStore((s) => {
    const a = s.active;
    if (a && a.kind === 'task') return s.tasks[a.id] || null;
    return null;
  });
}
