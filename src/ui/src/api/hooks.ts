import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { del, get, patch, post, put } from './client';
import type {
  AuditResponse,
  AutostartStatus,
  CardsResponse,
  ChatMessages,
  ChatSessions,
  DaysResponse,
  Health,
  JobsResponse,
  Meter,
  MemoryList,
  Profile,
  ProfileOptions,
  SearchResults,
  StyleInfo,
  Task,
  TraceStep,
  UsageResponse,
  VoiceStatus,
  Card,
  Memory,
} from './schema';
import type {
  CatalogModel,
  Hardware,
  InstalledModel,
  LocalModel,
  LocalStatus,
  PullJob,
  ProviderInfo,
  RoleRow,
} from './modelTypes';

/* ---------- cards & jobs ---------- */
export const useCards = (params: { day?: string; kind?: string; q?: string; starred?: boolean } = {}) => {
  const qs = new URLSearchParams();
  if (params.day) qs.set('day', params.day);
  if (params.kind) qs.set('kind', params.kind);
  if (params.q) qs.set('q', params.q);
  if (params.starred) qs.set('starred', 'true');
  return useQuery({ queryKey: ['cards', params], queryFn: ({ signal }) => get<CardsResponse>(`/api/cards?${qs}`, signal), placeholderData: keepPreviousData, refetchInterval: 15_000 });
};
export const useCardDays = () => useQuery({ queryKey: ['card-days'], queryFn: ({ signal }) => get<DaysResponse>('/api/cards/days', signal) });
export const useJobs = () => useQuery({ queryKey: ['jobs'], queryFn: ({ signal }) => get<JobsResponse>('/api/jobs', signal) });

export function useCardAction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, action, value }: { id: number; action: 'read' | 'star' | 'dismiss'; value: boolean }) =>
      post<Card>(`/api/cards/${id}/${action}`, { value }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['cards'] });
      void qc.invalidateQueries({ queryKey: ['card-days'] });
    },
  });
}
export const useDiscuss = () => useMutation({ mutationFn: (id: number) => post<{ session_id: string }>(`/api/cards/${id}/discuss`) });
export const useRunJob = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => post(`/api/jobs/${name}/run`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['jobs'] }),
  });
};

/* ---------- usage / audit / health ---------- */
export const useMeter = () => useQuery({ queryKey: ['meter'], queryFn: ({ signal }) => get<Meter>('/api/usage/meter', signal), refetchInterval: 60_000 });
export const useUsage = () => useQuery({ queryKey: ['usage'], queryFn: ({ signal }) => get<UsageResponse>('/api/usage?days=14', signal), refetchInterval: 30_000 });
export const useAudit = (outcome?: string) =>
  useQuery({ queryKey: ['audit', outcome], queryFn: ({ signal }) => get<AuditResponse>(`/api/audit?limit=80${outcome ? `&outcome=${outcome}` : ''}`, signal) });
export const useHealth = () => useQuery({ queryKey: ['health'], queryFn: ({ signal }) => get<Health>('/api/health', signal), refetchInterval: 15_000 });
export const useSetBudget = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { daily: number; monthly: number }) => put<Meter>('/api/usage/budget', b),
    onSuccess: (m) => {
      qc.setQueryData(['meter'], m);
      void qc.invalidateQueries({ queryKey: ['usage'] });
    },
  });
};

/* ---------- memory / profile / search ---------- */
export const useMemory = (q = '', kind = '') =>
  useQuery({
    queryKey: ['memory', q, kind],
    queryFn: ({ signal }) => get<MemoryList>(`/api/memory?q=${encodeURIComponent(q)}${kind ? `&kind=${kind}` : ''}`, signal),
    placeholderData: keepPreviousData,
  });
export function useMemoryActions() {
  const qc = useQueryClient();
  const inv = () => qc.invalidateQueries({ queryKey: ['memory'] });
  return {
    add: useMutation({ mutationFn: (b: { text: string; kind: string }) => post<Memory>('/api/memory', b), onSuccess: inv }),
    edit: useMutation({ mutationFn: (b: { id: number; text: string }) => put<Memory>(`/api/memory/${b.id}`, { text: b.text }), onSuccess: inv }),
    pin: useMutation({ mutationFn: (b: { id: number; value: boolean }) => post<Memory>(`/api/memory/${b.id}/pin`, { value: b.value }), onSuccess: inv }),
    forget: useMutation({ mutationFn: (id: number) => del(`/api/memory/${id}?hard=true&confirm=true`), onSuccess: inv }),
    share: useMutation({ mutationFn: (value: boolean) => put<{ share_claude: boolean }>('/api/memory/share', { value }), onSuccess: inv }),
  };
}
export const useStyle = () => useQuery({ queryKey: ['style'], queryFn: ({ signal }) => get<StyleInfo>('/api/memory/style', signal) });
export function useStyleActions() {
  const qc = useQueryClient();
  const inv = () => qc.invalidateQueries({ queryKey: ['style'] });
  return {
    save: useMutation({ mutationFn: (text: string) => put<StyleInfo>('/api/memory/style', { text }), onSuccess: inv }),
    lock: useMutation({ mutationFn: (value: boolean) => put('/api/memory/style/lock', { value }), onSuccess: inv }),
  };
}
export const useProfile = () => useQuery({ queryKey: ['profile'], queryFn: ({ signal }) => get<Profile>('/api/profile', signal) });
export const useProfileOptions = () => useQuery({ queryKey: ['profile-options'], queryFn: ({ signal }) => get<ProfileOptions>('/api/profile/options', signal), staleTime: Infinity });
export const useSaveProfile = () => {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (p: Partial<Profile>) => put<Profile>('/api/profile', p), onSuccess: (p) => qc.setQueryData(['profile'], p) });
};
export const useSearch = (q: string) =>
  useQuery({ queryKey: ['search', q], queryFn: ({ signal }) => get<SearchResults>(`/api/search?q=${encodeURIComponent(q)}&limit=10`, signal), enabled: q.trim().length > 0 });

/* ---------- chat & tasks ---------- */
export const useSessions = () =>
  useQuery({
    queryKey: ['sessions'],
    queryFn: ({ signal }) => get<ChatSessions>('/api/chat/sessions', signal),
    refetchInterval: (query) => (query.state.data?.sessions.some((s) => s.running) ? 2_000 : false),
  });
export const useMessages = (sid: string | null) =>
  useQuery({ queryKey: ['messages', sid], queryFn: ({ signal }) => get<ChatMessages>(`/api/chat/sessions/${sid}/messages`, signal), enabled: !!sid, refetchInterval: 5_000 });
export function useSessionActions() {
  const qc = useQueryClient();
  const inv = () => {
    for (const k of ['sessions', 'threads', 'threads-archived']) void qc.invalidateQueries({ queryKey: [k] });
  };
  return {
    create: useMutation({ mutationFn: () => post<{ id: string }>('/api/chat/sessions'), onSuccess: inv }),
    rename: useMutation({ mutationFn: (b: { id: string; title: string }) => patch(`/api/chat/sessions/${b.id}`, { title: b.title }), onSuccess: inv }),
    archive: useMutation({ mutationFn: (id: string) => del(`/api/chat/sessions/${id}`), onSuccess: inv }),
  };
}
export function useMessageActions() {
  const qc = useQueryClient();
  const inv = () => qc.invalidateQueries({ queryKey: ['messages'] });
  return {
    ask: useMutation({ mutationFn: (mid: number) => post(`/api/chat/messages/${mid}/ask`), onSuccess: inv }),
    start: useMutation({ mutationFn: (b: { mid: number; path?: string | null }) => post<{ task_id: number }>(`/api/chat/messages/${b.mid}/start`, { path: b.path ?? null }), onSuccess: inv }),
    confirm: useMutation({ mutationFn: (mid: number) => post<{ task_id: number }>(`/api/chat/messages/${mid}/confirm`), onSuccess: inv }),
  };
}
export const useTasks = () => useQuery({ queryKey: ['task-list'], queryFn: ({ signal }) => get<Task[]>('/tasks', signal), refetchInterval: 5_000 });
export const useTask = (id: number | null) =>
  useQuery({
    queryKey: ['task', id],
    queryFn: ({ signal }) => get<Task>(`/tasks/${id}`, signal),
    enabled: id !== null,
    refetchInterval: (q) => (q.state.data && ['Done', 'Failed'].includes(q.state.data.status) ? false : 3_000),
  });
export const useTrace = (id: number | null, status?: string) =>
  useQuery({
    queryKey: ['trace', id],
    queryFn: ({ signal }) => get<TraceStep[]>(`/tasks/${id}/trace`, signal),
    enabled: id !== null,
    refetchInterval: status && ['Done', 'Failed'].includes(status) ? false : 3_000,
  });
export interface TaskFile { path: string; size: number }
export const useTaskFiles = (id: number | null) =>
  useQuery({ queryKey: ['task-files', id], queryFn: ({ signal }) => get<{ files: TaskFile[]; workspace: string }>(`/api/tasks/${id}/files`, signal), enabled: id !== null });
export const useTaskFile = (id: number | null, path: string | null) =>
  useQuery({
    queryKey: ['task-file', id, path],
    queryFn: ({ signal }) => get<{ kind: string; content: string; size: number; truncated: boolean }>(`/api/tasks/${id}/file?path=${encodeURIComponent(path ?? '')}`, signal),
    enabled: id !== null && !!path,
  });
export interface Approval { id: number; kind: string; ref: string; status: string }
export const useApprovals = () => useQuery({ queryKey: ['approvals'], queryFn: ({ signal }) => get<{ approvals: Approval[] }>('/api/approvals', signal), refetchInterval: 5_000 });
export const useDecide = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { id: number; approve: boolean }) => post(`/api/approvals/${b.id}`, { approve: b.approve }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['approvals'] });
      void qc.invalidateQueries({ queryKey: ['messages'] });
    },
  });
};
export const useSubmitTask = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { message: string; path?: string | null }) => post<{ id: number }>('/api/tasks/submit', b),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['task-list'] }),
  });
};

/* ---------- skills & lessons ---------- */
export interface Skill {
  name: string;
  description: string;
  version: number;
  status: string;
  uses: number;
  success_rate: number;
  source?: string;
  kind?: string;
  hash?: string;
  provenance?: {
    created_by?: string;
    source_task_id?: number | null;
    created_at?: string;
    last_modified_by?: string;
    last_modified_at?: string;
  };
}
export interface SkillVersion { version: number; hash: string; is_current: boolean }
export interface Lesson { id: number; skill_name: string | null; task_id: number | null; text: string; ts: string }
export const useSkills = () => useQuery({ queryKey: ['skills'], queryFn: ({ signal }) => get<{ skills: Skill[] }>('/api/skills', signal) });
export interface AgentRow { name: string; status: string; description?: string; uses?: number; success_rate?: number; source?: string }
export const useAgents = () => useQuery({ queryKey: ['agents'], queryFn: ({ signal }) => get<{ agents: AgentRow[] }>('/api/agents', signal) });
export const useAgentTrash = () => useQuery({ queryKey: ['agent-trash'], queryFn: ({ signal }) => get<{ trash: { name: string; description?: string }[] }>('/api/agent-trash', signal) });
export function useAgentActions() {
  const qc = useQueryClient();
  const inv = () => {
    void qc.invalidateQueries({ queryKey: ['agents'] });
    void qc.invalidateQueries({ queryKey: ['agent-trash'] });
  };
  return {
    author: useMutation({ mutationFn: (request: string) => post<{ kind: string; name?: string; passed?: boolean; text?: string; message?: string }>('/api/agents/author', { request }), onSuccess: inv }),
    approve: useMutation({ mutationFn: (name: string) => post<{ message: string }>(`/api/agents/${name}/approve`), onSuccess: inv }),
    discard: useMutation({ mutationFn: (name: string) => post<{ message: string }>(`/api/agents/${name}/discard`), onSuccess: inv }),
    remove: useMutation({ mutationFn: (name: string) => del<{ message: string }>(`/api/agents/${name}`), onSuccess: inv }),
    restore: useMutation({ mutationFn: (name: string) => post<{ message: string }>(`/api/agents/${name}/restore`), onSuccess: inv }),
  };
}
export const useSkill = (name: string | null) => useQuery({ queryKey: ['skill', name], queryFn: ({ signal }) => get<Skill & { text: string }>(`/api/skills/${name}`, signal), enabled: !!name });
export const useSkillVersions = (name: string | null) => useQuery({ queryKey: ['skill-versions', name], queryFn: ({ signal }) => get<{ versions: SkillVersion[] }>(`/api/skills/${name}/versions`, signal), enabled: !!name });
export const useSkillDiff = (name: string | null, v1?: number, v2?: number) => useQuery({
  queryKey: ['skill-diff', name, v1, v2],
  queryFn: ({ signal }) => get<{ diff: string }>(`/api/skills/${name}/diff?${v1 ? `v1=${v1}&` : ''}${v2 ? `v2=${v2}` : ''}`, signal),
  enabled: !!name,
});

export function useSkillActions() {
  const qc = useQueryClient();
  const inv = () => {
    void qc.invalidateQueries({ queryKey: ['skills'] });
    void qc.invalidateQueries({ queryKey: ['skill'] });
    void qc.invalidateQueries({ queryKey: ['skill-versions'] });
  };
  return {
    status: useMutation({ mutationFn: (b: { name: string; status: string }) => put(`/api/skills/${b.name}/status`, { status: b.status }), onSuccess: inv }),
    edit: useMutation({ mutationFn: (b: { name: string; text: string }) => put(`/api/skills/${b.name}`, { text: b.text }), onSuccess: inv }),
    rollback: useMutation({ mutationFn: (b: { name: string; target_version: number }) => post(`/api/skills/${b.name}/rollback`, { target_version: b.target_version }), onSuccess: inv }),
    testRun: useMutation({ mutationFn: (name: string) => post<{ ok: boolean; output?: string; error?: string; sandbox?: boolean }>(`/api/skills/${name}/test-run`) }),
    author: useMutation({ mutationFn: (request: string) => post<{ kind: string; name?: string; passed?: boolean; text?: string; message?: string }>('/api/skills/author', { request }), onSuccess: inv }),
    approve: useMutation({ mutationFn: (name: string) => post<{ message: string }>(`/api/skills/${name}/approve`), onSuccess: inv }),
    discard: useMutation({ mutationFn: (name: string) => post<{ message: string }>(`/api/skills/${name}/discard`), onSuccess: inv }),
    remove: useMutation({ mutationFn: (b: { name: string; builtin?: boolean }) => del<{ message: string }>(`/api/skills/${b.name}${b.builtin ? '?builtin=true' : ''}`), onSuccess: inv }),
    enable: useMutation({ mutationFn: (name: string) => post(`/api/skills/${name}/enable`), onSuccess: inv }),
    disable: useMutation({ mutationFn: (name: string) => post(`/api/skills/${name}/disable`), onSuccess: inv }),
  };
}
export const useLessons = () => useQuery({ queryKey: ['lessons'], queryFn: ({ signal }) => get<{ lessons: Lesson[] }>('/api/lessons', signal) });

/* ---------- mcp client & server ---------- */
export interface McpServerConfig {
  id: string;
  name: string;
  transport: string;
  command: string[];
  url?: string | null;
  headers?: Record<string, string>;
  default_risk: string;
  read_only: boolean;
  enabled: boolean;
  timeout: number;
  allowed_tools?: string[] | null;
  connected?: boolean;
  tools?: string[];
  tool_count?: number;
  last_error?: string | null;
}

export interface McpServerInfo {
  enabled: boolean;
  token: string;
  exposed_tools: string[] | null;
  available_tools: { name: string; description: string; risk: string }[];
  endpoint: string;
}

export const useMcpServers = () =>
  useQuery({ queryKey: ['mcp-servers'], queryFn: ({ signal }) => get<{ servers: McpServerConfig[] }>('/api/mcp/servers', signal) });

export const useMcpServerConfig = () =>
  useQuery({ queryKey: ['mcp-server-config'], queryFn: ({ signal }) => get<McpServerInfo>('/api/mcp/config', signal) });

export function useMcpActions() {
  const qc = useQueryClient();
  const inv = () => {
    void qc.invalidateQueries({ queryKey: ['mcp-servers'] });
    void qc.invalidateQueries({ queryKey: ['mcp-server-config'] });
  };
  return {
    addServer: useMutation({ mutationFn: (body: Partial<McpServerConfig>) => post<McpServerConfig>('/api/mcp/servers', body), onSuccess: inv }),
    updateServer: useMutation({ mutationFn: ({ id, ...body }: { id: string } & Partial<McpServerConfig>) => put<McpServerConfig>(`/api/mcp/servers/${id}`, body), onSuccess: inv }),
    removeServer: useMutation({ mutationFn: (id: string) => del<{ ok: boolean }>(`/api/mcp/servers/${id}`), onSuccess: inv }),
    toggleServer: useMutation({ mutationFn: (id: string) => post<McpServerConfig>(`/api/mcp/servers/${id}/toggle`), onSuccess: inv }),
    testServer: useMutation({ mutationFn: (body: Partial<McpServerConfig>) => post<{ ok: boolean; tools?: unknown[]; error?: string }>('/api/mcp/servers/test', body) }),
    regenerateToken: useMutation({ mutationFn: () => post<{ token: string }>('/api/mcp/token/regenerate'), onSuccess: inv }),
    updateServerConfig: useMutation({ mutationFn: (body: { enabled?: boolean; exposed_tools?: string[] | null }) => post<McpServerInfo>('/api/mcp/config', body), onSuccess: inv }),
  };
}

/* ---------- settings: voice, autostart, notifications, output folder ---------- */
export const useVoiceStatus = () => useQuery({ queryKey: ['voice'], queryFn: ({ signal }) => get<VoiceStatus>('/api/voice/status', signal), refetchInterval: (q) => (q.state.data?.downloading ? 2_000 : false) });
export const useVoiceDownload = () => {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (size?: string) => post('/api/voice/download', { size: size ?? null }), onSuccess: () => void qc.invalidateQueries({ queryKey: ['voice'] }) });
};
export interface TtsVoice { id: string; label: string; lang: 'en' | 'bn'; locale: string; gender: 'female' | 'male'; note: string }
export const useTtsVoices = () => useQuery({ queryKey: ['tts-voices'], queryFn: ({ signal }) => get<{ available: boolean; online: boolean; voices: TtsVoice[] }>('/api/voice/tts/voices', signal), staleTime: 5 * 60_000 });

/* ---------- where models run (one global switch) + token-based endpoints ---------- */
export type RuntimeMode = 'hybrid' | 'claude_only' | 'local_only';
export interface RuntimeInfo { mode: RuntimeMode; modes: { id: RuntimeMode; label: string; hint: string; spends: boolean; needs_local: boolean }[]; embeddings: { provider: string; model: string } }
export const useRuntime = () => useQuery({ queryKey: ['runtime'], queryFn: ({ signal }) => get<RuntimeInfo>('/api/models/runtime', signal) });
export function useSetRuntime() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (mode: RuntimeMode) => put<RuntimeInfo>('/api/models/runtime', { mode }), onSuccess: (d) => { qc.setQueryData(['runtime'], d); void qc.invalidateQueries({ queryKey: ['study-settings'] }); } });
}
export interface EndpointInfo { name: string; base_url: string; has_key: boolean }
export const useEndpoints = () => useQuery({ queryKey: ['endpoints'], queryFn: ({ signal }) => get<{ endpoints: EndpointInfo[] }>('/api/models/endpoints', signal) });
export function useEndpointActions() {
  const qc = useQueryClient();
  const inv = () => Promise.all([qc.invalidateQueries({ queryKey: ['endpoints'] }), qc.invalidateQueries({ queryKey: ['roles'] }), qc.invalidateQueries({ queryKey: ['providers'] })]);
  return {
    add: useMutation({ mutationFn: (b: { name: string; base_url: string; api_key?: string }) => post('/api/models/endpoints', b), onSuccess: inv }),
    remove: useMutation({ mutationFn: (name: string) => del(`/api/models/endpoints/${name}`), onSuccess: inv }),
    test: useMutation({ mutationFn: (name: string) => post<{ health: { ok: boolean; detail: string }; models: string[] }>(`/api/models/endpoints/${name}/test`) }),
  };
}
export const useAutostart = () => useQuery({ queryKey: ['autostart'], queryFn: ({ signal }) => get<AutostartStatus>('/api/autostart', signal), retry: false });
export const useSetAutostart = () => {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (value: boolean) => put<AutostartStatus>('/api/autostart', { value }), onSuccess: (s) => qc.setQueryData(['autostart'], s) });
};
export const useMute = () => useQuery({ queryKey: ['mute'], queryFn: ({ signal }) => get<{ muted: boolean }>('/api/notify/mute', signal) });
export const useSetMute = () => {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (value: boolean) => put<{ muted: boolean }>('/api/notify/mute', { value }), onSuccess: (s) => qc.setQueryData(['mute'], s) });
};
export const useOutputRoot = () => useQuery({ queryKey: ['output-root'], queryFn: ({ signal }) => get<{ path: string; custom: boolean }>('/api/settings/output', signal) });
export const useSetOutputRoot = () => {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (path: string | null) => put<{ path: string; custom: boolean }>('/api/settings/output', path ? { path } : {}), onSuccess: (s) => qc.setQueryData(['output-root'], s) });
};

/* ---------- models ---------- */
export const useHardware = () => useQuery({ queryKey: ['hardware'], queryFn: ({ signal }) => get<Hardware>('/api/models/hardware', signal), staleTime: 60_000 });
export const useProviders = () => useQuery({ queryKey: ['providers'], queryFn: ({ signal }) => get<{ providers: ProviderInfo[] }>('/api/models/providers', signal) });
export const useInstalled = (provider = 'ollama') =>
  useQuery({ queryKey: ['installed', provider], queryFn: ({ signal }) => get<{ models: InstalledModel[] }>(`/api/models/installed?provider=${provider}`, signal) });
export const useRoles = () => useQuery({ queryKey: ['roles'], queryFn: ({ signal }) => get<{ roles: RoleRow[]; providers: string[]; default?: { provider: string; model: string } }>('/api/models/roles', signal) });
export const useCatalog = () => useQuery({ queryKey: ['catalog'], queryFn: ({ signal }) => get<{ models: CatalogModel[] }>('/api/models/catalog', signal), staleTime: 5 * 60_000 });
export const usePullJobs = () => useQuery({ queryKey: ['pull-jobs'], queryFn: ({ signal }) => get<{ jobs: PullJob[] }>('/api/models/jobs', signal), refetchInterval: (q) => (q.state.data?.jobs.some((j) => ['running', 'queued', 'pulling'].includes(j.status)) ? 1_500 : 10_000) });
export const useLocalStatus = () => useQuery({ queryKey: ['local-status'], queryFn: ({ signal }) => get<LocalStatus>('/api/models/local/status', signal), refetchInterval: 8_000 });
export const useLocalModels = () => useQuery({ queryKey: ['local-models'], queryFn: ({ signal }) => get<{ models: LocalModel[] }>('/api/models/local/models', signal) });
export function useModelActions() {
  const qc = useQueryClient();
  const inv = (...keys: string[]) => () => Promise.all(keys.map((k) => qc.invalidateQueries({ queryKey: [k] })));
  return {
    setRole: useMutation({ mutationFn: (b: { role: string; provider: string; model: string }) => put('/api/models/roles', b), onSuccess: inv('roles', 'installed') }),
    resetRole: useMutation({ mutationFn: (role: string) => post(`/api/models/roles/${role}/reset`), onSuccess: inv('roles') }),
    setDefaultLocal: useMutation({ mutationFn: (b: { provider: string; model: string }) => put('/api/models/default-local', b), onSuccess: inv('roles', 'installed') }),
    pull: useMutation({ mutationFn: (b: { model: string; provider?: string }) => post('/api/models/pull', b), onSuccess: inv('pull-jobs') }),
    cancel: useMutation({ mutationFn: (jid: string) => post(`/api/models/jobs/${jid}/cancel`), onSuccess: inv('pull-jobs') }),
    unload: useMutation({ mutationFn: (b: { model: string; provider: string }) => post('/api/models/unload', b), onSuccess: inv('installed', 'local-status') }),
    remove: useMutation({ mutationFn: (b: { model: string; provider: string }) => api_delete_model(b), onSuccess: inv('installed', 'catalog', 'roles') }),
    test: useMutation({ mutationFn: (b: { model: string; provider: string }) => post<Record<string, unknown>>('/api/models/test', b) }),
    serverStart: useMutation({ mutationFn: (b: { model: string; ctx?: number }) => post('/api/models/local/server/start', b), onSuccess: inv('local-status', 'local-models') }),
    serverStop: useMutation({ mutationFn: () => post('/api/models/local/server/stop'), onSuccess: inv('local-status', 'local-models') }),
    importOllama: useMutation({ mutationFn: (name: string) => post('/api/models/local/import', { name }), onSuccess: inv('local-models') }),
  };
}
function api_delete_model(b: { model: string; provider: string }) {
  return del(`/api/models/installed?model=${encodeURIComponent(b.model)}&provider=${b.provider}&force=true`);
}

/* ---------- grounding ---------- */
export interface GroundingConfig {
  has_api_key: boolean;
  google_available: boolean;
  google_enabled: boolean;
  duckduckgo_enabled: boolean;
  model: string;
}

export const useGroundingConfig = () =>
  useQuery({ queryKey: ['grounding-config'], queryFn: ({ signal }) => get<GroundingConfig>('/api/grounding/config', signal) });

export function useUpdateGroundingConfig() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { google_api_key?: string; google_enabled?: boolean; duckduckgo_enabled?: boolean }) =>
      put<GroundingConfig>('/api/grounding/config', body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['grounding-config'] }),
  });
}
