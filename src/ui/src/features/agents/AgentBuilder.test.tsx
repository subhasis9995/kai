import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { mockFetch, renderWithClient } from '@/test/utils';
import type { AgentView, BuilderOptions } from '@/api/agentBuilderHooks';
import { AgentAnatomy } from './AgentAnatomy';
import { AgentBuilder } from './AgentBuilder';

afterEach(() => vi.unstubAllGlobals());

const OPTIONS: BuilderOptions = {
  tools: [
    { name: 'web_search', kind: 'tool', risk: 'READ', description: 'search the web', healthy: true, reason: '' },
    { name: 'file_write', kind: 'tool', risk: 'WRITE_LOCAL', description: 'write a file', healthy: true, reason: '' },
  ],
  skills: [{ name: 'summarise', description: 'summarise a page', tools: ['web_search'], healthy: true, risk: 'READ' }],
  agents: [
    { name: 'critic', title: 'Critic', description: 'reviews work', status: 'active', pattern: 'single', members: [], risk_ceiling: 'READ' },
    { name: 'writer', title: 'Writer', description: 'writes text', status: 'active', pattern: 'single', members: [], risk_ceiling: 'READ' },
  ],
  risks: ['READ', 'WRITE_LOCAL'], tiers: ['L', 'H1'],
  patterns: [
    { id: 'single', label: 'Works alone', hint: 'One agent.', lead: '', member: '', min: 0 },
    { id: 'sequential', label: 'Sequential', hint: 'A chain.', lead: '', member: 'step', min: 1 },
    { id: 'critique', label: 'Critique loop', hint: 'Draft and review.', lead: '', member: 'critic', min: 1 },
  ],
};

function view(over: Partial<AgentView> = {}): AgentView {
  return {
    name: 'boss', title: 'Boss', description: 'leads', status: 'unsaved', persona: 'You lead. {task}', deliverable: 'a brief', tier: 'H1', risk_ceiling: 'READ', max_steps: 10, max_cost_usd: 0.3,
    examples: ['lead', 'lead more'], negative_phrases: [], pattern: 'sequential', rounds: 1,
    pattern_info: { id: 'sequential', label: 'Sequential', hint: 'A chain.', lead: '', member: 'step', min: 1 },
    layout: [[{ id: 'critic', role: 'step' }], [{ id: 'boss', role: 'lead' }]],
    members: [{ id: 'critic', exists: true, title: 'Critic', description: 'reviews work', status: 'active', pattern: 'single', risk_ceiling: 'READ', tools: [], skills: [], has_members: false }],
    skills: [{ name: 'summarise', exists: true, healthy: true, description: 'summarise a page', body: 'STEP ONE: read the page', tools: ['web_search'] }],
    tools: [{ name: 'web_search', exists: true, risk: 'READ', description: 'search the web', healthy: true, reason: '', available: true, via: ['agent', 'skill:summarise'] }],
    max_risk: 'READ', estimated_cost_usd: 0.6, agents_in_run: 2, findings: [], ok: true, text: '', ...over,
  };
}

test('the builder previews the run as you type and saves a draft with the form you built', async () => {
  const calls = mockFetch({
    'GET /api/agent-builder/options': () => OPTIONS,
    'POST /api/agent-builder/preview': (_u, init) => {
      const f = JSON.parse(String(init?.body)).form;
      return view({ pattern: f.pattern, members: f.members.map((m: string) => ({ ...view().members[0], id: m })) });
    },
    'POST /api/agents/compose': () => ({ kind: 'drafted', name: 'boss', findings: [] }),
  });
  const saved = vi.fn();
  renderWithClient(<AgentBuilder onClose={() => {}} onSaved={saved} />);
  await screen.findByRole('radiogroup', { name: /works with other agents/i });
  const save = screen.getByRole('button', { name: 'Save as draft' });
  expect(save).toBeDisabled();                                   // nothing named yet

  await userEvent.click(screen.getByRole('tab', { name: /Configure/ }));
  await userEvent.type(screen.getByLabelText('Name'), 'boss');
  await userEvent.type(screen.getByLabelText('Phrases that should pick it'), 'lead research{enter}run a team');
  await userEvent.click(screen.getByRole('button', { name: /Its brief/ }));
  await userEvent.type(screen.getByLabelText('Hands back'), 'a brief');
  await userEvent.click(screen.getByRole('button', { name: /^Skills/ }));
  await userEvent.click(screen.getByRole('checkbox', { name: 'Skill summarise' }));
  await userEvent.click(screen.getByRole('button', { name: /^Tool access/ }));
  await userEvent.click(screen.getByRole('checkbox', { name: 'Tool web_search' }));
  expect(screen.getByText(/also from summarise/)).toBeInTheDocument();     // the tool the skill brings is shown on the tool

  await userEvent.click(screen.getByRole('radio', { name: /Sequential/ }));
  await userEvent.selectOptions(screen.getByLabelText('Add an agent to call'), 'critic');
  await userEvent.click(screen.getByRole('button', { name: /Add/ }));
  expect(await screen.findByRole('list', { name: 'Agents it calls' })).toHaveTextContent('Critic');

  const graph = await screen.findByLabelText('Run diagram');
  await waitFor(() => expect(within(graph).getByLabelText('This agent')).toBeInTheDocument());
  await waitFor(() => expect(screen.getByRole('button', { name: 'Save as draft' })).toBeEnabled());
  await userEvent.click(screen.getByRole('button', { name: 'Save as draft' }));
  await waitFor(() => expect(saved).toHaveBeenCalledWith('boss'));
  const body = calls.find((c) => c.url.endsWith('/api/agents/compose'))?.body as { form: Record<string, unknown> };
  expect(body.form).toMatchObject({ name: 'boss', pattern: 'sequential', members: ['critic'], skills: ['summarise'], tools: ['web_search'], examples: ['lead research', 'run a team'] });
});

test('Describe fills the Configure form through Claude, and Test runs a dry run without saving', async () => {
  const calls = mockFetch({
    'GET /api/agent-builder/options': () => OPTIONS,
    'POST /api/agent-builder/preview': () => view(),
    'POST /api/agent-builder/suggest': () => ({ form: { name: 'sceptic', title: 'Sceptic', description: 'doubts claims', persona: 'You doubt. {task}', deliverable: 'doubts', tools: ['web_search'], skills: [], risk_ceiling: 'READ', tier: 'H1', pattern: 'critique', members: ['critic'], rounds: 2, examples: ['doubt this', 'check this claim'] }, view: view() }),
    'POST /api/agent-builder/try': () => ({ passed: true, status: 'done', final: 'It found two weak claims.', notes: '', steps: [{ tool: 'web_search', status: 'ok', dry: true }] }),
  });
  renderWithClient(<AgentBuilder onClose={() => {}} onSaved={() => {}} />);
  await userEvent.type(await screen.findByLabelText('Describe the agent for Claude'), 'a sceptic that checks claims');
  await userEvent.click(screen.getByRole('button', { name: /Fill in the form/ }));
  expect(await screen.findByLabelText('Name')).toHaveValue('sceptic');            // the Configure tab shows what Claude filled
  expect(screen.getByRole('radio', { name: /Critique loop/ })).toHaveAttribute('aria-checked', 'true');
  expect(calls.find((c) => c.url.endsWith('/suggest'))?.body).toMatchObject({ request: 'a sceptic that checks claims' });
  await userEvent.type(screen.getByLabelText('Try it on a task'), 'check that cats are liquid');
  await waitFor(() => expect(screen.getByRole('button', { name: /Run a dry test/ })).toBeEnabled());
  await userEvent.click(screen.getByRole('button', { name: /Run a dry test/ }));
  expect(await screen.findByLabelText('Test result')).toHaveTextContent('It found two weak claims.');
  expect(calls.some((c) => c.url.endsWith('/api/agents/compose'))).toBe(false);
});

test('a pattern that needs agents blocks saving until they are chosen, and an unknown agent is shown as missing', async () => {
  mockFetch({
    'GET /api/agent-builder/options': () => OPTIONS,
    'POST /api/agent-builder/preview': () => view({ ok: false, members: [], layout: [[{ id: 'boss', role: 'lead' }]], findings: [{ level: 'error', code: 'MEMBERS_FEW', message: 'Sequential needs at least 1 agent(s) to call, got 0' }] }),
  });
  renderWithClient(<AgentBuilder initial={{ name: 'boss', title: 'Boss', description: '', persona: 'x {task}', deliverable: 'x', tools: ['web_search'], skills: [], risk_ceiling: 'READ', tier: 'H1', pattern: 'sequential', members: ['ghost'], rounds: 1, examples: ['a b', 'c d'] }} onClose={() => {}} onSaved={() => {}} />);
  await userEvent.click(await screen.findByRole('tab', { name: /Checks/ }));
  expect(await screen.findByText('Sequential needs at least 1 agent(s) to call, got 0')).toBeInTheDocument();
  expect(screen.getByText('missing')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Save as draft' })).toBeDisabled();
});

test('the review shows skills with their text, tools with risk and source, the agents it calls, and what a staged change does', async () => {
  const v = view({
    status: 'active', staged: true, verified: true, tools: [
      { name: 'file_write', exists: true, risk: 'WRITE_LOCAL', description: 'write a file', healthy: true, reason: '', available: true, via: ['agent'] },
      { name: 'web_search', exists: true, risk: 'READ', description: 'search the web', healthy: true, reason: '', available: true, via: ['skill:summarise'] },
    ],
    changes: { tools_added: ['file_write'], tools_removed: [], skills_added: [], skills_removed: [], members_added: ['critic'], members_removed: ['writer'], pattern: ['parallel', 'sequential'] },
    report: { passed: true, manual: true, checks: [{ name: 'lint', ok: true, detail: '' }, { name: 'trial', ok: true, detail: 'not run' }] },
  });
  const open = vi.fn();
  renderWithClient(<AgentAnatomy view={v} onOpen={open} />);
  const diff = screen.getByRole('list', { name: 'What the change does' });
  expect(diff).toHaveTextContent('+ file_write');
  expect(diff).toHaveTextContent('− writer');
  expect(diff).toHaveTextContent('parallel');
  expect(screen.getByText('from summarise')).toBeInTheDocument();
  expect(screen.getByText('write local')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /summarise/ }));
  expect(screen.getByLabelText('Skill summarise')).toHaveTextContent('STEP ONE: read the page');
  await userEvent.click(within(screen.getByLabelText('Run diagram')).getByRole('button', { name: 'Open agent critic' }));
  expect(screen.getByLabelText('Selected agent critic')).toHaveTextContent('reviews work');   // a click on a node inspects it
  await userEvent.click(screen.getByRole('button', { name: 'Open agent critic in full' }));
  expect(open).toHaveBeenCalledWith('critic');
  expect(screen.getByText(/no model review or trial has run yet/)).toBeInTheDocument();
});

test('the review shows AGENT.md and skill files, tool access apart from MCP access, and the limits', async () => {
  const v = view({
    tools: [
      { name: 'web_search', kind: 'tool', exists: true, risk: 'READ', description: 'search', healthy: true, reason: '', available: true, via: ['agent'] },
      { name: 'mcp_gh_list_issues', kind: 'mcp', server: 'gh', exists: true, risk: 'READ', description: 'list issues', healthy: true, reason: '', available: true, via: ['agent'] },
    ],
    mcp: [{ server: 'gh', tools: ['mcp_gh_list_issues'] }],
    files: [{ kind: 'agent', name: 'AGENT.md', path: 'agents/boss/AGENT.md', text: '---\nname: boss\n---\nMAIN' }, { kind: 'skill', name: 'summarise', path: 'skills/summarise/SKILL.md', text: 'SKILLTEXT', exists: true }],
  });
  renderWithClient(<AgentAnatomy view={v} />);
  expect(screen.getByLabelText('File agents/boss/AGENT.md')).toHaveTextContent('MAIN');
  await userEvent.click(screen.getByRole('button', { name: /skills\/summarise\/SKILL.md/ }));
  expect(screen.getByLabelText('File skills/summarise/SKILL.md')).toHaveTextContent('SKILLTEXT');
  expect(screen.getByRole('list', { name: 'MCP access' })).toHaveTextContent('mcp_gh_list_issues');
  expect(screen.getByText('Tool access · 1')).toBeInTheDocument();
  expect(screen.getByText(/Step limit/)).toBeInTheDocument();
});
