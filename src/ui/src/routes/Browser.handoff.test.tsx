import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BrowserPage } from './Browser';
import { loadDraft } from '@/features/chat/draft';
import { mockFetch, renderWithClient } from '@/test/utils';

const nav = vi.fn();
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, to }: { children: React.ReactNode; to: string }) => <a href={to}>{children}</a>,
  useNavigate: () => nav,
  useSearch: () => ({}),
}));
vi.mock('@/features/browser/BrowserConsole', () => ({ BrowserConsole: () => <div>live view</div> }));

afterEach(() => { vi.unstubAllGlobals(); localStorage.clear(); nav.mockClear(); });

describe('Browser tab hands tasks to chat (BF-F5)', () => {
  it('a goal typed here becomes a /browse draft in chat instead of a silent run', async () => {
    mockFetch({
      'GET /api/browser/sessions': () => ({ sessions: [], saved: [], takeover: [] }),
      'GET /api/browser/runs': () => ({ runs: [] }),
    });
    renderWithClient(<BrowserPage />);
    await userEvent.type(await screen.findByLabelText('What should the agent do?'), 'check apple price on amazon');
    await userEvent.click(screen.getByRole('button', { name: 'Continue in chat' }));
    expect(loadDraft(null)).toBe('/browse check apple price on amazon');
    expect(nav).toHaveBeenCalledWith({ to: '/chat' });
  });
});
