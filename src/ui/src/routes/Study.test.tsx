import { fireEvent, screen, waitFor } from '@testing-library/react';
import type { AnchorHTMLAttributes, ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StudyPage } from './Study';
import { course } from '@/features/study/fixtures';
import { mockFetch, renderWithClient } from '@/test/utils';

/** Course tiles keep rename/level/archive/delete in a "…" menu (PRF-14); Radix opens it from the keyboard in jsdom. */
const openMenu = async (title: RegExp) => fireEvent.keyDown(await screen.findByRole('button', { name: title }), { key: 'Enter' });

const navigate = vi.fn();
vi.mock('@tanstack/react-router', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  useNavigate: () => navigate,
  Link: ({ to, children, params: _p, ...props }: { to: string; children: ReactNode; params?: unknown } & AnchorHTMLAttributes<HTMLAnchorElement>) => <a href={to} {...props}>{children}</a>,
}));
afterEach(() => { vi.unstubAllGlobals(); navigate.mockReset(); });

const base = { 'GET /api/study/cards/due': () => ({ count: 0, cards: [] }) };

describe('Study library', () => {
  it('lists courses with status, progress and a Continue button, and offers a new-course form', async () => {
    mockFetch({ ...base, 'GET /api/study/courses': () => ({ courses: [course({ done_count: 1 }), course({ id: 'c2', title: 'Rust ownership', subject: 'Rust ownership', status: 'writing', step: 'Writing lesson 2 of 9', ready_count: 1, lesson_count: 9, progress: 0.3 })] }) });
    renderWithClient(<StudyPage />);
    expect(await screen.findByText('Docker Networking from Scratch')).toBeInTheDocument();
    expect(screen.getByText('Ready')).toBeInTheDocument();
    expect(screen.getByText('Writing')).toBeInTheDocument();
    expect(screen.getByText('Writing lesson 2 of 9')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /continue/i })).toBeInTheDocument();
    expect(screen.getByLabelText('What do you want to study?', { selector: 'input' })).toBeInTheDocument();
    await openMenu(/course actions for rust ownership/i);
    expect(await screen.findByRole('menuitem', { name: /delete/i })).toHaveAttribute('aria-disabled', 'true');       // cancel it before deleting
  });

  it('an empty library explains how to start', async () => {
    mockFetch({ ...base, 'GET /api/study/courses': () => ({ courses: [] }) });
    renderWithClient(<StudyPage />);
    expect(await screen.findByText('No courses yet.')).toBeInTheDocument();
  });

  it('starting a course sends the topic with the chosen style and level and opens it', async () => {
    const calls = mockFetch({ ...base, 'GET /api/study/courses': () => ({ courses: [] }), 'POST /api/study/courses': () => ({ outcome: 'started', id: 'c9' }) });
    renderWithClient(<StudyPage />);
    fireEvent.change(await screen.findByLabelText('What do you want to study?', { selector: 'input' }), { target: { value: 'Linear algebra' } });
    fireEvent.click(screen.getByText('Style and level (optional)'));
    fireEvent.click(screen.getByRole('radio', { name: 'Plain-language' }));
    fireEvent.click(screen.getByRole('radio', { name: 'Beginner' }));
    fireEvent.click(screen.getByRole('button', { name: /create course/i }));
    await waitFor(() => expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ text: 'Linear algebra', mode: 'general', level: 'beginner' }));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/study/$courseId', params: { courseId: 'c9' } }));
  });

  it('a quick question is declined with a plain message and nothing is opened', async () => {
    mockFetch({ ...base, 'GET /api/study/courses': () => ({ courses: [] }), 'POST /api/study/courses': () => ({ outcome: 'declined', message: 'This looks like a quick question.' }) });
    renderWithClient(<StudyPage />);
    fireEvent.change(await screen.findByLabelText('What do you want to study?', { selector: 'input' }), { target: { value: 'capital of France' } });
    fireEvent.click(screen.getByRole('button', { name: /create course/i }));
    expect(await screen.findByRole('status')).toHaveTextContent('quick question');
    expect(navigate).not.toHaveBeenCalled();
  });

  it('shows a banner when flashcards are due', async () => {
    mockFetch({ 'GET /api/study/cards/due': () => ({ count: 3, cards: [{ id: 'k1', course: 'c1', front: 'f', back: 'b' }] }), 'GET /api/study/courses': () => ({ courses: [course()] }) });
    renderWithClient(<StudyPage />);
    expect(await screen.findByTestId('due-banner')).toHaveTextContent('3 flashcards due');
  });

  it('archiving hides a course until "show archived" is ticked, and restoring brings it back', async () => {
    const calls = mockFetch({ ...base, 'GET /api/study/courses': () => ({ courses: [course({ id: 'c1', flags: { archived: true } }), course({ id: 'c2', title: 'Rust ownership', subject: 'Rust ownership' })] }),
      'POST /api/study/courses/c2/archive': () => ({}), 'POST /api/study/courses/c1/archive': () => ({}) });
    renderWithClient(<StudyPage />);
    expect(await screen.findByText('Rust ownership')).toBeInTheDocument();
    expect(screen.queryByText('Docker Networking from Scratch')).toBeNull();
    await openMenu(/course actions for rust ownership/i);
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Archive' }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith('/c2/archive'))?.body).toEqual({ archived: true }));
    fireEvent.click(screen.getByRole('radio', { name: /archived \(1\)/i }));
    expect(await screen.findByText('Docker Networking from Scratch')).toBeInTheDocument();
    await openMenu(/course actions for docker networking from scratch/i);
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Restore' }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith('/c1/archive'))?.body).toEqual({ archived: false }));
  });

  it('another version of a course starts a new one at the chosen level and opens it', async () => {
    const calls = mockFetch({ ...base, 'GET /api/study/courses': () => ({ courses: [course()] }), 'POST /api/study/courses': () => ({ outcome: 'started', id: 'c7' }) });
    renderWithClient(<StudyPage />);
    await openMenu(/course actions for docker networking from scratch/i);
    fireEvent.click(await screen.findByRole('menuitem', { name: /another version/i }));
    fireEvent.click(await screen.findByRole('radio', { name: 'advanced' }));
    fireEvent.click(screen.getByRole('button', { name: /start the new course/i }));
    await waitFor(() => expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ text: 'Docker networking', mode: 'technical', level: 'advanced' }));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/study/$courseId', params: { courseId: 'c7' } }));
  });
});
