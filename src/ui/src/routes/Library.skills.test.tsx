import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { SkillsPage } from './Library';
import { mockFetch, renderWithClient } from '@/test/utils';

afterEach(() => vi.unstubAllGlobals());

const skill = (name: string, status: string) => ({ name, status, version: 1, uses: 0, success_rate: 1, description: `${name} does things`, kind: 'markdown', source: 'studio' });

describe('SkillsPage (Skill Studio)', () => {
  it('creates a skill with Claude, approves a draft, and deletes a live skill', async () => {
    const state = { skills: [skill('standup-summary', 'draft'), skill('mail-helper', 'active')] };
    const calls = mockFetch({
      'GET /api/skills': () => ({ skills: state.skills }),
      'POST /api/skills/author': () => ({ kind: 'drafted', name: 'x', passed: true, text: 'Skill ready for your approval: x' }),
      'POST /api/skills/standup-summary/approve': () => {
        state.skills = state.skills.map((s) => (s.name === 'standup-summary' ? { ...s, status: 'active' } : s));
        return { message: 'live' };
      },
      'DELETE /api/skills/mail-helper': () => {
        state.skills = state.skills.filter((s) => s.name !== 'mail-helper');
        return { message: 'deleted' };
      },
    });
    vi.stubGlobal('confirm', () => true);
    renderWithClient(<SkillsPage />);
    expect(await screen.findByText('standup-summary')).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText('What should the skill do?'), 'summarise standups');
    await userEvent.click(screen.getByRole('button', { name: 'Create with Claude' }));
    expect(await screen.findByText(/Skill ready for your approval/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === 'POST' && c.url === '/api/skills/author' && (c.body as { request?: string })?.request === 'summarise standups')).toBe(true);
    await userEvent.keyboard('{Escape}');

    await userEvent.click(screen.getByRole('button', { name: 'Approve' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument());

    expect(screen.queryAllByRole('button', { name: 'Delete' })).toHaveLength(2);
    await userEvent.click(screen.getAllByRole('button', { name: 'Delete' })[1]!);
    await waitFor(() => expect(screen.queryByText('mail-helper')).not.toBeInTheDocument());
  });
});
