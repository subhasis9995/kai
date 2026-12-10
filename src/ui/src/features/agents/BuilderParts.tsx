import { ArrowDown, ArrowUp, Plus, Search, X } from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';
import {
  type AgentForm, type AgentOption, type Pattern, type PatternInfo, type SkillOption, type ToolOption,
} from '@/api/agentBuilderHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input, Select } from '@/components/ui/input';
import { cn } from '@/lib/cn';
import { RISK_TONE, riskLabel } from './AgentAnatomy';

/** The little picture on each pattern card. */
export const SKETCH: Record<Pattern, string> = {
  single: '★', sequential: '① → ② → ★', parallel: '①②③ → ★', critique: '★ → ① ↺', debate: '①  vs  ② → ★', coordinator: '★ → ①②③ → ★',
};

export function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => { const t = setTimeout(() => setV(value), ms); return () => clearTimeout(t); }, [value, ms]);
  return v;
}

export function Field({ label, id, hint, children }: { label: string; id: string; hint?: string; children: ReactNode }) {
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="block text-sm font-medium">{label}</label>
      {children}
      {hint && <p className="text-xs text-muted">{hint}</p>}
    </div>
  );
}

export function Check({ checked, onChange, label, children, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; children: ReactNode; disabled?: boolean }) {
  return (
    <label className={cn('flex cursor-pointer items-start gap-2 rounded-lg border px-3 py-1.5 text-sm transition-colors', checked ? 'border-accent/60 bg-accent-subtle' : 'border-line hover:border-accent/40', disabled && 'cursor-not-allowed opacity-60')}>
      <input type="checkbox" className="mt-1" aria-label={label} checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span className="min-w-0 flex-1 space-y-0.5">{children}</span>
    </label>
  );
}

export function toggle(list: string[], name: string, on: boolean) {
  return on ? (list.includes(name) ? list : [...list, name]) : list.filter((x) => x !== name);
}

export function SkillPicker({ options, form, set }: { options: SkillOption[]; form: AgentForm; set: (p: Partial<AgentForm>) => void }) {
  const [q, setQ] = useState('');
  const shown = options.filter((s) => `${s.name} ${s.description}`.toLowerCase().includes(q.trim().toLowerCase()));
  return (
    <div className="space-y-2">
      <div className="relative"><Search size={14} className="absolute left-2.5 top-2.5 text-muted" aria-hidden /><Input aria-label="Search skills" className="pl-8" placeholder="Search skills" value={q} onChange={(e) => setQ(e.target.value)} /></div>
      <div className="max-h-56 space-y-1.5 overflow-y-auto pr-1">
        {shown.length === 0 && <p className="text-xs text-muted">{options.length ? 'No skill matches.' : 'There are no skills yet. Make one in the Garden and it appears here.'}</p>}
        {shown.map((s) => (
          <Check key={s.name} label={`Skill ${s.name}`} checked={form.skills.includes(s.name)} onChange={(on) => set({ skills: toggle(form.skills, s.name, on) })}>
            <span className="flex flex-wrap items-center gap-1.5"><span className="font-medium">{s.name}</span>{s.tools.length > 0 && <Badge tone={RISK_TONE[s.risk] ?? 'neutral'}>{riskLabel(s.risk)}</Badge>}{!s.healthy && <Badge tone="bad">unavailable</Badge>}</span>
            <span className="block text-xs text-muted">{s.description}</span>
            {s.tools.length > 0 && <span className="block font-mono text-xs text-muted">brings: {s.tools.join(', ')}</span>}
          </Check>
        ))}
      </div>
    </div>
  );
}

export function ToolPicker({ options, form, set, fromSkills }: { options: ToolOption[]; form: AgentForm; set: (p: Partial<AgentForm>) => void; fromSkills: Map<string, string[]> }) {
  const [q, setQ] = useState('');
  const [max, setMax] = useState('ALL');
  const shown = options.filter((t) => (max === 'ALL' || t.risk === max) && `${t.name} ${t.description}`.toLowerCase().includes(q.trim().toLowerCase()));
  const risks = ['ALL', ...new Set(options.map((t) => t.risk))];
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-40 flex-1"><Search size={14} className="absolute left-2.5 top-2.5 text-muted" aria-hidden /><Input aria-label="Search tools" className="pl-8" placeholder="Search tools" value={q} onChange={(e) => setQ(e.target.value)} /></div>
        {risks.map((r) => <Button key={r} size="sm" variant={max === r ? 'primary' : 'outline'} aria-pressed={max === r} onClick={() => setMax(r)}>{r === 'ALL' ? 'All' : riskLabel(r)}</Button>)}
      </div>
      <div className="max-h-64 space-y-1.5 overflow-y-auto pr-1">
        {shown.map((t) => (
          <Check key={t.name} label={`Tool ${t.name}`} disabled={!t.healthy && !form.tools.includes(t.name)} checked={form.tools.includes(t.name)} onChange={(on) => set({ tools: toggle(form.tools, t.name, on) })}>
            <span className="flex flex-wrap items-center gap-1.5">
              <span className="font-mono text-xs font-medium">{t.name}</span><Badge tone={RISK_TONE[t.risk] ?? 'neutral'}>{riskLabel(t.risk)}</Badge>
              {fromSkills.has(t.name) && <Badge tone="accent">also from {fromSkills.get(t.name)?.join(', ')}</Badge>}
              {!t.healthy && <Badge tone="bad">unavailable: {t.reason || 'not connected'}</Badge>}
            </span>
            <span className="block text-xs text-muted">{t.description}</span>
          </Check>
        ))}
        {shown.length === 0 && <p className="text-xs text-muted">No tool matches.</p>}
      </div>
    </div>
  );
}

export function MemberPicker({ agents, form, set, self, info }: { agents: AgentOption[]; form: AgentForm; set: (p: Partial<AgentForm>) => void; self: string; info?: PatternInfo }) {
  const [pick, setPick] = useState('');
  const by = new Map(agents.map((a) => [a.name, a]));
  const free = agents.filter((a) => a.name !== self && !form.members.includes(a.name));
  const move = (i: number, d: number) => { const m = [...form.members]; const j = i + d; if (j < 0 || j >= m.length) return; [m[i], m[j]] = [m[j]!, m[i]!]; set({ members: m }); };
  const ordered = form.pattern === 'sequential' || form.pattern === 'critique';
  const role = info?.member || 'agent';
  return (
    <div className="space-y-2">
      <p className="text-xs text-muted">{form.members.length} of at least {info?.min ?? 1} agent{(info?.min ?? 1) === 1 ? '' : 's'} chosen{ordered ? '. The order is the order they run in.' : '.'}</p>
      <ol className="space-y-1.5" aria-label="Agents it calls">
        {form.members.map((m, i) => {
          const a = by.get(m);
          return (
            <li key={m} className={cn('flex flex-wrap items-center gap-2 rounded-lg border px-3 py-1.5 text-sm', a ? 'border-line' : 'border-bad/50 bg-bad-subtle')}>
              {ordered && <span className="text-xs text-muted">{i + 1}.</span>}
              <span className="font-medium">{a?.title || m}</span><span className="font-mono text-xs text-muted">{m}</span>
              <Badge>{role}</Badge>
              {a ? <Badge tone={a.status === 'active' ? 'ok' : 'warn'}>{a.status === 'active' ? 'live' : a.status}</Badge> : <Badge tone="bad">missing</Badge>}
              {a && a.risk_ceiling !== 'READ' && <Badge tone={RISK_TONE[a.risk_ceiling] ?? 'neutral'}>{riskLabel(a.risk_ceiling)}</Badge>}
              <span className="ml-auto flex gap-1">
                {ordered && <><Button size="sm" variant="ghost" aria-label={`Move ${m} up`} disabled={i === 0} onClick={() => move(i, -1)}><ArrowUp size={13} /></Button>
                  <Button size="sm" variant="ghost" aria-label={`Move ${m} down`} disabled={i === form.members.length - 1} onClick={() => move(i, 1)}><ArrowDown size={13} /></Button></>}
                <Button size="sm" variant="ghost" aria-label={`Remove ${m}`} onClick={() => set({ members: form.members.filter((x) => x !== m) })}><X size={13} /></Button>
              </span>
              {a?.description && <span className="basis-full text-xs text-muted">{a.description}</span>}
            </li>
          );
        })}
      </ol>
      <div className="flex gap-2">
        <Select aria-label="Add an agent to call" className="min-w-0 flex-1" value={pick} onChange={(e) => setPick(e.target.value)}>
          <option value="">{free.length ? 'Choose an agent to add…' : 'No other agents to add'}</option>
          {free.map((a) => <option key={a.name} value={a.name}>{a.title || a.name} ({a.name}){a.status !== 'active' ? ` · ${a.status}` : ''}</option>)}
        </Select>
        <Button size="sm" disabled={!pick} onClick={() => { set({ members: [...form.members, pick] }); setPick(''); }}><Plus size={14} /> Add</Button>
      </div>
    </div>
  );
}

