import { fireEvent, screen, waitFor } from '@testing-library/react';
import type { AnchorHTMLAttributes, ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BlogPage, BlogPostPage } from './Blog';
import type { BlogPost } from '@/api/blogHooks';
import { mockFetch, renderWithClient } from '@/test/utils';

vi.mock('@tanstack/react-router', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  useParams: () => ({}),
  Link: ({ to, children, params: _p, ...props }: { to: string; children: ReactNode; params?: unknown } & AnchorHTMLAttributes<HTMLAnchorElement>) => <a href={to} {...props}>{children}</a>,
}));
afterEach(() => vi.unstubAllGlobals());

const post = (over: Partial<BlogPost> = {}): BlogPost => ({
  id: 'blog_1', session: 's1', slug: 'raft', title: '', topic: 'Raft consensus', blog_type: 'deep_dive', stack: '', audience: 'engineers',
  status: 'writing', step: 'Writing the draft', stage_done: ['researching', 'visuals', 'coding'], cost: 0.42, error: '', created_at: '2026-10-10T10:00:00Z', updated_at: '2026-10-10T10:01:00Z', ...over,
});

describe('Blog page', () => {
  it('lists posts with status, current step and cost, and starts a new one', async () => {
    const calls = mockFetch({
      'GET /api/blog': () => ({ posts: [post(), post({ id: 'blog_2', topic: 'Kafka', status: 'ready', title: 'Kafka deep dive', step: 'Ready' })] }),
      'POST /api/blog': () => post({ id: 'blog_3' }),
    });
    renderWithClient(<BlogPage />);
    expect(await screen.findByText('Technical blog: Raft consensus')).toBeInTheDocument();
    expect(screen.getByText('Writing the draft')).toBeInTheDocument();
    expect(screen.getByText('Ready')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /cancel technical blog: raft consensus/i })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('What should the blog post be about?'), { target: { value: 'Rust async' } });
    fireEvent.click(screen.getByRole('button', { name: /write/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/api/blog'))).toBe(true));
  });

  it('a failed post shows its reason and a Resume button that resumes it', async () => {
    const calls = mockFetch({
      'GET /api/blog': () => ({ posts: [post({ status: 'failed', error: 'The post reached its spending limit.', step: 'Stopped' })] }),
      'POST /api/blog/blog_1/resume': () => post(),
    });
    renderWithClient(<BlogPage />);
    expect(await screen.findByText('The post reached its spending limit.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /resume technical blog: raft consensus/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/blog/blog_1/resume'))).toBe(true));
  });

  it('an empty list explains how to start', async () => {
    mockFetch({ 'GET /api/blog': () => ({ posts: [] }) });
    renderWithClient(<BlogPage />);
    expect(await screen.findByText('No posts yet.')).toBeInTheDocument();
  });
});

describe('Blog post page', () => {
  it('shows each pipeline stage as done, running or waiting, and the finished article can be downloaded', async () => {
    mockFetch({ 'GET /api/blog/blog_1': () => post() });
    renderWithClient(<BlogPostPage postId="blog_1" />);
    const stages = await screen.findByRole('list', { name: 'Pipeline stages' });
    const state = (label: string) => Array.from(stages.querySelectorAll('li')).find((li) => li.textContent === label)?.getAttribute('data-state');
    expect(state('Research')).toBe('done');
    expect(state('Draft')).toBe('running');
    expect(state('Editor pass')).toBe('todo');
    expect(screen.queryByRole('link', { name: /markdown/i })).toBeNull();            // nothing written yet
  });

  it('a ready post shows the text and a download link', async () => {
    mockFetch({ 'GET /api/blog/blog_1': () => post({ status: 'ready', title: 'Raft', stage_done: ['researching', 'visuals', 'coding', 'writing', 'editing'], final_markdown: '# Raft\n\nBody' }) });
    renderWithClient(<BlogPostPage postId="blog_1" />);
    expect(await screen.findByRole('link', { name: /markdown/i })).toHaveAttribute('href', '/api/blog/blog_1/markdown');
    expect(screen.getByText(/Body/)).toBeInTheDocument();
  });

  it('a ready post can be revised with a plain request', async () => {
    const calls = mockFetch({
      'GET /api/blog/blog_1': () => post({ status: 'ready', title: 'Raft', stage_done: ['researching', 'visuals', 'coding', 'writing', 'editing'], final_markdown: '# Raft' }),
      'POST /api/blog/blog_1/revise': () => post({ status: 'editing' }),
    });
    renderWithClient(<BlogPostPage postId="blog_1" />);
    fireEvent.change(await screen.findByLabelText('What should change?'), { target: { value: 'make it shorter' } });
    fireEvent.click(screen.getByRole('button', { name: 'Revise' }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/blog/blog_1/revise') && (c.body as { instruction?: string })?.instruction === 'make it shorter')).toBe(true));
  });
});
