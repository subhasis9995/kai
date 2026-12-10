import type { ErrorEnvelope } from './schema';

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
    public code = 'HTTP',
    public hint = '',
    public cid = '',
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

interface Init extends Omit<RequestInit, 'body'> {
  json?: unknown;
  body?: BodyInit | null;
}

/** Typed JSON fetch. Turns the server's error envelope (or FastAPI's {detail}) into an ApiError. */
export async function api<T>(path: string, init: Init = {}): Promise<T> {
  const { json, headers: h, ...rest } = init;
  const headers = new Headers(h);
  let body = init.body ?? null;
  if (json !== undefined) {
    headers.set('Content-Type', 'application/json');
    body = JSON.stringify(json);
  }
  let res: Response;
  try {
    res = await fetch(path, { ...rest, headers, body, credentials: 'same-origin' });
  } catch (e) {
    if (e instanceof DOMException && e.name === 'AbortError') throw e;
    throw new ApiError('Cannot reach the Kai server.', 0, 'NETWORK', 'It may still be starting. Retrying shortly.');
  }
  if (res.status === 204) return undefined as T;
  const data: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    const env = (data as ErrorEnvelope | null)?.error;
    if (env) throw new ApiError(env.message, res.status, env.code, env.hint ?? '', env.cid ?? '');
    const detail = (data as { detail?: unknown } | null)?.detail;
    throw new ApiError(typeof detail === 'string' ? detail : `Request failed (HTTP ${res.status})`, res.status);
  }
  return data as T;
}

export const get = <T>(path: string, signal?: AbortSignal) => api<T>(path, { signal });
export const post = <T>(path: string, json?: unknown) => api<T>(path, { method: 'POST', json: json ?? {} });
export const put = <T>(path: string, json?: unknown) => api<T>(path, { method: 'PUT', json: json ?? {} });
export const patch = <T>(path: string, json?: unknown) => api<T>(path, { method: 'PATCH', json: json ?? {} });
export const del = <T>(path: string) => api<T>(path, { method: 'DELETE' });

export function errorMessage(e: unknown): string {
  return e instanceof Error ? e.message : 'Something went wrong.';
}
