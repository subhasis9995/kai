import { screen } from '@testing-library/react';
import type { AnchorHTMLAttributes, ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StudyWidget } from './StudyWidget';
import { course } from '@/features/study/fixtures';
import { mockFetch, renderWithClient } from '@/test/utils';

vi.mock('@tanstack/react-router', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  Link: ({ to, children, params: _p, ...props }: { to: string; children: ReactNode; params?: unknown } & AnchorHTMLAttributes<HTMLAnchorElement>) => <a href={to} {...props}>{children}</a>,
}));
afterEach(() => vi.unstubAllGlobals());

describe('StudyWidget', () => {
  it('shows the latest course, how far you are and the flashcards due', async () => {
    mockFetch({ 'GET /api/study/courses': () => ({ courses: [course({ done_count: 1 })] }), 'GET /api/study/cards/due': () => ({ count: 2, cards: [{ id: 'k', course: 'c1' }] }) });
    renderWithClient(<StudyWidget />);
    expect(await screen.findByText(/continue: docker networking from scratch/i)).toBeInTheDocument();
    expect(screen.getByText('1/3')).toBeInTheDocument();
    expect(screen.getByText('2 flashcards due')).toBeInTheDocument();
  });

  it('shows nothing when there is no course to continue', async () => {
    mockFetch({ 'GET /api/study/courses': () => ({ courses: [] }), 'GET /api/study/cards/due': () => ({ count: 0, cards: [] }) });
    const { container } = renderWithClient(<StudyWidget />);
    await new Promise((r) => setTimeout(r, 50));
    expect(container).toBeEmptyDOMElement();
  });
});
