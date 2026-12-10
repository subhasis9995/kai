import { fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { InlineReview } from './InlineReview';
import type { Review } from '@/api/agentHooks';
import { mockFetch, renderWithClient } from '@/test/utils';

const review = (over: Partial<Review> = {}): Review => ({
  id: 'r1',
  created: 'x',
  expires: new Date(Date.now() + 3 * 3.6e6).toISOString(),
  status: 'pending',
  tool: 'mail_send',
  risk: 'WRITE_EXTERNAL',
  task_id: null,
  account: 'me@gmail.com',
  args: { to: 'evil@x.com', body: 'hello' },
  version: 3,
  summary: '',
  provenance: { to: 'untrusted' },
  reason: 'external write always reviewed',
  ...over,
});

afterEach(() => vi.unstubAllGlobals());

describe('InlineReview', () => {
  it('shows the tool and reason from the fetched review', async () => {
    mockFetch({ 'GET /api/reviews/r1': () => review() });
    renderWithClient(<InlineReview reviewId="r1" />);
    expect(await screen.findByText('mail_send')).toBeInTheDocument();
    expect(screen.getByText('external write always reviewed')).toBeInTheDocument();
  });

  it('Approve calls the decide mutation with approve=true and the fetched version', async () => {
    const calls = mockFetch({
      'GET /api/reviews/r1': () => review(),
      'POST /api/reviews/r1/decide': () => ({ status: 'ok', reason: '', error_code: null, receipt_id: 'x' }),
    });
    renderWithClient(<InlineReview reviewId="r1" />);
    await screen.findByText('mail_send');
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }));
    const c = calls.find((x) => x.url.includes('/decide'));
    expect(c?.body).toEqual({ approve: true, version: 3 });
  });

  it('Reject calls the decide mutation with approve=false', async () => {
    const calls = mockFetch({
      'GET /api/reviews/r1': () => review(),
      'POST /api/reviews/r1/decide': () => ({ status: 'denied', reason: 'rejected by user', error_code: null, receipt_id: null }),
    });
    renderWithClient(<InlineReview reviewId="r1" />);
    await screen.findByText('mail_send');
    await userEvent.click(screen.getByRole('button', { name: 'Reject' }));
    const c = calls.find((x) => x.url.includes('/decide'));
    expect(c?.body).toEqual({ approve: false, version: 3 });
  });

  it('shows a resolved state instead of Approve/Reject once the decide succeeds', async () => {
    let status: Review['status'] = 'pending';
    mockFetch({
      'GET /api/reviews/r1': () => review({ status }),
      'POST /api/reviews/r1/decide': () => {
        status = 'approved';
        return { status: 'ok', reason: '', error_code: null, receipt_id: 'x' };
      },
    });
    renderWithClient(<InlineReview reviewId="r1" />);
    await screen.findByText('mail_send');
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }));
    await waitFor(() => expect(screen.getByText('Approved')).toBeInTheDocument());
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Reject' })).toBeNull();
  });

  it('Edit opens a JSON editor and saves via PUT without approving', async () => {
    const calls = mockFetch({
      'GET /api/reviews/r1': () => review(),
      'PUT /api/reviews/r1': () => review({ args: { to: 'safe@x.com', body: 'hello' }, version: 4 }),
    });
    renderWithClient(<InlineReview reviewId="r1" />);
    await screen.findByText('mail_send');
    await userEvent.click(screen.getByRole('button', { name: 'Edit' }));
    const box = screen.getByLabelText('Edit review arguments');
    fireEvent.change(box, { target: { value: JSON.stringify({ to: 'safe@x.com', body: 'hello' }) } });
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.url === '/api/reviews/r1')).toBe(true));
    const put = calls.find((c) => c.method === 'PUT');
    expect(put?.body).toEqual({ args: { to: 'safe@x.com', body: 'hello' } });
    // still pending, still requires an explicit Approve - editing does not auto-approve
    expect(screen.getByRole('button', { name: 'Approve' })).toBeInTheDocument();
  });
});
