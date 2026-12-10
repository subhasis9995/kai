import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render } from '@testing-library/react';
import type { ReactElement } from 'react';
import { vi } from 'vitest';

export function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } });
}

export function renderWithClient(ui: ReactElement, client = makeClient()) {
  return { client, ...render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>) };
}

type Route = (url: string, init?: RequestInit) => unknown | Promise<unknown>;

/** Replace fetch with a router: keys are "METHOD /path" (query string ignored). Returns the call log. */
export function mockFetch(routes: Record<string, Route>) {
  const calls: { method: string; url: string; body?: unknown }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? 'GET').toUpperCase();
      const path = url.split('?')[0] ?? url;
      let body: unknown;
      if (typeof init?.body === 'string') {
        try {
          body = JSON.parse(init.body);
        } catch {
          body = init.body;
        }
      }
      calls.push({ method, url, body });
      const h = routes[`${method} ${path}`];
      if (!h) return new Response(JSON.stringify({ detail: `no mock for ${method} ${path}` }), { status: 404, headers: { 'Content-Type': 'application/json' } });
      const out = await h(url, init);
      if (out instanceof Response) return out;
      return new Response(JSON.stringify(out), { status: 200, headers: { 'Content-Type': 'application/json' } });
    }),
  );
  return calls;
}

export function ndjson(events: unknown[]): Response {
  const enc = new TextEncoder();
  const stream = new ReadableStream({
    start(c) {
      for (const e of events) c.enqueue(enc.encode(JSON.stringify(e) + '\n'));
      c.close();
    },
  });
  return new Response(stream, { status: 200, headers: { 'Content-Type': 'application/x-ndjson' } });
}

export const msg = (over: Record<string, unknown> = {}) => ({
  id: 1, session: 's1', role: 'assistant', kind: 'text', content: 'hi', task_id: null, ts: '2026-09-25T10:00:00Z', client_id: null, meta: null, ...over,
});
