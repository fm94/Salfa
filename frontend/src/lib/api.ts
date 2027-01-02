/* Typed API client: token auth, base URL override for remote backends. */

import type {
  Agent, BranchRoot, BrowseResult, BuiltinTool, ChangesData, ClientServerRegistry, CustomTool, DiffFile, Learning, McpServerView, MemoryData, Meta,
  ReviewDiff, ReviewStatus, SettingsData, SkillInfo, TaskDetail, Task, Preset, ProcessInfo,
  SearchResponse, DiscoveredModel, UpdateStatus, UpdateApplyResult, StatsData,
  SymbolInfo, SkillAssistResult, CopilotDevice, CopilotPoll, WorkspaceRoot,
  DebugEntry, DebugEntryMeta, STTStatus,
} from './types';

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

/** Where a request goes: base URL ('' = this page's origin) + access token. */
export interface ApiTarget {
  baseUrl: string;
  token: string;
}

let activeTarget: ApiTarget = { baseUrl: '', token: '' };

const cleanBase = (baseUrl: string): string => (baseUrl || '').trim().replace(/\/+$/, '');

export function configureApi(token: string, baseUrl: string): void {
  activeTarget = { token: token || '', baseUrl: cleanBase(baseUrl) };
}

export function getApiBase(): string {
  return activeTarget.baseUrl || window.location.origin;
}

export function getToken(): string {
  return activeTarget.token;
}

const qs = (params: Record<string, string | number | boolean | undefined | null>): string => {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null) sp.set(k, String(v));
  const s = sp.toString();
  return s ? `?${s}` : '';
};

function buildApi(getTarget: () => ApiTarget) {
  async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
    const target = getTarget();
    let resp: Response;
    try {
      resp = await fetch(target.baseUrl + path, {
        method,
        headers: {
          'x-salfa-token': target.token,
          ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        },
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
    } catch {
      throw new ApiError(0, 'Cannot reach the Salfa backend. Is `salfa serve` running?');
    }
    let data: any = null;
    const text = await resp.text();
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = { detail: text };
    }
    if (!resp.ok) {
      let detail = data?.detail;
      if (Array.isArray(detail)) detail = detail.map((d: any) => d.msg || JSON.stringify(d)).join('; ');
      throw new ApiError(resp.status, detail || `Request failed (${resp.status})`);
    }
    return data as T;
  }

  async function requestBlob(path: string): Promise<Blob> {
    const target = getTarget();
    let resp: Response;
    try {
      resp = await fetch(target.baseUrl + path, { headers: { 'x-salfa-token': target.token } });
    } catch {
      throw new ApiError(0, 'Cannot reach the Salfa backend. Is `salfa serve` running?');
    }
    if (!resp.ok) {
      const text = await resp.text();
      let detail = text;
      try {
        const data = JSON.parse(text);
        detail = typeof data?.detail === 'string' ? data.detail : text;
      } catch { /* keep text */ }
      throw new ApiError(resp.status, detail || `Request failed (${resp.status})`);
    }
    return resp.blob();
  }

  async function requestBuffer(path: string): Promise<ArrayBuffer> {
    const target = getTarget();
    let resp: Response;
    try {
      resp = await fetch(target.baseUrl + path, { headers: { 'x-salfa-token': target.token } });
    } catch {
      throw new ApiError(0, 'Cannot reach the Salfa backend. Is `salfa serve` running?');
    }
    if (!resp.ok) {
      const text = await resp.text();
      let detail = text;
      try {
        const data = JSON.parse(text);
        detail = typeof data?.detail === 'string' ? data.detail : text;
      } catch { /* keep text */ }
      throw new ApiError(resp.status, detail || `Request failed (${resp.status})`);
    }
    return resp.arrayBuffer();
  }

  const get = <T,>(path: string) => request<T>('GET', path);
  const post = <T,>(path: string, body?: unknown) => request<T>('POST', path, body ?? {});
  const put = <T,>(path: string, body?: unknown) => request<T>('PUT', path, body ?? {});
  const patch = <T,>(path: string, body?: unknown) => request<T>('PATCH', path, body ?? {});
  const del = <T,>(path: string) => request<T>('DELETE', path);

  return {
  // meta / auth
  health: () => request<{ ok: boolean; version: string; trusted_url?: string; trusted_enable_url?: string }>('GET', '/api/health'),
  verify: () => get<{ ok: boolean; version: string; home: string }>('/api/auth/verify'),
  meta: () => get<Meta>('/api/meta'),

  // settings
  getSettings: () => get<SettingsData>('/api/settings'),
  patchSettings: (patchBody: Record<string, unknown>) => patch<SettingsData>('/api/settings', patchBody),
  sttStatus: () => get<STTStatus>('/api/stt/status'),
  sttInstall: () => post<STTStatus>('/api/stt/install'),
  sttAsset: (name: string) => requestBuffer(`/api/stt/asset/${encodeURIComponent(name)}`),
  getClientServers: () => get<ClientServerRegistry>('/api/client-servers'),
  putClientServers: (body: { active_id: string; profiles: unknown[] }) => put<ClientServerRegistry>('/api/client-servers', body),
  testProvider: (pid: string, model?: string) => post<{ ok: boolean; message: string; latency_ms: number; fetched_models: string[] }>(`/api/providers/${encodeURIComponent(pid)}/test`, model ? { model } : {}),
  fetchModels: (pid: string) => post<{ models: string[] }>(`/api/providers/${encodeURIComponent(pid)}/fetch-models`),
  discoverModels: (draft: { provider_id?: string; name?: string; type: string; base_url: string; api_key?: string; models?: unknown[]; extra_headers?: Record<string, string> }) =>
    post<{ models: DiscoveredModel[]; count: number; provider: string }>('/api/providers/discover', draft),
  copilotDevice: () => post<CopilotDevice>('/api/providers/copilot/device'),
  copilotPoll: (provider_id: string, device_code: string) => post<CopilotPoll>('/api/providers/copilot/poll', { provider_id, device_code }),
  copilotStatus: (provider_id: string) => get<{ connected: boolean; user?: string; error?: string; base_url?: string }>(`/api/providers/copilot/status${qs({ provider_id })}`),
  copilotDisconnect: (provider_id: string) => post<{ ok: boolean; connected: boolean }>('/api/providers/copilot/disconnect', { provider_id }),

  // agents
  agents: () => get<{ agents: Agent[] }>('/api/agents'),
  createAgent: (body: Partial<Agent> & { name: string }) => post<{ agent: Agent }>('/api/agents', body),
  updateAgent: (id: string, body: Partial<Agent>) => put<{ agent: Agent }>(`/api/agents/${encodeURIComponent(id)}`, body),
  deleteAgent: (id: string) => del<{ ok: boolean }>(`/api/agents/${encodeURIComponent(id)}`),

  // tools
  tools: (taskId?: string) => get<{ builtin: BuiltinTool[]; custom: CustomTool[]; mcp_servers: McpServerView[] }>(`/api/tools${qs({ task_id: taskId })}`),
  toolsCatalog: (taskId?: string) => get<{ tools: BuiltinTool[] }>(`/api/tools/catalog${qs({ task_id: taskId })}`),
  saveCustomTool: (name: string, yaml: string) => put<{ tool: CustomTool }>(`/api/tools/custom/${encodeURIComponent(name)}`, { yaml }),
  deleteCustomTool: (name: string) => del<{ ok: boolean }>(`/api/tools/custom/${encodeURIComponent(name)}`),
  testTool: (name: string, args: Record<string, unknown>, workdir?: string) => post<{ ok: boolean; content: string; meta: Record<string, unknown> }>('/api/tools/test', { name, args, workdir }),

  // MCP
  mcp: () => get<{ servers: McpServerView[] }>('/api/mcp'),
  saveMcp: (id: string, cfg: Record<string, unknown>) => put<{ ok: boolean; id: string }>(`/api/mcp/${encodeURIComponent(id)}`, cfg),
  deleteMcp: (id: string) => del<{ ok: boolean }>(`/api/mcp/${encodeURIComponent(id)}`),
  testMcp: (id: string) => post<{ ok: boolean; message: string; tools: { name: string; description: string; read_only: boolean }[]; latency_ms: number }>(`/api/mcp/${encodeURIComponent(id)}/test`),

  // skills
  skills: () => get<{ skills: SkillInfo[]; builtin_dir: string }>('/api/skills'),
  skill: (name: string, file?: string) => get<SkillInfo & { content: string; files: string[]; meta?: Record<string, any> }>(`/api/skills/${encodeURIComponent(name)}${qs({ file })}`),
  createSkill: (body: { name: string; description: string; body: string; category?: string }) => post<{ skill: SkillInfo }>('/api/skills', body),
  updateSkill: (name: string, body: { description?: string; body?: string; enabled?: boolean }) => put<{ skill: SkillInfo }>(`/api/skills/${encodeURIComponent(name)}`, body),
  deleteSkill: (name: string) => del<{ ok: boolean }>(`/api/skills/${encodeURIComponent(name)}`),
  installSkill: (source_type: 'git' | 'zip' | 'path', value: string) => post<{ installed: string[] }>('/api/skills/install', { source_type, value }),
  skillAssist: (messages: { role: 'user' | 'assistant'; content: string }[], taskId?: string) =>
    post<SkillAssistResult>('/api/skills/assist', { messages, ...(taskId ? { task_id: taskId } : {}) }),

  // memory
  memory: () => get<MemoryData>('/api/memory'),
  putMemory: (target: 'memory' | 'user', content: string) => put<MemoryData>(`/api/memory/${target}`, { content }),
  restoreMemory: (hid: number) => post<MemoryData>(`/api/memory/history/${hid}/restore`),

  // learnings
  learnings: (status?: string) => get<{ learnings: Learning[] }>(`/api/learnings${qs({ status })}`),
  acceptLearning: (id: number) => post<{ status: string; learning: Learning }>(`/api/learnings/${id}/accept`),
  dismissLearning: (id: number) => post<{ status: string }>(`/api/learnings/${id}/dismiss`),
  undoLearning: (id: number) => post<{ ok: boolean; learning: Learning }>(`/api/learnings/${id}/undo`),

  // tasks
  tasks: () => get<{ tasks: Task[] }>('/api/tasks'),
  createTask: (body: Record<string, unknown>) => post<{ task: Task }>('/api/tasks', body),
  taskDetail: (id: string) => get<TaskDetail>(`/api/tasks/${id}`),
  listProcesses: (id: string) => get<{ processes: ProcessInfo[] }>(`/api/tasks/${id}/processes`),
  killProcess: (id: string, processId: string) => post<{ process: ProcessInfo }>(`/api/tasks/${id}/processes/${encodeURIComponent(processId)}/kill`),
  patchTask: (id: string, body: Record<string, unknown>) => patch<{ task: Task }>(`/api/tasks/${id}`, body),
  switchModel: (id: string, provider_id: string, model: string, reasoning_effort?: string | null) =>
    post<{ task: Task }>(`/api/tasks/${id}/model`, { provider_id, model, ...(reasoning_effort !== undefined ? { reasoning_effort } : {}) }),
  deleteTask: (id: string) => del<{ ok: boolean }>(`/api/tasks/${id}`),
  messages: (id: string, afterSeq = 0) => get<{ messages: import('./types').Message[]; stream: TaskDetail['stream'] }>(`/api/tasks/${id}/messages${qs({ after_seq: afterSeq })}`),
  sendMessage: (id: string, text: string, mode?: 'queue' | 'steer', attachmentIds?: string[]) => post<{ seq: number; mode: string }>(`/api/tasks/${id}/messages`, { text, ...(mode ? { mode } : {}), ...(attachmentIds && attachmentIds.length ? { attachment_ids: attachmentIds } : {}) }),
  uploadAttachment: (id: string, body: { name: string; mime?: string; data: string }) => post<{ attachment: import('./types').Attachment }>(`/api/tasks/${id}/attachments`, body),
  deleteAttachment: (id: string, attachmentId: string) => del<{ ok: boolean }>(`/api/tasks/${id}/attachments/${encodeURIComponent(attachmentId)}`),
  attachmentBlob: (attachmentId: string) => requestBlob(`/api/attachments/${encodeURIComponent(attachmentId)}`),
  stopTask: (id: string) => post<{ ok: boolean; status: string }>(`/api/tasks/${id}/stop`),
  resumeTask: (id: string) => post<{ ok: boolean; error?: string }>(`/api/tasks/${id}/resume`),
  compactTask: (id: string) => post<Record<string, unknown>>(`/api/tasks/${id}/compact`),
  learnNow: (id: string) => post<Record<string, unknown>>(`/api/tasks/${id}/learn`),
  reloadContext: (id: string) => post<{ ok: boolean; task: Task }>(`/api/tasks/${id}/reload-context`),
  deleteQueued: (id: string, seq: number) => del<{ ok: boolean }>(`/api/tasks/${id}/queue/${seq}`),
  promoteQueued: (id: string, seq: number) => post<{ ok: boolean }>(`/api/tasks/${id}/queue/${seq}/promote`),
  taskBranches: (id: string, refresh = false) => get<{ task_id: string; roots: BranchRoot[] }>(`/api/tasks/${id}/branches${qs({ refresh: refresh || undefined })}`),
  addPr: (id: string, body: { root: string; url: string }) => post<{ task: Task }>(`/api/tasks/${id}/prs`, body),
  deletePr: (id: string, prId: string) => del<{ ok: boolean; task: Task }>(`/api/tasks/${id}/prs/${encodeURIComponent(prId)}`),
  addNote: (id: string, text: string) => post<{ task: Task }>(`/api/tasks/${id}/notes`, { text }),
  updateNote: (id: string, noteId: string, text: string) => patch<{ task: Task }>(`/api/tasks/${id}/notes/${encodeURIComponent(noteId)}`, { text }),
  deleteNote: (id: string, noteId: string) => del<{ ok: boolean; task: Task }>(`/api/tasks/${id}/notes/${encodeURIComponent(noteId)}`),

  // stats
  stats: (days: number) => get<StatsData>(`/api/stats${qs({ days })}`),

  // approvals + questions
  resolveApproval: (id: string, decision: 'allow' | 'deny', reason?: string, remember?: boolean) =>
    post<{ ok: boolean }>(`/api/approvals/${id}`, { decision, reason, remember: !!remember }),
  resolveQuestion: (id: string, answer: string) => post<{ ok: boolean }>(`/api/questions/${id}`, { answer }),

  // changes
  changes: (taskId: string, refresh = false) => get<ChangesData>(`/api/tasks/${taskId}/changes${refresh ? '?refresh=1' : ''}`),
  hunkAction: (taskId: string, path: string, hunk_hash: string, action: 'accept' | 'reject') =>
    post<{ result: { ok: boolean; error?: string; reverted?: number; accepted?: number }; changes: ChangesData }>(`/api/tasks/${taskId}/changes/hunk`, { path, hunk_hash, action }),
  fileAction: (taskId: string, path: string, action: 'accept' | 'reject') =>
    post<{ result: { ok: boolean; error?: string }; changes: ChangesData }>(`/api/tasks/${taskId}/changes/file`, { path, action }),

  // files
  files: (taskId: string, path = '', root = '') => get<{ path: string; root?: string; entries: { name: string; path: string; type: 'dir' | 'file'; size?: number; changed?: boolean }[] }>(`/api/tasks/${taskId}/files${qs({ path, root })}`),
  file: (taskId: string, path: string, root = '') => get<{ path: string; root?: string; content: string; size: number; mime?: string; binary: boolean; truncated: boolean }>(`/api/tasks/${taskId}/file${qs({ path, root })}`),
  fileBlob: (taskId: string, path: string, root = '') => requestBlob(`/api/tasks/${taskId}/file-raw${qs({ path, root })}`),
  writeFile: (taskId: string, path: string, content: string, root = '') => put<{ ok: boolean; path: string; root?: string; size: number }>(`/api/tasks/${taskId}/file`, { path, content, root }),
  renameFile: (taskId: string, path: string, name: string, root = '') => post<{ path: string; old_path: string; root?: string; name: string }>(`/api/tasks/${taskId}/file/rename`, { path, name, root }),
  duplicateFile: (taskId: string, path: string, root = '') => post<{ path: string; root?: string; name: string }>(`/api/tasks/${taskId}/file/duplicate`, { path, root }),
  deleteFile: (taskId: string, path: string, root = '') => del<{ ok: boolean; path: string }>(`/api/tasks/${taskId}/file${qs({ path, root })}`),
  searchText: (taskId: string, q: string, opts: { case_sensitive?: boolean; regex?: boolean; whole_word?: boolean; limit?: number } = {}) =>
    get<SearchResponse>(`/api/tasks/${taskId}/search${qs({ q, ...opts })}`),
  fileIndex: (taskId: string) => get<{ files: string[]; truncated: boolean; roots?: WorkspaceRoot[] }>(`/api/tasks/${taskId}/file-index`),
  symbols: (taskId: string, q = '', file = '', limit = 60) => get<{ symbols: SymbolInfo[] }>(`/api/tasks/${taskId}/symbols${qs({ q, file, limit })}`),

  // self-update
  updateStatus: (fetch = true) => get<UpdateStatus>(`/api/update/status${qs({ fetch })}`),
  updateApply: (restart = true) => post<UpdateApplyResult>('/api/update/apply', { restart }),
  restartBackend: () => post<{ ok: boolean; restarting: boolean; host?: string; port?: number }>('/api/system/restart'),

  // review
  reviewStatus: (path: string, refresh = false) => get<ReviewStatus>(`/api/review/status${qs({ path, refresh: refresh || undefined })}`),
  reviewDiff: (path: string, mode: string, opts: { base?: string; head?: string; ref?: string; refresh?: boolean } = {}) =>
    get<ReviewDiff>(`/api/review/diff${qs({ path, mode, ...opts, refresh: opts.refresh || undefined })}`),

  // debug (captured model requests/responses)
  debugEntries: (taskId: string) => get<{ enabled: boolean; entries: DebugEntryMeta[] }>(`/api/tasks/${taskId}/debug`),
  debugEntry: (taskId: string, entryId: string) => get<{ entry: DebugEntry }>(`/api/tasks/${taskId}/debug/${entryId}`),
  clearDebug: (taskId: string) => del<{ ok: boolean; cleared: number }>(`/api/tasks/${taskId}/debug`),

  // fs browser
  browse: (path?: string) => get<BrowseResult>(`/api/fs/browse${qs({ path })}`),
  recentDirs: () => get<{ recent: string[] }>('/api/fs/recent'),
  mkdirDir: (parent: string, name: string) => post<{ path: string; name: string; parent?: string }>('/api/fs/mkdir', { parent, name }),
  };
}

/** Client bound to one server (base URL + token) — for calling a non-active backend. */
export function apiFor(target: ApiTarget) {
  const fixed: ApiTarget = { token: target.token || '', baseUrl: cleanBase(target.baseUrl) };
  return buildApi(() => fixed);
}

/** Client bound to the active/default server (configured via configureApi). */
export const api = buildApi(() => activeTarget);

export type { DiffFile, Preset };
