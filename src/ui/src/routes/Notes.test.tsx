import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import type { AnchorHTMLAttributes, ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { NotesPage } from './Notes';
import type { NoteItem } from '@/api/noteHooks';
import { mockFetch, renderWithClient } from '@/test/utils';

const navigate = vi.fn();
vi.mock('@tanstack/react-router', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  useNavigate: () => navigate,
  Link: ({ to, children, params: _p, ...props }: { to: string; children: ReactNode; params?: unknown } & AnchorHTMLAttributes<HTMLAnchorElement>) => <a href={to} {...props}>{children}</a>,
}));
afterEach(() => { vi.unstubAllGlobals(); navigate.mockReset(); });

const now = new Date().toISOString();
const note = (over: Partial<NoteItem> = {}): NoteItem => ({
  id: 'n1', title: 'Write a blog on AI agents', body: '', urls: ['https://en.wikipedia.org/wiki/Intelligent_agent'], tags: [], source: 'chat', pinned: 0, google_task_id: '',
  linked_job_id: '', linked_job_kind: '', status: 'open', kind: 'blog', do_on: '', done_at: '', session: 'chat_old', pending: '', sync: 'local',
  created_at: now, updated_at: now, ...over,
});
const base = {
  'GET /api/notes/counts': () => ({ open: 2, in_progress: 1, done: 3, archived: 0, due: 1 }),
  'GET /api/goals': () => ({ goals: [{ id: 7, title: 'Launch the AI blog series', status: 'active', outcome: '', target_date: '', progress: 0, milestones: [], links: [], overdue: 0, days_left: null, next_milestone: null }] }),
};

describe('Notes screen', () => {
  it('shows the counts per state, groups by the day taken and marks Google sync per note', async () => {
    mockFetch({ ...base, 'GET /api/notes': () => ({ notes: [note(), note({ id: 'n2', title: 'Look at Infosys stock', kind: 'stock', sync: 'synced', created_at: '2020-01-02T10:00:00Z' })] }) });
    renderWithClient(<NotesPage />);
    expect(await screen.findByText('Write a blog on AI agents')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Pending (2)' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'In progress (1)' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Done (3)' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Today' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: '2020-01-02' })).toBeInTheDocument();
    expect(screen.getByText('Google: not synced')).toBeInTheDocument();
    expect(screen.getByText('Google: synced')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Due today (1)' })).toBeInTheDocument();
  });

  it('switching tabs and kind asks the API for exactly that', async () => {
    const calls = mockFetch({ ...base, 'GET /api/notes': () => ({ notes: [] }) });
    renderWithClient(<NotesPage />);
    fireEvent.click(await screen.findByRole('tab', { name: 'Done (3)' }));
    fireEvent.click(screen.getByRole('button', { name: 'stock' }));
    fireEvent.click(screen.getByRole('button', { name: /due today/i }));
    await waitFor(() => expect(calls.some((c) => c.url.includes('status=done') && c.url.includes('kind=stock') && c.url.includes('due=today'))).toBe(true));
  });

  it('Start on a pending note starts it and opens its chat', async () => {
    const calls = mockFetch({ ...base, 'GET /api/notes': () => ({ notes: [note()] }), 'POST /api/notes/n1/start': () => ({ session: 'chat_old', started: true, message: 'ok', note: note({ status: 'in_progress' }) }) });
    renderWithClient(<NotesPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Start Write a blog on AI agents' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/api/notes/n1/start'))).toBe(true));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/chat/$sid', params: { sid: 'chat_old' } }));
  });

  it('a started note shows its live step, an Open chat link and Mark done, but no Start', async () => {
    mockFetch({ ...base, 'GET /api/notes': () => ({ notes: [note({ status: 'in_progress', linked_job_id: 'blog_1', job: { status: 'running', step: 'Writing the draft', source: 'blog', id: 'blog_1' } })] }) });
    renderWithClient(<NotesPage />);
    expect(await screen.findByText('Writing the draft')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /open chat/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Mark done' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Start/ })).toBeNull();
  });

  it('a note can be attached to a goal and given a day', async () => {
    const calls = mockFetch({ ...base, 'GET /api/notes': () => ({ notes: [note()] }), 'POST /api/notes/n1/goal': () => note(), 'PATCH /api/notes/n1': () => note() });
    renderWithClient(<NotesPage />);
    const card = await screen.findByLabelText('Note Write a blog on AI agents');
    await within(card).findByRole('option', { name: 'Launch the AI blog series' });          // the goal list loads after the card
    fireEvent.change(within(card).getByLabelText('Goal for Write a blog on AI agents'), { target: { value: '7' } });
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/notes/n1/goal') && (c.body as { goal_id?: number })?.goal_id === 7)).toBe(true));
    fireEvent.change(within(card).getByLabelText('Do Write a blog on AI agents on'), { target: { value: '2026-12-01' } });
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH' && (c.body as { do_on?: string })?.do_on === '2026-12-01')).toBe(true));
  });

  it('an empty pending list explains how notes get here', async () => {
    mockFetch({ ...base, 'GET /api/notes': () => ({ notes: [] }) });
    renderWithClient(<NotesPage />);
    expect(await screen.findByText('Nothing pending.')).toBeInTheDocument();
  });
});
