import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BackupsSettings } from './BackupsSettings';
import { mockFetch, renderWithClient } from '@/test/utils';

afterEach(() => vi.unstubAllGlobals());

const NAME = 'kai-backup-20261130-030000-auto.zip';
const list = (over = {}) => ({
  backups: [{ name: NAME, size_bytes: 2048, created_at: '2026-11-30T03:00:00+00:00', kind: 'auto', encrypted: false }],
  pending_restore: null,
  settings: { enabled: true, hour: 3, keep: 7 },
  encryption: false,
  ...over,
});

describe('BackupsSettings', () => {
  it('lists backups, backs up now and restores only after confirming', async () => {
    const calls = mockFetch({
      'GET /api/backups': () => list(),
      'GET /api/health/security': () => ({ host: '0.0.0.0', loopback: false, token_required: false, level: 'danger', warning: 'Kai listens on 0.0.0.0 without an API token' }),
      'POST /api/backups': () => ({ ...list().backups[0], name: 'kai-backup-20261130-040000-manual.zip', kind: 'manual' }),
      [`POST /api/backups/${NAME}/restore`]: () => ({ staged: true, restart_required: true }),
    });
    renderWithClient(<BackupsSettings />);
    expect(await screen.findByText(NAME)).toBeInTheDocument();
    expect(await screen.findByRole('alert')).toHaveTextContent(/without an API token/);
    expect(screen.getByRole('link', { name: 'Download' })).toHaveAttribute('href', `/api/backups/${NAME}`);
    fireEvent.click(screen.getByRole('button', { name: 'Back up now' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url === '/api/backups')).toBe(true));

    fireEvent.click(screen.getByRole('button', { name: `Restore ${NAME}` }));
    expect(calls.some((c) => c.url.endsWith('/restore'))).toBe(false);
    fireEvent.click(await screen.findByRole('button', { name: 'Restore on restart' }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith('/restore'))?.body).toMatchObject({ confirm: true }));
  });

  it('refuses an hour outside 0-23', async () => {
    mockFetch({ 'GET /api/backups': () => list(), 'GET /api/health/security': () => ({ level: 'ok', warning: null }) });
    renderWithClient(<BackupsSettings />);
    fireEvent.change(await screen.findByLabelText(/hour of the day/i), { target: { value: '30' } });
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  });
});
