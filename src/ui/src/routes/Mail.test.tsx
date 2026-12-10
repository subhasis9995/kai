import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MailPage } from './Mail';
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

afterEach(() => vi.unstubAllGlobals());

describe('MailPage - Multi-Mailbox & Smart Categorization', () => {
  const fakeAccounts = [
    {
      id: 'google:work@company.com',
      provider: 'google',
      display_name: 'work@company.com',
      email: 'work@company.com',
      is_active: true,
      status: 'connected',
    },
    {
      id: 'google:personal@gmail.com',
      provider: 'google',
      display_name: 'personal@gmail.com',
      email: 'personal@gmail.com',
      is_active: false,
      status: 'connected',
    },
  ];

  const fakeCategorizedResponse = {
    account_id: 'google:work@company.com',
    provider: 'google',
    total: 3,
    counts: {
      needs_reply: 1,
      promotional: 1,
      no_reply: 1,
      ignore: 0,
    },
    items: [
      {
        id: 'msg_1',
        thread_id: 'thread_1',
        from: 'Alice Director <alice@company.com>',
        to: 'work@company.com',
        subject: 'Q3 Product Review feedback needed by 3 PM',
        snippet: 'Can you please review the attached slide deck and confirm your feedback?',
        date: new Date().toISOString(),
        unread: true,
        category: 'needs_reply',
        urgency: 'high',
        summary: 'Alice needs your review and feedback on the Q3 product deck by 3 PM today.',
        action_needed: 'reply',
        reply_signals: ['Question asked', 'Explicit request from management', 'Urgent deadline mentioned'],
        allowed_actions: ['reply', 'archive', 'dismiss'],
      },
      {
        id: 'msg_2',
        thread_id: 'thread_2',
        from: 'Tech Weekly Deals <deals@store.com>',
        to: 'work@company.com',
        subject: '50% off Developer Monitors and Keyboards',
        snippet: 'Limited time summer sale! Upgrade your desk setup now.',
        date: new Date().toISOString(),
        unread: false,
        category: 'promotional',
        urgency: 'low',
        summary: 'Promotional offer offering 50% discount on monitors and keyboards.',
        action_needed: 'dismiss',
        reply_signals: [],
        allowed_actions: ['archive', 'delete', 'dismiss'],
      },
      {
        id: 'msg_3',
        thread_id: 'thread_3',
        from: 'GitHub Notifications <notifications@github.com>',
        to: 'work@company.com',
        subject: '[acme/app] Run failed: Build #142',
        snippet: 'Workflow run failed on main branch. View details on github.com.',
        date: new Date().toISOString(),
        unread: true,
        category: 'no_reply',
        urgency: 'normal',
        summary: 'Automated notification regarding workflow run failure on main branch.',
        action_needed: 'archive',
        reply_signals: [],
        allowed_actions: ['archive', 'delete', 'dismiss'],
      },
    ],
  };

  it('renders mailbox switcher pills and lists categorized email cards with executive 1-2 line summaries', async () => {
    mockFetch({
      'GET /api/mail/accounts': () => ({ accounts: fakeAccounts, active_account_id: 'google:work@company.com' }),
      'GET /api/google/status': () => ({ connected: true, email: 'work@company.com' }),
      'GET /api/mail/categorized': () => fakeCategorizedResponse,
    });

    renderWithClient(<MailPage />);

    // Mailbox pills
    expect(await screen.findByText('work@company.com')).toBeInTheDocument();
    expect(screen.getByText('personal@gmail.com')).toBeInTheDocument();
    expect(screen.getByText('Add Mailbox')).toBeInTheDocument();

    // Wait for categorized data to load
    expect(await screen.findByText('Q3 Product Review feedback needed by 3 PM')).toBeInTheDocument();
    expect(screen.getByText('Alice needs your review and feedback on the Q3 product deck by 3 PM today.')).toBeInTheDocument();

    // Category tabs and counts
    expect(await screen.findByRole('button', { name: /Needs Reply\s*1/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Offers & Promo\s*1/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /No-Reply\s*1/i })).toBeInTheDocument();

    // Verification of tailored actions
    // For needs_reply: Reply button should be present
    expect(screen.getByRole('button', { name: /Reply \(AI\)/i })).toBeInTheDocument();

    // For promo / no_reply: Archive, Delete, Dismiss should be present
    expect(screen.getAllByRole('button', { name: /Archive/i }).length).toBeGreaterThan(0);
  });

  it('filters email items when clicking category tabs', async () => {
    mockFetch({
      'GET /api/mail/accounts': () => ({ accounts: fakeAccounts, active_account_id: 'google:work@company.com' }),
      'GET /api/google/status': () => ({ connected: true, email: 'work@company.com' }),
      'GET /api/mail/categorized': () => fakeCategorizedResponse,
    });

    renderWithClient(<MailPage />);

    expect(await screen.findByText('Q3 Product Review feedback needed by 3 PM')).toBeInTheDocument();
    expect(screen.getByText('50% off Developer Monitors and Keyboards')).toBeInTheDocument();

    // Switch to Offers & Promo tab
    const promoTab = await screen.findByRole('button', { name: /Offers & Promo/i });
    fireEvent.click(promoTab);

    // Offers & Promo should be visible, Needs Reply should not
    expect(screen.getByText('50% off Developer Monitors and Keyboards')).toBeInTheDocument();
    expect(screen.queryByText('Q3 Product Review feedback needed by 3 PM')).toBeNull();
  });

  it('opens AI-assisted reply drawer with tone options when clicking Reply', async () => {
    mockFetch({
      'GET /api/mail/accounts': () => ({ accounts: fakeAccounts, active_account_id: 'google:work@company.com' }),
      'GET /api/google/status': () => ({ connected: true, email: 'work@company.com' }),
      'GET /api/mail/categorized': () => fakeCategorizedResponse,
      'POST /api/mail/suggest-reply': () => ({
        draft_subject: 'Re: Q3 Product Review feedback needed by 3 PM',
        draft_body: 'Hi Alice,\n\nI reviewed the Q3 product deck and everything looks solid.\n\nBest,\nSam',
        suggested_tones: [
          { id: 'confirming', label: 'Confirm & Proceed' },
          { id: 'brief', label: 'Brief / Noted' },
          { id: 'polite_decline', label: 'Polite Decline' },
          { id: 'request_details', label: 'Request Details' },
        ],
      }),
    });

    renderWithClient(<MailPage />);

    const replyButton = await screen.findByRole('button', { name: /Reply \(AI\)/i });
    fireEvent.click(replyButton);

    // Dialog should open with AI-Assisted Reply header
    expect(await screen.findByText(/AI-Assisted Reply/i)).toBeInTheDocument();
    expect(screen.getAllByText(/Alice Director/i).length).toBeGreaterThan(0);

    // Tone selectors
    expect(screen.getByRole('button', { name: /Confirm & Proceed/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Brief \/ Noted/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Polite Decline/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Request Details/i })).toBeInTheDocument();

    // Send button
    expect(screen.getByRole('button', { name: /Send Reply/i })).toBeInTheDocument();
    // From Mailbox picker & Voice reply mic
    expect(screen.getByLabelText(/From Mailbox/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Speak reply instruction/i })).toBeInTheDocument();
  });

  it('switches mailbox scope, displays triage brief, and answers Ask your mail', async () => {
    mockFetch({
      'GET /api/mail/accounts': () => ({ accounts: fakeAccounts, active_account_id: 'google:work@company.com' }),
      'GET /api/google/status': () => ({ connected: true, email: 'work@company.com' }),
      'GET /api/mail/categorized': () => fakeCategorizedResponse,
      'GET /api/mail/unified': () => ({
        scope: 'google:work@company.com',
        accounts: fakeAccounts,
        unread_counts: { 'google:work@company.com': 1 },
        messages: [
          {
            id: 'msg_1',
            thread_id: 'thread_1',
            account: 'google:work@company.com',
            account_label: 'Work',
            from: 'Alice Director <alice@company.com>',
            to: 'work@company.com',
            cc: '',
            subject: 'Q3 Product Review feedback needed by 3 PM',
            date: new Date().toISOString(),
            snippet: 'Can you please review?',
            attachments: [],
          },
        ],
      }),
    });

    renderWithClient(<MailPage />);

    // Default scope pill & triage brief
    expect(await screen.findByText(/Viewing: All inboxes/i)).toBeInTheDocument();
    expect(screen.getByText(/Since yesterday:/i)).toBeInTheDocument();

    // Switch scope to work@company.com
    fireEvent.click(screen.getByText('work@company.com'));
    expect(await screen.findByText(/Viewing: work@company.com/i)).toBeInTheDocument();

    // Ask your mail bar & voice search mic
    expect(screen.getByRole('button', { name: /Speak mail search/i })).toBeInTheDocument();
    const askInput = screen.getByLabelText(/Ask your mail/i);
    fireEvent.change(askInput, { target: { value: 'Q3 Product' } });
    fireEvent.submit(askInput.closest('form')!);
    expect(await screen.findByText(/Matches in work@company.com for/i)).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: /^Reply$/i })).toBeInTheDocument();
  });

  it('shows the last-synced time, refreshes on request and loads older mail', async () => {
    const calls: string[] = [];
    mockFetch({
      'GET /api/mail/accounts': () => ({ accounts: fakeAccounts, active_account_id: 'google:work@company.com' }),
      'GET /api/google/status': () => ({ connected: true, email: 'work@company.com' }),
      'GET /api/mail/categorized': () => fakeCategorizedResponse,
      'GET /api/mail/sync-state': () => ({
        queued_triage: 0,
        accounts: [
          { account: 'google:work@company.com', label: 'work', syncable: true, phase: 'ready', last_sync_ts: '2026-12-02T09:30:00+00:00', floor_ts: 1, error: '', stored: 5, complete: false },
        ],
      }),
      'POST /api/mail/sync': () => {
        calls.push('sync');
        return { results: {} };
      },
      'POST /api/mail/load-older': () => {
        calls.push('older');
        return { results: { 'google:work@company.com': { added: 3, complete: false } } };
      },
    });
    renderWithClient(<MailPage />);
    expect(await screen.findByTestId('mail-last-synced')).toHaveTextContent(/Synced/);
    fireEvent.click(await screen.findByRole('button', { name: /Refresh mail/i }));
    fireEvent.click(await screen.findByRole('button', { name: /Load older mail/i }));
    await waitFor(() => expect(calls).toEqual(['sync', 'older']));
    expect(await screen.findByText(/Loaded 3 older/)).toBeInTheDocument();
  });
});
