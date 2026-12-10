import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Quiz } from './Quiz';
import { Cards } from './Cards';
import { course } from './fixtures';
import { mockFetch, renderWithClient } from '@/test/utils';

afterEach(() => vi.unstubAllGlobals());

const questions = [
  { id: 'q1', lesson: 'l1', module: 'm1', question: 'Which driver is the default?', options: ['bridge', 'overlay', 'none'] },
  { id: 'q2', lesson: 'l2', module: 'm1', question: 'Which flag publishes a port?', options: ['-p', '-v', '-e'] },
];

describe('Quiz', () => {
  it('asks one question at a time, scores them together, explains each answer and points wrong ones back to the lesson', async () => {
    const calls = mockFetch({
      'GET /api/study/courses/c1/quiz': () => ({ questions }),
      'POST /api/study/courses/c1/quiz/submit': () => ({ score: 0.5, correct: 1, total: 2, results: [
        { id: 'q1', lesson: 'l1', correct: true, answer: 0, why: 'Bridge is the default.' },
        { id: 'q2', lesson: 'l2', correct: false, answer: 0, why: 'The -p flag maps a port.' },
      ] }),
    });
    const open = vi.fn();
    renderWithClient(<Quiz course={course()} onOpenLesson={open} />);
    expect(await screen.findByText('Which driver is the default?')).toBeInTheDocument();
    expect(screen.getByText(/question 1 of 2/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /next/i })).toBeDisabled();
    fireEvent.click(screen.getByRole('radio', { name: 'bridge' }));
    fireEvent.click(screen.getByRole('button', { name: /next/i }));
    expect(await screen.findByText('Which flag publishes a port?')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('radio', { name: '-v' }));
    fireEvent.click(screen.getByRole('button', { name: /see my score/i }));
    expect(await screen.findByText('1 / 2')).toBeInTheDocument();
    expect(calls.find((c) => c.url.endsWith('/quiz/submit'))?.body).toEqual({ answers: { q1: 0, q2: 1 } });
    expect(screen.getByText('The -p flag maps a port.')).toBeInTheDocument();
    expect(screen.getByLabelText('correct')).toBeInTheDocument();
    expect(screen.getByLabelText('wrong')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /re-read: bridge networks/i }));
    expect(open).toHaveBeenCalledWith('l2');
    fireEvent.click(screen.getByRole('button', { name: /try again/i }));
    expect(await screen.findByText(/question 1 of 2/i)).toBeInTheDocument();
  });

  it('a lesson quiz asks only for that lesson, and says what to do when there are no questions', async () => {
    const calls = mockFetch({ 'GET /api/study/courses/c1/quiz': () => ({ questions: [] }) });
    renderWithClient(<Quiz course={course()} lesson="l1" onOpenLesson={() => undefined} />);
    expect(await screen.findByText('No quiz questions yet.')).toBeInTheDocument();
    expect(screen.getByText(/quiz me on this lesson/i)).toBeInTheDocument();
    expect(calls[0]?.url).toContain('lesson=l1');
  });
});

describe('Cards', () => {
  const card = (over = {}) => ({ id: 'k1', course: 'c1', lesson: 'l1', front: 'Default network driver?', back: 'bridge', ease: 2.5, interval_days: 0, due: '2026-10-09T00:00:00+00:00', reps: 0, lapses: 0, ...over });

  it('shows the question, flips to the answer, and grading moves on to the next card', async () => {
    const calls = mockFetch({
      'GET /api/study/courses/c1/cards': () => ({ cards: [card(), card({ id: 'k2', front: 'Publish flag?', back: '-p' })] }),
      'POST /api/study/cards/k1/grade': () => card({ reps: 1 }),
    });
    renderWithClient(<Cards courseId="c1" />);
    expect(await screen.findByText('Default network driver?')).toBeInTheDocument();
    expect(screen.getByText(/2 cards left/i)).toBeInTheDocument();
    expect(screen.queryByRole('group', { name: /how did it go/i })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /show the answer/i }));
    expect(screen.getByText('bridge')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^good/i }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith('/k1/grade'))?.body).toEqual({ grade: 'good' }));
    expect(await screen.findByText('Publish flag?')).toBeInTheDocument();
  });

  it('keys work: Space flips and a number grades', async () => {
    const calls = mockFetch({ 'GET /api/study/courses/c1/cards': () => ({ cards: [card()] }), 'POST /api/study/cards/k1/grade': () => card() });
    renderWithClient(<Cards courseId="c1" />);
    await screen.findByText('Default network driver?');
    fireEvent.keyDown(window, { key: ' ' });
    expect(screen.getByText('bridge')).toBeInTheDocument();
    fireEvent.keyDown(window, { key: '1' });
    await waitFor(() => expect(calls.find((c) => c.url.endsWith('/grade'))?.body).toEqual({ grade: 'again' }));
    expect(await screen.findByText(/all done/i)).toBeInTheDocument();
  });

  it('nothing due offers to practise all cards', async () => {
    const calls = mockFetch({ 'GET /api/study/courses/c1/cards': (url) => ({ cards: url.includes('due=true') ? [] : [card()] }) });
    renderWithClient(<Cards courseId="c1" />);
    expect(await screen.findByText('Nothing is due right now.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /practise all cards/i }));
    expect(await screen.findByText('Default network driver?')).toBeInTheDocument();
    expect(calls.some((c) => c.url.includes('due=false'))).toBe(true);
  });
});
