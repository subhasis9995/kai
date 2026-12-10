import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { FeedbackButtons } from './FeedbackButtons';
import { mockFetch, renderWithClient } from '@/test/utils';

afterEach(() => vi.unstubAllGlobals());

const rec = (signal: string) => ({ id: 1, ts: 't', target: 'answer', ref: '5', signal, note: '', run_id: null, tier: null, tools: [] });

describe('FeedbackButtons', () => {
  it('posts a thumbs-up and shows the chosen state', async () => {
    const calls = mockFetch({
      'GET /api/feedback': () => ({}),
      'POST /api/feedback': () => rec('up'),
    });
    renderWithClient(<FeedbackButtons target="answer" id="5" />);
    fireEvent.click(await screen.findByRole('button', { name: /good answer/i }));
    await waitFor(() => expect(calls.find((c) => c.method === 'POST')?.body).toMatchObject({ target: 'answer', id: '5', signal: 'up' }));
    await waitFor(() => expect(screen.getByRole('button', { name: /good answer/i })).toHaveAttribute('aria-pressed', 'true'));
  });

  it('marks wrong with the run context', async () => {
    const calls = mockFetch({ 'GET /api/feedback': () => ({}), 'POST /api/feedback': () => rec('wrong') });
    renderWithClient(<FeedbackButtons target="run" id="r1" runId="r1" tier="local" tools={['browser_goto']} />);
    fireEvent.click(await screen.findByRole('button', { name: /wrong/i }));
    await waitFor(() => expect(calls.find((c) => c.method === 'POST')?.body).toMatchObject({ signal: 'wrong', run_id: 'r1', tier: 'local', tools: ['browser_goto'] }));
  });

  it('shows an existing signal on load', async () => {
    mockFetch({ 'GET /api/feedback': () => rec('down') });
    renderWithClient(<FeedbackButtons target="answer" id="5" />);
    await waitFor(() => expect(screen.getByRole('button', { name: /bad answer/i })).toHaveAttribute('aria-pressed', 'true'));
  });
});
