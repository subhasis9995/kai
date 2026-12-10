import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BrowserCard } from './BrowserCard';
import { BrowserConsole, toNative } from './BrowserConsole';
import { describeRun, type BrowserRun } from '@/api/browserHooks';
import { mockFetch, renderWithClient } from '@/test/utils';
import { useUi } from '@/store/ui';

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, to }: { children: React.ReactNode; to: string }) => <a href={to}>{children}</a>,
}));

const run = (over: Partial<BrowserRun> = {}): BrowserRun => ({
  id: 'r1',
  goal: 'find the price',
  status: 'done',
  final: 'It costs $19.99',
  session_id: 's1',
  review_id: null,
  reason: '',
  steps: 3,
  escalated: 0,
  tainted: 1,
  history: [],
  trace: [],
  created: '2024-01-01T00:00:00Z',
  updated: '2024-01-01T00:00:00Z',
  ...over,
});

afterEach(() => vi.unstubAllGlobals());

describe('toNative', () => {
  it('maps a click on a scaled screenshot to the 1280x800 page frame', () => {
    expect(toNative(150, 100, { left: 50, top: 50, width: 640, height: 400 })).toEqual({ x: 200, y: 100 });
    expect(toNative(50, 50, { left: 50, top: 50, width: 640, height: 400 })).toEqual({ x: 0, y: 0 });
    expect(toNative(690, 450, { left: 50, top: 50, width: 640, height: 400 })).toEqual({ x: 1280, y: 800 });
  });
});

describe('BrowserCard', () => {
  it('shows the result of a finished run', async () => {
    mockFetch({ 'GET /api/browser/runs/r1': () => run() });
    renderWithClient(<BrowserCard runId="r1" />);
    expect(await screen.findByText('It costs $19.99')).toBeInTheDocument();
    expect(screen.getByText('done')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Done' })).toBeNull();
  });

  it('shows the visited pages as expandable steps and the last one as a source link', async () => {
    mockFetch({
      'GET /api/browser/runs/r1': () => run({
        trace: [
          { step: 1, tool: 'browser_open', status: 'ok', code: null, args: { url: 'https://example.com/price' }, target: null },
          { step: 2, tool: 'browser_read', status: 'ok', code: null, args: {}, target: null },
        ],
        history: ['ACTION browser_open {"url":"https://example.com/price"}',
                  'RESULT Opened session s1: Widget (https://example.com/price)'],
      }),
    });
    renderWithClient(<BrowserCard runId="r1" />);
    expect(await screen.findByText('Steps (2)')).toBeInTheDocument();
    expect(screen.getByText('browser_open')).toBeInTheDocument();
    expect(screen.getByText('browser_read')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Source: https:\/\/example\.com\/price/ })).toHaveAttribute('href', 'https://example.com/price');
  });

  it('needs_user shows the reason and a Done button that resumes the run', async () => {
    const calls = mockFetch({
      'GET /api/browser/runs/r1': () => run({ status: 'needs_user', reason: 'please solve the captcha', final: '' }),
      'POST /api/browser/runs/r1/resume': () => run({ status: 'running' }),
    });
    renderWithClient(<BrowserCard runId="r1" />);
    expect(await screen.findByText(/please solve the captcha/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Done' }));
    expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/resume'))).toBe(true);
  });

  it('awaiting_review shows the approval inline and Approve resumes the run', async () => {
    const review = {
      id: 'rv1', created: 'x', expires: '2999-01-01T00:00:00Z', status: 'pending', tool: 'browser_click',
      risk: 'WRITE_LOCAL', task_id: null, account: '', args: { url: 'https://a.example' }, version: 1,
      summary: 'click a button', provenance: {}, reason: '',
    };
    const calls = mockFetch({
      'GET /api/browser/runs/r1': () => run({ status: 'awaiting_review', review_id: 'rv1', final: '' }),
      'GET /api/reviews/rv1': () => review,
      'POST /api/reviews/rv1/decide': () => ({ status: 'ok', reason: '', error_code: null, receipt_id: null }),
      'POST /api/browser/runs/r1/resume': () => run({ status: 'running' }),
    });
    renderWithClient(<BrowserCard runId="r1" />);
    expect(await screen.findByText('click a button')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Review it' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }));
    expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/reviews/rv1/decide'))).toBe(true);
    expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/resume'))).toBe(true);
  });

  it('Reject also resumes the run - nothing should need a second click after a decision', async () => {
    const review = {
      id: 'rv1', created: 'x', expires: '2999-01-01T00:00:00Z', status: 'pending', tool: 'browser_type',
      risk: 'WRITE_EXTERNAL', task_id: null, account: '', args: { text: 'cloud news' }, version: 1,
      summary: 'type a search', provenance: {}, reason: '',
    };
    const calls = mockFetch({
      'GET /api/browser/runs/r1': () => run({ status: 'awaiting_review', review_id: 'rv1', final: '' }),
      'GET /api/reviews/rv1': () => review,
      'POST /api/reviews/rv1/decide': () => ({ status: 'denied', reason: 'rejected by user', error_code: null, receipt_id: null }),
      'POST /api/browser/runs/r1/resume': () => run({ status: 'needs_user', reason: 'could not search' }),
    });
    renderWithClient(<BrowserCard runId="r1" />);
    expect(await screen.findByText('type a search')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Reject' }));
    expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/reviews/rv1/decide') && (c.body as { approve: boolean }).approve === false)).toBe(true);
    expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/resume'))).toBe(true);
  });
});

describe('describeRun (PB-22)', () => {
  const d = (over: Partial<BrowserRun>) => describeRun({ status: 'running', reason: '', steps: 0, allowed_domains: [], ...over });

  it('says plainly what each state means', () => {
    expect(d({ status: 'running', steps: 5 }).text).toMatch(/5 actions so far/);
    expect(d({ status: 'running', steps: 0 }).text).toMatch(/Starting/);
    expect(d({ status: 'awaiting_review' }).text).toMatch(/approval/);
    expect(d({ status: 'needs_user', reason: 'Solve the captcha.' }).text).toBe('Solve the captcha. Finish it there, then press Done.');
    expect(d({ status: 'stalled' }).text).toMatch(/stuck/);
    expect(d({ status: 'max_steps' }).text).toMatch(/step budget/);
    expect(d({ status: 'error' }).text).toMatch(/went wrong/);
    expect(d({ status: 'cancelled' }).text).toMatch(/cancelled/);
  });

  it('only the states that offer Continue explain what it does', () => {
    for (const s of ['paused', 'stalled', 'max_steps'] as const) expect(d({ status: s }).continueHint).toBeTruthy();
    for (const s of ['running', 'awaiting_review', 'needs_user', 'done', 'error', 'cancelled'] as const) expect(d({ status: s }).continueHint).toBeUndefined();
  });

  it('uses one label per state', () => {
    expect(new Set((['running', 'awaiting_review', 'needs_user', 'paused', 'done', 'error', 'max_steps', 'stalled', 'cancelled'] as const).map((s) => d({ status: s }).label)).size).toBe(9);
  });
});

describe('BrowserCard plain states (PB-22)', () => {
  it('a stuck run says so, lists what was tried, and explains Continue', async () => {
    mockFetch({ 'GET /api/browser/runs/r1': () => run({ status: 'stalled', final: 'I am not making progress (x). Tried so far: browser_snapshot x3.' }) });
    renderWithClient(<BrowserCard runId="r1" />);
    expect(await screen.findByText(/I got stuck and stopped instead of going in circles/)).toBeInTheDocument();
    expect(screen.getByText(/Tried so far: browser_snapshot x3/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Continue' })).toBeInTheDocument();
    expect(screen.getByText('Lets me try again with a fresh batch of steps.')).toBeInTheDocument();
  });

  it('an out-of-steps run explains that Continue allows one more batch', async () => {
    mockFetch({ 'GET /api/browser/runs/r1': () => run({ status: 'max_steps', final: 'Step budget reached (25 actions). Press Continue to allow more.' }) });
    renderWithClient(<BrowserCard runId="r1" />);
    expect(await screen.findByText('Allows one more batch of steps.')).toBeInTheDocument();
  });

  it('a failed run says so', async () => {
    mockFetch({ 'GET /api/browser/runs/r1': () => run({ status: 'error', final: 'The browser run failed unexpectedly.' }) });
    renderWithClient(<BrowserCard runId="r1" />);
    expect(await screen.findByText('Something went wrong and the run stopped.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Continue' })).toBeNull();
  });

  it('a finished run shows no status sentence and no Continue', async () => {
    mockFetch({ 'GET /api/browser/runs/r1': () => run({ status: 'done' }) });
    renderWithClient(<BrowserCard runId="r1" />);
    expect(await screen.findByText('It costs $19.99')).toBeInTheDocument();
    expect(screen.queryByText('Finished.')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Continue' })).toBeNull();
  });
});

describe('BrowserCard counters (PB-21, PB-06)', () => {
  it('shows the whole run actions and approvals, and the sites allowed for this run', async () => {
    mockFetch({ 'GET /api/browser/runs/r1': () => run({ steps: 12, approvals: 1, cycles: 3, allowed_domains: ['shop.example.com'] }) });
    renderWithClient(<BrowserCard runId="r1" />);
    expect(await screen.findByText(/12 actions · 1 approval$/)).toBeInTheDocument();
    expect(screen.getByText(/allowed: shop\.example\.com/)).toBeInTheDocument();
  });

  it('says "1 action" and hides the approval part when nobody was asked', async () => {
    mockFetch({ 'GET /api/browser/runs/r1': () => run({ steps: 1, approvals: 0 }) });
    renderWithClient(<BrowserCard runId="r1" />);
    expect(await screen.findByText('1 action')).toBeInTheDocument();
    expect(screen.queryByText(/allowed:/)).toBeNull();
  });

  it('an out-of-steps run offers Continue and says why it stopped', async () => {
    mockFetch({ 'GET /api/browser/runs/r1': () => run({ status: 'max_steps', final: 'Step budget reached (25 actions). Press Continue to allow more.' }) });
    renderWithClient(<BrowserCard runId="r1" />);
    expect(await screen.findByText(/Step budget reached \(25 actions\)/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Continue' })).toBeInTheDocument();
  });
});

describe('BrowserCard approvals (PB-08, PB-09)', () => {
  const first = {
    id: 'rv1', created: 'x', expires: '2999-01-01T00:00:00Z', status: 'pending', tool: 'browser_click',
    risk: 'WRITE_LOCAL', task_id: null, account: '', args: { ref: 'e5' }, version: 1, summary: 'click the Deals link',
    provenance: {}, reason: "first 'interact' use of shop.example.com", domain: 'shop.example.com', allow_domain_offer: true,
  };

  it('a first-interaction review offers to allow the site, and the choice reaches the server', async () => {
    useUi.setState({ toasts: [] });
    const calls = mockFetch({
      'GET /api/browser/runs/r1': () => run({ status: 'awaiting_review', review_id: 'rv1', final: '' }),
      'GET /api/reviews/rv1': () => first,
      'POST /api/reviews/rv1/decide': () => ({ status: 'ok', reason: '', error_code: null, receipt_id: null, granted_domain: 'shop.example.com' }),
      'POST /api/browser/runs/r1/resume': () => run({ status: 'running' }),
    });
    renderWithClient(<BrowserCard runId="r1" />);
    await userEvent.click(await screen.findByRole('button', { name: 'Approve and allow shop.example.com' }));
    const decide = calls.find((c) => c.method === 'POST' && c.url.endsWith('/reviews/rv1/decide'));
    expect(decide?.body).toEqual({ approve: true, version: 1, allow_domain: true });
  });

  it('a 409 from the follow-up resume (the server already resumed the run) does not show an error', async () => {
    useUi.setState({ toasts: [] });
    mockFetch({
      'GET /api/browser/runs/r1': () => run({ status: 'awaiting_review', review_id: 'rv1', final: '' }),
      'GET /api/reviews/rv1': () => first,
      'POST /api/reviews/rv1/decide': () => ({ status: 'ok', reason: '', error_code: null, receipt_id: null }),
      'POST /api/browser/runs/r1/resume': () =>
        new Response(JSON.stringify({ error: { code: 'CONFLICT', message: 'run is running', hint: '', cid: 'x' } }), { status: 409, headers: { 'Content-Type': 'application/json' } }),
    });
    renderWithClient(<BrowserCard runId="r1" />);
    await userEvent.click(await screen.findByRole('button', { name: 'Approve once' }));
    await new Promise((r) => setTimeout(r, 50));
    expect(useUi.getState().toasts.some((t) => t.title === 'Could not continue')).toBe(false);
  });

  it('any other resume failure is still shown', async () => {
    useUi.setState({ toasts: [] });
    mockFetch({
      'GET /api/browser/runs/r1': () => run({ status: 'awaiting_review', review_id: 'rv1', final: '' }),
      'GET /api/reviews/rv1': () => first,
      'POST /api/reviews/rv1/decide': () => ({ status: 'ok', reason: '', error_code: null, receipt_id: null }),
      'POST /api/browser/runs/r1/resume': () =>
        new Response(JSON.stringify({ error: { code: 'INTERNAL', message: 'boom', hint: '', cid: 'x' } }), { status: 500, headers: { 'Content-Type': 'application/json' } }),
    });
    renderWithClient(<BrowserCard runId="r1" />);
    await userEvent.click(await screen.findByRole('button', { name: 'Approve once' }));
    await vi.waitFor(() => expect(useUi.getState().toasts.some((t) => t.title === 'Could not continue')).toBe(true));
  });
});

describe('BrowserConsole', () => {
  it('without control it does not send input and the address is disabled', async () => {
    const calls = mockFetch({});
    renderWithClient(<BrowserConsole sessionId="s1" control={false} url="https://a.example" />);
    expect(screen.getByRole('textbox', { name: 'Address' })).toBeDisabled();
    screen.getByRole('application', { name: 'Browser view' }).focus();
    await userEvent.keyboard('abc');
    expect(calls.filter((c) => c.url.includes('/input'))).toHaveLength(0);
  });

  it('with control, typing and special keys are forwarded to the page', async () => {
    const calls = mockFetch({ 'POST /api/browser/sessions/s1/input': () => ({ id: 's1' }) });
    renderWithClient(<BrowserConsole sessionId="s1" control url="https://a.example" />);
    screen.getByRole('application', { name: 'Browser view' }).focus();
    await userEvent.keyboard('a{Enter}');
    const bodies = calls.filter((c) => c.url.includes('/input')).map((c) => c.body);
    expect(bodies).toEqual([
      { kind: 'text', text: 'a' },
      { kind: 'key', key: 'Enter' },
    ]);
    expect(screen.getByText(/You are in control/)).toBeInTheDocument();
  });
});

describe('BrowserCard auto-open (BF-F4)', () => {
  it('opens the live view on the right once when a chat run gets its session, not again after it is closed', async () => {
    mockFetch({ 'GET /api/browser/runs/r9': () => run({ id: 'r9', status: 'running', session_id: 's9', final: '' }) });
    const spy = vi.fn();
    useUi.setState({ openCompanion: spy });
    renderWithClient(<BrowserCard runId="r9" autoOpen />);
    await screen.findByText('find the price');
    expect(spy).toHaveBeenCalledTimes(1);
    expect(spy.mock.calls[0]![0]).toMatchObject({ kind: 'browser', id: 's9' });
    await new Promise((r) => setTimeout(r, 60));   // later renders of the same run do not reopen it
    expect(spy).toHaveBeenCalledTimes(1);
  });

  it('does not open anything without autoOpen (the Runs drawer lists many runs)', async () => {
    mockFetch({ 'GET /api/browser/runs/r8': () => run({ id: 'r8', status: 'running', session_id: 's8', final: '' }) });
    const spy = vi.fn();
    useUi.setState({ openCompanion: spy });
    renderWithClient(<BrowserCard runId="r8" />);
    await screen.findByText('find the price');
    expect(spy).not.toHaveBeenCalled();
  });
});
