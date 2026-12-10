import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { expiresIn, ReviewCard } from './ReviewCard';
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
  version: 2,
  summary: '',
  provenance: { to: 'untrusted' },
  reason: 'external write always reviewed',
  ...over,
});

afterEach(() => vi.unstubAllGlobals());

describe('ReviewCard', () => {
  it('shows exact args and warns when a recipient came only from untrusted content', () => {
    mockFetch({});
    renderWithClient(<ReviewCard review={review()} />);
    expect(screen.getByText('evil@x.com')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent(/to came only from web\/email content/);
    expect(screen.getByText('untrusted')).toBeInTheDocument();
  });

  it('no warning when every sensitive value came from the user', () => {
    mockFetch({});
    renderWithClient(<ReviewCard review={review({ provenance: { to: 'user' } })} />);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('approve sends the reviewed version so a stale card cannot approve a changed action', async () => {
    const calls = mockFetch({ 'POST /api/reviews/r1/decide': () => ({ status: 'ok', reason: '', error_code: null, receipt_id: 'x' }) });
    renderWithClient(<ReviewCard review={review()} />);
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }));
    const c = calls.find((x) => x.url.includes('/decide'));
    expect(c?.body).toEqual({ approve: true, version: 2 });
  });

  it('reject calls decide with approve=false', async () => {
    const calls = mockFetch({ 'POST /api/reviews/r1/decide': () => ({ status: 'denied', reason: 'rejected by user', error_code: null, receipt_id: null }) });
    renderWithClient(<ReviewCard review={review()} />);
    await userEvent.click(screen.getByRole('button', { name: 'Reject' }));
    expect(calls.find((x) => x.url.includes('/decide'))?.body).toEqual({ approve: false, version: 2 });
  });

  describe('approve and allow this site (PB-08)', () => {
    const offer = (over: Partial<Review> = {}) =>
      review({ tool: 'browser_click', risk: 'WRITE_LOCAL', args: { ref: 'e5' }, provenance: {}, reason: "first 'interact' use of shop.example.com", domain: 'shop.example.com', allow_domain_offer: true, ...over });

    it('offers "Approve once" and "Approve and allow <site>" for a first-interaction review', () => {
      mockFetch({});
      renderWithClient(<ReviewCard review={offer()} />);
      expect(screen.getByRole('button', { name: 'Approve once' })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Approve and allow shop.example.com' })).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
    });

    it('"Approve once" sends a plain approval (no allow_domain)', async () => {
      const calls = mockFetch({ 'POST /api/reviews/r1/decide': () => ({ status: 'ok', reason: '', error_code: null, receipt_id: 'x', granted_domain: null }) });
      renderWithClient(<ReviewCard review={offer()} />);
      await userEvent.click(screen.getByRole('button', { name: 'Approve once' }));
      expect(calls.find((x) => x.url.includes('/decide'))?.body).toEqual({ approve: true, version: 2 });
    });

    it('"Approve and allow" sends allow_domain together with the reviewed version', async () => {
      const calls = mockFetch({ 'POST /api/reviews/r1/decide': () => ({ status: 'ok', reason: '', error_code: null, receipt_id: 'x', granted_domain: 'shop.example.com' }) });
      renderWithClient(<ReviewCard review={offer()} />);
      await userEvent.click(screen.getByRole('button', { name: 'Approve and allow shop.example.com' }));
      expect(calls.find((x) => x.url.includes('/decide'))?.body).toEqual({ approve: true, version: 2, allow_domain: true });
    });

    it('Reject never sends allow_domain', async () => {
      const calls = mockFetch({ 'POST /api/reviews/r1/decide': () => ({ status: 'denied', reason: 'rejected by user', error_code: null, receipt_id: null }) });
      renderWithClient(<ReviewCard review={offer()} />);
      await userEvent.click(screen.getByRole('button', { name: 'Reject' }));
      expect(calls.find((x) => x.url.includes('/decide'))?.body).toEqual({ approve: false, version: 2 });
    });

    it('offers nothing extra for riskier or non-browser reviews', () => {
      mockFetch({});
      renderWithClient(<ReviewCard review={offer({ risk: 'FINANCIAL', allow_domain_offer: false, reason: 'external write always reviewed' })} />);
      expect(screen.getByRole('button', { name: 'Approve' })).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /allow/i })).toBeNull();
    });

    it('does not offer it without a domain, even if the flag is set', () => {
      mockFetch({});
      renderWithClient(<ReviewCard review={offer({ domain: '' })} />);
      expect(screen.queryByRole('button', { name: /allow/i })).toBeNull();
    });
  });

  it('expiresIn formats hours, minutes and expired', () => {
    const now = Date.parse('2026-09-26T10:00:00Z');
    expect(expiresIn('2026-09-26T12:30:00Z', now)).toBe('expires in 2h 30m');
    expect(expiresIn('2026-09-26T10:20:00Z', now)).toBe('expires in 20m');
    expect(expiresIn('2026-09-26T09:00:00Z', now)).toBe('expired');
  });
});
