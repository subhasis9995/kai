import { useNavigate } from '@tanstack/react-router';
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Bot,
  CheckCircle2,
  Clock,
  FlaskConical,
  GitBranch,
  History as HistoryIcon,
  MessageSquarePlus,
  Search,
  ShieldAlert,
  Sparkles,
  Sprout,
  Trash2,
  Wrench,
  Zap,
} from 'lucide-react';
import { useEffect, useState } from 'react';
import { errorMessage } from '@/api/client';
import {
  useAgentFile,
  usePipelines,
  type AgentReview,
  type RoleCell,
  type TeamPipeline,
} from '@/api/agentStudioHooks';
import {
  useGarden,
  useGardenMake,
  useGardenRuns,
  useGardenTrash,
  useStagedText,
  useWaitingReview,
  type GardenItem,
  type GardenOrigin,
  type GardenRun,
  type MakeResult,
} from '@/api/gardenHooks';
import { formOf, useAgentView } from '@/api/agentBuilderHooks';
import { useSkill, useSkillVersions } from '@/api/hooks';
import { AgentAnatomy } from '@/features/agents/AgentAnatomy';
import { AgentBuilder } from '@/features/agents/AgentBuilder';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Dialog } from '@/components/ui/dialog';
import { Input, Select, Textarea } from '@/components/ui/input';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { cn } from '@/lib/cn';
import { FeedbackButtons } from '@/features/feedback/FeedbackButtons';
import { useUi } from '@/store/ui';

const ORIGIN_DOT: Record<GardenOrigin, string> = {
  chat: 'bg-accent',
  'built-in': 'bg-slate-400',
  learned: 'bg-violet-500',
};
const ORIGIN_RAIL: Record<GardenOrigin, string> = {
  chat: 'from-accent to-accent/40',
  'built-in': 'from-slate-400/80 to-slate-400/20',
  learned: 'from-violet-500 to-violet-500/30',
};
const ORIGIN_LABEL: Record<GardenOrigin, string> = {
  chat: 'made in chat',
  'built-in': 'built in',
  learned: 'learned by Kai',
};
const STATUS_TONE: Record<string, Tone> = { active: 'ok', draft: 'warn', disabled: 'neutral' };
const RISK_TONE: Record<string, Tone> = {
  READ: 'neutral',
  WRITE_LOCAL: 'warn',
  WRITE_EXTERNAL: 'bad',
  DESTRUCTIVE: 'bad',
};
const SHAPE_LABEL: Record<TeamPipeline['shape'], { label: string; first: string; last: string }> = {
  pipeline: { label: 'One after another', first: '', last: '' },
  fanout_join: { label: 'Side by side, then joined', first: 'in parallel', last: 'joins' },
  debate: { label: 'Sides argue, one decides', first: 'sides', last: 'decides' },
};
const PHASE_ORDER = ['brief', 'prd', 'architecture', 'stories', 'build', 'review', 'tests', 'retro', 'fix', 'standards'];

const keyOf = (i: Pick<GardenItem, 'kind' | 'name'>) => `${i.kind}:${i.name}`;
const health = (i: GardenItem) =>
  i.uses ? `${i.uses} uses · ${Math.round((i.success_rate ?? 0) * 100)}% worked` : 'never used';
const repeat = (c: RoleCell) => (c.max > c.min ? `${c.min}–${c.max}` : c.min > 1 ? `×${c.min}` : '');
const createdDate = (iso: string) => {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString([], { month: 'short', day: 'numeric' });
};

function HealthBar({ uses, rate, weak }: { uses: number; rate?: number | null; weak?: boolean }) {
  if (!uses) return null;
  const pct = Math.max(0, Math.min(100, Math.round((rate ?? 0) * 100)));
  return (
    <div className="h-1 w-full overflow-hidden rounded-full bg-fg/[0.08]" aria-hidden>
      <div
        className={cn(
          'h-full rounded-full transition-all',
          weak || pct < 50 ? 'bg-bad' : pct >= 80 ? 'bg-ok' : 'bg-warn',
        )}
        style={{ width: `${Math.max(8, pct)}%` }}
      />
    </div>
  );
}

function GardenCard({ item, selected, onSelect }: { item: GardenItem; selected: boolean; onSelect: () => void }) {
  const draft = item.status === 'draft';
  const isAgent = item.kind === 'agent';
  const since = createdDate(item.created_at);
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={onSelect}
      className={cn(
        'group relative flex w-full cursor-pointer flex-col gap-2 overflow-hidden rounded-2xl border p-3 pl-4 text-left transition-all duration-150 hover:-translate-y-px',
        selected
          ? 'border-accent/70 bg-gradient-to-br from-accent-subtle/90 via-panel to-panel shadow-[0_6px_24px_-12px] shadow-accent ring-1 ring-accent/25'
          : draft
            ? 'border-dashed border-warn/60 bg-panel hover:border-warn'
            : item.weak
              ? 'border-bad/45 bg-gradient-to-br from-bad-subtle/30 to-panel hover:border-bad/70'
              : 'border-line bg-panel hover:border-accent/45 hover:bg-surface-2',
      )}
    >
      <span
        className={cn('absolute inset-y-2.5 left-1.5 w-1 rounded-full bg-gradient-to-b', ORIGIN_RAIL[item.origin])}
        aria-hidden
      />
      <div className="flex items-start gap-2.5">
        <span
          className={cn(
            'mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-xl border',
            isAgent
              ? 'border-accent/25 bg-accent-subtle text-accent'
              : 'border-violet-500/25 bg-violet-500/10 text-violet-600 dark:text-violet-400',
          )}
          aria-hidden
        >
          {isAgent ? <Bot size={14} /> : <Zap size={14} />}
        </span>
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="truncate text-sm font-semibold tracking-tight">{item.name}</span>
            {draft && <Badge tone="warn">seedling · draft</Badge>}
            {item.staged && <Badge tone="warn">change waiting</Badge>}
            {item.weak && (
              <>
                <Badge tone="bad">often fails</Badge>
                <Badge tone="warn">Improve</Badge>
              </>
            )}
          </div>
          <p className="line-clamp-2 text-xs leading-relaxed text-muted">{item.description || '—'}</p>
        </div>
      </div>

      <div className="space-y-1.5 pt-0.5">
        <HealthBar uses={item.uses} rate={item.success_rate} weak={item.weak} />
        <div className="flex flex-wrap items-center justify-between gap-1.5 text-[11px] text-muted">
          <span className="flex items-center gap-1.5 font-mono">
            <span className={cn('h-1.5 w-1.5 rounded-full', ORIGIN_DOT[item.origin])} aria-hidden />
            {ORIGIN_LABEL[item.origin]}
            {since ? `, ${since}` : ''} · {health(item)}
          </span>
          <span className="flex items-center gap-1">
            {item.pattern && item.pattern !== 'single' && (
              <Badge tone="accent">
                {item.pattern} · calls {item.members?.length ?? 0}
              </Badge>
            )}
            {item.risk && <Badge tone={RISK_TONE[item.risk] ?? 'neutral'}>{item.risk}</Badge>}
          </span>
        </div>
      </div>
    </button>
  );
}

function Shelf({
  title,
  icon,
  items,
  selected,
  onSelect,
}: {
  title: string;
  icon: React.ReactNode;
  items: GardenItem[];
  selected: string | null;
  onSelect: (k: string) => void;
}) {
  return (
    <section className="space-y-2" aria-label={title}>
      <div className="flex items-center justify-between px-1">
        <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-muted">
          <span aria-hidden>{icon}</span>
          {title}
        </h3>
        <span className="rounded-full bg-fg/[0.06] px-2 py-0.5 font-mono text-[11px] text-muted">{items.length}</span>
      </div>
      {items.length === 0 ? (
        <p className="rounded-xl border border-dashed border-line px-3 py-2.5 text-xs text-muted">Nothing here yet.</p>
      ) : (
        <div className="space-y-2">
          {items.map((i) => (
            <GardenCard key={keyOf(i)} item={i} selected={selected === keyOf(i)} onSelect={() => onSelect(keyOf(i))} />
          ))}
        </div>
      )}
    </section>
  );
}

function Links({ label, names, onOpen }: { label: string; names: string[]; onOpen?: (n: string) => void }) {
  if (!names.length) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5 text-xs">
      <span className="text-muted">{label} ·{' '}</span>
      {names.map((n) =>
        onOpen ? (
          <button
            key={n}
            type="button"
            className="cursor-pointer rounded-full border border-accent/30 bg-accent-subtle/60 px-2.5 py-0.5 font-medium text-accent transition-colors hover:bg-accent-subtle"
            onClick={() => onOpen(n)}
          >
            {n}
          </button>
        ) : (
          <span key={n} className="rounded-full border border-line bg-surface-2 px-2.5 py-0.5 font-medium">
            {n}
          </span>
        ),
      )}
    </div>
  );
}

function Findings({ r }: { r: AgentReview }) {
  return (
    <div className="space-y-2 rounded-xl border border-line bg-surface-2 p-3" aria-label="Review result">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={r.ok ? 'ok' : 'bad'}>{r.ok ? 'Passes the checks' : 'Has problems'}</Badge>
        <Badge>risk {r.max_risk}</Badge>
        {r.verified === true && <Badge tone="ok">verified</Badge>}
        {r.verified === false && <Badge tone="bad">changed since verified</Badge>}
        {r.staged && <Badge tone="warn">a change is waiting for approval</Badge>}
      </div>
      {r.findings.length === 0 ? (
        <p className="text-xs text-muted">No findings.</p>
      ) : (
        <ul className="space-y-1.5">
          {r.findings.map((f, i) => (
            <li key={i} className="flex flex-wrap items-center gap-1.5 text-xs">
              <Badge tone={f.level === 'error' ? 'bad' : 'warn'}>{f.level}</Badge>
              <span className="font-mono font-medium">{f.code}</span>
              <span className="text-muted">{f.message}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

const RUN_TONE: Record<string, Tone> = {
  done: 'ok',
  answered: 'ok',
  partial: 'warn',
  failed: 'bad',
  cancelled: 'neutral',
  running: 'accent',
  waiting: 'accent',
  awaiting_plan: 'warn',
};
const when = (iso: string) =>
  iso ? new Date(iso).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '';

function RunRow({ run, showName, onImprove }: { run: GardenRun; showName?: boolean; onImprove?: (run: GardenRun) => void }) {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  return (
    <li
      className="space-y-2 rounded-2xl border border-line bg-panel p-3.5 transition-colors hover:border-accent/35"
      aria-label={`Run of ${run.name}`}
    >
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="flex items-center gap-1 text-muted">
          <Clock size={12} aria-hidden />
          {when(run.at)}
        </span>
        {showName && <Badge>{run.kind} {run.name}</Badge>}
        <Badge tone={RUN_TONE[run.status] ?? 'neutral'}>{run.status.replace('_', ' ')}</Badge>
        {run.cost_usd > 0 && <span className="font-mono text-muted">${run.cost_usd.toFixed(3)}</span>}
        <span className="ml-auto flex flex-wrap items-center gap-2">
          {run.message_id != null && <FeedbackButtons target="answer" id={String(run.message_id)} />}
          {onImprove && (
            <button
              type="button"
              className="cursor-pointer font-medium text-accent hover:underline"
              onClick={() => onImprove(run)}
            >
              Improve this
            </button>
          )}
          {run.session && (
            <button
              type="button"
              className="cursor-pointer font-medium text-accent hover:underline"
              onClick={() => void navigate({ to: '/chat/$sid', params: { sid: run.session } })}
            >
              Open chat
            </button>
          )}
        </span>
      </div>
      <p className="text-sm font-medium leading-snug">{run.task || '—'}</p>
      {run.output ? (
        <div className="space-y-1.5">
          <button
            type="button"
            aria-expanded={open}
            className="cursor-pointer text-xs font-medium text-accent hover:underline"
            onClick={() => setOpen(!open)}
          >
            {open ? 'Hide the answer' : 'Show the answer'}
          </button>
          {open && (
            <pre
              className="max-h-64 overflow-auto whitespace-pre-wrap rounded-xl border border-line bg-surface-2 p-3 font-mono text-xs"
              aria-label="Answer"
            >
              {run.output}
            </pre>
          )}
        </div>
      ) : (
        <p className="text-xs text-muted">No answer yet.</p>
      )}
    </li>
  );
}

function Runs({ kind, name, onImprove }: { kind?: 'agent' | 'skill'; name?: string; onImprove?: (run: GardenRun) => void }) {
  const [itemFilter, setItemFilter] = useState('');
  const [kindFilter, setKindFilter] = useState<'all' | 'agent' | 'skill'>('all');
  const q = useGardenRuns(kind, name);
  if (q.isLoading) return <Skeleton variant="line" count={2} />;
  if (q.error) return <ErrorState error={q.error} retry={() => void q.refetch()} />;
  const runs = q.data?.runs ?? [];
  if (!runs.length) {
    return (
      <div className="rounded-2xl border border-dashed border-line bg-surface-2/60 p-6 text-center">
        <p className="text-xs text-muted">
          {name
            ? 'Not used in chat yet. Tag it with @ to give it a task.'
            : 'Nothing has been run yet. Tag an agent or skill in a chat with @.'}
        </p>
      </div>
    );
  }

  const options = !name
    ? [...new Map(runs.map((r) => [`${r.kind}:${r.name}`, { key: `${r.kind}:${r.name}`, label: `${r.kind}: ${r.name}` }])).values()]
    : [];
  const visible = !name
    ? runs.filter((r) => (kindFilter === 'all' || r.kind === kindFilter) && (!itemFilter || `${r.kind}:${r.name}` === itemFilter))
    : runs;
  const doneCount = visible.filter((r) => r.status === 'done' || r.status === 'answered').length;
  const totalCost = visible.reduce((sum, r) => sum + (r.cost_usd || 0), 0);

  return (
    <div className="space-y-3">
      {!name && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-line bg-panel px-3.5 py-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center gap-1 rounded-full bg-fg/[0.04] p-0.5 ring-1 ring-line/70" role="group" aria-label="Run kind filter">
              {(['all', 'agent', 'skill'] as const).map((k) => (
                <button
                  key={k}
                  type="button"
                  aria-pressed={kindFilter === k}
                  onClick={() => setKindFilter(k)}
                  className={cn(
                    'cursor-pointer rounded-full px-2.5 py-1 text-xs capitalize transition-colors',
                    kindFilter === k ? 'bg-accent text-white' : 'text-muted hover:text-fg',
                  )}
                >
                  {k === 'all' ? 'All' : `${k}s`}
                </button>
              ))}
            </div>
            {options.length > 1 && (
              <Select
                aria-label="Filter runs by item"
                className="h-8 max-w-60 text-xs"
                value={itemFilter}
                onChange={(e) => setItemFilter(e.target.value)}
              >
                <option value="">All items ({runs.length})</option>
                {options.map((o) => (
                  <option key={o.key} value={o.key}>
                    {o.label}
                  </option>
                ))}
              </Select>
            )}
          </div>
          <div className="flex items-center gap-3 font-mono text-xs text-muted">
            <span>{visible.length} runs</span>
            <span>{doneCount} completed</span>
            {totalCost > 0 && <span>${totalCost.toFixed(3)} total</span>}
          </div>
        </div>
      )}
      <ul className="space-y-2.5" aria-label="Runs">
        {visible.map((r) => (
          <RunRow key={r.id} run={r} showName={!name} onImprove={onImprove} />
        ))}
      </ul>
    </div>
  );
}

function Outcome({ label, r }: { label: string; r: MakeResult }) {
  const text = r.text || r.message || '';
  return (
    <pre
      role="status"
      aria-label={label}
      className="max-h-48 overflow-auto whitespace-pre-wrap rounded-xl border border-line bg-surface-2 p-3 font-mono text-xs"
    >
      {text}
    </pre>
  );
}

function MakeDialog({ open, onClose, onMade }: { open: boolean; onClose: () => void; onMade: (key: string) => void }) {
  const make = useGardenMake();
  const toast = useUi((s) => s.toast);
  const [request, setRequest] = useState('');
  const [out, setOut] = useState<MakeResult | null>(null);
  const go = () =>
    make.author.mutate(
      { kind: 'skill', request: request.trim() },
      {
        onSuccess: (r) => {
          setOut(r);
          if (r.name && r.kind !== 'need') {
            onMade(`skill:${r.name}`);
            setRequest('');
          }
        },
        onError: (e) => toast({ title: 'Could not draft it', body: errorMessage(e), kind: 'error' }),
      },
    );
  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        if (!v) {
          onClose();
          setOut(null);
        }
      }}
      title="New skill"
      description="A skill is a how: steps an agent or a chat can follow. Claude drafts it; nothing goes live until you approve it."
    >
      <div className="space-y-3">
        <label className="block text-sm font-medium" htmlFor="make-request">
          What should it do?
        </label>
        <Textarea
          id="make-request"
          rows={4}
          value={request}
          onChange={(e) => setRequest(e.target.value)}
          placeholder="Describe it in plain words."
        />
        <div className="flex justify-end gap-2">
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              onClose();
              setOut(null);
            }}
          >
            Close
          </Button>
          <Button size="sm" variant="primary" disabled={make.author.isPending || !request.trim()} onClick={go}>
            {make.author.isPending ? 'Drafting…' : 'Draft with Claude'}
          </Button>
        </div>
        {out && <Outcome label="Draft result" r={out} />}
      </div>
    </Dialog>
  );
}

function TrashDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const q = useGardenTrash(open);
  const make = useGardenMake();
  const toast = useUi((s) => s.toast);
  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        if (!v) onClose();
      }}
      title="Trash"
      description="Deleted items stay here for 30 days."
    >
      {q.isLoading ? (
        <Skeleton variant="line" count={2} />
      ) : q.error ? (
        <ErrorState error={q.error} retry={() => void q.refetch()} />
      ) : (q.data ?? []).length === 0 ? (
        <p className="text-sm text-muted">The trash is empty.</p>
      ) : (
        <ul className="space-y-2" aria-label="Trash">
          {(q.data ?? []).map((t) => (
            <li key={`${t.kind}:${t.name}`} className="flex items-center gap-2 rounded-xl border border-line bg-surface-2 px-3 py-2 text-sm">
              <Badge>{t.kind}</Badge>
              <span className="font-medium">{t.name}</span>
              <span className="line-clamp-1 min-w-0 text-xs text-muted">{t.description}</span>
              <Button
                size="sm"
                className="ml-auto"
                aria-label={`Restore ${t.name}`}
                disabled={make.restore.isPending}
                onClick={() =>
                  make.restore.mutate(
                    { kind: t.kind, name: t.name },
                    {
                      onSuccess: (m) => toast({ title: t.name, body: m.message, kind: 'success' }),
                      onError: (e) => toast({ title: 'Could not restore', body: errorMessage(e), kind: 'error' }),
                    },
                  )
                }
              >
                Restore
              </Button>
            </li>
          ))}
        </ul>
      )}
    </Dialog>
  );
}

function Pre({ children, label }: { children: string; label?: string }) {
  return (
    <pre
      aria-label={label}
      className="max-h-[50vh] overflow-auto whitespace-pre-wrap rounded-xl border border-line bg-surface-2 p-3.5 font-mono text-xs"
    >
      {children}
    </pre>
  );
}

function About({ item, onOpen }: { item: GardenItem; onOpen: (kind: 'agent' | 'skill', name: string) => void }) {
  const agent = useAgentFile(item.kind === 'agent' ? item.name : null);
  const skill = useSkill(item.kind === 'skill' ? item.name : null);
  const staged = useStagedText(item.kind, item.name, item.staged);
  const isAgent = item.kind === 'agent';
  const text = (isAgent ? agent.data?.text : skill.data?.text) ?? 'Loading…';
  return (
    <div className="space-y-4">
      <div className="space-y-2 rounded-2xl border border-line bg-surface-2/70 p-3.5">
        <h4 className="text-xs font-semibold uppercase tracking-wider text-muted">Connections & tools</h4>
        {isAgent && item.tools.length > 0 && (
          <p className="text-xs">
            <span className="text-muted">Tools · </span>
            <span className="font-mono">{item.tools.join(', ')}</span>
          </p>
        )}
        {isAgent && <Links label="Carries skills" names={item.carries} onOpen={(n) => onOpen('skill', n)} />}
        {!isAgent && <Links label="Carried by agents" names={item.carried_by} onOpen={(n) => onOpen('agent', n)} />}
        {isAgent && <Links label="Works in" names={item.works_in} />}
        {isAgent && <Links label="Called by agents" names={item.called_by ?? []} onOpen={(n) => onOpen('agent', n)} />}
        {isAgent && !item.carries.length && !item.works_in.length && (
          <p className="text-xs text-muted">Not used by any team or build phase yet.</p>
        )}
        {!isAgent && !item.carried_by.length && (
          <p className="text-xs text-muted">No agent carries this skill; it is used when a chat picks it.</p>
        )}
      </div>

      {item.staged && staged.data?.text && (
        <div className="space-y-1.5 rounded-2xl border border-warn/40 bg-warn-subtle/40 p-3.5" aria-label="Change waiting for approval">
          <h4 className="text-xs font-semibold uppercase tracking-wider text-warn-fg">Change waiting for approval</h4>
          <Pre>{staged.data.text}</Pre>
        </div>
      )}

      <div className="space-y-1.5">
        <h4 className="text-xs font-semibold uppercase tracking-wider text-muted">The file behind it</h4>
        <Pre>{text}</Pre>
      </div>
    </div>
  );
}

function Check({ item }: { item: GardenItem }) {
  const make = useGardenMake();
  const toast = useUi((s) => s.toast);
  const [review, setReview] = useState<AgentReview | null>(null);
  const [task, setTask] = useState('');
  const [tried, setTried] = useState<{ passed: boolean; text: string } | null>(null);
  const err = (e: unknown) => toast({ title: 'Action failed', body: errorMessage(e), kind: 'error' });
  const who = { kind: item.kind, name: item.name };
  return (
    <div className="space-y-4">
      <div className="space-y-2.5 rounded-2xl border border-line bg-panel p-3.5">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h4 className="text-sm font-semibold">Safety & lint review</h4>
            <p className="text-xs text-muted">Runs local deterministic checks without spending model tokens.</p>
          </div>
          <Button size="sm" disabled={make.review.isPending} onClick={() => make.review.mutate(who, { onSuccess: setReview, onError: err })}>
            {make.review.isPending ? 'Reviewing…' : `Review this ${item.kind}`}
          </Button>
        </div>
        {review && <Findings r={review} />}
      </div>

      <div className="space-y-2.5 rounded-2xl border border-line bg-panel p-3.5">
        <label className="block text-sm font-semibold" htmlFor={`try-${item.name}`}>
          Try it on a task (dry run, nothing is changed)
        </label>
        <Textarea
          id={`try-${item.name}`}
          aria-label={`Task for ${item.name}`}
          rows={2}
          value={task}
          onChange={(e) => setTask(e.target.value)}
          placeholder="What should it do?"
        />
        <Button
          size="sm"
          disabled={make.trial.isPending || !task.trim()}
          onClick={() => make.trial.mutate({ ...who, request: task.trim() }, { onSuccess: setTried, onError: err })}
        >
          <FlaskConical size={14} /> {make.trial.isPending ? 'Trying…' : 'Try (dry run)'}
        </Button>
        {tried && (
          <pre
            className="max-h-48 overflow-auto whitespace-pre-wrap rounded-xl border border-line bg-surface-2 p-3 font-mono text-xs"
            aria-label="Trial result"
          >
            {tried.passed ? 'Trial passed.\n' : 'Trial did not pass.\n'}
            {tried.text}
          </pre>
        )}
      </div>
    </div>
  );
}

function History({ name }: { name: string }) {
  const q = useSkillVersions(name);
  const make = useGardenMake();
  const toast = useUi((s) => s.toast);
  const versions = q.data?.versions ?? [];
  if (versions.length < 2) return <p className="text-xs text-muted">Only one version so far.</p>;
  return (
    <ul className="space-y-1.5" aria-label="Versions">
      {[...versions]
        .sort((a, b) => b.version - a.version)
        .map((v) => (
          <li key={v.version} className="flex items-center gap-2 rounded-xl border border-line bg-surface-2 px-3 py-1.5 text-sm">
            <span className="font-mono font-medium">v{v.version}</span>
            {v.is_current && <Badge tone="ok">live</Badge>}
            {!v.is_current && (
              <Button
                size="sm"
                className="ml-auto"
                disabled={make.rollback.isPending}
                onClick={() =>
                  make.rollback.mutate(
                    { name, target_version: v.version },
                    {
                      onSuccess: () => toast({ title: name, body: `Went back to v${v.version}.`, kind: 'success' }),
                      onError: (e) => toast({ title: 'Could not go back', body: errorMessage(e), kind: 'error' }),
                    },
                  )
                }
              >
                Go back to v{v.version}
              </Button>
            )}
          </li>
        ))}
    </ul>
  );
}

function Change({ item, onEdit, initialWish }: { item: GardenItem; onEdit: (name: string) => void; initialWish?: string }) {
  const make = useGardenMake();
  const toast = useUi((s) => s.toast);
  const [wish, setWish] = useState(initialWish ?? '');
  const [out, setOut] = useState<MakeResult | null>(null);
  const [sure, setSure] = useState(false);
  useEffect(() => {
    if (initialWish) setWish(initialWish);
  }, [initialWish]);
  const who = { kind: item.kind, name: item.name };
  const fail = (e: unknown) => toast({ title: 'Action failed', body: errorMessage(e), kind: 'error' });
  const done = (m: { message: string }) => toast({ title: item.name, body: m.message, kind: 'success' });
  const paused = item.status === 'disabled';
  return (
    <div className="space-y-4">
      {item.kind === 'agent' && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-line bg-surface-2 p-3.5">
          <div className="min-w-0 flex-1 space-y-1">
            <h4 className="text-sm font-semibold">Change it by hand</h4>
            <p className="text-xs text-muted">
              Add or remove skills and tools, change who it calls and how, edit the brief. It is checked as you go and staged until you approve it.
            </p>
          </div>
          <Button size="sm" variant="outline" onClick={() => onEdit(item.name)}>
            <Wrench size={14} /> Open in the builder
          </Button>
        </div>
      )}

      <div className="space-y-2 rounded-2xl border border-line bg-panel p-3.5">
        <label className="block text-sm font-semibold" htmlFor={`wish-${item.name}`}>
          What should change?
        </label>
        <Textarea
          id={`wish-${item.name}`}
          rows={3}
          value={wish}
          onChange={(e) => setWish(e.target.value)}
          placeholder="Say it in plain words. The change is staged beside the live one until you approve it."
        />
        <Button
          size="sm"
          variant="primary"
          disabled={make.revise.isPending || !wish.trim()}
          onClick={() =>
            make.revise.mutate(
              { ...who, request: wish.trim() },
              {
                onSuccess: (r) => {
                  setOut(r);
                  setWish('');
                },
                onError: fail,
              },
            )
          }
        >
          <Sparkles size={14} /> {make.revise.isPending ? 'Working…' : 'Change with Claude'}
        </Button>
        {out && <Outcome label="Change result" r={out} />}
      </div>

      {item.kind === 'skill' && (
        <div className="space-y-2 rounded-2xl border border-line bg-panel p-3.5">
          <h4 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-muted">
            <HistoryIcon size={13} aria-hidden /> Versions
          </h4>
          <History name={item.name} />
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2 border-t border-line pt-3">
        {item.kind === 'skill' && item.status !== 'draft' && (
          <Button
            size="sm"
            disabled={make.pause.isPending}
            onClick={() =>
              make.pause.mutate(
                { name: item.name, on: !paused },
                {
                  onSuccess: () => toast({ title: item.name, body: paused ? 'Resumed.' : 'Paused. Chats will not pick it.', kind: 'success' }),
                  onError: fail,
                },
              )
            }
          >
            {paused ? 'Resume' : 'Pause'}
          </Button>
        )}
        {item.origin === 'built-in' ? (
          <span className="text-xs text-muted">Ships with Kai, so it cannot be deleted.</span>
        ) : sure ? (
          <span className="flex flex-wrap items-center gap-2 text-sm" role="alert">
            Move {item.name} to the trash? It can be restored for 30 days.
            <Button size="sm" variant="danger" disabled={make.remove.isPending} onClick={() => make.remove.mutate(who, { onSuccess: done, onError: fail })}>
              Yes, move to trash
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setSure(false)}>
              Keep it
            </Button>
          </span>
        ) : (
          <Button size="sm" variant="ghost" onClick={() => setSure(true)}>
            <Trash2 size={14} /> Delete
          </Button>
        )}
      </div>
    </div>
  );
}

function Anatomy({ name, onOpen }: { name: string; onOpen: (name: string) => void }) {
  const q = useAgentView(name);
  if (q.isLoading) return <Skeleton variant="card" count={2} />;
  if (q.error || !q.data) return <ErrorState error={q.error} retry={() => void q.refetch()} />;
  return <AgentAnatomy view={q.data} onOpen={onOpen} />;
}

const DETAIL_TAB =
  'cursor-pointer rounded-full border-0 bg-transparent px-3 py-1 text-xs font-medium text-muted shadow-none transition-all hover:bg-fg/[0.06] hover:text-fg data-[state=active]:bg-accent data-[state=active]:text-white';

function Detail({
  item,
  onOpen,
  onEdit,
  onImprove,
  improveRequest,
}: {
  item: GardenItem;
  onOpen: (kind: 'agent' | 'skill', name: string) => void;
  onEdit: (name: string) => void;
  onImprove?: (run: GardenRun) => void;
  improveRequest?: { key: string; wish: string; nonce: number } | null;
}) {
  const make = useGardenMake();
  const toast = useUi((s) => s.toast);
  const setPendingTag = useUi((s) => s.setPendingTag);
  const navigate = useNavigate();
  const forMe = improveRequest?.key === keyOf(item) ? improveRequest : null;
  const [tab, setTab] = useState(forMe ? 'change' : item.kind === 'agent' ? 'anatomy' : 'about');
  useEffect(() => {
    if (forMe) setTab('change');
  }, [forMe]);
  const waiting = item.status === 'draft' || item.staged;
  const draft = item.status === 'draft';
  const isAgent = item.kind === 'agent';
  const checks = useWaitingReview(item.kind, item.name, waiting);
  const who = { kind: item.kind, name: item.name };
  const fail = (e: unknown) => toast({ title: 'Action failed', body: errorMessage(e), kind: 'error' });
  const done = (m: { message: string }) => toast({ title: item.name, body: m.message, kind: 'success' });
  const busy = make.approve.isPending || make.discard.isPending;
  const problems = checks.data?.findings.filter((f) => f.level === 'error').length ?? 0;

  return (
    <div className="flex h-full min-h-0 flex-col" aria-label={`${item.kind} ${item.name}`}>
      {/* Hero header */}
      <div className="space-y-3 border-b border-line bg-gradient-to-br from-accent/[0.06] via-panel to-panel px-5 py-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 items-start gap-3">
            <span
              className={cn(
                'grid h-10 w-10 shrink-0 place-items-center rounded-2xl border',
                isAgent
                  ? 'border-accent/30 bg-accent-subtle text-accent'
                  : 'border-violet-500/30 bg-violet-500/10 text-violet-600 dark:text-violet-400',
              )}
              aria-hidden
            >
              {isAgent ? <Bot size={18} /> : <Zap size={18} />}
            </span>
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-lg font-semibold tracking-tight">{item.name}</h3>
                <Badge tone={STATUS_TONE[item.status] ?? 'neutral'}>{item.status === 'active' ? 'live' : item.status}</Badge>
                {item.risk && <Badge tone={RISK_TONE[item.risk] ?? 'neutral'}>risk {item.risk}</Badge>}
                <Badge>{ORIGIN_LABEL[item.origin]}</Badge>
                {item.version ? <Badge>v{item.version}</Badge> : null}
              </div>
              <p className="text-sm text-muted">{item.description || 'No description yet.'}</p>
            </div>
          </div>

          <div className="flex flex-col items-end gap-1 rounded-xl border border-line bg-panel/90 px-3 py-1.5 text-right">
            <span className="font-mono text-xs font-medium">{health(item)}</span>
            {item.uses > 0 && <HealthBar uses={item.uses} rate={item.success_rate} weak={item.weak} />}
          </div>
        </div>

        {/* Relationship quick-links */}
        {(item.carries.length > 0 || item.carried_by.length > 0 || item.works_in.length > 0) && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 pt-0.5">
            {isAgent && <Links label="Carries" names={item.carries} onOpen={(n) => onOpen('skill', n)} />}
            {!isAgent && <Links label="Carried by" names={item.carried_by} onOpen={(n) => onOpen('agent', n)} />}
            {isAgent && <Links label="Works in" names={item.works_in} />}
          </div>
        )}

        {waiting && checks.data && (
          <div
            className={cn(
              'flex flex-wrap items-center gap-2 rounded-xl border px-3 py-2 text-xs',
              checks.data.ok ? 'border-ok/35 bg-ok-subtle/50' : 'border-bad/40 bg-bad-subtle/50',
            )}
            aria-label="Checks summary"
          >
            {checks.data.ok ? <CheckCircle2 size={14} className="text-ok-fg" aria-hidden /> : <ShieldAlert size={14} className="text-bad-fg" aria-hidden />}
            <Badge tone={checks.data.ok ? 'ok' : 'bad'}>
              {checks.data.ok ? 'Passes the checks' : `${problems} problem${problems === 1 ? '' : 's'} found`}
            </Badge>
            {checks.data.verified === false && <Badge tone="bad">changed since verified</Badge>}
            <button type="button" className="cursor-pointer font-medium text-accent hover:underline" onClick={() => setTab('check')}>
              See the review
            </button>
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2 pt-0.5">
          {draft || item.staged ? (
            <>
              <Button size="sm" variant="primary" disabled={busy} onClick={() => make.approve.mutate(who, { onSuccess: done, onError: fail })}>
                {draft ? 'Approve and make live' : 'Approve the change'}
              </Button>
              <Button size="sm" disabled={busy} onClick={() => make.discard.mutate(who, { onSuccess: done, onError: fail })}>
                {draft ? 'Discard the draft' : 'Discard the change'}
              </Button>
            </>
          ) : null}
          {item.status === 'active' ? (
            <Button
              size="sm"
              variant={waiting ? 'outline' : 'primary'}
              onClick={() => {
                setPendingTag({ kind: item.kind, name: item.name });
                void navigate({ to: '/chat' });
              }}
            >
              <MessageSquarePlus size={14} /> Use in chat
            </Button>
          ) : draft ? (
            <span className="text-xs text-muted">Approve it before it can be used in chat. You can still try it as a dry run.</span>
          ) : null}
          {isAgent && (
            <Button size="sm" variant="outline" onClick={() => onEdit(item.name)}>
              <Wrench size={14} /> Edit in builder
            </Button>
          )}
          {item.weak && (
            <Button size="sm" variant="outline" onClick={() => setTab('change')}>
              <Sparkles size={14} /> Improve
            </Button>
          )}
        </div>
      </div>

      {/* Studio sub-tabs */}
      <Tabs value={tab} onValueChange={setTab} className="flex min-h-0 flex-1 flex-col">
        <div className="border-b border-line/60 bg-surface-2/40 px-5 py-2">
          <TabsList className="flex-nowrap gap-1 rounded-full bg-fg/[0.04] p-0.5 ring-1 ring-line/60">
            {isAgent && <TabsTrigger value="anatomy" className={DETAIL_TAB}>Anatomy</TabsTrigger>}
            <TabsTrigger value="about" className={DETAIL_TAB}>{isAgent ? 'File' : 'About'}</TabsTrigger>
            <TabsTrigger value="activity" className={DETAIL_TAB}>Activity</TabsTrigger>
            <TabsTrigger value="check" className={DETAIL_TAB}>Check</TabsTrigger>
            <TabsTrigger value="change" className={DETAIL_TAB}>Change</TabsTrigger>
          </TabsList>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          {isAgent && (
            <TabsContent value="anatomy">
              <Anatomy name={item.name} onOpen={(n) => onOpen('agent', n)} />
            </TabsContent>
          )}
          <TabsContent value="about">
            <About item={item} onOpen={onOpen} />
          </TabsContent>
          <TabsContent value="activity">
            <Runs kind={item.kind} name={item.name} onImprove={onImprove} />
          </TabsContent>
          <TabsContent value="check">
            <Check item={item} />
          </TabsContent>
          <TabsContent value="change">
            <Change item={item} onEdit={onEdit} initialWish={forMe?.wish} />
          </TabsContent>
        </div>
      </Tabs>
    </div>
  );
}

type StatusFilter = 'all' | 'active' | 'draft' | 'staged';
const STATUS_FILTERS: { id: StatusFilter; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'active', label: 'Live' },
  { id: 'draft', label: 'Draft' },
  { id: 'staged', label: 'Change waiting' },
];

function Roster({
  selected,
  setSelected,
  onEdit,
  needle,
  onImprove,
  improveRequest,
}: {
  selected: string | null;
  setSelected: (k: string | null) => void;
  onEdit: (name: string) => void;
  needle: string;
  onImprove: (run: GardenRun) => void;
  improveRequest: { key: string; wish: string; nonce: number } | null;
}) {
  const q = useGarden();
  const [status, setStatus] = useState<StatusFilter>('all');
  const all = [...(q.data?.agents ?? []), ...(q.data?.skills ?? [])];
  const n = needle.trim().toLowerCase();
  const matchesStatus = (i: GardenItem) =>
    status === 'all' ||
    (status === 'active' && i.status === 'active') ||
    (status === 'draft' && i.status === 'draft') ||
    (status === 'staged' && i.staged);
  const shown = (kind: 'agent' | 'skill') =>
    all.filter((i) => i.kind === kind && matchesStatus(i) && (!n || `${i.name} ${i.description}`.toLowerCase().includes(n)));
  const agents = shown('agent'),
    skills = shown('skill');
  const first = agents[0] ?? skills[0];
  const current = all.find((i) => keyOf(i) === selected) ?? null;
  useEffect(() => {
    if (q.data && current === null && first) setSelected(keyOf(first));
  }, [q.data, current, first, setSelected]);
  if (q.isLoading) return <div className="px-4 sm:px-6"><Skeleton variant="card" count={3} /></div>;
  if (q.error || !q.data) return <div className="px-4 sm:px-6"><ErrorState error={q.error} retry={() => void q.refetch()} /></div>;
  const waiting = all.filter((i) => i.status === 'draft' || i.staged);

  return (
    <div className="flex h-full min-h-0 flex-col gap-3 px-4 pb-4 sm:px-6">
      {waiting.length > 0 && (
        <div
          className="flex flex-wrap items-center gap-2 rounded-2xl border border-warn/35 bg-warn-subtle/70 px-3.5 py-2 text-xs text-warn-fg"
          role="status"
        >
          <AlertTriangle size={14} className="shrink-0" aria-hidden />
          Waiting for you:{' '}
          {waiting.map((w, i) => (
            <span key={keyOf(w)} className="inline-flex items-center gap-1">
              {i > 0 && ' · '}
              <button
                type="button"
                className="cursor-pointer rounded-full bg-panel/80 px-2 py-0.5 font-medium underline hover:bg-panel"
                onClick={() => setSelected(keyOf(w))}
              >
                {w.name}
              </button>{' '}
              ({w.status === 'draft' ? 'draft' : 'change staged'})
            </span>
          ))}
          <span className="text-warn-fg/80">Open one to read it and approve or discard it.</span>
        </div>
      )}

      <div className="grid min-h-0 flex-1 gap-4 max-md:grid-rows-[minmax(0,15rem)_minmax(0,1fr)] md:grid-cols-[22rem_minmax(0,1fr)]">
        <div className="flex min-h-0 flex-col gap-3">
          <div className="flex flex-wrap items-center gap-1 rounded-2xl border border-line bg-panel p-1.5" role="group" aria-label="Status filter">
            {STATUS_FILTERS.map((f) => (
              <button
                key={f.id}
                type="button"
                aria-pressed={status === f.id}
                onClick={() => setStatus(f.id)}
                className={cn(
                  'cursor-pointer rounded-xl px-2.5 py-1 text-xs font-medium transition-colors',
                  status === f.id ? 'bg-accent text-white shadow-xs' : 'text-muted hover:bg-fg/[0.05] hover:text-fg',
                )}
              >
                {f.label}
              </button>
            ))}
          </div>

          <div className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-1" data-testid="garden-list">
            <Shelf title="Agents" icon={<Bot size={13} />} items={agents} selected={selected} onSelect={setSelected} />
            <Shelf title="Skills" icon={<Zap size={13} />} items={skills} selected={selected} onSelect={setSelected} />
          </div>
        </div>

        <Card className="min-h-0 overflow-hidden rounded-2xl p-0 shadow-xs" data-testid="garden-detail">
          {current ? (
            <Detail
              key={keyOf(current)}
              item={current}
              onOpen={(kind, name) => setSelected(`${kind}:${name}`)}
              onEdit={onEdit}
              onImprove={onImprove}
              improveRequest={improveRequest}
            />
          ) : (
            <Empty icon={<Sprout size={20} />} title="Nothing here yet" hint="Make an agent or a skill with the button above." />
          )}
        </Card>
      </div>
    </div>
  );
}

function SkillDots({ skills }: { skills: string[] }) {
  if (!skills.length) return null;
  return (
    <span
      className="mt-1.5 flex flex-wrap items-center gap-1"
      aria-label={`Carries skills: ${skills.join(', ')}`}
      title={`Skills: ${skills.join(', ')}`}
    >
      {skills.map((s) => (
        <span key={s} className="h-2 w-2 rounded-full bg-accent/85 ring-2 ring-accent/20" title={s} aria-hidden />
      ))}
    </span>
  );
}

function RoleChip({ cell, skills, onOpen }: { cell: RoleCell; skills: string[]; onOpen: (name: string) => void }) {
  return (
    <button
      type="button"
      onClick={() => onOpen(cell.role_id)}
      aria-label={`Open agent ${cell.role_id}`}
      className={cn(
        'flex w-full min-w-36 cursor-pointer flex-col rounded-xl border bg-panel px-3 py-2 text-left text-sm transition-all hover:-translate-y-px hover:border-accent/60 hover:shadow-xs',
        cell.exists ? 'border-line' : 'border-bad/50 bg-bad-subtle/30',
      )}
    >
      <span className="flex items-center gap-1.5 font-medium">
        {cell.title}
        {repeat(cell) && <Badge>{repeat(cell)}</Badge>}
      </span>
      <span className="font-mono text-xs text-muted">{cell.exists ? cell.role_id : 'agent file is missing'}</span>
      <SkillDots skills={skills} />
    </button>
  );
}

function MapView({ onOpen }: { onOpen: (name: string) => void }) {
  const q = usePipelines();
  const garden = useGarden();
  if (q.isLoading) return <Skeleton variant="card" count={2} />;
  if (q.error || !q.data) return <ErrorState error={q.error} retry={() => void q.refetch()} />;
  const carriesByAgent = new Map((garden.data?.agents ?? []).map((a) => [a.name, a.carries]));
  const phases = [...q.data.build].sort((a, b) => PHASE_ORDER.indexOf(a.phase) - PHASE_ORDER.indexOf(b.phase));
  return (
    <div className="h-full space-y-4 overflow-y-auto px-4 pb-4 sm:px-6">
      <Card className="space-y-3 rounded-2xl border-line bg-panel p-4" aria-label="Build job">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="flex items-center gap-1.5 text-sm font-semibold">
              <GitBranch size={15} className="text-accent" aria-hidden /> Build job (/build)
            </h3>
            <p className="text-xs text-muted">Runs these phases in order; each phase acts as the agent shown.</p>
          </div>
          <Badge tone="accent">{phases.length} phases</Badge>
        </div>
        <div className="flex flex-wrap items-center gap-2 rounded-xl border border-dashed border-line bg-surface-2/60 p-3" role="list">
          {phases.map((p, i) => (
            <div key={p.phase} className="flex items-center gap-2" role="listitem">
              {i > 0 && <ArrowRight size={14} className="text-muted" aria-hidden />}
              <button
                type="button"
                aria-label={`Open agent ${p.role_id} (phase ${p.phase})`}
                onClick={() => onOpen(p.role_id)}
                className={cn(
                  'cursor-pointer rounded-xl border bg-panel px-3 py-2 text-left text-xs transition-all hover:-translate-y-px hover:border-accent/60',
                  p.exists ? 'border-line' : 'border-bad/50 bg-bad-subtle/30',
                )}
              >
                <span className="block uppercase tracking-wide text-muted">{p.phase}</span>
                <span className="font-semibold">{p.role_id}</span>
                <SkillDots skills={carriesByAgent.get(p.role_id) ?? []} />
              </button>
            </div>
          ))}
        </div>
      </Card>

      {q.data.teams.map((t) => {
        const s = SHAPE_LABEL[t.shape];
        return (
          <Card key={t.name} className="space-y-3 rounded-2xl border-line bg-panel p-4" aria-label={`${t.name} team`}>
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-semibold">{t.name} team</h3>
              <Badge tone="accent">{s.label}</Badge>
              {t.caps.max_agents ? <Badge>up to {t.caps.max_agents} agents</Badge> : null}
              {t.caps.revisions ? <Badge>{t.caps.revisions} revisions</Badge> : null}
            </div>
            <p className="text-xs text-muted">{t.description}</p>
            <div
              className="flex flex-wrap items-stretch gap-3 rounded-xl border border-dashed border-line bg-surface-2/60 p-3"
              role="list"
              aria-label={`${s.label} flow`}
            >
              {t.columns.map((col, i) => (
                <div key={i} className="flex items-center gap-3" role="listitem">
                  {i > 0 && <ArrowRight size={16} className="shrink-0 text-muted" aria-hidden />}
                  <div className="flex flex-col gap-1.5">
                    <span className="text-xs font-medium uppercase tracking-wide text-muted">
                      {t.shape === 'pipeline' ? `step ${i + 1}` : i === 0 ? s.first : s.last}
                    </span>
                    {col.map((c) => (
                      <RoleChip key={c.role_id} cell={c} skills={carriesByAgent.get(c.role_id) ?? []} onOpen={onOpen} />
                    ))}
                  </div>
                </div>
              ))}
            </div>
            {t.note && <p className="text-xs text-muted">{t.note}</p>}
          </Card>
        );
      })}
    </div>
  );
}

function BuilderHost({ edit, onClose, onSaved }: { edit: string | null; onClose: () => void; onSaved: (name: string) => void }) {
  const q = useAgentView(edit);
  if (edit && q.isLoading) return <div className="px-4 sm:px-6"><Skeleton variant="card" count={3} /></div>;
  if (edit && (q.error || !q.data)) return <div className="px-4 sm:px-6"><ErrorState error={q.error} retry={() => void q.refetch()} /></div>;
  return (
    <Card className="mt-3 min-h-0 flex-1 overflow-hidden rounded-2xl p-0" data-testid="agent-builder-host">
      <AgentBuilder editing={!!edit} initial={edit && q.data ? formOf(q.data) : undefined} onClose={onClose} onSaved={onSaved} />
    </Card>
  );
}

const SEG =
  'cursor-pointer rounded-full border-0 bg-transparent px-3.5 py-1 text-sm font-medium text-muted shadow-none transition-all hover:bg-fg/[0.06] hover:text-fg data-[state=active]:bg-accent data-[state=active]:text-white data-[state=active]:shadow-[0_0_14px_-3px] data-[state=active]:shadow-accent';

function CommandBar({
  tab,
  needle,
  setNeedle,
  onTrash,
  onSkill,
  onAgent,
}: {
  tab: string;
  needle: string;
  setNeedle: (v: string) => void;
  onTrash: () => void;
  onSkill: () => void;
  onAgent: () => void;
}) {
  const q = useGarden();
  const agents = q.data?.agents ?? [],
    skills = q.data?.skills ?? [];
  const all = [...agents, ...skills];
  const waiting = all.filter((i) => i.status === 'draft' || i.staged).length;
  const live = all.filter((i) => i.status === 'active').length;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2.5 border-b border-line bg-gradient-to-r from-accent/[0.09] via-panel to-panel px-4 py-3 sm:px-6">
      <div className="flex items-center gap-2.5">
        <span
          className="grid h-8 w-8 place-items-center rounded-xl bg-accent/15 text-accent shadow-[0_0_18px_-4px] shadow-accent"
          aria-hidden
        >
          <Sprout size={16} />
        </span>
        <div className="leading-tight">
          <div className="text-base font-semibold tracking-tight">Garden</div>
          <div className="font-mono text-[11px] text-muted" aria-label="Counts">
            {agents.length} agents · {skills.length} skills · {live} live
            {waiting > 0 ? ` · ${waiting} waiting` : ''}
          </div>
        </div>
      </div>

      <TabsList className="flex-nowrap gap-0.5 rounded-full bg-fg/[0.04] p-0.5 ring-1 ring-line/70">
        <TabsTrigger value="roster" className={SEG}>
          Roster
        </TabsTrigger>
        <TabsTrigger value="map" className={SEG}>
          Map
        </TabsTrigger>
        <TabsTrigger value="runs" className={SEG}>
          <Activity size={13} className="mr-1 inline" aria-hidden />
          Runs
        </TabsTrigger>
      </TabsList>

      {tab === 'roster' && (
        <>
          <ul className="hidden items-center gap-3 text-[11px] text-muted xl:flex" aria-label="Colour key">
            {(Object.keys(ORIGIN_DOT) as GardenOrigin[]).map((o) => (
              <li key={o} className="flex items-center gap-1.5">
                <span className={cn('h-2 w-2 rounded-full', ORIGIN_DOT[o])} aria-hidden />
                {ORIGIN_LABEL[o]}
              </li>
            ))}
          </ul>
          <div className="relative min-w-40 max-w-60 flex-1">
            <Search size={14} className="pointer-events-none absolute left-3 top-2 text-muted" aria-hidden />
            <Input
              aria-label="Search the garden"
              className="h-8 rounded-full pl-8"
              value={needle}
              onChange={(e) => setNeedle(e.target.value)}
              placeholder="Search agents & skills…"
            />
          </div>
        </>
      )}

      <div className="ml-auto flex items-center gap-2">
        <Button size="sm" variant="ghost" aria-label="Trash" onClick={onTrash}>
          <Trash2 size={14} />
        </Button>
        <Button size="sm" variant="outline" onClick={onSkill}>
          New skill
        </Button>
        <Button size="sm" variant="primary" onClick={onAgent}>
          <Sprout size={14} /> New agent
        </Button>
      </div>
    </div>
  );
}

export function GardenPage() {
  const [tab, setTab] = useState('roster');
  const [selected, setSelected] = useState<string | null>(null);
  const [making, setMaking] = useState(false);
  const [trash, setTrash] = useState(false);
  const [needle, setNeedle] = useState('');
  const [building, setBuilding] = useState<{ edit: string | null } | null>(null);
  const [improveRequest, setImproveRequest] = useState<{ key: string; wish: string; nonce: number } | null>(null);
  const handleImprove = (run: GardenRun) => {
    const key = `${run.kind}:${run.name}`;
    setSelected(key);
    setTab('roster');
    setImproveRequest({ key, wish: run.task ? `Improve how it handled: ${run.task}` : '', nonce: Date.now() });
  };
  return (
    <Page width="full" hideHeader title="Garden">
      {building ? (
        <div className="flex min-h-0 flex-1 flex-col px-4 pb-4 sm:px-6">
          <BuilderHost
            edit={building.edit}
            onClose={() => setBuilding(null)}
            onSaved={(n) => {
              setBuilding(null);
              setSelected(`agent:${n}`);
              setTab('roster');
            }}
          />
        </div>
      ) : (
        <Tabs value={tab} onValueChange={setTab} className="flex min-h-0 flex-1 flex-col gap-3">
          <CommandBar
            tab={tab}
            needle={needle}
            setNeedle={setNeedle}
            onTrash={() => setTrash(true)}
            onSkill={() => setMaking(true)}
            onAgent={() => setBuilding({ edit: null })}
          />
          <TabsContent value="roster" className="min-h-0 flex-1">
            <Roster
              selected={selected}
              setSelected={setSelected}
              onEdit={(n) => setBuilding({ edit: n })}
              needle={needle}
              onImprove={handleImprove}
              improveRequest={improveRequest}
            />
          </TabsContent>
          <TabsContent value="runs" className="min-h-0 flex-1 overflow-y-auto px-4 pb-4 sm:px-6">
            <Runs onImprove={handleImprove} />
          </TabsContent>
          <TabsContent value="map" className="min-h-0 flex-1">
            <MapView
              onOpen={(name) => {
                setSelected(`agent:${name}`);
                setTab('roster');
              }}
            />
          </TabsContent>
        </Tabs>
      )}
      <MakeDialog
        open={making}
        onClose={() => setMaking(false)}
        onMade={(k) => {
          setSelected(k);
          setTab('roster');
        }}
      />
      <TrashDialog open={trash} onClose={() => setTrash(false)} />
    </Page>
  );
}
