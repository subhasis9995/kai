import { ChevronDown, ChevronRight, Wrench, Sparkles, Network, ShieldCheck, GitCompare, FileText, Plug, SlidersHorizontal } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/cn';
import type { AgentView, ToolView } from '@/api/agentBuilderHooks';
import { OrchestrationGraph } from './OrchestrationGraph';

export const RISK_TONE: Record<string, Tone> = { READ: 'ok', WRITE_LOCAL: 'warn', WRITE_EXTERNAL: 'bad', DESTRUCTIVE: 'bad', CREDENTIAL: 'bad' };
export const riskLabel = (r: string) => r.toLowerCase().replace('_', ' ');

/** The files behind the agent: AGENT.md first, then each skill's SKILL.md. Open one to read it. */
export function FileList({ files }: { files: NonNullable<AgentView['files']> }) {
  const [open, setOpen] = useState<string | null>(files[0]?.path ?? null);
  if (files.length === 0) return <p className="text-xs text-muted">Nothing on disk yet.</p>;
  return (
    <ul className="space-y-1.5" aria-label="Files">
      {files.map((f) => (
        <li key={f.path} className="rounded-lg border border-line bg-panel">
          <button type="button" aria-expanded={open === f.path} onClick={() => setOpen(open === f.path ? null : f.path)} className="flex w-full cursor-pointer items-center gap-2 px-2.5 py-1.5 text-left text-xs">
            {open === f.path ? <ChevronDown size={12} aria-hidden /> : <ChevronRight size={12} aria-hidden />}
            <FileText size={12} className={f.kind === 'agent' ? 'text-accent' : 'text-muted'} aria-hidden />
            <span className="font-mono">{f.path}</span>
            <Badge tone={f.kind === 'agent' ? 'accent' : 'neutral'}>{f.kind === 'agent' ? 'main file' : 'skill file'}</Badge>
            {f.exists === false && <Badge tone="bad">missing</Badge>}
          </button>
          {open === f.path && <pre aria-label={`File ${f.path}`} className="max-h-64 overflow-auto whitespace-pre-wrap border-t border-line bg-panel-alt p-3 font-mono text-xs">{f.text || '(empty)'}</pre>}
        </li>
      ))}
    </ul>
  );
}

export function Section({ icon, title, count, hint, children }: { icon?: ReactNode; title: string; count?: number; hint?: string; children: ReactNode }) {
  return (
    <section className="space-y-2" aria-label={title}>
      <div className="flex items-center gap-2">
        {icon && <span className="text-muted" aria-hidden>{icon}</span>}
        <h4 className="text-xs font-medium uppercase tracking-wide text-muted">{title}{count !== undefined ? ` · ${count}` : ''}</h4>
        {hint && <span className="text-xs text-muted">{hint}</span>}
      </div>
      {children}
    </section>
  );
}

export function ToolRow({ t }: { t: ToolView }) {
  const bad = !t.exists || !t.healthy || !t.available;
  return (
    <li className={cn('flex flex-wrap items-center gap-2 rounded-lg border px-3 py-1.5 text-sm', bad ? 'border-bad/50 bg-bad-subtle' : 'border-line')}>
      <span className="font-mono text-xs font-medium">{t.name}</span>
      {t.risk && <Badge tone={RISK_TONE[t.risk] ?? 'neutral'}>{riskLabel(t.risk)}</Badge>}
      {t.via.map((v) => <Badge key={v} tone={v === 'agent' ? 'neutral' : 'accent'}>{v === 'agent' ? 'its own' : `from ${v.replace('skill:', '')}`}</Badge>)}
      {!t.exists ? <span className="text-xs text-bad-fg">Kai has no such tool</span> : !t.healthy ? <span className="text-xs text-bad-fg">unavailable: {t.reason || 'not connected'}</span> : !t.available ? <span className="text-xs text-bad-fg">not available to agents</span> : null}
      {t.description && <span className="basis-full text-xs text-muted">{t.description}</span>}
    </li>
  );
}

function SkillRow({ s }: { s: AgentView['skills'][number] }) {
  const [open, setOpen] = useState(false);
  return (
    <li className={cn('rounded-lg border', s.exists ? 'border-line' : 'border-bad/50 bg-bad-subtle')}>
      <button type="button" aria-expanded={open} disabled={!s.exists} onClick={() => setOpen(!open)} className="flex w-full cursor-pointer items-center gap-2 px-3 py-1.5 text-left text-sm disabled:cursor-default">
        {s.exists ? (open ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />) : null}
        <span className="font-medium">{s.name}</span>
        {!s.exists && <span className="text-xs text-bad-fg">no such skill</span>}
        {s.tools.length > 0 && <span className="text-xs text-muted">brings {s.tools.length} tool{s.tools.length === 1 ? '' : 's'}</span>}
        <span className="line-clamp-1 min-w-0 flex-1 text-xs text-muted">{s.description}</span>
      </button>
      {open && s.exists && (
        <div className="space-y-2 border-t border-line px-3 py-2">
          {s.tools.length > 0 && <p className="text-xs"><span className="text-muted">Tools it uses · </span><span className="font-mono">{s.tools.join(', ')}</span></p>}
          <pre aria-label={`Skill ${s.name}`} className="max-h-60 overflow-auto whitespace-pre-wrap rounded bg-panel-alt p-2 font-mono text-xs">{s.body || 'No text.'}</pre>
        </div>
      )}
    </li>
  );
}

function Diff({ c }: { c: NonNullable<AgentView['changes']> }) {
  const rows: [string, string[], string[]][] = [['Tools', c.tools_added, c.tools_removed], ['Skills', c.skills_added, c.skills_removed], ['Agents it calls', c.members_added, c.members_removed]];
  const any = rows.some(([, a, r]) => a.length || r.length) || c.pattern.length;
  if (!any) return <p className="text-xs text-muted">Only the wording changes: no tool, skill or agent is added or removed.</p>;
  return (
    <ul className="space-y-1 text-xs" aria-label="What the change does">
      {c.pattern.length > 0 && <li><span className="text-muted">Pattern · </span><span className="line-through">{c.pattern[0]}</span> → <b>{c.pattern[1]}</b></li>}
      {rows.map(([label, added, removed]) => (added.length || removed.length) ? (
        <li key={label}><span className="text-muted">{label} · </span>
          {added.map((n) => <Badge key={n} tone="ok" className="mr-1">+ {n}</Badge>)}
          {removed.map((n) => <Badge key={n} tone="bad" className="mr-1">− {n}</Badge>)}
        </li>
      ) : null)}
    </ul>
  );
}

/** Everything an agent is made of, readable before it is approved: how it runs, the agents it calls, its skills (with their text), its tools (with risk and where each came from), the checks. */
export function AgentAnatomy({ view, onOpen }: { view: AgentView; onOpen?: (name: string) => void }) {
  const errors = view.findings.filter((f) => f.level === 'error');
  const plain = view.tools.filter((t) => t.kind !== 'mcp');
  const mcpRows = view.tools.filter((t) => t.kind === 'mcp');
  const [sel, setSel] = useState<string | null>(null);
  const picked = view.members.find((m) => m.id === sel) ?? null;
  return (
    <div className="space-y-5" aria-label={`Anatomy of ${view.name}`}>
      <div className="flex flex-wrap items-center gap-2" aria-label="Summary">
        <Badge tone={view.ok ? 'ok' : 'bad'}>{view.ok ? 'Passes the checks' : `${errors.length} problem${errors.length === 1 ? '' : 's'}`}</Badge>
        <Badge tone={RISK_TONE[view.max_risk] ?? 'neutral'}>highest risk · {riskLabel(view.max_risk)}</Badge>
        <Badge>{view.pattern_info.label}</Badge>
        <Badge>{view.agents_in_run} agent{view.agents_in_run === 1 ? '' : 's'} per run</Badge>
        <Badge>about ${view.estimated_cost_usd.toFixed(2)} per run</Badge>
        <Badge>tier {view.tier}</Badge>
        {view.verified === true && <Badge tone="ok">verified</Badge>}
        {view.verified === false && <Badge tone="bad">changed since verified</Badge>}
      </div>

      {view.staged && view.changes && (
        <Section icon={<GitCompare size={14} />} title="Change waiting for approval">
          <Diff c={view.changes} />
        </Section>
      )}

      <Section icon={<Network size={14} />} title="How it runs" hint={view.pattern_info.hint}>
        <OrchestrationGraph view={view} onOpen={(n) => setSel(sel === n ? null : n)} />
        {picked && (
          <div className="space-y-1.5 rounded-xl border border-accent/40 bg-accent-subtle/50 p-3" aria-label={`Selected agent ${picked.id}`}>
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-semibold">{picked.title}</span><span className="font-mono text-xs text-muted">{picked.id}</span>
              <Badge tone={picked.status === 'active' ? 'ok' : 'warn'}>{picked.status === 'active' ? 'live' : picked.status}</Badge>
              {picked.risk_ceiling && <Badge tone={RISK_TONE[picked.risk_ceiling] ?? 'neutral'}>{riskLabel(picked.risk_ceiling)}</Badge>}
              <span className="ml-auto flex gap-1.5">
                {onOpen && <Button size="sm" variant="outline" aria-label={`Open agent ${picked.id} in full`} onClick={() => onOpen(picked.id)}>Open agent</Button>}
                <Button size="sm" variant="ghost" aria-label="Close" onClick={() => setSel(null)}>Close</Button>
              </span>
            </div>
            <p className="text-xs text-muted">{picked.description}</p>
            <p className="text-xs"><span className="text-muted">Skills · </span>{picked.skills.length ? picked.skills.join(', ') : 'none'}</p>
            <p className="text-xs"><span className="text-muted">Tools · </span><span className="font-mono">{picked.tools.length ? picked.tools.join(', ') : 'none'}</span></p>
          </div>
        )}
        {view.members.some((m) => !m.exists) && <p className="text-xs text-bad-fg">It calls an agent that does not exist, so it cannot run until that is fixed.</p>}
      </Section>

      {view.members.length > 0 && (
        <Section title="Agents it calls" count={view.members.length}>
          <ul className="space-y-1.5">
            {view.members.map((m) => (
              <li key={m.id} className={cn('rounded-lg border px-3 py-1.5 text-sm', m.exists ? 'border-line' : 'border-bad/50 bg-bad-subtle')}>
                <div className="flex flex-wrap items-center gap-2">
                  {onOpen && m.exists ? <button type="button" className="cursor-pointer font-medium text-accent hover:underline" onClick={() => onOpen(m.id)}>{m.title}</button> : <span className="font-medium">{m.title}</span>}
                  <span className="font-mono text-xs text-muted">{m.id}</span>
                  <Badge tone={m.status === 'active' ? 'ok' : m.exists ? 'warn' : 'bad'}>{m.exists ? (m.status === 'active' ? 'live' : m.status) : 'missing'}</Badge>
                  {m.risk_ceiling && <Badge tone={RISK_TONE[m.risk_ceiling] ?? 'neutral'}>{riskLabel(m.risk_ceiling)}</Badge>}
                </div>
                {m.description && <p className="text-xs text-muted">{m.description}</p>}
                {(m.tools.length > 0 || m.skills.length > 0) && <p className="mt-0.5 text-xs text-muted">{m.skills.length ? `skills: ${m.skills.join(', ')}` : ''}{m.skills.length && m.tools.length ? ' · ' : ''}{m.tools.length ? `tools: ${m.tools.join(', ')}` : ''}</p>}
              </li>
            ))}
          </ul>
        </Section>
      )}

      <Section icon={<FileText size={14} />} title="Files" count={view.files?.length ?? 0} hint="What is on disk: the agent's own file, then each skill file it uses">
        <FileList files={view.files ?? []} />
      </Section>

      <Section icon={<Sparkles size={14} />} title="Skills" count={view.skills.length} hint="Open one to read what the agent will follow">
        {view.skills.length === 0 ? <p className="text-xs text-muted">No skill attached. It works from its brief and its tools.</p> : <ul className="space-y-1.5">{view.skills.map((s) => <SkillRow key={s.name} s={s} />)}</ul>}
      </Section>

      <Section icon={<Wrench size={14} />} title="Tool access" count={plain.length} hint="Highest risk first. A tool a skill brings is marked.">
        {plain.length === 0 ? <p className="text-xs text-muted">No built-in tools: it can only write from what it is given.</p> : <ul className="space-y-1.5">{plain.map((t) => <ToolRow key={t.name} t={t} />)}</ul>}
        <p className="text-xs text-muted">It may use tools up to <b>{riskLabel(view.risk_ceiling)}</b>. Anything above needs your yes first.</p>
      </Section>

      <Section icon={<Plug size={14} />} title="MCP access" count={mcpRows.length} hint="Tools that come from connected MCP servers">
        {mcpRows.length === 0 ? <p className="text-xs text-muted">No MCP server tools. Connect a server under Apps &amp; Tools, then add its tools here.</p> : (
          <ul className="space-y-2" aria-label="MCP access">
            {(view.mcp ?? []).map((g) => (
              <li key={g.server} className="space-y-1.5">
                <p className="font-mono text-xs text-accent">server · {g.server}</p>
                <ul className="space-y-1.5">{mcpRows.filter((t) => t.server === g.server).map((t) => <ToolRow key={t.name} t={t} />)}</ul>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="Brief">
        <pre aria-label="Brief" className="max-h-56 overflow-auto whitespace-pre-wrap rounded-lg border border-line bg-panel-alt p-3 font-mono text-xs">{view.persona}</pre>
        <p className="text-xs"><span className="text-muted">Hands back · </span>{view.deliverable}</p>
        {view.examples.length > 0 && <p className="text-xs"><span className="text-muted">Picked when you say · </span>{view.examples.map((e) => `“${e}”`).join('  ')}</p>}
      </Section>

      <Section icon={<SlidersHorizontal size={14} />} title="Others" hint="Limits and routing">
        <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs sm:grid-cols-4">
          <div><dt className="text-muted">Model tier</dt><dd className="font-mono">{view.tier}</dd></div>
          <div><dt className="text-muted">Most it may do</dt><dd>{riskLabel(view.risk_ceiling)}</dd></div>
          <div><dt className="text-muted">Step limit</dt><dd className="font-mono">{view.max_steps}</dd></div>
          <div><dt className="text-muted">Cost limit</dt><dd className="font-mono">${view.max_cost_usd.toFixed(2)}</dd></div>
        </dl>
        {view.negative_phrases.length > 0 && <p className="text-xs"><span className="text-muted">Not picked when you say · </span>{view.negative_phrases.map((e) => `“${e}”`).join('  ')}</p>}
      </Section>

      <Section icon={<ShieldCheck size={14} />} title="Checks" count={view.findings.length}>
        {view.findings.length === 0 ? <p className="text-xs text-muted">No findings.</p> : (
          <ul className="space-y-1" aria-label="Findings">
            {view.findings.map((f, i) => <li key={i} className="text-xs"><Badge tone={f.level === 'error' ? 'bad' : 'warn'}>{f.level}</Badge> <span className="font-mono">{f.code}</span> {f.message}</li>)}
          </ul>
        )}
        {view.report && (
          <ul className="flex flex-wrap gap-2 text-xs" aria-label="Verification">
            {view.report.checks.map((c) => <li key={c.name} title={c.detail}><Badge tone={c.ok ? 'ok' : 'bad'}>{c.name}{view.report?.manual && c.name !== 'lint' ? ' · skipped' : ''}</Badge></li>)}
            {view.report.manual && <li className="basis-full text-muted">Written in the builder: no model review or trial has run yet. Use “Try it” before you approve.</li>}
          </ul>
        )}
      </Section>
    </div>
  );
}
