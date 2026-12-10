import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { TaskCard } from './TaskCard';
import { mockFetch, renderWithClient } from '@/test/utils';
import { useUi } from '@/store/ui';

const snap = { id: 7, status: 'Running', message: 'write hello.py', cloud_tokens: 1234, done_steps: 2, total_steps: 4, result: null, approval: null };

beforeEach(() => {
  mockFetch({ 'GET /api/approvals': () => ({ approvals: [] }) });
  useUi.setState({ taskPanel: null });
});
afterEach(() => vi.unstubAllGlobals());

describe('TaskCard', () => {
  it('shows live status/progress and opens the right-hand panel instead of navigating', async () => {
    renderWithClient(<TaskCard taskId={7} snap={snap as never} />);
    expect(screen.getByText('Running')).toBeInTheDocument();
    expect(screen.getByText(/step 2\/4/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Task #7' }));
    expect(useUi.getState().taskPanel).toBe(7);
    useUi.setState({ taskPanel: null });
    await userEvent.click(screen.getByRole('button', { name: /Open log/ }));
    expect(useUi.getState().taskPanel).toBe(7);
  });

  it('shows the result when finished and approval buttons when approval is pending', async () => {
    const calls = mockFetch({ 'GET /api/approvals': () => ({ approvals: [] }), 'POST /api/approvals/5': () => ({ ok: true }) });
    renderWithClient(<TaskCard taskId={7} snap={{ ...snap, status: 'AwaitingApproval', approval: { id: 5, kind: 'action' } } as never} />);
    await userEvent.click(screen.getByRole('button', { name: /Approve/ }));
    expect(calls.some((c) => c.url === '/api/approvals/5' && (c.body as { approve: boolean }).approve === true)).toBe(true);
    renderWithClient(<TaskCard taskId={8} snap={{ ...snap, id: 8, status: 'Done', result: 'All good', approval: null } as never} />);
    expect(screen.getByText('All good')).toBeInTheDocument();
  });
});
