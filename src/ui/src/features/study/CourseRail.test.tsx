import { fireEvent, screen, waitFor } from '@testing-library/react';
import type { AnchorHTMLAttributes, ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CourseRail } from './CourseRail';
import { course, row } from './fixtures';
import { mockFetch, renderWithClient } from '@/test/utils';

vi.mock('@tanstack/react-router', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  Link: ({ to, children, params: _p, search: _s, ...props }: { to: string; children: ReactNode; params?: unknown; search?: unknown } & AnchorHTMLAttributes<HTMLAnchorElement>) => <a href={to} {...props}>{children}</a>,
}));
afterEach(() => vi.unstubAllGlobals());

const writing = () => course({
  status: 'writing', step: 'Writing lesson 2 of 3: Bridge networks', ready_count: 1, finished: null,
  modules: [
    { id: 'm1', idx: 0, title: 'Basics', summary: '', status: 'writing', lessons: [row({ done: true }), row({ id: 'l2', title: 'Bridge networks', status: 'writing' })] },
    { id: 'm2', idx: 1, title: 'In practice', summary: '', status: 'todo', lessons: [row({ id: 'l3', title: 'Publishing ports', status: 'todo' }), row({ id: 'l4', title: 'Debugging', status: 'failed', error: 'bad' })] },
  ],
});

describe('CourseRail', () => {
  it('shows each lesson with its state, the writing banner with Cancel, and the practice links', async () => {
    const calls = mockFetch({ 'GET /api/study/courses/c1/weak': () => ({ lessons: [] }), 'POST /api/study/courses/c1/cancel': () => ({}) });
    renderWithClient(<CourseRail course={writing()} activeLesson="l1" onSelect={() => undefined} />);
    expect(screen.getByLabelText('finished')).toBeInTheDocument();
    expect(screen.getByLabelText('being written')).toBeInTheDocument();
    expect(screen.getByLabelText('waiting to be written')).toBeInTheDocument();
    expect(screen.getByLabelText('could not be written')).toBeInTheDocument();
    expect(screen.getByText('Writing now…')).toBeInTheDocument();
    expect(screen.getByText('Queued')).toBeInTheDocument();
    expect(screen.getByTestId('writing-banner')).toHaveTextContent('Writing lesson 2 of 3');
    expect(screen.getByRole('link', { name: /quiz/i })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /flashcards/i })).toBeInTheDocument();
    expect(screen.getByText('1/3 finished')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /cancel/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/cancel'))).toBe(true));
  });

  it('selecting a lesson reports it, the current one is marked, and a failed one can be written again', async () => {
    const calls = mockFetch({ 'GET /api/study/courses/c1/weak': () => ({ lessons: [] }), 'POST /api/study/courses/c1/lessons/l4/retry': () => ({}) });
    const onSelect = vi.fn();
    renderWithClient(<CourseRail course={writing()} activeLesson="l2" onSelect={onSelect} />);
    expect(screen.getByRole('button', { name: /1\.2 Bridge networks/ })).toHaveAttribute('aria-current', 'true');
    fireEvent.click(screen.getByRole('button', { name: /2\.1 Publishing ports/ }));
    expect(onSelect).toHaveBeenCalledWith('l3');
    fireEvent.click(screen.getByRole('button', { name: /write debugging again/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/l4/retry'))).toBe(true));
  });

  it('a stopped course offers to continue; a partial one explains the spending limit; weak lessons are listed', async () => {
    const calls = mockFetch({
      'GET /api/study/courses/c1/weak': () => ({ lessons: [{ lesson: 'l2', title: 'Bridge networks', mastery: 0.35 }] }),
      'POST /api/study/courses/c1/resume': () => ({}),
    });
    const onSelect = vi.fn();
    renderWithClient(<CourseRail course={course({ status: 'interrupted', partial: 1, error: 'app restarted' })} activeLesson={undefined} onSelect={onSelect} />);
    expect(screen.getByText(/spending limit/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /continue writing/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/resume'))).toBe(true));
    const weak = await screen.findByTestId('weak-spots');
    expect(weak).toHaveTextContent('35%');
    fireEvent.click(screen.getByRole('button', { name: 'Bridge networks', hidden: true }));
    expect(onSelect).toHaveBeenCalledWith('l2');
  });
});
