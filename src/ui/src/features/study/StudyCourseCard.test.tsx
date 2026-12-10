import { fireEvent, screen, waitFor } from '@testing-library/react';
import type { AnchorHTMLAttributes, ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StudyCourseCard } from './StudyCourseCard';
import { course } from './fixtures';
import { mockFetch, renderWithClient } from '@/test/utils';

vi.mock('@tanstack/react-router', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  Link: ({ to, children, params: _p, ...props }: { to: string; children: ReactNode; params?: unknown } & AnchorHTMLAttributes<HTMLAnchorElement>) => <a href={to} {...props}>{children}</a>,
}));
afterEach(() => vi.unstubAllGlobals());

describe('StudyCourseCard', () => {
  it('shows progress with the modules as a checklist, a Cancel button, and a way to start reading as soon as one lesson is ready', async () => {
    const calls = mockFetch({
      'GET /api/study/courses/c1': () => course({ status: 'writing', step: 'Writing lesson 2 of 3: Bridge networks', finished: null, ready_count: 1, progress: 0.4,
        modules: [{ id: 'm1', idx: 0, title: 'Basics', summary: '', status: 'writing', lessons: [] }, { id: 'm2', idx: 1, title: 'In practice', summary: '', status: 'todo', lessons: [] }] }),
      'POST /api/study/courses/c1/cancel': () => ({}),
    });
    renderWithClient(<StudyCourseCard id="c1" />);
    expect(await screen.findByText('Course: Docker Networking from Scratch')).toBeInTheDocument();
    expect(screen.getByText('Running')).toBeInTheDocument();
    expect(screen.getByText('Basics')).toBeInTheDocument();
    expect(screen.getByText('In practice')).toBeInTheDocument();
    expect(Number(screen.getByRole('progressbar').getAttribute('aria-valuenow'))).toBe(40);
    expect(screen.getByRole('link', { name: /start reading \(1 of 3 ready\)/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /cancel/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url === '/api/study/courses/c1/cancel')).toBe(true));
  });

  it('a finished course says Done and offers Open course, with no Cancel', async () => {
    mockFetch({ 'GET /api/study/courses/c1': () => course() });
    renderWithClient(<StudyCourseCard id="c1" />);
    expect(await screen.findByText('Done')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /open course/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /cancel/i })).toBeNull();
  });

  it('a stopped course with lessons offers to continue writing and says when the spending limit stopped it', async () => {
    const calls = mockFetch({
      'GET /api/study/courses/c1': () => course({ status: 'interrupted', partial: 1, ready_count: 1, error: 'app restarted' }),
      'POST /api/study/courses/c1/resume': () => ({}),
    });
    renderWithClient(<StudyCourseCard id="c1" />);
    fireEvent.click(await screen.findByRole('button', { name: /continue writing/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/resume'))).toBe(true));
    expect(screen.getByText(/spending limit/i)).toBeInTheDocument();
  });

  it('asks the style question as buttons and sends the chosen value', async () => {
    const calls = mockFetch({
      'GET /api/study/courses/c1': () => course({ status: 'waiting', subject: 'Stoicism', title: 'Stoicism', modules: [], ready_count: 0, lesson_count: 0,
        flags: { ask: 'style', questions: [{ id: 'style', prompt: 'How should I teach Stoicism?', options: [{ label: 'Plain-language overview', value: 'general:beginner' }, { label: 'Exam or interview prep', value: 'exam:intermediate' }] }] } }),
      'POST /api/study/courses/c1/answer': () => ({ outcome: 'started' }),
    });
    renderWithClient(<StudyCourseCard id="c1" />);
    expect(await screen.findByText('How should I teach Stoicism?')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Plain-language overview' }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith('/answer'))?.body).toEqual({ text: 'general:beginner' }));
  });

  it('shows the estimate for a costly course and sends yes', async () => {
    const calls = mockFetch({
      'GET /api/study/courses/c1': () => course({ status: 'waiting', modules: [], flags: { ask: 'confirm', estimate: 1.8 } }),
      'POST /api/study/courses/c1/answer': () => ({ outcome: 'started' }),
    });
    renderWithClient(<StudyCourseCard id="c1" />);
    expect(await screen.findByText(/\$1\.80/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /start the course/i }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith('/answer'))?.body).toEqual({ text: 'yes' }));
  });

  it('asks for the subject when none was given', async () => {
    const calls = mockFetch({
      'GET /api/study/courses/c1': () => course({ status: 'waiting', subject: '?', title: '?', modules: [], flags: { ask: 'subject' } }),
      'POST /api/study/courses/c1/answer': () => ({ outcome: 'asking' }),
    });
    renderWithClient(<StudyCourseCard id="c1" />);
    const box = await screen.findByLabelText('What would you like to study?');
    fireEvent.change(box, { target: { value: 'Rust ownership' } });
    fireEvent.click(screen.getByRole('button', { name: 'Go' }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith('/answer'))?.body).toEqual({ text: 'Rust ownership' }));
  });

  it('says so when the course is gone', async () => {
    mockFetch({});
    renderWithClient(<StudyCourseCard id="zzz" />);
    expect(await screen.findByText(/no longer available/i)).toBeInTheDocument();
  });
});
