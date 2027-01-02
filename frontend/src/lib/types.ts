/* Shared API types (mirror of the backend JSON shapes). */

export type ApprovalMode = 'ask' | 'auto' | 'yolo';
export type SendMode = 'queue' | 'steer';
export type TaskStatus = 'idle' | 'running' | 'awaiting_approval' | 'awaiting_input' | 'error' | 'interrupted';
export type TaskLifecycle = 'active' | 'done' | 'abandoned';
export type TabId = 'chat' | 'notes' | 'files' | 'changes' | 'review' | 'workflow' | 'debug';
export type PageId = 'tools' | 'mcp' | 'agents' | 'skills' | 'memory' | 'settings';

export interface Pricing { input_per_m: number; cached_input_per_m: number; output_per_m: number }

export interface ModelSpec {
  id: string;
  context_window: number;
  max_tokens: number;
  reasoning: 'auto' | 'deepseek' | 'openai' | 'none';
  /** Copilot endpoint route ("chat" | "responses" | "messages"), stored by discovery. */
  api?: string;
  pricing?: Pricing | null;
}

export interface ProviderSettings {
  name: string;
  type: 'openai_chat' | 'anthropic' | 'mock' | 'copilot';
  base_url: string;
  api_key?: string;
  api_key_set?: boolean;
  api_key_env?: string;
  api_key_hint?: string;
  models: ModelSpec[];
  extra_headers: Record<string, string>;
  extra_body: Record<string, unknown>;
  timeout_s: number;
  max_tokens_param: string;
  enabled: boolean;
}

export interface AuxTask {
  enabled: boolean;
  provider: string | null;
  model: string | null;
  reasoning_effort: string | null;
}

export interface CompactionSettings {
  enabled: boolean;
  auto_threshold: number;
  keep_recent_tokens: number;
  summary_max_tokens: number;
}

export interface McpServerConfig {
  name: string;
  enabled: boolean;
  transport: 'stdio' | 'http';
  command: string;
  args: string[];
  env: Record<string, string>;
  url: string;
  headers: Record<string, string>;
  timeout_s: number;
}

export interface SettingsData {
  server: { host: string; port: number };
  model: { provider: string | null; model: string | null };
  auxiliary: { title: AuxTask; compaction: AuxTask; reflection: AuxTask; vision: AuxTask };
  providers: Record<string, ProviderSettings>;
  agent: {
    max_steps: number;
    reasoning_effort: string | null;
    approval_mode: ApprovalMode;
    send_mode: SendMode;
    compaction: CompactionSettings;
    shell: { timeout_s: number; max_output_chars: number };
  };
  subagents: { enabled: boolean; max_parallel: number };
  approvals: { rules: { tool: string; prefix: string | null; exact?: boolean }[] };
  learning: { mode: 'auto' | 'suggest' | 'off'; max_writes_per_task: number };
  memory: { enabled: boolean; memory_char_limit: number; user_char_limit: number; refresh: 'next_task' | 'new_epoch' };
  skills: { enabled: boolean; disabled: string[]; max_index_items: number; index_desc_limit: number };
  standards: { enabled: boolean; files: string[]; max_chars_per_file: number; max_total_chars: number };
  context: ContextSettings;
  web: WebSettings;
  debug: DebugSettings;
  stt?: { enabled: boolean; language: 'en' };
  mcp_servers: Record<string, McpServerConfig>;
  ui: { theme: 'dark' | 'light'; accent: string; density: 'comfortable' | 'compact'; status_bar: string[]; chat_detail: 'everything' | 'thinking' | 'answer' };
  update: UpdateSettings;
  home?: string;
}

export interface ContextSettings {
  identity: boolean;
  agent_profile: boolean;
  rules: boolean;
  environment: boolean;
  location: boolean;
  standards: boolean;
  memory: boolean;
  skills: boolean;
  custom_instructions: string;
  quick_chat_prompt: string;
}

export interface WebSettings {
  enabled: boolean;
  search_backend: 'auto' | 'ddgs' | 'searxng';
  searxng_url: string;
  search_engines: string;
  region: string;
  safesearch: 'on' | 'moderate' | 'off';
  max_results: number;
  timeout_s: number;
  extract_max_chars: number;
  allow_private_urls: boolean;
}

export interface DebugSettings {
  enabled: boolean;
  max_entries: number;
  max_chars: number;
}

export interface STTStatus {
  enabled: boolean;
  installed: boolean;
  downloading: boolean;
  bytes: number;
  total: number;
  error: string;
  language: string;
  model: string;
  note: string;
  download_mb: number;
}

export interface StatsBucket {
  tokens_in: number;
  tokens_cached: number;
  tokens_out: number;
  tokens_total: number;
  uncached_tokens: number;
  cache_hit_rate: number;
  cost_usd: number;
  requests: number;
}

export interface StatsDaily extends StatsBucket {
  date: string;
  tasks_created: number;
}

export interface StatsModelRow extends StatsBucket {
  provider_id: string;
  model: string;
}

export interface StatsPurposeRow extends StatsBucket {
  purpose: string;
}

export interface StatsTopTask extends StatsBucket {
  id: string;
  title: string;
  lifecycle: TaskLifecycle;
  status: TaskStatus;
  workdir: string;
}

export interface StatsData {
  generated_at: number;
  days: number;
  since: number | null;
  totals: {
    tokens_in: number;
    tokens_cached: number;
    tokens_out: number;
    tokens_total: number;
    uncached_tokens: number;
    cache_hit_rate: number;
    cost_usd: number;
    requests: number;
    avg_latency_ms: number;
    tasks_created: number;
    tasks_total: number;
    tokens_per_task: number;
    cost_per_task: number;
  };
  tasks: {
    total: number;
    created_in_period: number;
    by_lifecycle: { active: number; done: number; abandoned: number };
    by_lifecycle_in_period: { active: number; done: number; abandoned: number };
    by_status: Record<string, number>;
  };
  daily: StatsDaily[];
  by_model: StatsModelRow[];
  by_purpose: StatsPurposeRow[];
  top_tasks: StatsTopTask[];
  learnings: Record<string, number>;
}

export interface DebugEntryMeta {
  id: string;
  task_id: string;
  created_at: number;
  purpose: string;
  provider_id: string;
  model: string;
  attempt: number;
  latency_ms: number;
  status: 'ok' | 'error' | 'cancelled' | string;
  request_chars: number;
  response_chars: number;
}

export interface DebugEntry extends DebugEntryMeta {
  request: Record<string, unknown> | null;
  response: Record<string, unknown> | null;
}

export interface UpdateSettings {
  enabled: boolean;
  repository?: string;
  repo_dir: string;
  remote: string;
  branch: string;
  install_command: string;
  build_command: string;
  restart: boolean;
  auto_check?: boolean;
  last_update_at?: number | null;
}

export interface StoredServerProfile {
  id: string;
  name: string;
  baseUrl: string;
  token: string;
  isLocal?: boolean;
}

export interface ClientServerRegistry {
  active_id: string;
  profiles: StoredServerProfile[];
}

export interface UpdateCommit {
  sha: string;
  short: string;
  subject: string;
  author: string;
  date: string;
}

export interface UpdateStatus {
  mode?: 'git' | 'binary' | 'package' | 'desktop' | string;
  available: boolean;
  enabled: boolean;
  version: string;
  repository?: string;
  repo_url?: string;
  repo: string;
  error: string;
  reason: string;
  branch?: string;
  current_branch?: string;
  detached?: boolean;
  remote?: string;
  upstream?: string;
  sha?: string;
  sha_full?: string;
  remote_sha?: string;
  ahead: number;
  behind: number;
  commits: UpdateCommit[];
  can_update: boolean;
  dirty: boolean;
  dirty_files: string[];
  dirty_count: number;
  fetched?: boolean;
  auto_restart?: boolean;
  last_update_at?: number | null;
  checked_at?: number | null;
  auto_check?: boolean;
  settings?: { remote: string; branch: string; repository?: string };
  // GitHub Releases installs (mode: binary | package)
  latest_version?: string;
  latest_tag?: string;
  release_url?: string;
  published_at?: string;
  release_notes?: string;
  asset?: string;
  asset_url?: string;
  sha256_url?: string;
  asset_digest?: string;
  asset_size?: number;
  asset_kind?: string;
  executable?: string;
}

export interface UpdateStep {
  name: string;
  ok: boolean;
  output: string;
}

export interface UpdateApplyResult {
  ok: boolean;
  error: string;
  before: string;
  after: string;
  steps: UpdateStep[];
  status: UpdateStatus;
  restarting: boolean;
  restart_error?: string;
  restart_note?: string;
}

export interface SearchMatch {
  line: number;
  col: number;
  text: string;
}

export interface SearchFile {
  path: string;
  root?: string;
  matches: SearchMatch[];
}

export interface WorkspaceRoot {
  name: string;
  path: string;
  primary: boolean;
  description?: string;
}

export interface SearchResponse {
  query: string;
  files: SearchFile[];
  total: number;
  truncated: boolean;
}

export interface DiscoveredModel {
  id: string;
  reasoning: 'auto' | 'deepseek' | 'openai' | 'none';
  context_window: number;
  max_tokens: number;
  known?: boolean;
  api?: string;
}

export interface ToolCall { id: string; name: string; arguments: string }

export type ProcessStatus = 'running' | 'exited' | 'killed' | 'failed' | 'lost';

export interface ProcessInfo {
  id: string;
  task_id: string;
  command: string;
  workdir: string;
  status: ProcessStatus | string;
  exit_code: number | null;
  pid: number | null;
  started_at: number;
  ended_at: number | null;
}

export interface Usage {
  input_tokens: number;
  cached_tokens: number;
  output_tokens: number;
  reasoning_tokens?: number;
  latency_ms?: number;
  cost_usd?: number;
  cost_source?: 'provider' | 'pricing' | 'catalog' | 'unknown' | string;
  cache_rate?: number;
}

export interface Message {
  seq: number;
  task_id: string;
  role: 'user' | 'assistant' | 'tool';
  content: string;
  reasoning: string | null;
  tool_calls: ToolCall[] | null;
  tool_call_id: string | null;
  tool_name: string | null;
  meta: Record<string, any> | null;
  usage: Usage | null;
  epoch: number | null;
  active: number;
  created_at: number;
}

export type WorkflowStepStatus = 'pending' | 'in_progress' | 'done' | 'skipped' | 'blocked';
export type WorkflowStepOrigin = 'planned' | 'added';

export interface WorkflowStep {
  id: string;
  order: number;
  title: string;
  description: string;
  status: WorkflowStepStatus;
  origin: WorkflowStepOrigin;
  note: string;
  created_at: number;
  updated_at: number;
  started_at: number | null;
  completed_at: number | null;
}

export interface WorkflowHistoryEvent {
  id: string;
  at: number;
  action: string;
  step_id: string | null;
  title: string;
  note: string;
}

export interface WorkflowPlan {
  version: number;
  goal: string;
  steps: WorkflowStep[];
  history: WorkflowHistoryEvent[];
  created_at: number;
  updated_at: number;
  completed_at: number | null;
}

export interface PrLink {
  id: string;
  root: string;
  repo?: string;
  url: string;
  title: string;
  created_at: number;
}

export interface TaskNote {
  id: string;
  text: string;
  created_at: number;
  updated_at: number;
}

export interface BranchRoot {
  name: string;
  path: string;
  primary: boolean;
  is_git: boolean;
  repo: string;
  repo_root: string;
  branch: string;
  detached: boolean;
  head: string;
  dirty: boolean;
  dirty_count: number;
  remote_url: string;
  branch_url: string;
  error: string;
}

export interface Attachment {
  id: string;
  name: string;
  mime: string;
  size: number;
  kind: 'image' | 'file';
  source?: string;
  created_at?: number;
  /** Local source path for generated images (only on message meta.images). */
  source_path?: string;
  tool?: string;
}

export interface Task {
  id: string;
  title: string;
  title_source: string;
  kind?: 'task' | 'quick';
  subagents_enabled?: boolean | number;
  workflow_enabled?: boolean | number;
  skills_enabled?: string[] | null;
  agent_id: string;
  workdir: string;
  extra_dirs?: WorkspaceRoot[] | null;
  lifecycle: TaskLifecycle;
  prs?: PrLink[] | null;
  notes?: TaskNote[] | null;
  workflow?: WorkflowPlan | null;
  provider_id: string;
  model: string;
  reasoning_effort: string | null;
  approval_mode: ApprovalMode;
  send_mode: SendMode;
  status: TaskStatus;
  error: string | null;
  prompt_epoch: number;
  // Heavy server-only fields: present on runtime DB rows, stripped from API/WS task payloads.
  system_prompt?: string | null;
  tools_hash?: string | null;
  baseline?: { kind?: string; root?: string; tree?: string; snapshot_dir?: string } | null;
  tokens_in: number;
  tokens_cached: number;
  tokens_out: number;
  cost_usd: number;
  context_tokens: number;
  context_window: number;
  last_usage: (Usage & { model?: string }) | null;
  learned?: number;
  created_at: number;
  updated_at: number;
}

export type Preview =
  | { kind: 'command'; command: string }
  | { kind: 'diff'; path: string; files: DiffFile[]; created?: boolean }
  | { kind: 'replace'; path: string; old_string: string; new_string: string; note?: string }
  | { kind: 'memory'; operations: any[] }
  | { kind: 'tool'; name: string; args: Record<string, unknown> }
  | { kind: 'args'; args: Record<string, unknown>; note?: string }
  | { kind: 'summary'; path: string; note: string; old_chars?: number; new_chars?: number };

export interface Approval {
  id: string;
  task_id: string;
  tool_call_id: string | null;
  tool: string;
  args: Record<string, any>;
  preview: Preview | null;
  status: 'pending' | 'allowed' | 'denied' | 'cancelled';
  reason: string | null;
  created_at: number;
  decided_at: number | null;
}

export interface Question {
  id: string;
  task_id: string;
  tool_call_id: string | null;
  question: string;
  options: string[] | null;
  status: string;
  answer: string | null;
  created_at: number;
}

export interface DiffLine { t: ' ' | '+' | '-'; text: string }

export interface Hunk {
  hash: string;
  old_start: number;
  old_count: number;
  new_start: number;
  new_count: number;
  section: string;
  header: string;
  lines: DiffLine[];
  adds: number;
  dels: number;
}

export interface DiffFile {
  path: string;
  old_path: string | null;
  status: string;
  binary: boolean;
  adds: number;
  dels: number;
  hunks: Hunk[];
  // Full current file content (Changes tab inline view; absent in lightweight payloads)
  content?: string | null;
  content_truncated?: boolean;
  content_error?: string;
}

export interface ChangesData {
  task_id: string;
  files: DiffFile[];
  summary: { files: number; adds: number; dels: number };
  baseline_kind: string | null;
  /** True while the task's baseline snapshot is still being built in the background. */
  baseline_pending?: boolean;
}

export interface TaskDetail {
  task: Task;
  messages: Message[];
  pending_approvals: Approval[];
  pending_questions: Question[];
  processes: ProcessInfo[];
  stream: { stream_id: string; content: string; reasoning: string } | null;
  running: boolean;
}

export interface Agent {
  id: string;
  name: string;
  description: string;
  soul: string;
  model: string | null;
  approval: string | null;
  reasoning_effort: string | null;
  tools: string[] | 'all';
  mcp_servers: string[] | 'all';
  custom_tools: string[] | 'all';
  skills: string[] | 'all';
  memory: boolean;
}

export interface SkillInfo {
  name: string;
  description: string;
  origin: string;
  category: string | null;
  path: string;
  enabled: boolean;
  body?: string;
  files?: string[];
  chars?: number;
  meta?: Record<string, any>;
}

export interface CustomTool {
  name: string;
  description: string;
  read_only: boolean;
  argv: string[] | null;
  command: string | null;
  params: Record<string, any>;
  timeout_s: number;
  env: Record<string, string>;
  yaml?: string;
  path?: string;
}

export interface McpTool {
  name: string;
  description: string;
  input_schema: Record<string, any>;
  read_only: boolean;
}

export interface McpServerView {
  id: string;
  config: McpServerConfig;
  status: { ok: boolean; error: string | null; checked_at: number | null; tools: McpTool[] | number };
}

export interface BuiltinTool {
  name: string;
  description: string;
  source: string;
  read_only: boolean;
  safe?: boolean;
  input_schema: Record<string, any>;
}

export interface Learning {
  id: number;
  task_id: string | null;
  kind: string;
  summary: string;
  payload: any;
  status: 'pending' | 'applied' | 'dismissed' | 'undone' | 'failed';
  result: any;
  source: string;
  created_at: number;
  resolved_at: number | null;
}

export interface MemoryHistory { id: number; target: string; content: string; source: string; task_id: string | null; created_at: number }

export interface MemoryData {
  memory: string;
  user: string;
  limits: { memory: number; user: number };
  entries: { memory: string[]; user: string[] };
  history: MemoryHistory[];
}

export interface Preset {
  id: string;
  name: string;
  type: string;
  base_url: string;
  api_key_env: string;
  description: string;
  docs: string;
  models: ModelSpec[];
  max_tokens_param?: string;
  extra_headers?: Record<string, string>;
  extra_body?: Record<string, unknown>;
}

export interface Meta {
  version: string;
  home: string;
  platform: string;
  presets: Preset[];
  builtin_tools: { name: string; description: string; parameters: Record<string, any> }[];
  safe_tools: string[];
  custom_tool_template: string;
  recent_dirs: string[];
}

export interface ReviewStatus {
  path: string;
  is_git: boolean;
  repo_root: string | null;
  error: string | null;
  branch: string | null;
  detached: boolean;
  head: string | null;
  head_subject: string | null;
  dirty: boolean;
  working_copy: { path: string; old_path: string | null; status: string; xy: string; staged: boolean; untracked: boolean }[];
  branches: { name: string; sha: string; date: number; subject: string; current: boolean }[];
  stashes: { ref: string; date: number; message: string }[];
  commits: { sha: string; short: string; date: number; author: string; subject: string; refs: string[] }[];
}

export interface ReviewDiff {
  ok: boolean;
  error?: string;
  label: string;
  mode: string;
  files: DiffFile[];
  summary?: { files: number; adds: number; dels: number };
  base?: string;
  head?: string;
  ref?: string;
  commit?: { sha: string; short?: string; date?: number; author?: string; subject?: string; body?: string };
}

export interface BrowseResult {
  path: string;
  name: string;
  parent: string | null;
  dirs: { name: string; path: string; is_git: boolean }[];
  is_git: boolean;
}

export interface WsEvent {
  id: number | null;
  task_id: string | null;
  type: string;
  payload: any;
  ts: number;
}


export interface SymbolInfo {
  path: string;
  root: string;
  name: string;
  kind: string;
  line: number;
}

export interface SkillDraft {
  name: string;
  description: string;
  category?: string | null;
  body: string;
}

export interface SkillAssistResult {
  reply: string;
  skill: SkillDraft | null;
  provider_id?: string;
  model_id?: string;
}

export interface CopilotDevice {
  device_code: string;
  user_code: string;
  verification_uri: string;
  verification_uri_complete?: string;
  expires_in: number;
  interval: number;
}

export interface CopilotPoll {
  status: 'pending' | 'slow_down' | 'expired' | 'denied' | 'error' | 'ok';
  interval?: number;
  error?: string;
  user?: string;
  provider_id?: string;
  connected?: boolean;
}
