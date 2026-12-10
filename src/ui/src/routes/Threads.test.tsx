import { fireEvent, screen, waitFor } from '@testing-library/react';
import type { AnchorHTMLAttributes, ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ThreadDetailPage, ThreadsPage } from './Threads';
import type { ThreadDetail, ThreadItem } from '@/api/threadHooks';
import { mockFetch, renderWithClient } from '@/test/utils';

const navigate = vi.fn();
vi.mock('@tanstack/react-router', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  useNavigate: () => navigate,
  Link: ({ to, children, params: _p, ...props }: { to: string; children: ReactNode; params?: unknown } & AnchorHTMLAttributes<HTMLAnchorElement>) => <a href={to} {...props}>{children}</a>,
}));
afterEach(() => { vi.unstubAllGlobals(); navigate.mockReset(); });

const now = new Date().toISOString();
const thread = (over: Partial<ThreadItem> = {}): ThreadItem => ({
  type: 'thread', id: 'th_1', ref: 'T-1', title: 'Learn Rust', stage: 'captured', state: 'open', resolution: '', health: '', reason: '', next: '', progress: 0, ask: null,
  created_at: now, last_activity_at: now, rev: 1, private: false, ...over,
});
const counts = { state: { open: 2, parked: 1, resolved: 3 }, stage: { captured: 1, shaped: 0, pursued: 1 } };
const detail = (t: ThreadItem): ThreadDetail => ({
  thread: t, note: { body: 'Start with the book', urls: ['https://doc.rust-lang.org'], tags: [], kind: '' }, mandate: null,
  entries: [{ id: 1, ts: now, kind: 'capture', author: 'user', actor: 'user', origin: 'chat', session: '', text: 'Learn Rust', refs: {} }],
  conversations: [{ session: 'chat1', role: 'owner', since: now, until: '', is_primary: true }], chain: { ok: true, count: 1 }, cost: { cost_usd: 0, calls: 0 },
});

describe('Threads page', () => {
  it('lists threads with stage and health, and Needs you shows only those waiting', async () => {
    mockFetch({ 'GET /api/threads': () => ({ threads: [thread(), thread({ id: 'th_2', ref: 'T-2', title: 'Run a marathon', stage: 'pursued', health: 'needs_you', ask: { id: 1, question: 'Which plan?', options: ['A'] } })], counts }) });
    renderWithClient(<ThreadsPage />);
    expect(await screen.findByText('Learn Rust')).toBeInTheDocument();
    expect(screen.getAllByText('Needs you').length).toBeGreaterThan(1);
    expect(screen.getByText('Waiting for you: Which plan?')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Needs you' }));
    await waitFor(() => expect(screen.queryByText('Learn Rust')).not.toBeInTheDocument());
    expect(screen.getByText('Run a marathon')).toBeInTheDocument();
  });

  it('keeps a typed thread through the API', async () => {
    const calls = mockFetch({ 'GET /api/threads': () => ({ threads: [], counts }), 'POST /api/threads': () => thread() });
    renderWithClient(<ThreadsPage />);
    fireEvent.change(await screen.findByLabelText('Capture a thread'), { target: { value: 'Learn Rust' } });
    fireEvent.click(screen.getByRole('button', { name: 'Keep' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url === '/api/threads')).toBe(true));
  });
});

describe('Thread detail', () => {
  it('shows text, timeline and chats, and the state buttons post the action', async () => {
    const calls = mockFetch({ 'GET /api/threads/T-1': () => detail(thread()), 'POST /api/threads/T-1/state': () => thread({ state: 'parked' }) });
    renderWithClient(<ThreadDetailPage threadRef="T-1" />);
    expect(await screen.findByText('Start with the book')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Timeline' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Park/ }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url === '/api/threads/T-1/state')).toBe(true));
  });

  it('Discuss in chat opens the owner chat', async () => {
    mockFetch({ 'GET /api/threads/T-1': () => detail(thread()), 'POST /api/threads/T-1/chat': () => ({ session_id: 'chat1', created: false }) });
    renderWithClient(<ThreadDetailPage threadRef="T-1" />);
    fireEvent.click(await screen.findByRole('button', { name: /Discuss in chat/ }));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/chat/$sid', params: { sid: 'chat1' } }));
  });
});

describe('Thread detail: pursue, tabs, receipts, proposals', () => {
  it('Pursue opens the draft, lets the user edit it, and posts the mandate', async () => {
    const draft = { ref: 'T-1', outcome: 'Learn Rust', why: '', autonomy: 2, cadence: 'weekly', due: '', done_when: [{ text: 'You say it is done', kind: 'user' }], first_moves: ['Find two or three good sources'] };
    const calls = mockFetch({ 'GET /api/threads/T-1': () => detail(thread()), 'GET /api/threads/T-1/pursue-draft': () => draft, 'POST /api/threads/T-1/pursue': () => thread({ stage: 'pursued' }) });
    renderWithClient(<ThreadDetailPage threadRef="T-1" />);
    fireEvent.click(await screen.findByRole('button', { name: /Pursue/ }));
    fireEvent.change(await screen.findByLabelText('Why'), { target: { value: 'I want a job in systems' } });
    fireEvent.click(screen.getByRole('button', { name: 'Start pursuing' }));
    await waitFor(() => expect(calls.find((c) => c.method === 'POST' && c.url === '/api/threads/T-1/pursue')?.body).toMatchObject({ why: 'I want a job in systems', autonomy: 2 }));
  });

  it('shows what Kai read it as with an Undo, and the Mandate and Audit tabs', async () => {
    const d = detail(thread({ stage: 'pursued' }));
    d.entries.push({ id: 2, ts: now, kind: 'read', author: 'kai', actor: 'kai', origin: 'chat', session: '', text: 'async Rust', refs: { intent: 'learn' } });
    d.mandate = { autonomy: 2, cadence: 'weekly', due: '', criteria_progress: '0/1', health: { health: 'moving', reason: '' }, steps: [{ id: 1, title: 'Find sources', state: 'next', by_date: '' }], criteria: [{ id: 1, text: 'You say it is done', kind: 'user', met: 0 }], asks: [] };
    const calls = mockFetch({ 'GET /api/threads/T-1': () => d, 'POST /api/threads/T-1/undo': () => ({ message: 'Dropped T-1' }) });
    renderWithClient(<ThreadDetailPage threadRef="T-1" />);
    expect(await screen.findByText('learn')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Undo/ }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url === '/api/threads/T-1/undo')).toBe(true));
    fireEvent.click(screen.getByRole('tab', { name: 'Mandate' }));
    expect(screen.getByText('[next] Find sources')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Audit' }));
    expect(screen.getByText(/every entry verifies/)).toBeInTheDocument();
  });

  it('a waiting proposal can be accepted from the list', async () => {
    const calls = mockFetch({
      'GET /api/threads': () => ({ threads: [], counts }),
      'GET /api/threads/proposals/open': () => ({ proposals: [{ id: 4, title: 'You have 3 threads about rust. Pursue it?', refs: ['T-1', 'T-2', 'T-3'], state: 'open' }] }),
      'POST /api/threads/proposals/4/accept': () => ({ id: 4, state: 'accepted' }),
    });
    renderWithClient(<ThreadsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Pursue it' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url === '/api/threads/proposals/4/accept')).toBe(true));
  });
});
