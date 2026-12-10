import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Welcome } from './Welcome';
import { GeneralSettings } from './settings/GeneralSettings';
import { mockFetch, renderWithClient } from '@/test/utils';

import type { AnchorHTMLAttributes, ReactNode } from 'react';

vi.mock('@tanstack/react-router', async (orig) => {
  const actual = await orig<Record<string, unknown>>();
  return {
    ...actual,
    useNavigate: () => vi.fn(),
    Link: ({ to, children, ...props }: { to: string; children: ReactNode } & AnchorHTMLAttributes<HTMLAnchorElement>) => (
      <a href={to} {...props}>
        {children}
      </a>
    ),
  };
});

const googleStatus = () => ({ client_configured: false, connected: false, email: null, status: 'none', scopes: [], redirect_uri: '', available_scopes: [] });
const permissions = () => ({ grants: [], autonomy: 'ask_external', levels: ['ask_always', 'ask_external', 'trusted_routines'], paused: false, vault: [], desktop_apps: [] });
const rolesResp = () => ({ providers: ['ollama'], roles: [{ role: 'chat_step', description: 'chat', provider: 'ollama', model: 'qwen3:4b', recommended: null }] });

function routes(over: Record<string, () => unknown> = {}) {
  return {
    'GET /api/google/status': googleStatus,
    'GET /api/models/roles': rolesResp,
    'GET /api/models/installed': () => ({ provider: 'ollama', health: { ok: true, detail: '' }, models: [] }),
    'GET /api/models/local/models': () => ({ models: [], ollama: [] }),
    'GET /api/permissions': permissions,
    'POST /api/onboarding/complete': () => ({ onboarded: true }),
    ...over,
  };
}

afterEach(() => vi.unstubAllGlobals());

describe('Welcome onboarding wizard (PC-38)', () => {
  it('starts on the Connect Google step and lists every step in order', async () => {
    mockFetch(routes());
    renderWithClient(<Welcome />);
    expect(await screen.findByRole('heading', { name: 'Connect Google' })).toBeInTheDocument();
    const list = screen.getByRole('list', { name: 'Onboarding steps' });
    expect(list.textContent).toBe('1. Connect Google2. Pick your models3. Choose autonomy4. Grant desktop apps5. Starter routines6. Done');
  });

  it('Skip advances to the next step without requiring the step action (Google connect)', async () => {
    mockFetch(routes());
    renderWithClient(<Welcome />);
    await screen.findByRole('heading', { name: 'Connect Google' });
    await userEvent.click(screen.getByRole('button', { name: 'Skip' }));
    expect(await screen.findByRole('heading', { name: 'Pick your models' })).toBeInTheDocument();
  });

  it('Continue also advances (models -> autonomy -> desktop -> routines)', async () => {
    mockFetch(routes());
    renderWithClient(<Welcome />);
    await screen.findByRole('heading', { name: 'Connect Google' });
    for (const nextTitle of ['Pick your models', 'Choose autonomy', 'Grant desktop apps', 'Starter routines']) {
      await userEvent.click(screen.getByRole('button', { name: 'Continue' }));
      expect(await screen.findByRole('heading', { name: nextTitle })).toBeInTheDocument();
    }
  });

  it('skipping through every step reaches Done and Finish calls the onboarding-complete endpoint', async () => {
    const calls = mockFetch(routes());
    renderWithClient(<Welcome />);
    await screen.findByRole('heading', { name: 'Connect Google' });
    for (let i = 0; i < 5; i++) {
      await userEvent.click(screen.getByRole('button', { name: 'Skip' }));
    }
    expect(await screen.findByRole('heading', { name: 'All set' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Finish' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.includes('/api/onboarding/complete'))).toBe(true));
  });

  it('adding a starter routine posts the spec and marks it added', async () => {
    const calls = mockFetch(
      routes({
        'POST /api/routines': () => ({ id: 7, name: 'Joke at 08:00', status: 'draft' }),
        'PUT /api/routines/7/status': () => ({ id: 7, status: 'active' }),
      }),
    );
    renderWithClient(<Welcome />);
    await screen.findByRole('heading', { name: 'Connect Google' });
    await userEvent.click(screen.getByRole('button', { name: 'Skip' })); // -> models
    await userEvent.click(screen.getByRole('button', { name: 'Skip' })); // -> autonomy
    await userEvent.click(screen.getByRole('button', { name: 'Skip' })); // -> desktop
    await userEvent.click(screen.getByRole('button', { name: 'Skip' })); // -> routines
    await screen.findByRole('heading', { name: 'Starter routines' });
    const row = screen.getByText('Joke at 08:00').closest('li');
    if (!row) throw new Error('expected an ancestor li');
    await userEvent.click(within(row).getByRole('button', { name: 'Add' }));
    await waitFor(() => expect(screen.getAllByText('added').length).toBeGreaterThan(0));
    const create = calls.find((c) => c.method === 'POST' && c.url.includes('/api/routines') && !c.url.includes('status'));
    expect((create?.body as { spec: { name: string } }).spec.name).toBe('Joke at 08:00');
  });
});

describe('Welcome is re-entrant from Settings > General (PC-38)', () => {
  it('General settings links back to /welcome so the wizard can be run again', async () => {
    mockFetch({
      'GET /api/autostart': () => ({ enabled: false, current: true }),
      'GET /api/notify/mute': () => ({ muted: false }),
      'GET /api/settings/output': () => ({ path: '/home/tasks', custom: false }),
    });
    renderWithClient(<GeneralSettings />);
    const link = await screen.findByRole('link', { name: 'Run onboarding again' });
    expect(link).toHaveAttribute('href', '/welcome');
  });
});
