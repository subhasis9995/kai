import { createContext, useContext, useState } from 'react';
import { Link } from '@tanstack/react-router';
import {
  AlertTriangle, ArrowUpRight, Calendar, Check, CheckCircle2, ChevronDown, Circle, Clock, Copy, Info, Lightbulb, Link2,
  MapPin, Star, Train, Wallet, XCircle,
} from 'lucide-react';
import { cn } from '@/lib/cn';
import { Markdown } from '@/lib/markdown';
import { Chart } from './Chart';
import { Diagram } from './Diagram';
import { SvgDiagram } from './SvgDiagram';
import { linkCites } from './sources';
import type { AnswerBlock, AnswerSource, AnswerViewData, Tone } from './types';

/** Sends a chat message (followups, choices, actions). Provided by ChatPanel; nothing in a block runs a tool itself (ADR-013 D9). */
export const AnswerSend = createContext<((text: string) => void) | null>(null);

const ICONS: Record<string, typeof Info> = { train: Train, clock: Clock, money: Wallet, calendar: Calendar, place: MapPin, warn: AlertTriangle, check: Check, info: Info, star: Star, link: Link2 };
const TONE_TEXT: Record<Tone, string> = { good: 'text-ok', bad: 'text-bad', warn: 'text-warn', neutral: 'text-muted' };
const TONE_BADGE: Record<Tone, string> = { good: 'border-ok/30 bg-ok/10 text-ok', bad: 'border-bad/30 bg-bad/10 text-bad', warn: 'border-warn/30 bg-warn/10 text-warn', neutral: 'border-line bg-fg/[0.04] text-muted' };
const VISIBLE = 8;   // blocks shown before "Show more" (AV-4b long answers)

function Cites({ cite, sources }: { cite?: number[] | undefined; sources: AnswerSource[] }) {
  if (!cite?.length) return null;
  return (
    <>
      {cite.map((n) => {
        const s = sources.find((x) => x.n === n);
        return s ? (
          <sup key={n} className="cite">
            <a href={s.url} target="_blank" rel="noopener noreferrer" title={s.title} aria-label={`Source ${n}: ${s.title}`}>{n}</a>
          </sup>
        ) : null;
      })}
    </>
  );
}

/** Inline text with [n] markers and light markdown (bold, links). */
function T({ text, sources, className }: { text: string; sources: AnswerSource[]; className?: string }) {
  return <Markdown sources={sources} className={cn('inline-md', className)}>{linkCites(text, sources)}</Markdown>;
}

export function AnswerView({ view, sources }: { view: AnswerViewData; sources: AnswerSource[] }) {
  const [more, setMore] = useState(false);
  const blocks = more ? view.blocks : view.blocks.slice(0, VISIBLE);
  return (
    <div className="answer-view space-y-3" data-testid="answer-view" data-shape={view.shape} data-by={view.by}>
      {blocks.map((b, i) => (
        <Block key={i} b={b} sources={sources} />
      ))}
      {view.blocks.length > VISIBLE && (
        <button type="button" onClick={() => setMore(!more)} className="flex cursor-pointer items-center gap-1 text-xs text-muted hover:text-fg">
          <ChevronDown size={13} className={cn(more && 'rotate-180')} /> {more ? 'Show less' : `Show ${view.blocks.length - VISIBLE} more`}
        </button>
      )}
    </div>
  );
}

function Block({ b, sources }: { b: AnswerBlock; sources: AnswerSource[] }) {
  const send = useContext(AnswerSend);
  switch (b.type) {
    case 'headline':
      return (
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          {b.value && (
            <span className="text-2xl font-semibold tabular-nums tracking-tight">
              {b.value}
              {b.unit && <span className="ml-1 text-sm font-normal text-muted">{b.unit}</span>}
            </span>
          )}
          <div className="min-w-0 flex-1 text-[15px] font-medium leading-snug">
            <T text={b.text} sources={sources} />
            <Cites cite={b.cite} sources={sources} />
            {b.as_of && <span className="ml-2 text-xs font-normal text-muted">as of {b.as_of}</span>}
          </div>
        </div>
      );
    case 'keypoints':
      return (
        <ul className="space-y-1.5">
          {b.items.map((it, i) => {
            const Icon = (it.icon && ICONS[it.icon]) || null;
            return (
              <li key={i} className="flex gap-2.5 text-sm leading-relaxed">
                {Icon ? <Icon size={14} className="mt-1 shrink-0 text-accent" /> : (
                  <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-accent/15 text-xs font-bold text-accent">{i + 1}</span>
                )}
                <div className="min-w-0">
                  <T text={it.text} sources={sources} />
                  <Cites cite={it.cite} sources={sources} />
                </div>
              </li>
            );
          })}
        </ul>
      );
    case 'table':
      return <TableBlock b={b} sources={sources} />;
    case 'chart':
      return <Chart b={b} />;
    case 'stats':
      return (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-[repeat(auto-fit,minmax(8rem,1fr))]">
          {b.items.map((s, i) => (
            <div key={i} className="rounded-lg bg-fg/[0.04] px-3 py-2">
              <div className="text-xs text-muted">{s.label}</div>
              <div className="text-lg font-semibold tabular-nums leading-tight">{s.value}</div>
              {s.delta && <div className={cn('text-xs tabular-nums', TONE_TEXT[s.tone ?? 'neutral'])}>{s.delta}</div>}
            </div>
          ))}
        </div>
      );
    case 'steps':
      return (
        <ol className="relative ml-2.5 space-y-2.5 border-l border-line pl-6">
          {b.items.map((s, i) => (
            <li key={i} className="relative text-sm">
              <span className="absolute -left-[2.15rem] top-0 flex h-5 w-5 items-center justify-center rounded-full border border-line bg-panel text-xs font-semibold text-accent">{i + 1}</span>
              <div className="font-medium leading-5"><T text={s.title} sources={sources} /></div>
              {s.detail && <T text={s.detail} sources={sources} className="text-muted" />}
            </li>
          ))}
        </ol>
      );
    case 'compare':
      return (
        <div className="grid gap-2 sm:grid-cols-[repeat(auto-fit,minmax(12rem,1fr))]">
          {b.options.map((o) => (
            <div key={o.name} className="rounded-xl border border-line p-3 text-sm">
              <div className="mb-1.5 font-semibold">{o.name}</div>
              {o.pros.map((p, i) => (
                <div key={`p${i}`} className="flex gap-1.5"><CheckCircle2 size={14} className="mt-0.5 shrink-0 text-ok" /><T text={p} sources={sources} /></div>
              ))}
              {o.cons.map((c, i) => (
                <div key={`c${i}`} className="flex gap-1.5"><XCircle size={14} className="mt-0.5 shrink-0 text-bad" /><T text={c} sources={sources} /></div>
              ))}
              {o.verdict && <div className="mt-1.5 border-t border-line pt-1.5 text-xs text-muted">{o.verdict}</div>}
            </div>
          ))}
        </div>
      );
    case 'list':
      return (
        <div className="divide-y divide-line overflow-hidden rounded-xl border border-line">
          {b.items.map((it, i) => {
            const inner = (
              <>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 font-medium">
                    <span className="truncate">{it.title}</span>
                    {it.badge && <span className={cn('rounded-full border px-1.5 text-xs leading-4', TONE_BADGE[it.tone ?? 'neutral'])}>{it.badge}</span>}
                    <Cites cite={it.cite} sources={sources} />
                  </div>
                  {it.subtitle && <div className="line-clamp-2 text-xs text-muted">{it.subtitle}</div>}
                </div>
                {it.meta && <span className="shrink-0 text-xs tabular-nums text-muted">{it.meta}</span>}
                {(it.url || it.open) && <ArrowUpRight size={13} className="shrink-0 text-muted" />}
              </>
            );
            const cls = 'flex items-center gap-3 px-3 py-2 text-sm';
            if (it.open) return <Link key={i} to={it.open} className={cn(cls, 'hover:bg-fg/[0.03]')}>{inner}</Link>;
            if (it.url) return <a key={i} href={it.url} target="_blank" rel="noopener noreferrer" className={cn(cls, 'no-underline text-fg hover:bg-fg/[0.03]')}>{inner}</a>;
            return <div key={i} className={cls}>{inner}</div>;
          })}
        </div>
      );
    case 'callout': {
      const conf = {
        info: { Icon: Info, cls: 'border-accent/30 border-l-accent bg-accent/[0.09]', ic: 'text-accent' },
        tip: { Icon: Lightbulb, cls: 'border-ok/30 border-l-ok bg-ok/[0.10]', ic: 'text-ok' },
        warn: { Icon: AlertTriangle, cls: 'border-warn/35 border-l-warn bg-warn/[0.11]', ic: 'text-warn' },
        error: { Icon: XCircle, cls: 'border-bad/35 border-l-bad bg-bad/[0.10]', ic: 'text-bad' },
      }[b.tone];
      return (
        <div className={cn('flex gap-2.5 rounded-xl border border-l-4 px-3.5 py-2.5 text-sm', conf.cls)} role={b.tone === 'error' || b.tone === 'warn' ? 'alert' : 'note'}>
          <conf.Icon size={16} className={cn('mt-0.5 shrink-0', conf.ic)} />
          <T text={b.text} sources={sources} />
        </div>
      );
    }
    case 'code':
      return <CodeBlock b={b} />;
    case 'markdown':
      return <Markdown sources={sources}>{linkCites(b.text, sources)}</Markdown>;
    case 'followups':
      return send ? (
        <div className="flex flex-wrap gap-1.5">
          {b.items.map((q) => (
            <button key={q} type="button" onClick={() => send(q)} className="cursor-pointer rounded-full border border-line px-2.5 py-1 text-xs hover:border-accent hover:text-accent">
              {q} <ArrowUpRight size={11} className="inline" />
            </button>
          ))}
        </div>
      ) : null;
    case 'prose':
      return (
        <article className="prose-answer space-y-3">
          {b.title && <h3 className="text-lg font-semibold leading-snug">{b.title}</h3>}
          {b.sections.map((s, i) => (
            <section key={i}>
              {s.heading && <h4 className="mb-1 text-[15px] font-semibold">{s.heading}</h4>}
              <Markdown sources={sources} className="text-[15px] leading-7">{linkCites(s.text, sources)}</Markdown>
            </section>
          ))}
        </article>
      );
    case 'timeline':
      return (
        <ol className="space-y-2 border-l-2 border-accent/30 pl-3">
          {b.items.map((t, i) => (
            <li key={i} className="relative text-sm">
              <span className="absolute -left-[1.03rem] top-1.5 h-2 w-2 rounded-full bg-accent" />
              <div className="text-xs font-medium uppercase tracking-wide text-muted">{t.date}</div>
              <div className="font-medium"><T text={t.title} sources={sources} /><Cites cite={t.cite} sources={sources} /></div>
              {t.detail && <T text={t.detail} sources={sources} className="text-muted" />}
            </li>
          ))}
        </ol>
      );
    case 'checklist':
      return <Checklist b={b} />;
    case 'quote':
      return (
        <blockquote className="border-l-2 border-accent pl-3 text-sm italic text-muted">
          “{b.text}”{b.who && <span className="not-italic"> — {b.who}</span>}
          <Cites cite={b.cite} sources={sources} />
        </blockquote>
      );
    case 'image':
      return (
        <figure>
          <img src={b.src} alt={b.alt} loading="lazy" className="max-h-80 rounded-lg border border-line object-contain" />
          {(b.caption || b.credit) && <figcaption className="mt-1 text-xs text-muted">{b.caption}{b.caption && b.credit ? ' · ' : ''}{b.credit && <span className="italic">{b.credit}</span>}</figcaption>}
        </figure>
      );
    case 'place':
      return (
        <a href={b.maps_url} target="_blank" rel="noopener noreferrer" className="flex items-center gap-2 rounded-lg border border-line px-3 py-2 text-sm text-fg no-underline hover:border-accent">
          <MapPin size={15} className="shrink-0 text-accent" />
          <span className="min-w-0 flex-1">
            <span className="block font-medium">{b.name}</span>
            {b.address && <span className="block truncate text-xs text-muted">{b.address}</span>}
          </span>
          <ArrowUpRight size={13} className="text-muted" />
        </a>
      );
    case 'math':
      return <pre className="overflow-x-auto rounded-lg bg-fg/[0.04] px-3 py-2 font-mono text-sm" aria-label="formula">{b.tex}</pre>;
    case 'diagram':
      return <Diagram source={b.mermaid} alt={b.alt} caption={b.caption} />;
    case 'svgdiagram':
      return <SvgDiagram svg={b.svg} nodes={b.nodes} edges={b.edges} alt={b.alt} caption={b.caption} />;
    case 'actions':
      return (
        <div className="flex flex-wrap gap-2">
          {b.items.map((a) =>
            a.open ? (
              <Link key={a.label} to={a.open} className="rounded-lg border border-line px-3 py-1.5 text-xs font-medium hover:border-accent">{a.label}</Link>
            ) : send && a.send ? (
              <button key={a.label} type="button" onClick={() => send(a.send!)} className="cursor-pointer rounded-lg border border-line px-3 py-1.5 text-xs font-medium hover:border-accent">{a.label}</button>
            ) : null,
          )}
        </div>
      );
    case 'choices':
      return (
        <div>
          {b.question && <div className="mb-1.5 text-sm">{b.question}</div>}
          <div className="flex flex-wrap gap-1.5">
            {b.items.map((c) => (
              <button key={c} type="button" disabled={!send} onClick={() => send?.(c)} className="cursor-pointer rounded-full border border-accent/40 bg-accent/[0.06] px-3 py-1 text-xs font-medium text-accent hover:bg-accent/15">
                {c}
              </button>
            ))}
          </div>
        </div>
      );
    case 'exercise':
      return <ExerciseBlock b={b} sources={sources} />;
    default:
      return null;
  }
}

/** A practice task: the hint and the solution stay hidden until the reader asks (study lessons, ST-4). */
function ExerciseBlock({ b, sources }: { b: Extract<AnswerBlock, { type: 'exercise' }>; sources: AnswerSource[] }) {
  const [hint, setHint] = useState(false);
  const [solution, setSolution] = useState(false);
  return (
    <div className="rounded-lg border border-accent/30 bg-accent/[0.05] px-3 py-2.5 text-sm" data-testid="exercise">
      <div className="mb-1 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-accent"><Lightbulb size={13} /> Try it</div>
      <T text={b.prompt} sources={sources} />
      <div className="mt-2 flex flex-wrap gap-2">
        {b.hint && <button type="button" aria-expanded={hint} onClick={() => setHint(!hint)} className="cursor-pointer rounded-md border border-line px-2.5 py-1 text-xs font-medium hover:border-accent">{hint ? 'Hide hint' : 'Show hint'}</button>}
        {b.solution && <button type="button" aria-expanded={solution} onClick={() => setSolution(!solution)} className="cursor-pointer rounded-md border border-line px-2.5 py-1 text-xs font-medium hover:border-accent">{solution ? 'Hide solution' : 'Show solution'}</button>}
      </div>
      {hint && b.hint && <div className="mt-2 rounded-md bg-fg/[0.04] px-2.5 py-1.5"><T text={b.hint} sources={sources} /></div>}
      {solution && b.solution && <div className="mt-2 rounded-md bg-ok/[0.08] px-2.5 py-1.5"><T text={b.solution} sources={sources} /></div>}
    </div>
  );
}

function TableBlock({ b, sources }: { b: Extract<AnswerBlock, { type: 'table' }>; sources: AnswerSource[] }) {
  const [all, setAll] = useState(false);
  // a column the source had no data for ("-" in every row) is noise: hide it; a lone "-" shows as a dash, not a bullet
  const blank = (s: string | undefined) => !s || /^\s*[-–—]?\s*$/.test(s);
  const keep = b.columns.map((_, c) => b.rows.some((r) => !blank(r[c])));
  const cols = b.columns.filter((_, c) => keep[c]);
  const allRows = b.rows.map((r) => r.filter((_, c) => keep[c]));
  const rows = all ? allRows : allRows.slice(0, 20);
  const hl = b.highlight_col !== undefined && keep[b.highlight_col] ? keep.slice(0, b.highlight_col).filter(Boolean).length : -1;
  const numeric = cols.map((_, c) => allRows.every((r) => /^[\s₹$€£+-]*[\d,.]+\s*%?$/.test(r[c] ?? '') || blank(r[c])));
  return (
    <figure>
      <div className="overflow-x-auto rounded-xl border border-line">
        <table className="w-full border-collapse text-sm">
          <thead className="sticky top-0 bg-fg/[0.04]">
            <tr>
              {cols.map((c, i) => (
                <th key={i} className={cn('whitespace-nowrap px-3 py-2 text-left text-xs font-semibold text-muted', numeric[i] && 'text-right')}>{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, ri) => (
              <tr key={ri} className="border-t border-line/70 even:bg-fg/[0.02]">
                {r.map((cell, ci) => (
                  <td key={ci} className={cn('px-3 py-1.5 align-top', numeric[ci] && 'text-right tabular-nums', hl === ci && 'font-semibold')}>
                    {blank(cell) ? <span className="text-muted">—</span> : <T text={cell} sources={sources} />}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {(b.caption || b.rows.length > 20) && (
        <figcaption className="mt-1 flex items-center gap-2 text-xs text-muted">
          {b.caption}
          {b.rows.length > 20 && (
            <button type="button" className="cursor-pointer underline" onClick={() => setAll(!all)}>{all ? 'Show fewer' : `Show all ${b.rows.length}`}</button>
          )}
        </figcaption>
      )}
    </figure>
  );
}

function CodeBlock({ b }: { b: Extract<AnswerBlock, { type: 'code' }> }) {
  const [copied, setCopied] = useState(false);
  const [open, setOpen] = useState(false);
  const lines = b.text.split('\n');
  const long = lines.length > 40;
  return (
    <div className="overflow-hidden rounded-lg border border-line bg-code text-code-fg">
      <div className="flex items-center justify-between border-b border-white/10 px-3 py-1 text-xs text-code-fg/70">
        <span className="font-mono">
          {b.filename || b.lang || 'code'}
          {b.checked === 'ran' && <span className="ml-2 rounded bg-ok/20 px-1.5 py-px text-xs text-ok">ran OK</span>}
          {b.checked === 'failed' && <span className="ml-2 rounded bg-warn/20 px-1.5 py-px text-xs text-warn">not verified</span>}
          {b.checked === 'not_run' && <span className="ml-2 rounded bg-fg/10 px-1.5 py-px text-xs text-code-fg/70">not run</span>}
        </span>
        <button
          type="button"
          className="flex cursor-pointer items-center gap-1 hover:text-code-fg"
          onClick={() => void navigator.clipboard?.writeText(b.text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1200); })}
        >
          <Copy size={11} /> {copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      <pre className="overflow-x-auto px-3 py-2 font-mono text-[12.5px] leading-5"><code>{long && !open ? lines.slice(0, 40).join('\n') : b.text}</code></pre>
      {long && (
        <button type="button" onClick={() => setOpen(!open)} className="w-full cursor-pointer border-t border-white/10 py-1 text-xs text-code-fg/70 hover:text-code-fg">
          {open ? 'Collapse' : `Show all ${lines.length} lines`}
        </button>
      )}
    </div>
  );
}

function Checklist({ b }: { b: Extract<AnswerBlock, { type: 'checklist' }> }) {
  const [done, setDone] = useState(() => b.items.map((i) => !!i.done));
  return (
    <ul className="space-y-1">
      {b.items.map((it, i) => (
        <li key={i}>
          <button type="button" onClick={() => setDone(done.map((d, j) => (j === i ? !d : d)))} className="flex cursor-pointer items-start gap-2 text-left text-sm" aria-pressed={done[i]}>
            {done[i] ? <CheckCircle2 size={15} className="mt-0.5 shrink-0 text-ok" /> : <Circle size={15} className="mt-0.5 shrink-0 text-muted" />}
            <span className={cn(done[i] && 'text-muted line-through')}>{it.text}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}
