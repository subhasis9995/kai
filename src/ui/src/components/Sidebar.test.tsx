import { fireEvent, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Sidebar } from './Sidebar';
import { mockFetch, renderWithClient } from '@/test/utils';
import { useUi } from '@/store/ui';

import type { AnchorHTMLAttributes, ReactNode } from 'react';

vi.mock('@tanstack/react-router', async (orig) => {
  const actual = await orig<Record<string, unknown>>();
  return {
    ...actual,
    useRouterState: ({ select }: { select?: (s: { location: { pathname: string; search?: Record<string, unknown> } }) => unknown } = {}) =>
      select ? select({ location: { pathname: '/today', search: {} } }) : { location: { pathname: '/today', search: {} } },
    Link: ({ to, children, ...props }: { to: string; children: ReactNode } & AnchorHTMLAttributes<HTMLAnchorElement>) => (
      <a href={to} {...props}>
        {children}
      </a>
    ),
  };
});

afterEach(() => {
  vi.unstubAllGlobals();
  useUi.getState().setTheme('system');
  try {
    localStorage.removeItem('kai.sidebar.sections');
  } catch {
    /* ignore */
  }
});

const meter = () =>
  mockFetch({
    'GET /api/needs-you': () => ({ count: 3, paused: false, reason: '', items: [], reviews: [] }),
    'GET /api/threads/counts': () => ({ needs_you: 0 }),
    'GET /api/meter': () => ({ daily_used: 1200, daily_cap: 10000, daily_pct: 12, local_today: 450, level: 'ok' }),
  });

describe('Sidebar navigation: Co-worker, Learn and Workspace groups', () => {
  it('groups the pages, puts Activity at the bottom with the Needs-you badge and keeps subsystems out of the top level', async () => {
    mockFetch({
      'GET /api/needs-you': () => ({ count: 3, paused: false, reason: '', items: [], reviews: [] }),
      'GET /api/threads/counts': () => ({ needs_you: 0 }),
      'GET /api/meter': () => ({
        daily_used: 1200,
        daily_cap: 10000,
        daily_pct: 12,
        local_today: 450,
        level: 'ok',
      }),
    });

    renderWithClient(<Sidebar />);

    // Three groups: Co-worker, Learn, Workspace - each with its pages in order
    const groupLinks = (title: string) => {
      const header = screen.getByRole('button', { name: new RegExp(`^${title}$`, 'i') });
      return within(header.parentElement as HTMLElement).getAllByRole('link').map((a) => a.getAttribute('href'));
    };
    expect(groupLinks('Co-worker')).toEqual(['/today', '/chat', '/threads']);
    expect(groupLinks('Learn')).toEqual(['/study', '/research', '/blog', '/build']);
    expect(groupLinks('Workspace')).toEqual(['/mail', '/garden', '/apps', '/archive', '/settings', '/activity']);

    // Inbox & Reviews is gone from the sidebar (/inbox and /reviews redirect to /activity)
    expect(screen.queryByRole('link', { name: /inbox & reviews/i })).toBeNull();
    expect(screen.queryByRole('link', { name: /^reviews$/i })).toBeNull();

    // Verify Needs-you badge on Activity
    expect(await screen.findByText('3')).toBeInTheDocument();

    // The /ideas nav entry is gone (PC-42, C-U7) - it now only redirects to /today (suggestions live there)
    // (router.tsx keeps the redirect for old bookmarks/links), so it must not appear as a visible link.
    expect(screen.queryByRole('link', { name: /^ideas$/i })).toBeNull();

    // Browser runs live under Activity > Browser, not in the sidebar; raw developer tools stay out of top navigation
    expect(screen.queryByRole('link', { name: /^browser$/i })).toBeNull();
    expect(screen.queryByRole('link', { name: /computer|terminal/i })).toBeNull();
    expect(screen.queryByRole('link', { name: /^mailbox$/i })).toBeNull();

    // Subsystem pages nested in Settings or Goals must NOT clutter top navigation
    expect(screen.queryByRole('link', { name: /^watches$/i })).toBeNull();
    expect(screen.queryByRole('link', { name: /^routines$/i })).toBeNull();
    expect(screen.queryByRole('link', { name: /^skills$/i })).toBeNull();
    expect(screen.queryByRole('link', { name: /^lessons$/i })).toBeNull();
    expect(screen.queryByRole('link', { name: /^memory$/i })).toBeNull();
  });

  it('group headers report aria-expanded and collapse their pages', () => {
    meter();
    renderWithClient(<Sidebar />);
    const header = screen.getByRole('button', { name: /^Learn$/i });
    expect(header).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(header);
    expect(header).toHaveAttribute('aria-expanded', 'false');
    expect(document.getElementById(header.getAttribute('aria-controls') ?? '')).toHaveAttribute('aria-hidden', 'true');
  });

  it('the active page gets aria-current and no glow classes', () => {
    meter();
    renderWithClient(<Sidebar />);
    const today = screen.getByRole('link', { name: /^today$/i });
    expect(today).toHaveAttribute('aria-current', 'page');
    expect(today.className).not.toMatch(/shadow-|gradient|ring-white/);
  });

  it('theme selector sets data-theme on <html>', () => {
    meter();
    renderWithClient(<Sidebar />);
    const group = screen.getByRole('radiogroup', { name: /theme/i });
    expect(within(group).getByRole('radio', { name: /system/i })).toHaveAttribute('aria-checked', 'true');
    fireEvent.click(within(group).getByRole('radio', { name: /dark/i }));
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
    fireEvent.click(within(group).getByRole('radio', { name: /system/i }));
    expect(document.documentElement.hasAttribute('data-theme')).toBe(false);
  });
});
