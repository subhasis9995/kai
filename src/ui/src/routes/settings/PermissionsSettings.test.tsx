import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PermissionsSettings } from './PermissionsSettings';
import { mockFetch, renderWithClient } from '@/test/utils';

const basePermissions = () => ({
  grants: [],
  autonomy: 'ask_external',
  levels: ['ask_always', 'ask_external', 'trusted_routines'],
  paused: false,
  vault: [],
  desktop_apps: [{ app: 'notepad', ts: 't', source: 'user' }],
});

afterEach(() => vi.unstubAllGlobals());

describe('PermissionsSettings desktop app permissions (PC-34)', () => {
  it('lists granted desktop apps with a Revoke control', async () => {
    mockFetch({ 'GET /api/permissions': () => basePermissions() });
    renderWithClient(<PermissionsSettings />);
    expect(await screen.findByText('Desktop app permissions')).toBeInTheDocument();
    expect(screen.getByText('notepad')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Revoke' })).toBeInTheDocument();
  });

  it('shows an empty-state message when no desktop apps are granted', async () => {
    mockFetch({ 'GET /api/permissions': () => ({ ...basePermissions(), desktop_apps: [] }) });
    renderWithClient(<PermissionsSettings />);
    expect(await screen.findByText('No apps allowed yet.')).toBeInTheDocument();
  });

  it('submitting the app form calls the add-desktop-app endpoint and clears the field', async () => {
    const calls = mockFetch({
      'GET /api/permissions': () => basePermissions(),
      'POST /api/permissions/desktop-apps': () => ({ desktop_apps: [{ app: 'calc', ts: 't', source: 'user' }] }),
    });
    renderWithClient(<PermissionsSettings />);
    await screen.findByText('Desktop app permissions');
    const input = screen.getByLabelText('Application');
    await userEvent.type(input, 'calc.exe');
    const form = input.closest('form');
    if (!form) throw new Error('expected an ancestor form');
    await userEvent.click(within(form).getByRole('button', { name: 'Allow' }));
    const call = calls.find((c) => c.url.includes('/api/permissions/desktop-apps') && c.method === 'POST');
    expect(call?.body).toEqual({ app: 'calc.exe' });
    expect((input as HTMLInputElement).value).toBe('');
  });

  it('clicking Revoke on a desktop app calls the delete endpoint with that app', async () => {
    const calls = mockFetch({
      'GET /api/permissions': () => basePermissions(),
      'DELETE /api/permissions/desktop-apps': () => ({ removed: 1 }),
    });
    renderWithClient(<PermissionsSettings />);
    await screen.findByText('notepad');
    await userEvent.click(screen.getByRole('button', { name: 'Revoke' }));
    const call = calls.find((c) => c.url.includes('/api/permissions/desktop-apps') && c.method === 'DELETE');
    expect(call?.url).toContain('app=notepad');
  });
});
