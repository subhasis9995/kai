import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { EntitiesPanel, FeedbackPanel, HealthPanel, LessonsPanel, PreferencesPanel, RankPanel } from './BrainSettings';
import { mockFetch, renderWithClient } from '@/test/utils';

afterEach(() => vi.unstubAllGlobals());

describe('Brain dashboard panels', () => {
  it('health shows counts and the offline-embedding warning', async () => {
    mockFetch({ 'GET /api/brain/health': () => ({ memories: 12, pinned: 2, stale: 3, cortex_active: 7, superseded: 1, token_estimate: 340, degraded: true }) });
    renderWithClient(<HealthPanel />);
    expect(await screen.findByText('12')).toBeInTheDocument();
    expect(screen.getByText('Not used in 6 months')).toBeInTheDocument();
    expect(screen.getByText(/embedding model offline/i)).toBeInTheDocument();
  });

  it('ranking lists items with their reasons', async () => {
    mockFetch({ 'GET /api/brain/rank': () => ({ items: [{ kind: 'task', ref: '1', title: 'Pay rent', score: 1.2, reason: 'due in 20 h · importance 0.7 · effort 0.5 h' }] }) });
    renderWithClient(<RankPanel />);
    expect(await screen.findByText('Pay rent')).toBeInTheDocument();
    expect(screen.getByText(/due in 20 h/)).toBeInTheDocument();
  });

  it('lessons can be rejected', async () => {
    const calls = mockFetch({
      'GET /api/brain/lessons': () => ({ lessons: [{ id: 5, subject: 'browser_goto', predicate: 'login pages', object: 'avoid retrying without the captcha', confidence: 0.7 }] }),
      'DELETE /api/brain/lessons/5': () => ({ ok: true }),
    });
    renderWithClient(<LessonsPanel />);
    expect(await screen.findByText(/avoid retrying/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /reject/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.url === '/api/brain/lessons/5')).toBe(true));
  });

  it('feedback shows the split, or an empty state', async () => {
    mockFetch({ 'GET /api/feedback/stats': () => ({ up: 3, down: 1, edit: 0, wrong: 0, total: 4 }) });
    renderWithClient(<FeedbackPanel />);
    expect(await screen.findByText(/75% positive of 4/)).toBeInTheDocument();
    vi.unstubAllGlobals();
    mockFetch({ 'GET /api/feedback/stats': () => ({ up: 0, down: 0, edit: 0, wrong: 0, total: 0 }) });
    renderWithClient(<FeedbackPanel />);
    expect(await screen.findByText('No feedback yet')).toBeInTheDocument();
  });

  it('entities show names and the relations between things', async () => {
    mockFetch({ 'GET /api/brain/entities': () => ({ entities: [{ id: 1, name: 'Meesho', type: 'org', aliases: 2, episodes: 3 }], edges: [{ subject: 'Anita', predicate: 'works_at', object: 'Meesho' }] }) });
    renderWithClient(<EntitiesPanel />);
    expect(await screen.findByText('Meesho · org')).toBeInTheDocument();
    expect(screen.getByText('Anita → works at → Meesho')).toBeInTheDocument();
  });

  it('preference suggestions are accepted only on click', async () => {
    const calls = mockFetch({
      'GET /api/brain/preferences': () => ({ suggestions: [{ id: 3, field: 'topics', change: { add: 'tech' }, reason: 'You liked 3 stories.' }] }),
      'POST /api/brain/preferences/3/accept': () => ({ id: 3 }),
    });
    renderWithClient(<PreferencesPanel />);
    expect(await screen.findByText('Add "tech" to your news topics')).toBeInTheDocument();
    expect(calls.some((c) => c.method === 'POST')).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: /accept/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/3/accept'))).toBe(true));
  });
});
