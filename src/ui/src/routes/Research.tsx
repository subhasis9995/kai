import { Link, useParams } from '@tanstack/react-router';
import { Download, MessageSquare, Pause, Play, Plus, Printer, Search, Square, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import {
  isActiveResearch,
  isLiveResearch,
  isResumableResearch,
  toAnswerSources,
  useAddQuestion,
  useAskResearch,
  useDeepenResearch,
  useRemoveQuestion,
  useResearchAction,
  useResearchSettings,
  useSaveResearchSettings,
  useResearchReport,
  useResearchReports,
  useStartResearch,
  type Depth,
  type Lens,
  type ReportBody,
  type ReportSection,
  type ResearchAction,
  type ResearchReport,
  type ResearchStatus,
} from '@/api/researchHooks';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Page } from '@/components/ui/page';
import { OutlineRail } from '@/features/common/OutlineRail';
import { Stepper } from '@/features/common/Stepper';
import { Input } from '@/components/ui/input';
import { TokenBadge } from '@/components/TokenBadge';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { AnswerView } from '@/features/chat/answer/AnswerView';
import type { AnswerBlock } from '@/features/chat/answer/types';
import { ProgressView } from '@/features/work/WorkCard';
import { useUi } from '@/store/ui';
import { AddToChatButton } from '@/features/share/AddToChatButton';

const TONE: Record<ResearchStatus, Tone> = {
  scoping: 'accent', planning: 'accent', researching: 'accent', synthesizing: 'accent', reviewing: 'accent',
  awaiting_plan: 'warn', paused: 'warn', ready: 'ok', failed: 'bad', cancelled: 'neutral', interrupted: 'bad',
};
const LABEL: Record<ResearchStatus, string> = {
  scoping: 'Starting', planning: 'Planning', researching: 'Researching', synthesizing: 'Writing', reviewing: 'Finishing',
  awaiting_plan: 'Plan to approve', paused: 'Paused', ready: 'Ready', failed: 'Failed', cancelled: 'Cancelled', interrupted: 'Interrupted',
};
const LENS_LABEL: Record<Lens, string> = { market: 'Competitor & market', academic: 'Academic review', explainer: 'Explainer' };
const CONF_TONE = { high: 'ok', medium: 'warn', low: 'bad' } as const;

const titleOf = (r: Pick<ResearchReport, 'title' | 'topic'>) => r.title || `Research: ${r.topic}`;
const hasReport = (r: ResearchReport): r is ResearchReport & { report: ReportBody } => !!r.report && 'sections' in r.report && r.version > 0;
const view = (blocks: AnswerBlock[]) => ({ v: 1, by: 'rules' as const, shape: 'structured' as const, blocks });

/** Pause, resume / approve, and cancel for a report; used on the list and on the report page. */
export function ResearchActions({ r }: { r: Pick<ResearchReport, 'id' | 'status' | 'title' | 'topic'> }) {
  const act = useResearchAction();
  const toast = useUi((s) => s.toast);
  const go = (action: ResearchAction, fail: string) => act.mutate({ id: r.id, action }, { onError: (e) => toast({ title: fail, body: errorMessage(e), kind: 'error' }) });
  const name = titleOf(r);
  return (
    <div className="flex items-center gap-2 print:hidden">
      {isActiveResearch(r.status) ? (
        <Button size="sm" aria-label={`Pause ${name}`} disabled={act.isPending} onClick={() => go('pause', 'Could not pause')}>
          <Pause size={14} /> Pause
        </Button>
      ) : null}
      {r.status === 'awaiting_plan' ? (
        <Button size="sm" variant="primary" aria-label={`Approve plan ${name}`} disabled={act.isPending} onClick={() => go('approve', 'Could not start')}>
          <Play size={14} /> Approve and start
        </Button>
      ) : null}
      {isResumableResearch(r.status) ? (
        <Button size="sm" aria-label={`Resume ${name}`} disabled={act.isPending} onClick={() => go('resume', 'Could not resume')}>
          <Play size={14} /> Resume
        </Button>
      ) : null}
      {isLiveResearch(r.status) ? (
        <Button size="sm" variant="ghost" aria-label={`Cancel ${name}`} disabled={act.isPending} onClick={() => go('cancel', 'Could not cancel')}>
          <Square size={14} /> Cancel
        </Button>
      ) : null}
    </div>
  );
}

function SettingsStrip() {
  const q = useResearchSettings();
  const save = useSaveResearchSettings();
  const toast = useUi((s) => s.toast);
  const [budget, setBudget] = useState<string | null>(null);
  const s = q.data;
  if (!s) return null;
  const shown = budget ?? String(s.budget_usd);
  return (
    <details className="rounded-lg border border-line bg-panel px-3 py-2 text-sm">
      <summary className="cursor-pointer text-muted">Limits and approval: ${s.budget_usd.toFixed(2)} per report, plan approval for {s.approve_plan === 'deep' ? 'deep runs' : s.approve_plan === 'always' ? 'every run' : 'no run'}</summary>
      <form
        className="mt-2 flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          const n = Number(shown);
          if (!(n >= 0.1 && n <= s.budget_max_usd)) return;
          save.mutate({ budget_usd: n }, { onSuccess: () => setBudget(null), onError: (er) => toast({ title: 'Could not save', body: errorMessage(er), kind: 'error' }) });
        }}
      >
        <label className="flex flex-col gap-1 text-xs text-muted">Spending cap per report (USD)
          <Input aria-label="Spending cap per report" type="number" step="any" min="0.1" max={s.budget_max_usd} value={shown} onChange={(e) => setBudget(e.target.value)} className="w-32" />
        </label>
        <Button type="submit" size="sm" disabled={save.isPending}>Save</Button>
        <label className="flex flex-col gap-1 text-xs text-muted">Show the plan before researching
          <select aria-label="Plan approval" className="h-9 rounded-lg border border-line bg-panel px-2 text-sm text-fg" value={s.approve_plan}
            onChange={(e) => save.mutate({ approve_plan: e.target.value as 'deep' | 'always' | 'never' }, { onError: (er) => toast({ title: 'Could not save', body: errorMessage(er), kind: 'error' }) })}>
            <option value="deep">Deep runs only</option>
            <option value="always">Every run</option>
            <option value="never">Never</option>
          </select>
        </label>
      </form>
    </details>
  );
}

export function ResearchPage() {
  const q = useResearchReports();
  const start = useStartResearch();
  const toast = useUi((s) => s.toast);
  const [topic, setTopic] = useState('');
  const [lens, setLens] = useState<Lens | ''>('');
  const [depth, setDepth] = useState<Depth | ''>('');
  const reports = q.data?.reports ?? [];
  const sel = 'h-9 rounded-lg border border-line bg-panel px-2 text-sm text-fg';
  return (
    <Page title="Deep research" width="read">
    <div className="space-y-4" data-testid="research-scroll">
      <form
        className="space-y-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (topic.trim().length < 2) return;
          start.mutate({ topic: topic.trim(), lens, depth }, { onSuccess: () => setTopic(''), onError: (er) => toast({ title: 'Could not start', body: errorMessage(er), kind: 'error' }) });
        }}
      >
        <div className="flex gap-2">
          <Input aria-label="What should I research?" placeholder="e.g. the EV battery market in India, or CRISPR gene editing" value={topic} onChange={(e) => setTopic(e.target.value)} />
          <Button type="submit" disabled={start.isPending || topic.trim().length < 2}><Search size={15} /> Research</Button>
        </div>
        <div className="flex flex-wrap gap-2 text-sm text-muted">
          <label className="flex items-center gap-1.5">Lens
            <select aria-label="Lens" className={sel} value={lens} onChange={(e) => setLens(e.target.value as Lens | '')}>
              <option value="">Auto</option>
              <option value="market">Competitor and market</option>
              <option value="academic">Academic (PhD-style)</option>
              <option value="explainer">Everything about it</option>
            </select>
          </label>
          <label className="flex items-center gap-1.5">Depth
            <select aria-label="Depth" className={sel} value={depth} onChange={(e) => setDepth(e.target.value as Depth | '')}>
              <option value="">Auto</option>
              <option value="quick">Quick (4 questions)</option>
              <option value="standard">Standard (8)</option>
              <option value="deep">Deep (12, plan to approve)</option>
            </select>
          </label>
        </div>
      </form>
      <SettingsStrip />
      {q.isLoading ? <Skeleton variant="card" count={3} /> : q.error ? <ErrorState error={q.error} retry={() => void q.refetch()} /> : reports.length === 0 ? (
        <Empty icon={<Search size={20} />} title="No research yet." hint="Describe a topic above, or type /research in any chat." />
      ) : (
        reports.map((r) => (
          <Card key={r.id} className="flex flex-col gap-2" aria-label={`Report ${titleOf(r)}`}>
            <div className="flex items-start gap-2">
              <Link to="/research/$reportId" params={{ reportId: r.id }} className="min-w-0 flex-1 truncate rounded text-base font-semibold text-fg no-underline hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent">{titleOf(r)}</Link>
              <Badge tone={TONE[r.status]}>{LABEL[r.status]}</Badge>
            </div>
            {isLiveResearch(r.status) ? <div className="text-xs text-muted">{r.step}</div> : null}
            {r.error ? <div className="text-xs text-bad-fg">{r.error}</div> : null}
            <div className="flex items-center justify-between text-xs text-muted">
              <span>{LENS_LABEL[r.lens]} · {r.depth} · ${r.cost.toFixed(2)}{r.version > 1 ? ` · v${r.version}` : ''} · <TokenBadge tokens={r.tokens} /></span>
              <ResearchActions r={r} />
            </div>
          </Card>
        ))
      )}
    </div>
    </Page>
  );
}

function planStatus(r: ResearchReport): Record<string, string> {
  const done = new Set(r.sections_done);
  const firstOpen = r.outline.find((s) => !done.has(s.id))?.id;
  const out: Record<string, string> = {};
  for (const s of r.outline) {
    const running = r.units.some((u) => s.units.includes(u.id) && u.status === 'running') || (r.status === 'synthesizing' && s.id === firstOpen);
    out[s.title] = done.has(s.id) ? 'done' : running && isActiveResearch(r.status) ? 'running' : 'todo';
  }
  return out;
}

function Progress({ r }: { r: ResearchReport }) {
  const act = useResearchAction();
  const total = r.units.length || 1;
  const fin = r.units.filter((u) => ['done', 'empty', 'failed'].includes(u.status)).length;
  const secDone = r.sections_done.length / Math.max(1, r.outline.length);
  const progress = r.status === 'ready' ? 1 : r.status === 'synthesizing' ? 0.65 + 0.3 * secDone : r.status === 'reviewing' ? 0.96 : r.units.length ? 0.05 + 0.6 * (fin / total) : 0.03;
  const status = r.status === 'ready' ? 'done' : isActiveResearch(r.status) ? 'running' : r.status === 'awaiting_plan' || r.status === 'paused' ? 'waiting' : r.status === 'cancelled' ? 'cancelled' : 'failed';
  return (
    <ProgressView
      title={titleOf(r)}
      tokens={r.tokens}
      status={status}
      step={r.step}
      progress={progress}
      started={r.created_at}
      finished={status === 'done' || status === 'failed' || status === 'cancelled' ? r.updated_at : null}
      plan={r.outline.map((s) => s.title)}
      planStatus={planStatus(r)}
      error={r.error || null}
      onCancel={isLiveResearch(r.status) ? () => act.mutate({ id: r.id, action: 'cancel' }) : undefined}
      cancelling={act.isPending}
    />
  );
}

function PlanEditor({ r }: { r: ResearchReport }) {
  const add = useAddQuestion();
  const remove = useRemoveQuestion();
  const toast = useUi((s) => s.toast);
  const [text, setText] = useState('');
  const [section, setSection] = useState('');
  const by = new Map(r.units.map((u) => [u.id, u]));
  const fail = (t: string) => (e: unknown) => toast({ title: t, body: errorMessage(e), kind: 'error' });
  return (
    <Card className="space-y-3 print:hidden" aria-label="Research plan">
      <div className="text-sm font-semibold">Research plan</div>
      <p className="text-xs text-muted">Remove questions you do not need or add your own. Nothing is searched until you approve.</p>
      {r.outline.map((s) => (
        <div key={s.id} className="space-y-1">
          <div className="text-sm font-medium">{s.title}</div>
          <ul className="space-y-1">
            {s.units.map((id) => (
              <li key={id} className="flex items-start gap-2 text-sm text-muted">
                <span className="min-w-0 flex-1">{by.get(id)?.question}</span>
                <button type="button" aria-label={`Remove question: ${by.get(id)?.question}`} className="shrink-0 text-muted hover:text-bad" onClick={() => remove.mutate({ id: r.id, uid: id }, { onError: fail('Could not remove') })}>
                  <Trash2 size={14} />
                </button>
              </li>
            ))}
          </ul>
        </div>
      ))}
      <form
        className="flex flex-wrap gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (text.trim().length < 8) return;
          add.mutate({ id: r.id, question: text.trim(), section }, { onSuccess: () => setText(''), onError: fail('Could not add') });
        }}
      >
        <Input aria-label="Add a question" placeholder="Add a question to research" value={text} onChange={(e) => setText(e.target.value)} className="min-w-[14rem] flex-1" />
        <select aria-label="Section for the new question" className="h-9 rounded-lg border border-line bg-panel px-2 text-sm" value={section} onChange={(e) => setSection(e.target.value)}>
          <option value="">Last section</option>
          {r.outline.map((s) => <option key={s.id} value={s.id}>{s.title}</option>)}
        </select>
        <Button type="submit" size="sm" disabled={add.isPending || text.trim().length < 8}><Plus size={14} /> Add</Button>
      </form>
    </Card>
  );
}

function Toc({ report }: { report: ReportBody }) {
  const items = [{ id: 'summary', title: 'Executive summary' }, ...report.sections.map((s) => ({ id: `sec-${s.id}`, title: s.title })), { id: 'limits', title: 'Limitations' }, { id: 'refs', title: 'Sources' }];
  return <OutlineRail items={items} label="Report contents" />;
}

/** Run timeline while a report is being made: plan -> evidence -> sections -> review. */
function RunStepper({ r }: { r: ResearchReport }) {
  const order = ['plan', 'evidence', 'sections', 'review'] as const;
  const at: Record<string, number> = { scoping: 0, planning: 0, awaiting_plan: 0, researching: 1, synthesizing: 2, reviewing: 3, ready: 4 };
  const failed = r.status === 'failed' || r.status === 'interrupted' || r.status === 'cancelled';
  const pos = at[r.status] ?? (r.sections_done.length ? 2 : r.units.some((u) => u.status !== 'todo') ? 1 : 0);
  const fin = r.units.filter((u) => ['done', 'empty', 'failed'].includes(u.status)).length;
  const detail: Record<(typeof order)[number], string | undefined> = {
    plan: r.outline.length ? `${r.outline.length} sections` : undefined,
    evidence: r.units.length ? `${fin}/${r.units.length} questions` : undefined,
    sections: r.outline.length ? `${r.sections_done.length}/${r.outline.length} written` : undefined,
    review: undefined,
  };
  const labels = { plan: 'Plan', evidence: 'Evidence', sections: 'Sections', review: 'Review' };
  return (
    <Stepper
      label="Research steps"
      steps={order.map((k, i) => ({
        label: labels[k],
        detail: detail[k],
        state: i < pos ? 'done' : i === pos ? (failed ? 'failed' : r.status === 'ready' ? 'done' : 'current') : 'todo',
      }))}
    />
  );
}

function Section({ s, sources }: { s: ReportSection; sources: ReturnType<typeof toAnswerSources> }) {
  return (
    <section id={`sec-${s.id}`} aria-label={s.title} className="scroll-mt-4 space-y-3 print:break-inside-avoid-page">
      <div className="flex items-center gap-2">
        <h2 className="text-base font-semibold">{s.title}</h2>
        <Badge tone={CONF_TONE[s.confidence]} title="How many independent sources back this section">{s.confidence} confidence</Badge>
      </div>
      <AnswerView view={view(s.blocks)} sources={sources} />
    </section>
  );
}

export function ReportBodyView({ r }: { r: ResearchReport & { report: ReportBody } }) {
  const sources = toAnswerSources(r.sources ?? r.report.sources);
  const used = r.report.sources;
  return (
    <div className="flex gap-6">
      <Toc report={r.report} />
      <article className="min-w-0 max-w-[72ch] flex-1 space-y-6" data-testid="report">
        {r.report.summary.length ? (
          <section id="summary" aria-label="Executive summary" className="scroll-mt-4 space-y-3 rounded-xl border border-line bg-panel p-4">
            <h2 className="text-base font-semibold">Executive summary</h2>
            <AnswerView view={view(r.report.summary)} sources={sources} />
          </section>
        ) : null}
        {r.report.sections.map((s) => <Section key={s.id} s={s} sources={sources} />)}
        {r.report.limitations.length ? (
          <section id="limits" aria-label="Limitations" className="scroll-mt-4 space-y-2">
            <h2 className="text-base font-semibold">Limitations</h2>
            <ul className="list-disc space-y-1 pl-5 text-sm text-muted">{r.report.limitations.map((x, i) => <li key={i}>{x}</li>)}</ul>
          </section>
        ) : null}
        <section id="refs" aria-label="Sources" className="scroll-mt-4 space-y-2">
          <h2 className="text-base font-semibold">Sources</h2>
          <ol className="space-y-1 text-sm">
            {used.map((s) => (
              <li key={s.n} className="flex items-baseline gap-2">
                <span className="w-6 shrink-0 text-right font-mono text-xs text-muted">{s.n}</span>
                <a href={s.url} target="_blank" rel="noopener noreferrer" className="min-w-0 truncate">{s.title || s.url}</a>
                {s.trust !== 'web' ? <Badge tone="ok">{s.trust}</Badge> : null}
              </li>
            ))}
          </ol>
        </section>
      </article>
    </div>
  );
}

function AskBox({ r }: { r: ResearchReport }) {
  const ask = useAskResearch();
  const deepen = useDeepenResearch();
  const toast = useUi((s) => s.toast);
  const [text, setText] = useState('');
  const [shown, setShown] = useState<{ q: string; a: string; covered: boolean }[]>([]);
  const qa = [...(r.flags.qa ?? []), ...shown.filter((s) => !(r.flags.qa ?? []).some((x) => x.q === s.q))];
  const busy = ask.isPending || deepen.isPending;
  return (
    <Card className="space-y-3 print:hidden" aria-label="Ask about this report">
      <div className="text-sm font-semibold">Ask about this report</div>
      {qa.map((x, i) => (
        <div key={i} className="space-y-1 text-sm">
          <div className="font-medium">{x.q}</div>
          <div className="whitespace-pre-wrap text-muted">{x.a}</div>
        </div>
      ))}
      <form className="flex flex-wrap gap-2" onSubmit={(e) => e.preventDefault()}>
        <Input aria-label="Ask a question or say what to add" placeholder="Ask a question, or say what to add (e.g. pricing in Europe)" value={text} onChange={(e) => setText(e.target.value)} className="min-w-[14rem] flex-1" />
        <Button
          type="submit"
          size="sm"
          disabled={busy || text.trim().length < 3}
          onClick={() => ask.mutate({ id: r.id, text: text.trim() }, { onSuccess: (o) => { setShown((s) => [...s, { q: text.trim(), a: o.answer, covered: o.covered }]); setText(''); }, onError: (e) => toast({ title: 'Could not answer', body: errorMessage(e), kind: 'error' }) })}
        >
          <MessageSquare size={14} /> Ask
        </Button>
        <Button
          size="sm"
          disabled={busy || text.trim().length < 4}
          onClick={() => deepen.mutate({ id: r.id, text: text.trim() }, { onSuccess: () => setText(''), onError: (e) => toast({ title: 'Could not add', body: errorMessage(e), kind: 'error' }) })}
        >
          <Plus size={14} /> Go deeper
        </Button>
      </form>
      {r.flags.deepen?.length ? <div className="text-xs text-muted">Added so far: {r.flags.deepen.join('; ')}</div> : null}
    </Card>
  );
}

export function ResearchReportPage({ reportId }: { reportId: string }) {
  const q = useResearchReport(reportId);
  if (q.isLoading)
    return (
      <Page title="Deep research" width="read">
        <Skeleton variant="card" count={4} label="Loading the report…" />
      </Page>
    );
  if (q.error || !q.data) return <ErrorState error={q.error ?? new Error('Not found')} retry={() => void q.refetch()} />;
  const r = q.data;
  const editable = r.status === 'awaiting_plan' || r.status === 'paused';
  return (
    // Report pages are wider than the read column so the outline rail fits beside a ~72ch text column.
    <Page title={titleOf(r)} width="wide" className="max-w-5xl" actions={<Badge tone={TONE[r.status]}>{LABEL[r.status]}</Badge>}>
    <div className="space-y-4 print:h-auto print:overflow-visible" data-testid="research-scroll">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
        <span>{LENS_LABEL[r.lens]} · {r.depth} · ${r.cost.toFixed(2)}{r.version > 0 ? ` · version ${r.version}` : ''}</span>
        <TokenBadge tokens={r.tokens} />
        {r.session ? <Link to="/chat/$sid" params={{ sid: r.session }} className="print:hidden">Open chat</Link> : null}
        <span className="ml-auto flex items-center gap-2 print:hidden">
          <ResearchActions r={r} />
          {r.version > 0 ? (
            <>
              <AddToChatButton kind="research" refId={r.id} />
              <a className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line px-3 text-sm text-fg no-underline hover:bg-fg/5" href={`/api/research/${r.id}/markdown`} download>
                <Download size={14} /> Markdown
              </a>
              <Button size="sm" onClick={() => window.print()}><Printer size={14} /> Print</Button>
            </>
          ) : null}
        </span>
      </div>
      {r.status !== 'ready' ? <RunStepper r={r} /> : null}
      {(r.status !== 'ready' && r.status !== 'awaiting_plan') || r.error ? <Progress r={r} /> : null}
      {isActiveResearch(r.status) && r.step ? <div className="text-xs text-muted" role="status">{r.step}</div> : null}
      {isActiveResearch(r.status) && r.version > 0 ? <div className="rounded-lg bg-accent/10 p-2 text-xs text-accent" role="status">Updating the report. You are reading version {r.version} until the new one is ready.</div> : null}
      {editable && r.outline.length ? <PlanEditor r={r} /> : null}
      {hasReport(r) ? <ReportBodyView r={r} /> : r.status === 'ready' ? <Empty title="This report has no text." /> : null}
      {r.status === 'ready' && hasReport(r) ? <AskBox r={r} /> : null}
    </div>
    </Page>
  );
}

export function ResearchReportRoute() {
  const { reportId } = useParams({ strict: false }) as { reportId?: string };
  return reportId ? <ResearchReportPage reportId={reportId} /> : null;
}
