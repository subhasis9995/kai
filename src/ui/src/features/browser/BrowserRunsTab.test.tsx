import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BrowserRunsTab } from './BrowserRunsTab';
import { mockFetch, renderWithClient } from '@/test/utils';

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, to }: { children: React.ReactNode; to: string }) => <a href={to}>{children}</a>,
}));

afterEach(() => vi.unstubAllGlobals());

describe('BrowserRunsTab', () => {
  it('says so when there are no browser runs', async () => {
    mockFetch({ 'GET /api/browser/runs': () => ({ runs: [] }), 'GET /api/browser/sessions': () => ({ sessions: [], saved: [], takeover: [] }) });
    renderWithClient(<BrowserRunsTab />);
    expect(await screen.findByText('No browser runs yet')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /open live browser/i })).toHaveAttribute('href', '/browser');
  });
});
