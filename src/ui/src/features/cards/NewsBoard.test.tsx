import { vi } from 'vitest';
vi.mock('@tanstack/react-router', async (orig) => ({ ...(await orig<Record<string, unknown>>()), useNavigate: () => () => undefined }));
import { describe, expect, it } from 'vitest';
import { groupTiles, summaryOf, tileOf, toPages } from './NewsBoard';
import type { Card } from '@/api/schema';

const c = (id: number, kind: string, category: string): Card =>
  ({ id, kind, category, title: `t${id}`, body: '', sources: [], tier: '', tokens: 0, starred: 0, read: 0, dismissed: 0, day: 'd', created_at: 'x' }) as Card;

describe('NewsBoard grouping', () => {
  it('folds politics and business into one India tile, AI digest and papers into AI', () => {
    expect(tileOf(c(1, 'news', 'politics'))).toBe('india');
    expect(tileOf(c(2, 'news', 'business'))).toBe('india');
    expect(tileOf(c(3, 'ai', 'paper'))).toBe('ai');
    expect(tileOf(c(4, 'ai', 'lab'))).toBe('lab');
    expect(tileOf(c(5, 'greeting', 'greeting'))).toBe('greeting');
    expect(tileOf(c(6, 'idea', 'cognitive'))).toBe('idea');
    expect(tileOf(c(7, 'info', 'routine'))).toBe('foryou');
  });

  it('orders tiles Good news, India, Tech, AI, AI labs and puts Top 3 first in For you', () => {
    const g = groupTiles([c(1, 'info', 'routine'), c(2, 'ai', 'lab'), c(3, 'news', 'tech'), c(4, 'news', 'goodnews'), c(5, 'info', 'top3'), c(6, 'news', 'politics')]);
    expect(g.tiles.map((t) => t.key)).toEqual(['goodnews', 'india', 'tech', 'lab', 'foryou']);
    expect(g.tiles.at(-1)!.cards[0]!.category).toBe('top3');
  });
});

describe('NewsBoard pages', () => {
  const src = (n: number) => ({ n, title: `S${n}`, url: `https://s${n}.example`, source: 'X', summary: `sum ${n}`, image: '' });

  it('opens a digest into one page per story and skips links that already have their own card', () => {
    const digest = { ...c(1, 'ai', 'digest'), sources: [src(1), src(2), src(3)] } as Card;
    const lab = { ...c(2, 'ai', 'lab'), sources: [src(2)] } as Card;
    const pages = toPages([digest], new Set(['https://s2.example']));
    expect(pages.map((p) => p.story?.title)).toEqual(['S1', 'S3']);
    expect(toPages([lab], new Set()).length).toBe(1);
    expect(toPages([c(3, 'info', 'tech')], new Set())[0]!.story).toBeUndefined();
  });

  it('turns a card body into a plain summary without the source link line or [n] marks', () => {
    expect(summaryOf('A **new** model helps devs [1].\n\n[Google DeepMind](https://deepmind.google/x)')).toBe('A new model helps devs.');
  });
});

describe('Explorer ideas (PO-63/64)', () => {
  it('lands in the Ideas tile and offers more like this / not for me / save as goal, each sent as feedback or a goal', async () => {
    const { screen } = await import('@testing-library/react');
    const userEvent = (await import('@testing-library/user-event')).default;
    const { mockFetch, renderWithClient } = await import('@/test/utils');
    const { NewsBoard } = await import('./NewsBoard');
    const calls = mockFetch({
      'GET /api/feedback': () => ({}),
      'POST /api/feedback': () => ({ id: 1, signal: 'up' }),
      'POST /api/goals': () => ({ id: 3, title: 'Run a browser agent' }),
    });
    const idea = {
      ...c(9, 'idea', 'Open source'),
      title: 'Run a browser agent',
      body: "**What's new:** a 400-line agent is trending [1]\n\n**First step (30 min):** clone it",
      sources: [{ title: 'agentkit/browser-use-lite', url: 'https://github.com/agentkit/browser-use-lite' }],
    } as Card;
    expect(tileOf(idea)).toBe('idea');
    renderWithClient(<NewsBoard cards={[idea]} empty="none" />);
    await userEvent.click(await screen.findByRole('button', { name: /More like this/ }));
    await userEvent.click(screen.getByRole('button', { name: /Not for me/ }));
    await userEvent.type(screen.getByLabelText('Why not for you'), 'no agents');
    await userEvent.click(screen.getByRole('button', { name: 'Send' }));
    await userEvent.click(screen.getByRole('button', { name: /Save as goal/ }));
    const posts = calls.filter((x) => x.method === 'POST').map((x) => [x.url, x.body]);
    expect(posts.some(([u, b]) => String(u).includes('/api/feedback') && JSON.stringify(b).includes('"signal":"up"'))).toBe(true);
    expect(posts.some(([u, b]) => String(u).includes('/api/feedback') && JSON.stringify(b).includes('no agents'))).toBe(true);
    expect(posts.some(([u]) => String(u).includes('/api/goals'))).toBe(true);
  });
});
