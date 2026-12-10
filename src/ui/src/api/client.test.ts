import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, api, post } from './client';
import { mockFetch } from '@/test/utils';

afterEach(() => vi.unstubAllGlobals());

describe('api client', () => {
  it('returns parsed JSON and sends JSON bodies with the right header', async () => {
    const calls = mockFetch({ 'POST /api/x': () => ({ ok: 1 }) });
    await expect(post('/api/x', { a: 1 })).resolves.toEqual({ ok: 1 });
    expect(calls[0]).toMatchObject({ method: 'POST', body: { a: 1 } });
  });

  it('turns the server error envelope into a typed ApiError', async () => {
    mockFetch({
      'GET /api/y': () => new Response(JSON.stringify({ error: { code: 'BUDGET_STOP', message: 'Cap reached', hint: 'Raise it', cid: 'req-1' } }), { status: 402, headers: { 'Content-Type': 'application/json' } }),
    });
    const e = await api('/api/y').catch((x: unknown) => x);
    expect(e).toBeInstanceOf(ApiError);
    expect(e).toMatchObject({ status: 402, code: 'BUDGET_STOP', message: 'Cap reached', hint: 'Raise it', cid: 'req-1' });
  });

  it('understands FastAPI {detail} errors and 204 responses', async () => {
    mockFetch({
      'GET /api/d': () => new Response(JSON.stringify({ detail: 'not found' }), { status: 404 }),
      'DELETE /api/e': () => new Response(null, { status: 204 }),
    });
    await expect(api('/api/d')).rejects.toMatchObject({ status: 404, message: 'not found' });
    await expect(api('/api/e', { method: 'DELETE' })).resolves.toBeUndefined();
  });

  it('reports an unreachable server with a friendly message', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(api('/api/z')).rejects.toMatchObject({ code: 'NETWORK', message: expect.stringContaining('Cannot reach') });
  });
});
