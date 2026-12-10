// Shapes of /api/models/* (hand-written; contract-tested in tests/test_models_contract.py).
export interface Fit {
  verdict: 'gpu' | 'partial' | 'cpu' | 'too_big' | string;
  gpu_pct: number;
  needed_gb: number;
  speed: string;
  label: string;
  measured: boolean;
}
export interface Hardware {
  gpu: { name: string; vram_total_mb: number; vram_used_mb: number; vram_free_mb: number; count: number } | null;
  cuda_version: number | null;
  ram_total_gb: number;
  ram_free_gb: number;
  cpu_threads: number;
}
export interface ProviderInfo {
  id: string;
  kind: string;
  health: { ok: boolean; detail: string };
}
export interface InstalledModel {
  name: string;
  provider: string;
  size_bytes: number;
  params: string;
  quant: string;
  family: string;
  loaded: boolean;
  capabilities: string[];
  fit: Fit;
  roles: string[];
}
export interface RoleRow {
  role: string;
  description: string;
  provider: string;
  model: string;
  recommended?: { model: string; reason: string } | null;
}
export interface CatalogModel {
  id: string;
  family: string;
  kind: string;
  desc: string;
  capabilities: string[];
  size_bytes: number;
  params: string;
  quant: string;
  installed: boolean;
  fit: Fit;
}
export interface PullJob {
  id: string;
  model: string;
  provider: string;
  status: string;
  percent?: number;
  message?: string;
  error?: string | null;
}
export interface LocalServer {
  running: boolean;
  model: string | null;
  port: number | null;
  pid: number | null;
  ctx: number | null;
  base_url: string | null;
  log_tail: string[];
}
export interface LocalStatus {
  runtime: { installed: boolean; tag?: string; variant?: string; path?: string; binary?: string };
  server: LocalServer;
}
export interface LocalModel {
  name: string;
  path: string;
  size_bytes: number;
  quant: string;
  loaded: boolean;
  fit: Fit;
}
