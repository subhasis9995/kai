import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { mockFetch, renderWithClient } from '@/test/utils';
import { useUi } from '@/store/ui';
import { GardenPage } from './Garden';

const navigate = vi.fn();
vi.mock('@tanstack/react-router', async (orig) => ({ ...(await orig<Record<string, unknown>>()), useNavigate: () => navigate }));

afterEach(() => vi.unstubAllGlobals());

const item = (kind: string, name: string, extra = {}) => ({
  kind, name, title: name, description: `${name} does things`, status: 'active', version: 1, uses: 4, success_rate: 0.75, last_used: '', risk: 'READ',
  origin: 'chat', created_at: '', staged: false, weak: false, carries: [], carried_by: [], works_in: [], tools: [], ...extra,
});
const GARDEN = {
  agents: [
    item('agent', 'sceptic', { status: 'draft', carries: ['cite-sources'], tools: ['web_search'], works_in: ['research team'] }),
    item('agent', 'reviewer', { origin: 'built-in', works_in: ['build team', 'build: review'] }),
  ],
  skills: [item('skill', 'cite-sources', { carried_by: ['sceptic'] }), item('skill', 'tax-rules', { weak: true, uses: 6, success_rate: 0.33 })],
};
const card = async (n: string) => (await screen.findAllByRole('button', { name: new RegExp(n) })).find((b) => b.hasAttribute('aria-pressed') && b.className.includes('rounded-2xl border'))!;
const REVIEW_OK = (name: string, extra = {}) => ({ name, ok: true, max_risk: 'READ', verified: true, findings: [], status: 'draft', staged: false, ...extra });
const tab = (n: string) => screen.findByRole('tab', { name: n });
const cell = (id: string, extra = {}) => ({ role_id: id, min: 1, max: 1, title: id, exists: true, status: 'active', ...extra });

const INSPECT = (name: string) => ({
  name, title: name, description: '', status: 'draft', persona: 'You doubt. {task}', deliverable: 'doubts', tier: 'H1', risk_ceiling: 'READ', max_steps: 10, max_cost_usd: 0.3, examples: [], negative_phrases: [],
  pattern: 'single', rounds: 1, pattern_info: { id: 'single', label: 'Works alone', hint: 'One agent.', lead: '', member: '', min: 0 }, layout: [[{ id: name, role: 'lead' }]], members: [], skills: [], tools: [],
  max_risk: 'READ', estimated_cost_usd: 0.15, agents_in_run: 1, findings: [], ok: true, text: '',
});

function routes(extra = {}) {
  return {
    'GET /api/garden': () => GARDEN,
    'GET /api/agent-pipelines': () => ({ teams: [{ name: 'research', description: 'Research', when_to_use: '', examples: [], shape: 'fanout_join', caps: {}, rounds: null, note: '',
      columns: [[cell('researcher', { min: 3, max: 5 })], [cell('synthesizer', { exists: false })]] }], build: [{ phase: 'review', role_id: 'reviewer', exists: true }] }),
    'GET /api/agents/sceptic/inspect': () => INSPECT('sceptic'),
    'GET /api/agents/sceptic': () => ({ name: 'sceptic', status: 'draft', text: 'sceptic file text' }),
    'GET /api/skills/cite-sources': () => ({ name: 'cite-sources', text: 'skill file text', status: 'active' }),
    'POST /api/agents/sceptic/review': () => REVIEW_OK('sceptic'),
    ...extra,
  };
}

test('shows everything, colour-keyed by where it came from, and flags drafts and failing items', async () => {
  mockFetch(routes());
  renderWithClient(<GardenPage />);
  expect(await card('sceptic')).toBeInTheDocument();
  expect(screen.getByText(/seedling · draft/)).toBeInTheDocument();
  expect(screen.getByText('often fails')).toBeInTheDocument();
  expect(screen.queryByRole('group', { name: 'Filter' })).toBeNull();            // no filter: all is shown
  expect(screen.getByRole('list', { name: 'Colour key' })).toHaveTextContent('made in chat');
  expect(screen.getByText(/Waiting for you:/)).toHaveTextContent('Waiting for you: sceptic');
  expect(await card('reviewer')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /sceptic \(/ })).toBeNull();
});

test('an agent shows the skills it carries and where it works; a skill links back to its agents', async () => {
  mockFetch(routes());
  renderWithClient(<GardenPage />);
  await userEvent.click(await card('sceptic'));
  const detail = await screen.findByLabelText('agent sceptic');
  await userEvent.click(within(detail).getByRole('tab', { name: 'File' }));
  expect(detail).toHaveTextContent('Carries skills · cite-sources');
  expect(detail).toHaveTextContent('Works in · research team');
  await userEvent.click(screen.getAllByRole('button', { name: 'cite-sources' })[0]!);
  const skill = await screen.findByLabelText('skill cite-sources');
  expect(skill).toHaveTextContent('Carried by agents · sceptic');
});

test('review and dry run work for agents and for skills, on the Check tab', async () => {
  const calls = mockFetch(routes({
    'POST /api/agents/sceptic/review': () => ({ name: 'sceptic', ok: false, max_risk: 'READ', verified: null, staged: false, status: 'draft', findings: [{ level: 'error', code: 'INJECTION', message: 'bad' }] }),
    'POST /api/agents/sceptic/trial': () => ({ name: 'sceptic', passed: true, text: 'would call web_search' }),
    'POST /api/skills/tax-rules/review': () => REVIEW_OK('tax-rules', { status: 'active', findings: [{ level: 'warning', code: 'OVERLAP', message: 'similar to another skill' }] }),
    'POST /api/skills/tax-rules/trial': () => ({ name: 'tax-rules', passed: false, text: 'did not call a tool' }),
  }));
  renderWithClient(<GardenPage />);
  await userEvent.click(await card('sceptic'));
  await userEvent.click(await tab('Check'));
  await userEvent.click(await screen.findByRole('button', { name: 'Review this agent' }));
  expect(await screen.findByText('INJECTION')).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText('Task for sceptic'), 'doubt this');
  await userEvent.click(screen.getByRole('button', { name: 'Try (dry run)' }));
  expect(await screen.findByLabelText('Trial result')).toHaveTextContent('Trial passed.');
  expect(calls.find((c) => c.url.endsWith('/api/agents/sceptic/trial'))?.body).toEqual({ request: 'doubt this' });
  await userEvent.click(await card('tax-rules'));
  await userEvent.click(await tab('Check'));
  await userEvent.click(await screen.findByRole('button', { name: 'Review this skill' }));
  expect(await screen.findByText('OVERLAP')).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText('Task for tax-rules'), 'file my taxes');
  await userEvent.click(screen.getByRole('button', { name: 'Try (dry run)' }));
  expect(await screen.findByLabelText('Trial result')).toHaveTextContent('Trial did not pass.');
  expect(calls.some((c) => c.url.endsWith('/api/skills/tax-rules/trial'))).toBe(true);
});

test('the Map tab draws the teams and opening a role selects that agent in the roster', async () => {
  mockFetch(routes());
  renderWithClient(<GardenPage />);
  await userEvent.click(await screen.findByRole('tab', { name: 'Map' }));
  expect(await screen.findByText('research team')).toBeInTheDocument();
  expect(screen.getByText('3–5')).toBeInTheDocument();
  expect(screen.getByLabelText('Open agent synthesizer')).toHaveTextContent('agent file is missing');
  await userEvent.click(screen.getByLabelText('Open agent reviewer (phase review)'));
  expect(await screen.findByLabelText('agent reviewer')).toBeInTheDocument();
});

test('Use in chat tags the item and opens the chat; a draft cannot be used', async () => {
  mockFetch(routes());
  navigate.mockClear();
  useUi.getState().setPendingTag(null);
  renderWithClient(<GardenPage />);
  await userEvent.click(await card('sceptic'));
  expect(screen.queryByRole('button', { name: /Use in chat/ })).toBeNull();
  expect(screen.getByText(/Approve it before it can be used in chat/)).toBeInTheDocument();
  await userEvent.click(await card('reviewer'));
  await userEvent.click(screen.getByRole('button', { name: /Use in chat/ }));
  expect(useUi.getState().pendingTag).toEqual({ kind: 'agent', name: 'reviewer' });
  expect(navigate).toHaveBeenCalledWith({ to: '/chat' });
});

const RUNS = { runs: [
  { id: 'tr_1', kind: 'agent', name: 'reviewer', task: 'check my plan', output: 'Two high findings.', status: 'done', cost_usd: 0.012, at: '2026-12-04T10:00:00Z', session: 's1', message_id: 7 },
  { id: 'm3', kind: 'skill', name: 'cite-sources', task: 'check this claim', output: '', status: 'waiting', cost_usd: 0, at: '2026-12-04T09:00:00Z', session: 's2', message_id: null },
] };

test('an item shows its last runs: the task, the answer on demand, thumbs on the answer, and a way back to the chat', async () => {
  const calls = mockFetch(routes({ 'GET /api/garden/runs': () => ({ runs: [RUNS.runs[0]] }), 'GET /api/feedback': () => ({}) }));
  navigate.mockClear();
  renderWithClient(<GardenPage />);
  await userEvent.click(await card('sceptic'));
  await userEvent.click(await tab('Activity'));
  const run = await screen.findByLabelText('Run of reviewer');
  expect(run).toHaveTextContent('check my plan');
  expect(screen.queryByLabelText('Answer')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: 'Show the answer' }));
  expect(screen.getByLabelText('Answer')).toHaveTextContent('Two high findings.');
  expect(screen.getByRole('group', { name: 'Feedback' })).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Open chat' }));
  expect(navigate).toHaveBeenCalledWith({ to: '/chat/$sid', params: { sid: 's1' } });
  expect(calls.some((c) => c.url.includes('/api/garden/runs?kind=agent&name=sceptic'))).toBe(true);
});

test('the Runs tab lists every run with the item it belongs to; an unanswered one says so', async () => {
  mockFetch(routes({ 'GET /api/garden/runs': () => RUNS, 'GET /api/feedback': () => ({}) }));
  renderWithClient(<GardenPage />);
  await userEvent.click(await screen.findByRole('tab', { name: 'Runs' }));
  expect(await screen.findByText('agent reviewer')).toBeInTheDocument();
  expect(screen.getByText('skill cite-sources')).toBeInTheDocument();
  expect(screen.getByText('No answer yet.')).toBeInTheDocument();
});

// ------------------------------------------------------------------ PG-04: make and mend
test('new agent: the builder opens, Claude can draft it from a sentence, and nothing goes live by itself', async () => {
  const calls = mockFetch(routes({
    'GET /api/agent-builder/options': () => ({ tools: [], skills: [], agents: [], risks: ['READ'], tiers: ['H1'], patterns: [{ id: 'single', label: 'Works alone', hint: 'One agent.', lead: '', member: '', min: 0 }] }),
    'POST /api/agent-builder/preview': () => ({ ...INSPECT('sceptic'), status: 'unsaved' }),
    'POST /api/agent-builder/suggest': () => ({ form: { name: 'sceptic', title: 'Sceptic', description: '', persona: 'x {task}', deliverable: 'x', tools: [], skills: [], risk_ceiling: 'READ', tier: 'H1', pattern: 'single', members: [], rounds: 1, examples: ['a b', 'c d'] }, view: INSPECT('sceptic') }),
  }));
  renderWithClient(<GardenPage />);
  await userEvent.click(await screen.findByRole('button', { name: 'New agent' }));
  await userEvent.type(await screen.findByLabelText('Describe the agent for Claude'), 'an agent that doubts claims');
  await userEvent.click(screen.getByRole('button', { name: /Fill in the form/ }));
  expect(await screen.findByLabelText('Name')).toHaveValue('sceptic');
  expect(calls.find((c) => c.url.endsWith('/suggest'))?.body).toMatchObject({ request: 'an agent that doubts claims' });
  expect(calls.some((c) => c.url.includes('/approve'))).toBe(false);
});

test('a skill is drafted through the skill endpoint, and a missing capability is explained instead of drafted', async () => {
  const calls = mockFetch(routes({ 'POST /api/skills/author': () => ({ kind: 'need', message: 'That needs a browser tool Kai does not have.' }) }));
  renderWithClient(<GardenPage />);
  await userEvent.click(await screen.findByRole('button', { name: 'New skill' }));
  await userEvent.type(screen.getByLabelText('What should it do?'), 'fill tax forms');
  await userEvent.click(screen.getByRole('button', { name: 'Draft with Claude' }));
  expect(await screen.findByRole('status', { name: 'Draft result' })).toHaveTextContent('needs a browser tool');
  expect(calls.some((c) => c.url.endsWith('/api/skills/author'))).toBe(true);
});

test('a draft is approved or discarded by a person click, and the waiting strip no longer sends you to chat', async () => {
  const calls = mockFetch(routes({
    'POST /api/agents/sceptic/approve': () => ({ message: 'sceptic is live.' }),
    'POST /api/agents/sceptic/discard': () => ({ message: 'discarded' }),
  }));
  renderWithClient(<GardenPage />);
  expect(await screen.findByRole('status')).not.toHaveTextContent(/in chat with/);
  await userEvent.click(await card('sceptic'));
  await userEvent.click(await screen.findByRole('button', { name: 'Approve and make live' }));
  expect(calls.some((c) => c.url.endsWith('/api/agents/sceptic/approve'))).toBe(true);
  await userEvent.click(screen.getByRole('button', { name: 'Discard the draft' }));
  expect(calls.some((c) => c.url.endsWith('/api/agents/sceptic/discard'))).toBe(true);
});

test('a staged change on a live item is shown before it is approved', async () => {
  mockFetch(routes({
    'GET /api/garden': () => ({ agents: [], skills: [item('skill', 'cite-sources', { staged: true })] }),
    'GET /api/garden/pending': () => ({ text: 'Staged line.' }),
    'POST /api/skills/cite-sources/approve': () => ({ message: 'ok' }),
  }));
  renderWithClient(<GardenPage />);
  await userEvent.click(await card('cite-sources'));
  expect(await screen.findByLabelText('Change waiting for approval')).toHaveTextContent('Staged line.');
  expect(screen.getByRole('button', { name: 'Approve the change' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Discard the change' })).toBeInTheDocument();
});

test('change with Claude sends the wish to revise and says the change waits for approval', async () => {
  const calls = mockFetch(routes({ 'POST /api/skills/cite-sources/revise': () => ({ kind: 'staged', name: 'cite-sources', passed: true, text: 'Staged a change.' }) }));
  renderWithClient(<GardenPage />);
  await userEvent.click(await card('cite-sources'));
  await userEvent.click(await tab('Change'));
  await userEvent.type(await screen.findByLabelText('What should change?'), 'also cite dates');
  await userEvent.click(screen.getByRole('button', { name: 'Change with Claude' }));
  expect(await screen.findByRole('status', { name: 'Change result' })).toHaveTextContent('Staged a change.');
  expect(calls.find((c) => c.url.endsWith('/api/skills/cite-sources/revise'))?.body).toEqual({ request: 'also cite dates' });
});

test('deleting asks first, then moves it to the trash, and the trash can bring it back', async () => {
  const calls = mockFetch(routes({
    'DELETE /api/skills/cite-sources': () => ({ message: 'moved to trash' }),
    'GET /api/agent-trash': () => ({ trash: [] }),
    'GET /api/skill-trash': () => ({ trash: [{ name: 'old-skill', description: 'gone but not lost' }] }),
    'POST /api/skills/old-skill/restore': () => ({ message: 'restored' }),
  }));
  renderWithClient(<GardenPage />);
  await userEvent.click(await card('cite-sources'));
  await userEvent.click(await tab('Change'));
  await userEvent.click(await screen.findByRole('button', { name: 'Delete' }));
  expect(calls.some((c) => c.method === 'DELETE')).toBe(false);
  await userEvent.click(screen.getByRole('button', { name: 'Yes, move to trash' }));
  expect(calls.some((c) => c.method === 'DELETE' && c.url.endsWith('/api/skills/cite-sources'))).toBe(true);
  await userEvent.click(screen.getByRole('button', { name: 'Trash' }));
  expect(await screen.findByText('old-skill')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Restore old-skill' }));
  expect(calls.some((c) => c.url.endsWith('/api/skills/old-skill/restore'))).toBe(true);
});

test('a built-in item cannot be deleted: there is no Delete button, only the reason', async () => {
  mockFetch(routes());
  renderWithClient(<GardenPage />);
  await userEvent.click(await card('reviewer'));
  await screen.findByLabelText('agent reviewer');
  await userEvent.click(await tab('Change'));
  expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull();
  expect(screen.getByText(/cannot be deleted/)).toBeInTheDocument();
});

// ------------------------------------------------------------------ PG-06 / PG-07: a window-fit screen and the gaps
test('the page fits the window: the list and the detail scroll on their own and the first item is already open', async () => {
  mockFetch(routes());
  renderWithClient(<GardenPage />);
  expect(await screen.findByLabelText('agent sceptic')).toBeInTheDocument();
  expect(screen.getByTestId('garden-list').className).toContain('overflow-y-auto');
  expect(screen.getByTestId('garden-detail').className).toContain('overflow-hidden');
  expect(screen.getByRole('heading', { level: 1, name: 'Garden' }).closest('div[class*="h-full"]')).not.toBeNull();
});

test('before a draft is approved the page shows what the checks found', async () => {
  mockFetch(routes({ 'POST /api/agents/sceptic/review': () => REVIEW_OK('sceptic', { ok: false, verified: false, findings: [{ level: 'error', code: 'INJECTION', message: 'bad' }] }) }));
  renderWithClient(<GardenPage />);
  const summary = await screen.findByLabelText('Checks summary');
  expect(summary).toHaveTextContent('1 problem found');
  expect(summary).toHaveTextContent('changed since verified');
  await userEvent.click(screen.getByRole('button', { name: 'See the review' }));
  expect(await screen.findByRole('button', { name: 'Review this agent' })).toBeInTheDocument();
});

test('a skill shows its versions and can go back to an older one; a live skill can be paused', async () => {
  const calls = mockFetch(routes({
    'GET /api/skills/cite-sources/versions': () => ({ versions: [{ version: 1, hash: 'a', is_current: false }, { version: 2, hash: 'b', is_current: true }] }),
    'POST /api/skills/cite-sources/rollback': () => ({ ok: true }),
    'POST /api/skills/cite-sources/disable': () => ({ ok: true }),
  }));
  renderWithClient(<GardenPage />);
  await userEvent.click(await card('cite-sources'));
  await userEvent.click(await tab('Change'));
  const list = await screen.findByLabelText('Versions');
  expect(list).toHaveTextContent('v2');
  await userEvent.click(screen.getByRole('button', { name: 'Go back to v1' }));
  expect(calls.find((c) => c.url.endsWith('/api/skills/cite-sources/rollback'))?.body).toEqual({ target_version: 1 });
  await userEvent.click(screen.getByRole('button', { name: 'Pause' }));
  expect(calls.some((c) => c.url.endsWith('/api/skills/cite-sources/disable'))).toBe(true);
});

test('status filter chips filter the roster, weak items show Improve nudge, and cards show risk and date', async () => {
  mockFetch(routes({
    'GET /api/garden': () => ({
      agents: [item('agent', 'sceptic', { status: 'draft', risk: 'WRITE_LOCAL', created_at: '2026-12-03T10:00:00Z' })],
      skills: [item('skill', 'tax-rules', { status: 'active', weak: true, uses: 6, success_rate: 0.33, staged: true })],
    }),
  }));
  renderWithClient(<GardenPage />);
  const scepticCard = await card('sceptic');
  expect(scepticCard).toHaveTextContent('WRITE_LOCAL');
  expect(scepticCard).toHaveTextContent(/made in chat, Dec 3|made in chat, 3 Dec/);
  expect(await card('tax-rules')).toHaveTextContent('Improve');

  const statusGroup = screen.getByRole('group', { name: 'Status filter' });
  await userEvent.click(within(statusGroup).getByRole('button', { name: 'Live' }));
  expect(within(screen.getByTestId('garden-list')).queryByRole('button', { name: /sceptic/ })).toBeNull();
  expect(await card('tax-rules')).toBeInTheDocument();

  await userEvent.click(within(statusGroup).getByRole('button', { name: 'Draft' }));
  expect(await card('sceptic')).toBeInTheDocument();
});

test('the Map tab shows carried skill dots under agents', async () => {
  mockFetch(routes({
    'GET /api/agent-pipelines': () => ({
      teams: [{ name: 'research', description: 'Research', when_to_use: '', examples: [], shape: 'fanout_join', caps: {}, rounds: null, note: '',
        columns: [[cell('sceptic')], [cell('reviewer')]] }],
      build: [{ phase: 'review', role_id: 'sceptic', exists: true }],
    }),
  }));
  renderWithClient(<GardenPage />);
  await userEvent.click(await screen.findByRole('tab', { name: 'Map' }));
  const dots = await screen.findAllByLabelText('Carries skills: cite-sources');
  expect(dots.length).toBeGreaterThanOrEqual(2);
});

test('the Runs tab filters by item and Improve this opens the Change tab with the task prefilled', async () => {
  mockFetch(routes({ 'GET /api/garden/runs': () => RUNS, 'GET /api/feedback': () => ({}) }));
  renderWithClient(<GardenPage />);
  await userEvent.click(await screen.findByRole('tab', { name: 'Runs' }));
  const filter = await screen.findByLabelText('Filter runs by item');
  await userEvent.selectOptions(filter, 'skill:cite-sources');
  expect(screen.queryByText('agent reviewer')).toBeNull();
  expect(screen.getByText('skill cite-sources')).toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', { name: 'Improve this' }));
  expect(await screen.findByLabelText('skill cite-sources')).toBeInTheDocument();
  expect(await screen.findByLabelText('What should change?')).toHaveValue('Improve how it handled: check this claim');
});
