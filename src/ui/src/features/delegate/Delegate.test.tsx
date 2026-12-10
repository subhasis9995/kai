import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DelegateJobCard } from './DelegateJobCard';
import { DelegateSettings } from './DelegateSettings';
import { DelegateSuggestion } from './DelegateSuggestion';
import { mockFetch, renderWithClient } from '@/test/utils';

afterEach(() => vi.unstubAllGlobals());

const job = (over: Record<string, unknown> = {}) => ({
  id: 'j1', status: 'running', mode: 'plan', prompt: 'audit the repo', cwd: '/p', cost_usd: 0.0123, tokens: 10,
  transcript: 'reading files', result: null, error: null, created_at: '2026-10-06T10:00:00+00:00', started_at: '2026-10-06T10:00:01+00:00', finished_at: null, ...over,
});

describe('DelegateJobCard', () => {
  it('shows status, cost and live output, and cancels a running job', async () => {
    const calls = mockFetch({
      'GET /api/delegate/jobs/j1': () => job(),
      'POST /api/delegate/jobs/j1/cancel': () => job({ status: 'cancelled' }),
    });
    renderWithClient(<DelegateJobCard jobId="j1" />);
    expect(await screen.findByText('running')).toBeInTheDocument();
    expect(screen.getByText(/\$0\.0123/)).toBeInTheDocument();
    expect(screen.getByText(/reading files/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /cancel/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/cancel'))).toBe(true));
  });

  it('hides Cancel and shows the result once the job is finished', async () => {
    mockFetch({ 'GET /api/delegate/jobs/j1': () => job({ status: 'done', result: 'all clear', finished_at: '2026-10-06T10:01:00+00:00' }) });
    renderWithClient(<DelegateJobCard jobId="j1" />);
    expect(await screen.findByText('done')).toBeInTheDocument();
    expect(screen.getByText('all clear')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /cancel/i })).toBeNull();
  });
});

describe('DelegateSettings', () => {
  const base = { roots: ['/p'], default_mode: 'plan', budget_usd: 1, max_budget_usd: 5, monthly_usd: 0, max_concurrent: 2, available: true };

  it('shows a degraded-capability notice when the Claude CLI is missing', async () => {
    mockFetch({ 'GET /api/delegate/settings': () => ({ ...base, available: false }) });
    renderWithClient(<DelegateSettings />);
    expect(await screen.findByText(/claude code cli not found/i)).toBeInTheDocument();
  });

  it('saves edited settings', async () => {
    const calls = mockFetch({ 'GET /api/delegate/settings': () => base, 'PUT /api/delegate/settings': (_u, init) => JSON.parse(String(init?.body)) });
    renderWithClient(<DelegateSettings />);
    expect(screen.queryByText(/claude code cli not found/i)).toBeNull();
    fireEvent.change(await screen.findByLabelText(/allowed folders/i), { target: { value: '/p\n/q' } });
    fireEvent.change(screen.getByLabelText(/default mode/i), { target: { value: 'edit' } });
    fireEvent.change(screen.getByLabelText(/max concurrent/i), { target: { value: '3' } });
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true));
    const put = calls.find((c) => c.method === 'PUT')!.body as Record<string, unknown>;
    expect(put).toMatchObject({ roots: ['/p', '/q'], default_mode: 'edit', max_concurrent: 3 });
  });
});

describe('DelegateSuggestion', () => {
  const base = { roots: ['/p', '/q'], default_mode: 'plan', budget_usd: 1, max_budget_usd: 5, monthly_usd: 0, max_concurrent: 2, available: true, router: true, auto_code: false, auto_analysis: false, auto_research: false };
  const sug = { prompt: 'refactor everything', category: 'code', est_usd: 1 };

  it('starts a job in the chosen folder and reports it', async () => {
    const calls = mockFetch({ 'GET /api/delegate/settings': () => base, 'POST /api/delegate/jobs': () => job({ status: 'queued' }) });
    renderWithClient(<DelegateSuggestion sessionId="c1" suggestion={sug} />);
    await screen.findByRole('option', { name: '/q' });
    fireEvent.change(screen.getByLabelText(/folder/i), { target: { value: '/q' } });
    fireEvent.click(screen.getByRole('button', { name: /run in claude code/i }));
    await waitFor(() => expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ prompt: 'refactor everything', cwd: '/q', session: 'c1' }));
    expect(await screen.findByText(/started/i)).toBeInTheDocument();
  });

  it('explains what to do when no folder is allowed or the CLI is missing', async () => {
    mockFetch({ 'GET /api/delegate/settings': () => ({ ...base, roots: [] }) });
    renderWithClient(<DelegateSuggestion sessionId="c1" suggestion={sug} />);
    expect(await screen.findByText(/allow a folder/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /run in claude code/i })).toBeDisabled();
  });
});

describe('DelegateSettings router options', () => {
  it('saves the router switch and per-category auto-delegate', async () => {
    const base = { roots: ['/p'], default_mode: 'plan', budget_usd: 1, max_budget_usd: 5, monthly_usd: 0, max_concurrent: 2, available: true, router: true, auto_code: false, auto_analysis: false, auto_research: false };
    const calls = mockFetch({ 'GET /api/delegate/settings': () => base, 'PUT /api/delegate/settings': (_u, init) => JSON.parse(String(init?.body)) });
    renderWithClient(<DelegateSettings />);
    fireEvent.click(await screen.findByLabelText(/auto-start code jobs/i));
    fireEvent.click(screen.getByLabelText(/suggest claude code/i));
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true));
    expect(calls.find((c) => c.method === 'PUT')?.body).toMatchObject({ auto_code: true, router: false });
  });
});
