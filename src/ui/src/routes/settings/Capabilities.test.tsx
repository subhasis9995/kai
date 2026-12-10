import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CapabilitiesCard } from '@/routes/Usage';
import { mockFetch, renderWithClient } from '@/test/utils';

import type { AnchorHTMLAttributes, ReactNode } from 'react';

vi.mock('@tanstack/react-router', async (orig) => {
  const actual = await orig<Record<string, unknown>>();
  return {
    ...actual,
    Link: ({ to, children, ...props }: { to: string; children: ReactNode } & AnchorHTMLAttributes<HTMLAnchorElement>) => (
      <a href={to} {...props}>
        {children}
      </a>
    ),
  };
});

const baseRoutes = {
  'GET /api/autostart': () => ({ enabled: false, current: true }),
  'GET /api/notify/mute': () => ({ muted: false }),
  'GET /api/settings/output': () => ({ path: 'C:/tasks', custom: false }),
};

afterEach(() => vi.unstubAllGlobals());

describe('Usage capabilities (C-U8, PC-42)', () => {
  it('lists each degraded capability with its tool name and reason', async () => {
    mockFetch({
      ...baseRoutes,
      'GET /api/health/capabilities': () => ({
        degraded: { image_generate: 'image generation is not configured: no local ComfyUI/SD.cpp endpoint is reachable and no Gemini image model is set up (see PC-29)' },
      }),
    });

    renderWithClient(<CapabilitiesCard />);

    expect(screen.getByText('Capabilities')).toBeInTheDocument();
    expect(await screen.findByText('image_generate')).toBeInTheDocument();
    expect(screen.getByText(/no local ComfyUI\/SD\.cpp endpoint is reachable/)).toBeInTheDocument();
  });

  it('shows an empty-state message when nothing is degraded', async () => {
    mockFetch({ ...baseRoutes, 'GET /api/health/capabilities': () => ({ degraded: {} }) });

    renderWithClient(<CapabilitiesCard />);

    expect(await screen.findByText(/no degraded capabilities/i)).toBeInTheDocument();
  });
});
