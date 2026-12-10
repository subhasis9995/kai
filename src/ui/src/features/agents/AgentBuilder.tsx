import { ArrowLeft, Plug, ChevronDown, ChevronRight, FileText, FlaskConical, MessageSquareText, ShieldCheck, SlidersHorizontal, Sparkles } from 'lucide-react';
import { useMemo, useState, type ReactNode } from 'react';
import { errorMessage } from '@/api/client';
import {
  EMPTY_FORM, useAgentPreview, useBuilderOptions, useCompose, useSuggest, useTryForm,
  type AgentForm, type BuilderOptions, type Pattern, type TryResult,
} from '@/api/agentBuilderHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input, Select, Textarea } from '@/components/ui/input';
import { ErrorState, Skeleton } from '@/components/ui/states';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';
import { FileList, RISK_TONE, riskLabel, ToolRow } from './AgentAnatomy';
import { Field, MemberPicker, SKETCH, SkillPicker, ToolPicker, useDebounced } from './BuilderParts';
import { OrchestrationGraph } from './OrchestrationGraph';

const SEG = 'cursor-pointer rounded-full border-0 bg-transparent px-3 py-1 text-sm text-muted shadow-none transition-all hover:bg-fg/[0.06] hover:text-fg data-[state=active]:bg-accent data-[state=active]:text-white data-[state=active]:shadow-[0_0_14px_-3px] data-[state=active]:shadow-accent';

/** Starting points: a pattern plus the saved agents that usually fill it. Only agents you have are used. */
const STARTERS: { id: string; label: string; hint: string; pattern: Pattern; rounds: number; members: string[]; persona: string }[] = [
  { id: 'maker-critic', label: 'Maker + critic', hint: 'drafts, a reviewer sends it back', pattern: 'critique', rounds: 2, members: ['critic', 'reviewer'], persona: 'You draft the work and fix what the reviewer asks for. The team\'s task: {task}' },
  { id: 'research-crew', label: 'Research crew', hint: 'several look at once, one joins', pattern: 'parallel', rounds: 1, members: ['researcher', 'fact-checker', 'analyst'], persona: 'You join what the others found into one cited answer. The team\'s task: {task}' },
  { id: 'debate', label: 'Debate', hint: 'two sides argue, one rules', pattern: 'debate', rounds: 2, members: ['advocate', 'critic'], persona: 'You read both sides and rule, saying what stays uncertain. The team\'s task: {task}' },
  { id: 'coordinator', label: 'Coordinator', hint: 'picks who to call, then combines', pattern: 'coordinator', rounds: 1, members: ['researcher', 'analyst', 'critic', 'synthesizer'], persona: 'You decide which specialists the task needs and combine their answers. The team\'s task: {task}' },
];

function Section({ id, icon, title, summary, open, onToggle, children }: { id: string; icon: ReactNode; title: string; summary?: string; open: boolean; onToggle: () => void; children: ReactNode }) {
  return (
    <section className="rounded-xl border border-line bg-panel" aria-label={title}>
      <button type="button" aria-expanded={open} aria-controls={`sec-${id}`} onClick={onToggle} className="flex w-full cursor-pointer items-center gap-2 px-3 py-2 text-left">
        <span className="text-accent" aria-hidden>{icon}</span>
        <span className="text-sm font-semibold">{title}</span>
        {summary && <span className="min-w-0 flex-1 truncate text-xs text-muted">{summary}</span>}
        <span className="ml-auto text-muted" aria-hidden>{open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</span>
      </button>
      {open && <div id={`sec-${id}`} className="space-y-3 border-t border-line px-3 py-3">{children}</div>}
    </section>
  );
}

/** Describe: say it in words (or say what to change); Claude fills the same form the Configure tab shows. Nothing is saved. */
function Describe({ form, options, apply }: { form: AgentForm; options: BuilderOptions; apply: (f: AgentForm) => void }) {
  const suggest = useSuggest();
  const toast = useUi((s) => s.toast);
  const [ask, setAsk] = useState('');
  const [log, setLog] = useState<{ you: string; kai: string }[]>([]);
  const have = new Set(options.agents.filter((a) => a.status === 'active').map((a) => a.name));
  const send = () => {
    const request = ask.trim();
    suggest.mutate({ request, form: form.name.trim() ? form : undefined }, {
      onSuccess: (r) => {
        apply(r.form);
        setAsk('');
        const bits = [`${r.form.skills.length} skill${r.form.skills.length === 1 ? '' : 's'}`, `${r.form.tools.length} tool${r.form.tools.length === 1 ? '' : 's'}`, r.form.pattern === 'single' ? 'works alone' : `${r.form.pattern}, calls ${r.form.members.length}`];
        setLog((l) => [...l, { you: request, kai: `Filled in “${r.form.title || r.form.name}”: ${bits.join(', ')}. Check it under Configure, or tell me what to change.` }]);
      },
      onError: (e) => toast({ title: 'Could not draft it', body: errorMessage(e), kind: 'error' }),
    });
  };
  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <h3 className="text-xs font-medium uppercase tracking-wide text-muted">Start from</h3>
        <div className="grid grid-cols-2 gap-2" role="group" aria-label="Starting points">
          {STARTERS.map((t) => {
            const members = t.members.filter((m) => have.has(m)).slice(0, t.pattern === 'debate' ? 2 : 4);
            return (
              <button key={t.id} type="button" onClick={() => apply({ ...form, pattern: t.pattern, rounds: t.rounds, members, persona: form.persona.startsWith('You are …') || !form.persona.trim() ? t.persona : form.persona })}
                className="flex cursor-pointer flex-col gap-0.5 rounded-xl border border-line bg-panel px-3 py-2 text-left transition-all hover:-translate-y-px hover:border-accent/50">
                <span className="text-sm font-medium">{t.label}</span>
                <span className="font-mono text-xs text-accent" aria-hidden>{SKETCH[t.pattern]}</span>
                <span className="text-xs text-muted">{t.hint}</span>
              </button>
            );
          })}
        </div>
      </div>
      <div className="space-y-2">
        <h3 className="text-xs font-medium uppercase tracking-wide text-muted">Tell Claude</h3>
        {log.length > 0 && (
          <ul className="space-y-2" aria-label="Conversation">
            {log.map((m, i) => (
              <li key={i} className="space-y-1 text-sm">
                <p className="ml-6 rounded-xl rounded-br-sm bg-accent-subtle px-3 py-1.5">{m.you}</p>
                <p className="mr-6 rounded-xl rounded-bl-sm border border-line bg-panel px-3 py-1.5 text-muted">{m.kai}</p>
              </li>
            ))}
          </ul>
        )}
        <Textarea aria-label="Describe the agent for Claude" rows={4} value={ask} onChange={(e) => setAsk(e.target.value)}
          placeholder={form.name.trim() ? 'What should change? e.g. also let it search the web, and add a critic that reviews it.' : 'What should it do? e.g. a sceptical reviewer that checks claims against their sources.'} />
        <div className="flex items-center gap-2">
          <Button size="sm" variant="primary" disabled={suggest.isPending || ask.trim().length < 3} onClick={send}><Sparkles size={14} /> {suggest.isPending ? 'Claude is writing…' : form.name.trim() ? 'Update the form' : 'Fill in the form'}</Button>
          <span className="text-xs text-muted">Nothing is saved or run.</span>
        </div>
      </div>
    </div>
  );
}

/** Test pane: a dry run of the agent as it is now. */
function TestPane({ form, blocked }: { form: AgentForm; blocked: boolean }) {
  const run = useTryForm();
  const toast = useUi((s) => s.toast);
  const [sample, setSample] = useState('');
  const [out, setOut] = useState<TryResult | null>(null);
  const go = () => run.mutate({ form, sample }, { onSuccess: setOut, onError: (e) => toast({ title: 'Could not run it', body: errorMessage(e), kind: 'error' }) });
  return (
    <div className="space-y-2">
      <label htmlFor="ab-sample" className="block text-sm font-medium">Try it on a task</label>
      <Textarea id="ab-sample" rows={3} value={sample} onChange={(e) => setSample(e.target.value)} placeholder="A realistic task. It is a dry run: nothing is sent, written or changed." />
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" disabled={run.isPending || !form.name.trim() || blocked} onClick={go}><FlaskConical size={14} /> {run.isPending ? 'Running…' : 'Run a dry test'}</Button>
        {form.pattern !== 'single' && <span className="text-xs text-muted">Tests this agent alone; the agents it calls are not run.</span>}
        {blocked && <span className="text-xs text-warn-fg">Fix the problems under Checks first.</span>}
      </div>
      {out && (
        <div className="space-y-1.5" aria-label="Test result">
          <Badge tone={out.passed ? 'ok' : 'warn'}>{out.passed ? 'It did its job' : out.status === 'blocked' ? 'Not run' : 'It did not finish cleanly'}</Badge>
          {out.final && <pre className="max-h-56 overflow-auto whitespace-pre-wrap rounded-lg border border-line bg-panel-alt p-3 font-mono text-xs">{out.final}</pre>}
          {out.steps.length > 0 && <p className="font-mono text-xs text-muted">{out.steps.map((s) => `${s.tool}${s.dry ? ' (dry)' : ''}`).join(' → ')}</p>}
          {out.notes && <pre className="whitespace-pre-wrap text-xs text-muted">{out.notes}</pre>}
        </div>
      )}
    </div>
  );
}

/** Build or change an agent. Three ideas borrowed from the big builders: Describe and Configure are two views of one form, the flow is a picture you edit,
    and there is always a place to test. It saves a DRAFT; going live is still your approval in the review. */
export function AgentBuilder({ initial, editing, onClose, onSaved }: { initial?: AgentForm; editing?: boolean; onClose: () => void; onSaved: (name: string) => void }) {
  const opts = useBuilderOptions();
  const compose = useCompose();
  const toast = useUi((s) => s.toast);
  const [form, setForm] = useState<AgentForm>(initial ?? EMPTY_FORM);
  const set = (p: Partial<AgentForm>) => setForm((f) => ({ ...f, ...p }));
  const [left, setLeft] = useState(editing ? 'configure' : 'describe');
  const [bottom, setBottom] = useState('test');
  const [open, setOpen] = useState<Record<string, boolean>>({ identity: true });
  const [examplesText, setExamplesText] = useState((initial ?? EMPTY_FORM).examples.join('\n'));
  const flip = (k: string) => setOpen((o) => ({ ...o, [k]: !o[k] }));
  const settled = useDebounced(form, 350);
  const preview = useAgentPreview(settled, true);
  const view = preview.data && !preview.data.error ? preview.data : null;
  const fromSkills = useMemo(() => {
    const m = new Map<string, string[]>();
    for (const s of opts.data?.skills ?? []) if (form.skills.includes(s.name)) for (const t of s.tools) m.set(t, [...(m.get(t) ?? []), s.name]);
    return m;
  }, [opts.data, form.skills]);

  if (opts.isLoading) return <div className="p-4"><Skeleton variant="card" count={3} /></div>;
  if (opts.error || !opts.data) return <div className="p-4"><ErrorState error={opts.error} retry={() => void opts.refetch()} /></div>;
  const o = opts.data;
  const info = o.patterns.find((p) => p.id === form.pattern);
  const todo = [...(form.name.trim() ? [] : ['Give it a name.']), ...(form.deliverable.trim() ? [] : ['Say what it hands back.']), ...(form.examples.length >= 2 ? [] : ['Add at least two example phrases.'])];
  const errors = (view?.findings ?? []).filter((f) => f.level === 'error');
  const blockers = [...todo, ...errors.map((e) => e.message)];
  const stale = settled !== form || preview.isFetching;
  const apply = (f: AgentForm) => { setForm(f); setExamplesText(f.examples.join('\n')); setLeft('configure'); setOpen({ identity: true }); };
  const save = () => compose.mutate(form, {
    onSuccess: (r) => { toast({ title: r.kind === 'staged' ? 'Change staged' : 'Draft saved', body: 'Read it in the review, then approve it. Nothing is live yet.', kind: 'success' }); onSaved(r.name); },
    onError: (e) => toast({ title: 'Could not save it', body: errorMessage(e), kind: 'error' }),
  });
  const chosen = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`;

  return (
    <div className="flex h-full min-h-0 flex-col" aria-label="Agent builder">
      <div className="flex flex-wrap items-center gap-2 border-b border-line bg-gradient-to-r from-accent/[0.07] to-transparent px-4 py-2.5">
        <Button size="sm" variant="ghost" onClick={onClose}><ArrowLeft size={14} /> Back</Button>
        <div className="leading-tight">
          <h2 className="text-sm font-semibold">{editing ? `Change ${form.name}` : form.title || form.name || 'New agent'}</h2>
          <p className="font-mono text-[11px] text-muted">{editing ? 'staged until you approve' : 'unsaved draft'} · {o.patterns.find((p) => p.id === form.pattern)?.label}</p>
        </div>
        <span className="ml-auto flex items-center gap-2">
          {blockers.length > 0 && <span className="text-xs text-warn-fg" role="status">{blockers.length} thing{blockers.length === 1 ? '' : 's'} to fix</span>}
          <Button size="sm" variant="primary" disabled={compose.isPending || stale || blockers.length > 0} onClick={save}>{compose.isPending ? 'Saving…' : editing ? 'Stage the change' : 'Save as draft'}</Button>
        </span>
      </div>

      <div className="grid min-h-0 flex-1 gap-3 overflow-y-auto p-3 lg:grid-cols-[minmax(22rem,26rem)_minmax(0,1fr)] lg:overflow-hidden">
        {/* left: Describe and Configure are two views of the same form */}
        <Tabs value={left} onValueChange={setLeft} className="flex min-h-0 flex-col gap-2">
          <TabsList className="flex-nowrap gap-0.5 self-start rounded-full bg-fg/[0.04] p-0.5 ring-1 ring-line/70">
            <TabsTrigger value="describe" className={SEG}><MessageSquareText size={13} className="mr-1 inline" aria-hidden />Describe</TabsTrigger>
            <TabsTrigger value="configure" className={SEG}><SlidersHorizontal size={13} className="mr-1 inline" aria-hidden />Configure</TabsTrigger>
          </TabsList>
          <div className="min-h-0 flex-1 overflow-y-auto pr-1">
            <TabsContent value="describe"><Describe form={form} options={o} apply={apply} /></TabsContent>
            <TabsContent value="configure" className="space-y-2">
              <Section id="identity" icon={<Sparkles size={14} />} title="Who it is" summary={form.name || 'not named yet'} open={!!open.identity} onToggle={() => flip('identity')}>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label="Name" id="ab-name" hint="Lowercase letters, digits, - or _."><Input id="ab-name" value={form.name} disabled={editing} onChange={(e) => set({ name: e.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, '-') })} placeholder="tax-checker" /></Field>
                  <Field label="Title" id="ab-title"><Input id="ab-title" value={form.title} onChange={(e) => set({ title: e.target.value })} placeholder="Tax checker" /></Field>
                </div>
                <Field label="What it is good at" id="ab-desc" hint="One specific sentence. Kai uses it to pick this agent."><Input id="ab-desc" value={form.description} onChange={(e) => set({ description: e.target.value })} /></Field>
                <Field label="Phrases that should pick it" id="ab-examples" hint="One per line, at least two."><Textarea id="ab-examples" rows={3} value={examplesText} onChange={(e) => { setExamplesText(e.target.value); set({ examples: e.target.value.split('\n').map((x) => x.trim()).filter(Boolean) }); }} /></Field>
              </Section>
              <Section id="brief" icon={<FileText size={14} />} title="Its brief" summary={form.deliverable || 'what it hands back'} open={!!open.brief} onToggle={() => flip('brief')}>
                <Field label="Brief" id="ab-persona" hint="Who it is and how it works. Write {task} where the task goes. Say to ask you first before anything that sends, deletes or pays."><Textarea id="ab-persona" rows={6} value={form.persona} onChange={(e) => set({ persona: e.target.value })} /></Field>
                <Field label="Hands back" id="ab-deliv" hint="Concrete and checkable."><Input id="ab-deliv" value={form.deliverable} onChange={(e) => set({ deliverable: e.target.value })} placeholder="rules and deadlines, each with its source" /></Field>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label="Most it may do" id="ab-ceiling" hint="Tools above this need your yes."><Select id="ab-ceiling" value={form.risk_ceiling} onChange={(e) => set({ risk_ceiling: e.target.value })}>{o.risks.map((r) => <option key={r} value={r}>{riskLabel(r)}</option>)}</Select></Field>
                  <Field label="Model tier" id="ab-tier" hint="L local · H1 Claude · H2 Gemini."><Select id="ab-tier" value={form.tier} onChange={(e) => set({ tier: e.target.value })}>{o.tiers.map((t) => <option key={t} value={t}>{t}</option>)}</Select></Field>
                </div>
              </Section>
              <Section id="skills" icon={<Sparkles size={14} />} title="Skills" summary={chosen(form.skills.length, 'skill')} open={!!open.skills} onToggle={() => flip('skills')}>
                <SkillPicker options={o.skills} form={form} set={set} />
              </Section>
              <Section id="tools" icon={<SlidersHorizontal size={14} />} title="Tool access" summary={chosen(form.tools.filter((t) => !t.startsWith('mcp_')).length, 'tool')} open={!!open.tools} onToggle={() => flip('tools')}>
                <ToolPicker options={o.tools.filter((t) => t.kind !== 'mcp')} form={form} set={set} fromSkills={fromSkills} />
              </Section>
              <Section id="mcp" icon={<Plug size={14} />} title="MCP access" summary={chosen(form.tools.filter((t) => t.startsWith('mcp_')).length, 'MCP tool')} open={!!open.mcp} onToggle={() => flip('mcp')}>
                {o.tools.some((t) => t.kind === 'mcp')
                  ? <ToolPicker options={o.tools.filter((t) => t.kind === 'mcp')} form={form} set={set} fromSkills={fromSkills} />
                  : <p className="text-xs text-muted">No MCP server is connected. Add one under Apps &amp; Tools and its tools show up here.</p>}
              </Section>
              <Section id="files" icon={<FileText size={14} />} title="Files" summary={`AGENT.md${form.skills.length ? ` + ${chosen(form.skills.length, 'skill file')}` : ''}`} open={!!open.files} onToggle={() => flip('files')}>
                <FileList files={view?.files ?? []} />
              </Section>
              <p className="px-1 text-xs text-muted">Who it works with is set on the canvas, on the right.</p>
            </TabsContent>
          </div>
        </Tabs>

        {/* right: the flow you edit, and the place to test */}
        <div className="flex min-h-0 flex-col gap-3 lg:overflow-y-auto">
          <section className="space-y-3 rounded-xl border border-line bg-panel p-3" aria-label="Flow">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-semibold">Flow</h3>
              {stale && <span className="text-xs text-muted">checking…</span>}
              {view && <span className="ml-auto flex flex-wrap gap-1.5">
                <Badge tone={RISK_TONE[view.max_risk] ?? 'neutral'}>highest risk · {riskLabel(view.max_risk)}</Badge>
                <Badge>{chosen(view.agents_in_run, 'agent')} per run</Badge>
                <Badge>about ${view.estimated_cost_usd.toFixed(2)} a run</Badge>
              </span>}
            </div>
            <div className="flex flex-wrap gap-1 rounded-2xl bg-fg/[0.04] p-1 ring-1 ring-line/70" role="radiogroup" aria-label="How it works with other agents">
              {o.patterns.map((p) => (
                <button key={p.id} type="button" role="radio" aria-checked={form.pattern === p.id} title={p.hint}
                  onClick={() => set({ pattern: p.id, rounds: p.id === 'critique' ? Math.max(form.rounds, 2) : form.rounds })}
                  className={cn('flex cursor-pointer items-baseline gap-1.5 rounded-xl px-2.5 py-1 text-sm transition-all', form.pattern === p.id ? 'bg-accent text-white shadow-[0_0_14px_-3px] shadow-accent' : 'text-muted hover:bg-fg/[0.06] hover:text-fg')}>
                  {p.label}<span className={cn('font-mono text-[10px]', form.pattern === p.id ? 'text-white/80' : 'text-accent')} aria-hidden>{SKETCH[p.id]}</span>
                </button>
              ))}
            </div>
            {info && <p className="text-xs text-muted">{info.hint}</p>}
            <div className="overflow-x-auto rounded-xl border border-dashed border-line bg-[radial-gradient(circle,var(--color-line,#8884)_1px,transparent_1px)] [background-size:16px_16px] p-3">
              {view ? <OrchestrationGraph view={view} /> : <p className="text-xs text-muted">Give it a name and the flow appears here.</p>}
            </div>
            {form.pattern !== 'single' && (
              <>
                <MemberPicker agents={o.agents} form={form} set={set} self={form.name} info={info} />
                {(form.pattern === 'critique' || form.pattern === 'debate') && (
                  <Field label={form.pattern === 'debate' ? 'Rounds' : 'Most revisions'} id="ab-rounds" hint="Up to 3."><Input id="ab-rounds" type="number" min={1} max={3} className="max-w-24" value={form.rounds} onChange={(e) => set({ rounds: Math.max(1, Math.min(3, Number(e.target.value) || 1)) })} /></Field>
                )}
              </>
            )}
          </section>

          <Tabs value={bottom} onValueChange={setBottom} className="flex flex-col gap-2">
            <TabsList className="flex-nowrap gap-0.5 self-start rounded-full bg-fg/[0.04] p-0.5 ring-1 ring-line/70">
              <TabsTrigger value="test" className={SEG}><FlaskConical size={13} className="mr-1 inline" aria-hidden />Test</TabsTrigger>
              <TabsTrigger value="checks" className={SEG}><ShieldCheck size={13} className="mr-1 inline" aria-hidden />Checks{blockers.length > 0 ? ` · ${blockers.length}` : ''}</TabsTrigger>
              <TabsTrigger value="file" className={SEG}><FileText size={13} className="mr-1 inline" aria-hidden />AGENT.md</TabsTrigger>
            </TabsList>
            <div className="rounded-xl border border-line bg-panel p-3">
              <TabsContent value="test"><TestPane form={form} blocked={blockers.length > 0} /></TabsContent>
              <TabsContent value="checks" className="space-y-3" aria-label="Checks">
                {blockers.length === 0 && (view?.findings.length ?? 0) === 0 ? <p className="text-xs text-ok-fg">Nothing wrong found.</p> : null}
                <ul className="space-y-1">
                  {todo.map((m) => <li key={m} className="text-xs"><Badge tone="bad">to do</Badge> {m}</li>)}
                  {(view?.findings ?? []).map((f, i) => <li key={i} className="text-xs"><Badge tone={f.level === 'error' ? 'bad' : 'warn'}>{f.level}</Badge> <span className="font-mono">{f.code}</span> {f.message}</li>)}
                </ul>
                {view && view.tools.length > 0 && <ul className="space-y-1.5" aria-label="Every tool it will have">{view.tools.map((t) => <ToolRow key={t.name} t={t} />)}</ul>}
              </TabsContent>
              <TabsContent value="file"><pre aria-label="The file it will be saved as" className="max-h-80 overflow-auto whitespace-pre-wrap font-mono text-xs">{view?.text ?? 'Give it a name to see the file.'}</pre></TabsContent>
            </div>
          </Tabs>
        </div>
      </div>
    </div>
  );
}
