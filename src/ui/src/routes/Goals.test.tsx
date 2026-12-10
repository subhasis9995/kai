import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { GoalsPage } from './Goals';
import { mockFetch, renderWithClient } from '@/test/utils';

const navigate = vi.fn();
vi.mock('@tanstack/react-router', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  useNavigate: () => navigate,
}));
afterEach(() => { vi.unstubAllGlobals(); navigate.mockReset(); });

const goal = {
  id: 7, title: 'Learn Rust', outcome: '', target_date: '', status: 'active', progress: 0, milestones: [], links: [],
  overdue: 0, days_left: null, next_milestone: null,
};

describe('GoalsPage and GoalCard', () => {
  it('renders goals and expands linked sensors, routines, and tasks from /api/goals/:id/links', async () => {
    mockFetch({
      'GET /api/goals': () => ({
        goals: [
          {
            id: 42,
            title: 'Launch Autonomous Co-Worker',
            outcome: 'Deliver unified experience',
            target_date: '2026-10-01',
            status: 'active',
            progress: 0.5,
            milestones: [
              { id: 1, title: 'Draft Spec', due: '2026-09-28', status: 'done', overdue: false },
            ],
            links: [],
            overdue: 0,
            days_left: 3,
            next_milestone: null,
          },
        ],
      }),
      'GET /api/goals/42/links': () => ({
        tasks: [{ id: 't-1', title: 'Compile humor prompt', status: 'done' }],
        watches: [{ id: 10, name: 'Sensor Price Alert', kind: 'price_below', status: 'active', last_value: '$49' }],
        routines: [{ id: 20, name: 'Morning Joke Routine', status: 'active', summary: 'Daily humor on screen' }],
      }),
    });

    renderWithClient(<GoalsPage />);
    expect(await screen.findByText('Launch Autonomous Co-Worker')).toBeInTheDocument();
    expect(screen.getByText('50%')).toBeInTheDocument();

    // Click Details & Links
    const toggle = screen.getByRole('button', { name: /details & links/i });
    await userEvent.click(toggle);

    // Verify linked sections appear
    expect(await screen.findByText('Sensor Price Alert')).toBeInTheDocument();
    expect(screen.getByText('Morning Joke Routine')).toBeInTheDocument();
    expect(screen.getByText('Compile humor prompt')).toBeInTheDocument();
  });

  it('opens a seeded chat from Discuss in chat and shows linked to-dos', async () => {
    const calls = mockFetch({
      'GET /api/goals': () => ({ goals: [goal] }),
      'POST /api/goals/7/discuss': () => ({ session_id: 'goal-7' }),
      'GET /api/goals/7/links': () => ({ tasks: [], watches: [], routines: [], todos: [{ id: 3, title: 'Install rustup', done: false }] }),
    });
    renderWithClient(<GoalsPage />);
    await userEvent.click(await screen.findByRole('button', { name: /discuss learn rust in chat/i }));
    await vi.waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/chat/$sid', params: { sid: 'goal-7' } }));
    expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/api/goals/7/discuss'))).toBe(true);
    await userEvent.click(screen.getByRole('button', { name: /details & links/i }));
    expect(await screen.findByText('Install rustup')).toBeInTheDocument();
  });
});
