import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TodoPage } from './Todo';
import type { NoteItem } from '@/api/noteHooks';
import type { TodoItem } from '@/api/todoHooks';
import type { WorkItem } from '@/api/schema';
import { mockFetch, renderWithClient } from '@/test/utils';

afterEach(() => vi.unstubAllGlobals());

const OPEN: TodoItem[] = [
  { id: 1, title: 'Write report', due: '2026-10-01', done: false, source: '', goal_id: null, created_at: '2026-09-29T00:00:00Z', done_at: null },
];

const SAMPLE_NOTES: NoteItem[] = [
  {
    id: 'note_1',
    title: 'Research Agent Architectures',
    body: 'Look into ReAct and hierarchical planner models.',
    urls: ['https://example.com/paper'],
    tags: ['ai', 'research'],
    source: 'chat',
    pinned: 1,
    google_task_id: '',
    linked_job_id: '',
    linked_job_kind: '',
    status: 'open', kind: 'research', do_on: '', done_at: '', session: '', pending: '', sync: 'local',
    created_at: '2026-10-09T00:00:00Z',
    updated_at: '2026-10-09T00:00:00Z',
  },
];

const SAMPLE_WORK: WorkItem[] = [
  {
    source: 'blog',
    kind: 'blog',
    key: 'blog:blog_123',
    id: 'blog_123',
    title: 'Autonomous Coding Agents: Architecture Review',
    status: 'running',
    step: 'writing',
    progress: 0.6,
    started: '2026-10-09T10:00:00Z',
    finished: null,
    error: null,
  },
];

describe('TodoPage', () => {
  it('renders open to-dos, adds one, marks it done and removes it', async () => {
    const state = { open: [...OPEN], done: [] as TodoItem[] };
    const calls = mockFetch({
      'GET /api/todo': (url) => ({ todo: url.includes('done=true') ? state.done : state.open }),
      'POST /api/todo': (_url, init) => {
        const body = JSON.parse(String(init?.body)) as { title: string; due?: string };
        const item = { id: 2, title: body.title, due: body.due ?? '', done: false, source: '', goal_id: null, created_at: '2026-09-29T00:00:00Z', done_at: null };
        state.open.push(item);
        return item;
      },
      'POST /api/todo/1/done': () => {
        const item = state.open.find((t) => t.id === 1)!;
        state.open = state.open.filter((t) => t.id !== 1);
        const doneItem = { ...item, done: true, done_at: '2026-09-29T01:00:00Z' };
        state.done.push(doneItem);
        return doneItem;
      },
      'DELETE /api/todo/2': () => {
        state.open = state.open.filter((t) => t.id !== 2);
        return { deleted: 2 };
      },
      'GET /api/notes': () => ({ notes: [] }),
      'GET /api/work': () => ({ work: [] }),
    });

    renderWithClient(<TodoPage />);

    expect(await screen.findByText('Write report')).toBeInTheDocument();

    // add a new to-do
    const input = screen.getByPlaceholderText('Add a to-do');
    await userEvent.type(input, 'Buy milk');
    await userEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(await screen.findByText('Buy milk')).toBeInTheDocument();
    expect(calls.some((c) => c.method === 'POST' && c.url.includes('/api/todo') && (c.body as { title?: string })?.title === 'Buy milk')).toBe(true);

    // mark "Write report" done - it disappears from the Open tab
    await userEvent.click(screen.getByRole('checkbox', { name: 'Mark "Write report" done' }));
    await waitFor(() => expect(screen.queryByText('Write report')).not.toBeInTheDocument());

    // remove "Buy milk" - it disappears from the list
    await userEvent.click(screen.getByRole('button', { name: 'Remove "Buy milk"' }));
    await waitFor(() => expect(screen.queryByText('Buy milk')).not.toBeInTheDocument());
  });

  it('navigates to Notes & Bookmarks, creates note, triggers 1-click agent action, and promotes note', async () => {
    const notesState = [...SAMPLE_NOTES];
    const calls = mockFetch({
      'GET /api/todo': () => ({ todo: [] }),
      'GET /api/notes': () => ({ notes: notesState }),
      'POST /api/notes': (_url, init) => {
        const body = JSON.parse(String(init?.body)) as { title: string; body?: string; urls?: string[]; tags?: string[] };
        const newNote: NoteItem = {
          id: 'note_2',
          title: body.title,
          body: body.body ?? '',
          urls: body.urls ?? [],
          tags: body.tags ?? [],
          source: 'ui',
          pinned: 0,
          google_task_id: '',
          linked_job_id: '',
          linked_job_kind: '',
          status: 'open', kind: 'other', do_on: '', done_at: '', session: '', pending: '', sync: 'local',
          created_at: '2026-10-09T01:00:00Z',
          updated_at: '2026-10-09T01:00:00Z',
        };
        notesState.push(newNote);
        return newNote;
      },
      'POST /api/notes/note_1/promote': () => ({
        ok: true,
        message: 'Promoted note to task #10',
        task: { id: 10, title: 'Research Agent Architectures' },
      }),
      'POST /api/notes/note_1/action': (_url, init) => {
        const body = JSON.parse(String(init?.body)) as { action: string };
        return {
          ok: true,
          message: `Dispatched action ${body.action}`,
          note: { ...SAMPLE_NOTES[0], linked_job_id: 'job_42', linked_job_kind: body.action },
        };
      },
      'DELETE /api/notes/note_1': () => {
        const idx = notesState.findIndex((n) => n.id === 'note_1');
        if (idx >= 0) notesState.splice(idx, 1);
        return { ok: true };
      },
      'GET /api/work': () => ({ work: [] }),
    });

    renderWithClient(<TodoPage />);

    // Switch to Notes & Bookmarks tab
    await userEvent.click(screen.getByRole('tab', { name: 'Notes & Bookmarks' }));

    // Verify existing note appears with title, body, URL and tag
    expect(await screen.findByText('Research Agent Architectures')).toBeInTheDocument();
    expect(screen.getByText('Look into ReAct and hierarchical planner models.')).toBeInTheDocument();
    expect(screen.getByText('https://example.com/paper')).toBeInTheDocument();
    expect(screen.getByText('#ai')).toBeInTheDocument();

    // Promote to Task
    await userEvent.click(screen.getByRole('button', { name: /Turn to Task/i }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === 'POST' && c.url.includes('/api/notes/note_1/promote'))).toBe(true);
    });

    // Write Blog action
    await userEvent.click(screen.getByRole('button', { name: /Write Blog/i }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === 'POST' && c.url.includes('/api/notes/note_1/action') && (c.body as { action?: string })?.action === 'blog')).toBe(true);
    });

    // Add a new note
    await userEvent.click(screen.getByRole('button', { name: '+ New Note' }));
    await userEvent.type(screen.getByPlaceholderText('Title or thought summary…'), 'Graph RAG Ideas');
    await userEvent.type(screen.getByPlaceholderText('Details, raw thoughts, or markdown…'), 'Knowledge graph indexing with neo4j');
    await userEvent.click(screen.getByRole('button', { name: 'Save Note' }));

    expect(await screen.findByText('Graph RAG Ideas')).toBeInTheDocument();
    expect(calls.some((c) => c.method === 'POST' && c.url === '/api/notes' && (c.body as { title?: string })?.title === 'Graph RAG Ideas')).toBe(true);
  });

  it('navigates to Agent Work tab and renders active background jobs', async () => {
    mockFetch({
      'GET /api/todo': () => ({ todo: [] }),
      'GET /api/notes': () => ({ notes: [] }),
      'GET /api/work': () => ({ work: SAMPLE_WORK }),
    });

    renderWithClient(<TodoPage />);

    // Switch to Agent Work tab
    await userEvent.click(screen.getByRole('tab', { name: 'Agent Work' }));

    // Active work item should be displayed
    expect(await screen.findByText('Autonomous Coding Agents: Architecture Review')).toBeInTheDocument();
    expect(screen.getByText('Running')).toBeInTheDocument();
  });
  it('a stopped blog post on the Agent Work tab can be resumed, and a note shows the live state of its job', async () => {
    const calls = mockFetch({
      'GET /api/todo': () => ({ todo: [] }),
      'GET /api/notes': () => ({ notes: [{ id: 'n1', title: 'Kafka', body: '', urls: [], tags: [], source: 'web', pinned: 0, google_task_id: '', linked_job_id: 'blog_1', linked_job_kind: 'blog', created_at: '', updated_at: '', job: { status: 'failed', step: 'Stopped', link: '/blog/blog_1', source: 'blog', id: 'blog_1' } }] }),
      'GET /api/work': () => ({ work: [{ source: 'blog', kind: 'blog', id: 'blog_1', key: 'blog:blog_1', title: 'Technical blog: Kafka', status: 'failed', step: 'Stopped', error: 'boom', link: '/blog/blog_1', cancel: false, plan: ['Research'], plan_status: { Research: 'done' } }] }),
      'POST /api/blog/blog_1/resume': () => ({}),
    });
    renderWithClient(<TodoPage />);
    await userEvent.click(screen.getByRole('tab', { name: /notes/i }));
    expect(await screen.findByText(/blog job failed — Stopped/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: 'Agent Work' }));
    await userEvent.click(await screen.findByRole('button', { name: /resume technical blog/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/api/blog/blog_1/resume'))).toBe(true));
  });
});
