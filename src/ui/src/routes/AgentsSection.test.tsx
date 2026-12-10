import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { mockFetch, renderWithClient } from '@/test/utils';
import { AgentsSection } from './AgentsSection';

afterEach(() => vi.unstubAllGlobals());

test('lists agents, creates a draft, and approving is a click', async () => {
  let agents = [{ name: 'critic', status: 'active', description: 'checks claims', uses: 3 }];
  const calls = mockFetch({
    'GET /api/agents': () => ({ agents }),
    'GET /api/agent-trash': () => ({ trash: [{ name: 'old-one' }] }),
    'POST /api/agents/author': () => {
      agents = [...agents, { name: 'sceptic', status: 'draft', description: 'doubts', uses: 0 }];
      return { kind: 'drafted', name: 'sceptic', passed: true, text: 'Draft ready' };
    },
    'POST /api/agents/sceptic/approve': () => ({ message: 'live' }),
    'POST /api/agents/old-one/restore': () => ({ message: 'back' }),
  });
  renderWithClient(<AgentsSection />);
  expect(await screen.findByText('critic')).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText('What should the agent do?'), 'a sceptical reviewer');
  await userEvent.click(screen.getByRole('button', { name: /Create agent with Claude/ }));
  expect(await screen.findByText('sceptic')).toBeInTheDocument();
  await userEvent.click(await screen.findByRole('button', { name: 'Approve' }));
  await userEvent.click(screen.getByRole('button', { name: 'Restore' }));
  await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/api/agents/sceptic/approve'))).toBe(true));
  expect(calls.some((c) => c.url.endsWith('/api/agents/old-one/restore'))).toBe(true);
  expect(calls.find((c) => c.url.endsWith('/api/agents/author'))?.body).toEqual({ request: 'a sceptical reviewer' });
});
