import { TagChip } from './TagChip';
import { parseTagged } from './tags';
import { Link } from '@tanstack/react-router';
import { BrainCircuit, Copy, Layers, LayoutTemplate, Type } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import type { ChatMessage, TaskSnapshot } from '@/api/schema';
import { Badge, statusTone } from '@/components/ui/badge';
import { Collapsible } from '@/components/ui/collapsible';
import { Menu } from '@/components/ui/menu';
import { cn } from '@/lib/cn';
import { hhmm } from '@/lib/format';
import { Markdown } from '@/lib/markdown';
import { useUi } from '@/store/ui';
import { FeedbackButtons } from '@/features/feedback/FeedbackButtons';
import { BrowserCard } from '@/features/browser/BrowserCard';
import { Cards, type ChatCard } from './ChatCards';
import { InlineReview } from './InlineReview';
import { DelegateJobCard } from '@/features/delegate/DelegateJobCard';
import { DelegateSuggestion } from '@/features/delegate/DelegateSuggestion';
import { TaskCard, TaskProposal } from './TaskCard';
import { StockReviewCard } from '@/features/stocks/StockCard';
import { SkillPreview, type SkillPreviewData } from './SkillPreview';
import { TeamCard, type TeamCardData } from './TeamCard';
import { StudyActions, type StudyAction } from '@/features/study/StudyActions';
import { BuildJobCard } from '@/features/build/BuildCard';
import { ResearchReportCard } from '@/features/research/ResearchReportCard';
import { StudyCourseCard } from '@/features/study/StudyCourseCard';
import { WorkCard } from '@/features/work/WorkCard';
import { AnswerView } from './answer/AnswerView';
import { SourcesRow } from './answer/SourcesRow';
import { ShowAs } from './answer/ShowAs';
import { copyText, linkCites, normaliseSources, splitLegacySources } from './answer/sources';
import type { AnswerViewData } from './answer/types';

const TIERS: Record<string, { label: string; tip: string; tone: 'neutral' | 'accent' }> = {
  local: { label: 'local', tip: 'answered by your local model', tone: 'neutral' },
  web: { label: 'web', tip: 'answered from web sources', tone: 'accent' },
  claude: { label: 'Claude', tip: 'answered by Claude', tone: 'accent' },
  none: { label: 'no answer', tip: 'no tier could answer', tone: 'neutral' },
};

export function TierBadge({ meta }: { meta: NonNullable<ChatMessage['meta']> }) {
  const t = meta.tier ? TIERS[meta.tier] : undefined;
  if (!t) return null;
  const tip = `${t.tip} · local tokens ${meta.local_tokens ?? 0}${meta.ext_tokens ? ` · Claude tokens ${meta.ext_tokens}` : ''}${meta.steps?.length ? `\n${meta.steps.join(' > ')}` : ''}`;
  return (
    <Badge tone={meta.tier === 'none' ? 'bad' : t.tone} title={tip} className="cursor-help">
      {t.label}
    </Badge>
  );
}

const compact = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n));

/** Per-reply token spend: local model vs Claude, always visible (not just on hover). */
export function TokenUse({ meta }: { meta: NonNullable<ChatMessage['meta']> }) {
  const local = meta.local_tokens ?? 0;
  const ext = meta.ext_tokens ?? 0;
  if (meta.local_tokens == null && meta.ext_tokens == null) return null;
  return (
    <span className="tabular-nums" title={`This reply used ${local} local-model tokens and ${ext} Claude tokens`}>
      local {compact(local)} · Claude {compact(ext)}
    </span>
  );
}

type Freshness = { need: string; status?: string; source?: string; as_of?: string; refetched?: boolean };

/** PF-30: was this answer built from a fetch made just now? Only shown for live/recent questions. */
export function FreshnessChip({ meta }: { meta: NonNullable<ChatMessage['meta']> }) {
  const f = meta['freshness'] as Freshness | undefined;
  if (!f || f.need === 'stable') return null;
  if (f.status === 'fresh') {
    const host = (() => {
      try {
        return new URL(f.source ?? '').hostname.replace(/^www\./, '');
      } catch {
        return f.source ?? 'fetched';
      }
    })();
    return (
      <Badge tone="accent" title={`Fetched ${f.as_of ?? ''} from ${f.source ?? ''}${f.refetched ? ' (re-checked after a doubtful first draft)' : ''}`}>
        fresh · {host}
        {f.as_of ? ` · ${f.as_of.slice(11)}` : ''}
      </Badge>
    );
  }
  return (
    <Badge tone="bad" title="No live source could be fetched, so no figure was given">
      unverified
    </Badge>
  );
}

function TaskList({ content }: { content: string }) {
  const openTask = useUi((s) => s.openTask);
  const rows = content
    .split('\n')
    .map((l) => l.split(' · '))
    .filter((p) => /^#\d+$/.test(p[0] ?? ''));
  return (
    <div className="flex flex-col gap-1">
      {rows.map((p) => {
        const id = Number((p[0] ?? '').slice(1));
        return (
          <button key={id} onClick={() => openTask(id)} className="flex cursor-pointer items-center gap-2 rounded-lg border border-line px-2.5 py-1.5 text-left text-sm hover:border-accent">
            <b>#{id}</b>
            <Badge tone={statusTone(p[1] ?? '')}>{p[1]}</Badge>
            <span className="truncate text-muted">{p.slice(2).join(' · ')}</span>
          </button>
        );
      })}
    </div>
  );
}

export function MessageBubble({ m, tasks }: { m: ChatMessage; tasks: Record<string, TaskSnapshot> }) {
  const [copied, setCopied] = useState(false);
  const [asText, setAsText] = useState(false);
  const mine = m.role === 'user';
  // ADR-013: sources are chips (meta.sources, or a legacy 'Sources:' block split off older replies), the view is the card layout
  const legacy = mine ? { text: m.content, sources: [] } : splitLegacySources(m.content);
  const sources = mine ? [] : normaliseSources(m.meta?.sources).length ? normaliseSources(m.meta?.sources) : legacy.sources;
  const view = !mine && m.meta?.['view'] && Array.isArray((m.meta['view'] as AnswerViewData).blocks) ? (m.meta['view'] as AnswerViewData) : null;
  const notes = !mine && !view && Array.isArray(m.meta?.notes) && !legacy.text.includes(String(m.meta?.notes?.[0] ?? '')) ? (m.meta?.notes as string[]) : [];
  const reviewId = !mine && m.meta?.['status'] === 'awaiting_review' && typeof m.meta?.['review_id'] === 'string' ? (m.meta['review_id'] as string) : null;
  let body;
  if (reviewId) body = <InlineReview reviewId={reviewId} />;
  else if (m.kind === 'task' && m.task_id) body = <TaskCard taskId={m.task_id} snap={tasks[String(m.task_id)]} />;
  else if (m.kind === 'tasklist') body = <TaskList content={m.content} />;
  else if (m.kind === 'proposal' || m.kind === 'ask_location') body = <TaskProposal msg={m} />;
  else if (mine) {
    const tagged = parseTagged(m.content);   // PG-02: "/agent run reviewer ..." shows as a chip, not as the raw words
    body = <div className="whitespace-pre-wrap break-words">{tagged ? <><TagChip tag={tagged.tag} />{tagged.rest}</> : m.content}</div>;
  }
  else if (view && !asText) body = <AnswerView view={view} sources={sources} />;
  else body = <Markdown sources={sources}>{linkCites(legacy.text, sources)}</Markdown>;
  if (notes.length) body = <div>{body}<p className="mt-2 text-xs italic text-muted">{notes.join(' ')}</p></div>;
  if (sources.length && !reviewId) body = <div>{body}<SourcesRow sources={sources} /></div>;
  const threadRefs = !mine && Array.isArray(m.meta?.['thread_refs']) ? (m.meta['thread_refs'] as string[]).filter((r) => typeof r === 'string') : [];
  if (threadRefs.length && !reviewId) {
    body = (
      <div>
        {body}
        <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs" aria-label="Threads in this answer">
          <span className="text-muted">Threads:</span>
          {threadRefs.map((r) => <Link key={r} to="/threads/$ref" params={{ ref: r }} className="rounded-full border border-line px-2 py-0.5 text-muted no-underline hover:border-accent hover:text-fg">{r}</Link>)}
        </div>
      </div>
    );
  }
  // Everything a reply started or links to (runs, jobs, courses, reports...) goes in one "Attached work" stack.
  const attached: { key: string; node: ReactNode }[] = [];
  const runId = !mine && typeof m.meta?.['browser_run'] === 'string' ? (m.meta['browser_run'] as string) : null;
  if (runId) attached.push({ key: 'browser', node: <BrowserCard runId={runId} autoOpen /> });
  const delegateJob = !mine && typeof m.meta?.['delegate_job'] === 'string' ? (m.meta['delegate_job'] as string) : null;
  if (delegateJob) attached.push({ key: 'delegate', node: <DelegateJobCard jobId={delegateJob} /> });
  const stockId = !mine && typeof m.meta?.['stock_review'] === 'string' ? (m.meta['stock_review'] as string) : null;
  if (stockId) attached.push({ key: 'stock', node: <StockReviewCard id={stockId} view={m.meta?.['agent'] === 'stocks' ? 'report' : 'progress'} /> });
  const studyId = !mine && typeof m.meta?.['study_course'] === 'string' ? (m.meta['study_course'] as string) : null;
  if (studyId) attached.push({ key: 'study', node: <StudyCourseCard id={studyId} /> });
  const studyActions = !mine && Array.isArray(m.meta?.['study_actions']) ? (m.meta['study_actions'] as StudyAction[]) : [];
  const studyOpen = !mine && typeof m.meta?.['study_open'] === 'string' ? (m.meta['study_open'] as string) : undefined;
  if (studyActions.length || studyOpen) attached.push({ key: 'study-actions', node: <StudyActions actions={studyActions} open={studyOpen} /> });
  const skillPreview = !mine && m.meta?.['skill_preview'] ? (m.meta['skill_preview'] as SkillPreviewData) : null;
  if (skillPreview) attached.push({ key: 'skill-preview', node: <SkillPreview preview={skillPreview} /> });
  const agentPreview = !mine && m.meta?.['agent_preview'] ? (m.meta['agent_preview'] as SkillPreviewData) : null;   // an agent draft uses the same card: checks and one-click commands
  if (agentPreview) attached.push({ key: 'agent-preview', node: <SkillPreview preview={agentPreview} /> });
  const team = !mine && m.meta?.['team'] ? (m.meta['team'] as TeamCardData) : null;
  if (team) attached.push({ key: 'team', node: <TeamCard team={team} /> });
  const work = !mine && !stockId && !studyId && m.meta?.['work'] ? (m.meta['work'] as { source: string; id: string }) : null;
  if (work?.source && work.id) attached.push({ key: 'work', node: <WorkCard source={work.source} id={String(work.id)} /> });
  const researchId = !mine && typeof m.meta?.['research_report'] === 'string' ? (m.meta['research_report'] as string) : null;
  const buildId = !mine && typeof m.meta?.['build_job'] === 'string' ? (m.meta['build_job'] as string) : null;
  if (buildId) attached.push({ key: 'build', node: <BuildJobCard id={buildId} /> });
  if (researchId) attached.push({ key: 'research', node: <ResearchReportCard id={researchId} /> });
  const sugg = !mine && m.meta?.['delegate_suggestion'] ? (m.meta['delegate_suggestion'] as { prompt: string; category: string; est_usd: number }) : null;
  if (sugg) attached.push({ key: 'suggestion', node: <DelegateSuggestion sessionId={m.session} suggestion={sugg} /> });
  const cards = !mine && Array.isArray(m.meta?.['cards']) ? (m.meta['cards'] as ChatCard[]) : null;
  if (cards?.length) attached.push({ key: 'cards', node: <Cards cards={cards} /> });
  if (attached.length === 1) body = <div>{body}{attached[0]!.node}</div>;
  else if (attached.length > 1)
    body = (
      <div>
        {body}
        <Collapsible
          variant="subtle"
          defaultOpen
          className="mt-3"
          icon={<Layers size={13} className="text-accent" />}
          title={<span className="text-xs font-medium text-muted">Attached work ({attached.length})</span>}
        >
          <div className="space-y-2">
            {attached.map((x) => (
              <div key={x.key}>{x.node}</div>
            ))}
          </div>
        </Collapsible>
      </div>
    );
  const steps = !mine && Array.isArray(m.meta?.['steps']) && (m.meta['steps'] as string[]).length > 0 ? (m.meta['steps'] as string[]) : null;
  if (steps) {
    body = (
      <div>
        <Collapsible
          variant="subtle"
          className="mb-2 text-xs border-line/60 bg-panel/50"
          icon={<BrainCircuit size={13} className="text-accent" />}
          title={<span className="font-medium text-muted">Reasoning steps ({steps.length})</span>}
        >
          <ol className="list-decimal space-y-1 pl-4 text-xs text-muted">
            {steps.map((st, i) => (
              <li key={i} className="leading-snug">{st}</li>
            ))}
          </ol>
        </Collapsible>
        {body}
      </div>
    );
  }
  const copyable = !mine && !reviewId && (m.kind === 'text' || m.kind === 'search');
  const doCopy = () => {
    void navigator.clipboard?.writeText(copyText(legacy.text, sources)).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    });
  };
  // On devices that can hover, the meta row fades in on hover/focus; on touch it stays, with extras in a "..." menu.
  const hoverOnly = '[@media(hover:hover)]:opacity-0 [@media(hover:hover)]:group-hover/msg:opacity-100 [@media(hover:hover)]:group-focus-within/msg:opacity-100';
  const touchMenu = [
    ...(copyable ? [{ label: copied ? 'Copied' : 'Copy', icon: <Copy size={14} />, onSelect: doCopy }] : []),
    ...(view ? [{ label: asText ? 'Show as a card' : 'Show as plain text', icon: asText ? <LayoutTemplate size={14} /> : <Type size={14} />, onSelect: () => setAsText(!asText) }] : []),
  ];
  return (
    <div className={cn('group/msg flex flex-col', mine ? 'items-end' : 'items-start')} data-role={m.role}>
      <div
        className={cn(
          'max-w-[86%] rounded-2xl px-3.5 py-2.5',
          mine ? 'border border-accent/15 bg-accent/10 text-fg' : 'px-1 text-fg',
          view && !asText && 'w-full max-w-full px-1 py-1',
        )}
      >
        {body}
      </div>
      <div className={cn('mx-1.5 mt-0.5 flex min-h-6 flex-wrap items-center gap-x-2 gap-y-0.5 whitespace-nowrap text-xs text-muted transition-opacity duration-150', !mine && hoverOnly)}>
        <span title={m.ts}>{hhmm(m.ts)}</span>
        {!mine && m.meta?.tier && <TierBadge meta={m.meta} />}
        {!mine && m.meta && <FreshnessChip meta={m.meta} />}
        {copyable && <FeedbackButtons target="answer" id={String(m.id)} {...(m.meta?.tier ? { tier: m.meta.tier } : {})} />}
        {copyable && m.kind === 'text' && <ShowAs m={m} />}
        <span className="hidden items-center gap-x-2 [@media(hover:hover)]:flex">
          {!mine && m.meta && <TokenUse meta={m.meta} />}
          {view && (
            <button className="flex cursor-pointer items-center gap-1 rounded hover:text-fg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent" onClick={() => setAsText(!asText)} title={asText ? 'Show as a card' : 'Show as plain text'}>
              {asText ? <LayoutTemplate size={12} /> : <Type size={12} />} {asText ? 'Card' : 'Text'}
            </button>
          )}
          {copyable && (
            <button className="flex cursor-pointer items-center gap-1 rounded hover:text-fg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent" onClick={doCopy}>
              <Copy size={12} /> {copied ? 'Copied' : 'Copy'}
            </button>
          )}
        </span>
        {touchMenu.length > 0 && (
          <span className="flex items-center [@media(hover:hover)]:hidden">
            <Menu label="More answer actions" className="h-7 w-7" items={touchMenu} />
          </span>
        )}
      </div>
    </div>
  );
}
