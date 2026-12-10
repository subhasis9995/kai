import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Replay } from './Replay';
import { mockFetch, renderWithClient } from '@/test/utils';

afterEach(() => vi.unstubAllGlobals());

const data = {
  run_id: 'r1',
  recording: false,
  frames: [
    { i: 1, t: 100, file: '000001.jpg', url: 'http://x/' },
    { i: 2, t: 101, file: '000002.jpg', url: 'http://x/form' },
    { i: 3, t: 102, file: '000003.jpg', url: 'http://x/done' },
  ],
  timeline: [
    { t: 100.2, step: 1, tool: 'browser_open', status: 'ok', code: null, url: 'http://x/', frame: 1, target: null, args: {} },
    { t: 101.5, step: 2, tool: 'browser_click', status: 'ok', code: null, url: 'http://x/form', frame: 2, target: { role: 'link', name: 'Contact form' }, args: {} },
    { t: 102.5, step: 3, tool: 'browser_click', status: 'error', code: 'NOT_FOUND', url: 'http://x/done', frame: 3, target: { role: 'button', name: 'Send' }, args: {} },
  ],
};

const frameSrc = () => (screen.getByRole('img', { name: /replay frame/i }) as HTMLImageElement).getAttribute('src');

describe('Replay', () => {
  it('shows the first frame, a scrubber and the step timeline', async () => {
    mockFetch({ 'GET /api/browser/runs/r1/replay': () => data });
    renderWithClient(<Replay runId="r1" />);
    await screen.findByRole('img', { name: /replay frame/i });
    expect(frameSrc()).toBe('/api/browser/runs/r1/replay/frames/000001.jpg');
    expect(screen.getByRole('slider', { name: /scrub/i })).toHaveAttribute('max', '2');
    expect(screen.getByText(/Contact form/)).toBeInTheDocument();
    expect(screen.getByText(/NOT_FOUND/)).toBeInTheDocument(); // the failing step is visible
  });

  it('scrubbing changes the frame', async () => {
    mockFetch({ 'GET /api/browser/runs/r1/replay': () => data });
    renderWithClient(<Replay runId="r1" />);
    await screen.findByRole('img', { name: /replay frame/i });
    fireEvent.change(screen.getByRole('slider', { name: /scrub/i }), { target: { value: '2' } });
    expect(frameSrc()).toBe('/api/browser/runs/r1/replay/frames/000003.jpg');
  });

  it('clicking a step jumps to the frame recorded at that step', async () => {
    mockFetch({ 'GET /api/browser/runs/r1/replay': () => data });
    renderWithClient(<Replay runId="r1" />);
    await screen.findByRole('img', { name: /replay frame/i });
    fireEvent.click(screen.getByRole('button', { name: /step 2/i }));
    expect(frameSrc()).toBe('/api/browser/runs/r1/replay/frames/000002.jpg');
    expect(screen.getByRole('button', { name: /step 2/i })).toHaveAttribute('aria-current', 'step');
  });

  it('says so when a run has a timeline but no frames', async () => {
    mockFetch({ 'GET /api/browser/runs/r1/replay': () => ({ ...data, frames: [] }) });
    renderWithClient(<Replay runId="r1" />);
    expect(await screen.findByText(/no frames were recorded/i)).toBeInTheDocument();
    expect(screen.getByText(/Contact form/)).toBeInTheDocument();
  });

  it('shows a plain message when the run has no replay', async () => {
    mockFetch({ 'GET /api/browser/runs/r1/replay': () => new Response(JSON.stringify({ error: { code: 'NOT_FOUND', message: 'no replay' } }), { status: 404, headers: { 'Content-Type': 'application/json' } }) });
    renderWithClient(<Replay runId="r1" />);
    expect(await screen.findByText(/no replay recorded/i)).toBeInTheDocument();
  });

  it('deletes the replay only after a confirmation', async () => {
    const onDeleted = vi.fn();
    const calls = mockFetch({ 'GET /api/browser/runs/r1/replay': () => data, 'DELETE /api/browser/runs/r1/replay': () => ({ run_id: 'r1', deleted: true }) });
    renderWithClient(<Replay runId="r1" onDeleted={onDeleted} />);
    await screen.findByRole('img', { name: /replay frame/i });
    fireEvent.click(screen.getByRole('button', { name: /delete replay/i }));
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: /confirm delete/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true));
    await waitFor(() => expect(onDeleted).toHaveBeenCalled());
  });
});
