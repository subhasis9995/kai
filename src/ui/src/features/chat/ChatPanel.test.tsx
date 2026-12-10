import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ChatPanel } from './ChatPanel';
import { msg, mockFetch, ndjson, renderWithClient } from '@/test/utils';
import { useUi } from '@/store/ui';

afterEach(() => vi.unstubAllGlobals());

const session = { id: 's1', title: 'T', task_id: null, created_at: 'x', updated_at: 'x', archived: 0 };

describe('ChatPanel', () => {
  it('shows the welcome chips when the chat is empty and sends a chip as a message', async () => {
    const calls = mockFetch({
      'POST /api/chat/sessions': () => ({ id: 's1' }),
      'POST /api/chat/sessions/s1/messages': () => ndjson([{ type: 'status', text: 'Thinking…' }, { type: 'delta', text: 'Hello' }, { type: 'final', message: msg({ content: 'Hello' }) }]),
      'GET /api/chat/sessions': () => ({ sessions: [] }),
      'GET /api/chat/sessions/s1/messages': () => ({ session, messages: [msg({ id: 1, role: 'user', content: 'What can you do?', client_id: 'x' }), msg({ id: 2, content: 'Hello' })], tasks: {} }),
    });
    const onSession = vi.fn();
    renderWithClient(<ChatPanel sessionId={null} onSession={onSession} />);
    await userEvent.click(screen.getByRole('button', { name: 'What can you do?' }));
    await waitFor(() => expect(onSession).toHaveBeenCalledWith('s1'));
    const send = calls.find((c) => c.url.endsWith('/messages') && c.method === 'POST');
    expect(send?.body).toMatchObject({ text: 'What can you do?' });
    expect((send?.body as { client_id: string }).client_id).toMatch(/.{8,}/);
  });

  it('renders server messages with tier badge, and the Send button is disabled for empty input', async () => {
    mockFetch({
      'GET /api/chat/sessions/s1/messages': () => ({
        session,
        messages: [msg({ id: 1, role: 'user', content: 'hi' }), msg({ id: 2, content: 'Tokyo.', meta: { tier: 'web', local_tokens: 10, ext_tokens: 0, steps: ['a'] } })],
        tasks: {},
      }),
    });
    renderWithClient(<ChatPanel sessionId="s1" />);
    expect(await screen.findByText('Tokyo.')).toBeInTheDocument();
    expect(screen.getByText('web')).toBeInTheDocument();
    expect(screen.getByText('local 10 · Claude 0')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
  });

  it('renders an inline review card instead of plain text for an awaiting_review message (PC-36)', async () => {
    mockFetch({
      'GET /api/chat/sessions/s1/messages': () => ({
        session,
        messages: [
          msg({
            id: 3,
            content: 'I need your approval before I can continue: sending an email',
            meta: { agent: 'cognition', run_id: 'ar1', status: 'awaiting_review', review_id: 'r1' },
          }),
        ],
        tasks: {},
      }),
      'GET /api/reviews/r1': () => ({
        id: 'r1',
        created: 'x',
        expires: new Date(Date.now() + 3.6e6).toISOString(),
        status: 'pending',
        tool: 'mail_send',
        risk: 'WRITE_EXTERNAL',
        task_id: null,
        account: 'me@gmail.com',
        args: { to: 'x@example.com' },
        version: 1,
        summary: '',
        provenance: {},
        reason: 'external write always reviewed',
      }),
    });
    renderWithClient(<ChatPanel sessionId="s1" />);
    expect(await screen.findByText('mail_send')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Approve' })).toBeInTheDocument();
    expect(screen.queryByText(/I need your approval before I can continue/)).toBeNull();
  });

  it('never has two sends in flight: a follow-up typed during a reply is queued and sent after it (A-CH1)', async () => {
    let inflight = 0;
    let maxInflight = 0;
    const calls = mockFetch({
      'GET /api/chat/sessions/s1/messages': () => ({ session, messages: [], tasks: {} }),
      'POST /api/chat/sessions/s1/messages': async () => {
        inflight++;
        maxInflight = Math.max(maxInflight, inflight);
        await new Promise((r) => setTimeout(r, 300));
        inflight--;
        return ndjson([{ type: 'final', message: msg() }]);
      },
      'GET /api/chat/sessions': () => ({ sessions: [] }),
    });
    renderWithClient(<ChatPanel sessionId="s1" />);
    const box = screen.getByLabelText('Message');
    await userEvent.type(box, 'hello there');
    await userEvent.keyboard('{Enter}');
    await userEvent.type(box, 'second');
    await userEvent.keyboard('{Enter}');
    // Default findBy* timeout (1000ms) is tight under full-suite parallel worker load (many jsdom
    // environments contending for CPU) - every OTHER wait in this same test already uses 6000ms.
    expect(await screen.findByText('second', { selector: 'span' }, { timeout: 6000 })).toBeInTheDocument();          // visible in the queue
    await waitFor(() => expect(calls.filter((c) => c.method === 'POST' && c.url.endsWith('/messages'))).toHaveLength(2), { timeout: 6000 });
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull(), { timeout: 6000 });
    expect(maxInflight).toBe(1);                                                                    // never two at once
    const texts = calls.filter((c) => c.method === 'POST' && c.url.endsWith('/messages')).map((c) => (c.body as { text: string }).text);
    expect(texts).toEqual(['hello there', 'second']);                                               // in order
    expect((box as HTMLTextAreaElement).value).toBe('');
  });

  it('Stop pauses the queue; Send queued messages resumes it; the draft in the box is kept', async () => {
    const calls = mockFetch({
      'GET /api/chat/sessions/s1/messages': () => ({ session, messages: [], tasks: {} }),
      'POST /api/chat/sessions/s1/messages': async () => {
        await new Promise((r) => setTimeout(r, 2500));
        return ndjson([{ type: 'final', message: msg() }]);
      },
      'GET /api/chat/sessions': () => ({ sessions: [] }),
    });
    renderWithClient(<ChatPanel sessionId="s1" />);
    const box = screen.getByLabelText('Message');
    await userEvent.type(box, 'first');
    await userEvent.keyboard('{Enter}');
    await userEvent.type(box, 'follow up');
    await userEvent.keyboard('{Enter}');
    await userEvent.type(box, 'my unsent draft');
    await userEvent.click(await screen.findByRole('button', { name: 'Stop' }));
    expect(await screen.findByText('Queued messages are paused')).toBeInTheDocument();
    expect((box as HTMLTextAreaElement).value).toBe('my unsent draft');                            // Stop never eats the draft
    await new Promise((r) => setTimeout(r, 800));
    expect(calls.filter((c) => c.method === 'POST' && c.url.endsWith('/messages'))).toHaveLength(1);   // nothing sent while paused
    await userEvent.click(screen.getByRole('button', { name: 'Send queued messages' }));
    await waitFor(() => expect(calls.filter((c) => c.method === 'POST' && c.url.endsWith('/messages'))).toHaveLength(2), { timeout: 4000 });
  });

  it('shows a retry button with the same client_id when sending fails', async () => {
    let n = 0;
    const calls = mockFetch({
      'GET /api/chat/sessions/s1/messages': () => ({ session, messages: [], tasks: {} }),
      'POST /api/chat/sessions/s1/messages': () => (++n === 1 ? new Response('{}', { status: 500 }) : ndjson([{ type: 'final', message: msg() }])),
      'GET /api/chat/sessions': () => ({ sessions: [] }),
    });
    renderWithClient(<ChatPanel sessionId="s1" />);
    await userEvent.type(screen.getByLabelText('Message'), 'question');
    await userEvent.keyboard('{Enter}');
    const retry = await screen.findByRole('button', { name: 'Retry' });
    await userEvent.click(retry);
    await waitFor(() => expect(n).toBe(2));
    const posts = calls.filter((c) => c.method === 'POST' && c.url.endsWith('/messages')).map((c) => (c.body as { client_id: string }).client_id);
    expect(posts[0]).toBe(posts[1]); // idempotent retry
  });

  it('a planned turn shows its sub-questions as a live checklist inside the answering bubble', async () => {
    const enc = new TextEncoder();
    const open = () =>
      new Response(
        new ReadableStream({
          start(c) {   // plan + status, then the stream stays open like a running turn
            for (const e of [{ type: 'plan', work: { source: 'runs', id: 'r9' } }, { type: 'status', text: 'Step 1/2: which stations serve Kolkata' }]) c.enqueue(enc.encode(JSON.stringify(e) + '\n'));
          },
        }),
        { status: 200, headers: { 'Content-Type': 'application/x-ndjson' } },
      );
    const plan = ['which railway stations serve Kolkata', 'one list of all trains'];
    mockFetch({
      'GET /api/chat/sessions/s1/messages': () => ({ session, messages: [], tasks: {} }),
      'GET /api/chat/sessions': () => ({ sessions: [] }),
      'POST /api/chat/sessions/s1/messages': open,
      'GET /api/work/runs/r9': () => ({
        source: 'runs', kind: 'chat', id: 'r9', key: 'runs:r9', title: 'trains Kolkata to Puri', status: 'running', step: 'Step 1/2', progress: 0.1, started: '2026-10-07T10:00:00+00:00',
        updated: null, finished: null, session: 's1', link: '/chat/s1', cancel: true, steps: [], plan, plan_status: { [plan[0]!]: 'running', [plan[1]!]: 'todo' },
      }),
    });
    renderWithClient(<ChatPanel sessionId="s1" />);
    await userEvent.type(screen.getByLabelText('Message'), 'train service from Kolkata to Puri');
    await userEvent.keyboard('{Enter}');
    const li = (await screen.findByText('which railway stations serve Kolkata')).closest('li');
    expect(li?.getAttribute('data-state')).toBe('running');
    expect(screen.getByText('one list of all trains').closest('li')?.getAttribute('data-state')).toBe('todo');
  });

  it('a tag from the Garden is sent in front of the message and stays on for the follow-up (PG-02)', async () => {
    const calls = mockFetch({
      'GET /api/chat/sessions/s1/messages': () => ({ session, messages: [], tasks: {} }),
      'GET /api/chat/sessions': () => ({ sessions: [] }),
      'POST /api/chat/sessions/s1/messages': () => ndjson([{ type: 'final', message: msg({ content: 'ok' }) }]),
    });
    useUi.getState().setPendingTag({ kind: 'agent', name: 'reviewer' });
    renderWithClient(<ChatPanel sessionId="s1" />);
    expect(await screen.findByLabelText('Tagged')).toHaveTextContent('reviewer');
    expect(useUi.getState().pendingTag).toBeNull();
    const box = screen.getByLabelText('Message');
    await userEvent.type(box, 'check my plan');
    await userEvent.click(screen.getByRole('button', { name: 'Send' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/s1/messages'))).toBe(true));
    expect(calls.find((c) => c.method === 'POST' && c.url.endsWith('/s1/messages'))?.body).toMatchObject({ text: '/agent run reviewer check my plan' });
    expect(screen.getByLabelText('Tagged')).toBeInTheDocument();   // sticky
    await userEvent.click(screen.getByRole('button', { name: 'Remove tag reviewer' }));
    expect(screen.queryByLabelText('Tagged')).toBeNull();
  });
});
