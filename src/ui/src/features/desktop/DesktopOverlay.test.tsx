import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DesktopOverlay } from './DesktopOverlay';
import { mockFetch, renderWithClient } from '@/test/utils';

afterEach(() => vi.unstubAllGlobals());

describe('DesktopOverlay "controlling" banner (PC-34)', () => {
  it('renders nothing when the agent is not controlling anything', async () => {
    mockFetch({ 'GET /api/desktop/overlay': () => ({ controlling: false, target: null, granted_apps: [], paused: false }) });
    renderWithClient(<DesktopOverlay />);
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('shows a banner naming the controlled app when controlling is true', async () => {
    mockFetch({ 'GET /api/desktop/overlay': () => ({ controlling: true, target: 'notepad.exe', granted_apps: ['notepad'], paused: false }) });
    renderWithClient(<DesktopOverlay />);
    const banner = await screen.findByRole('alert');
    expect(banner).toHaveTextContent('Kai is controlling');
    expect(banner).toHaveTextContent('notepad.exe');
    expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument();
  });

  it('the Stop button calls the shared kill-switch pause endpoint', async () => {
    const calls = mockFetch({
      'GET /api/desktop/overlay': () => ({ controlling: true, target: 'notepad.exe', granted_apps: ['notepad'], paused: false }),
      'POST /api/agent/pause': () => ({ paused: true, reason: 'user', pending_reviews: 0, tools: 0 }),
    });
    renderWithClient(<DesktopOverlay />);
    await userEvent.click(await screen.findByRole('button', { name: 'Stop' }));
    expect(calls.find((c) => c.url.includes('/api/agent/pause'))).toBeTruthy();
  });
});
