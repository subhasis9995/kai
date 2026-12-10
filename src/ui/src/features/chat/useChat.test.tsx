import { QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useChat } from './useChat';
import { makeClient, mockFetch, msg, ndjson } from '@/test/utils';

afterEach(() => vi.unstubAllGlobals());

const session = { id: 's1', title: 'T', task_id: null, created_at: 'x', updated_at: 'x', archived: 0 };
const wrap = ({ children }: { children: ReactNode }) => <QueryClientProvider client={makeClient()}>{children}</QueryClientProvider>;

/** A response whose body the test feeds by hand, so a reply can stay "in progress". */
function openStream() {
  const enc = new TextEncoder();
  let ctl!: ReadableStreamDefaultController<Uint8Array>;
  const res = new Response(new ReadableStream<Uint8Array>({ start: (c) => { ctl = c; } }), { status: 200 });
  return { res, push: (e: unknown) => ctl.enqueue(enc.encode(JSON.stringify(e) + '\n')), close: () => ctl.close() };
}

describe('useChat re-attach and stop (PI-40)', () => {
  it('re-attaches to a reply still being written and shows the live partial', async () => {
    const live = openStream();
    mockFetch({
      'GET /api/chat/sessions/s1/messages': () => ({ session, messages: [msg({ id: 1, role: 'user', content: 'hi' })], tasks: {} }),
      'GET /api/chat/sessions/s1/stream': () => live.res,
      'GET /api/chat/sessions': () => ({ sessions: [] }),
    });
    const { result } = renderHook(() => useChat('s1'), { wrapper: wrap });
    act(() => live.push({ type: 'delta', text: 'Hel' }));
    await waitFor(() => expect(result.current.partial).toBe('Hel'));
    expect(result.current.streaming).toBe(true);
    act(() => live.push({ type: 'delta', text: 'lo' }));
    await waitFor(() => expect(result.current.partial).toBe('Hello'));
    act(() => live.push({ type: 'final', message: msg({ id: 2, content: 'Hello' }) }));
    act(() => live.close());
    await waitFor(() => expect(result.current.streaming).toBe(false));
    expect(result.current.partial).toBe('');
  });

  it('does not show a streaming state when no turn is running', async () => {
    mockFetch({
      'GET /api/chat/sessions/s1/messages': () => ({ session, messages: [], tasks: {} }),
      'GET /api/chat/sessions/s1/stream': () => ndjson([]),
    });
    const { result } = renderHook(() => useChat('s1'), { wrapper: wrap });
    await waitFor(() => expect(result.current.data).toBeDefined());
    expect(result.current.streaming).toBe(false);
  });

  it('Stop asks the server to cancel the turn', async () => {
    const calls = mockFetch({
      'GET /api/chat/sessions/s1/messages': () => ({ session, messages: [], tasks: {} }),
      'GET /api/chat/sessions/s1/stream': () => ndjson([]),
      'POST /api/chat/sessions/s1/stop': () => ({ stopped: true }),
    });
    const { result } = renderHook(() => useChat('s1'), { wrapper: wrap });
    await waitFor(() => expect(result.current.data).toBeDefined());
    act(() => result.current.stop());
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/sessions/s1/stop'))).toBe(true));
  });
});
