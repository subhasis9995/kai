import { Link } from '@tanstack/react-router';
import { CalendarDays, Clock, FileText, Layers, Mail, Paperclip, ShieldCheck, Target, Wallet } from 'lucide-react';
import { useAnswerAsk } from '@/api/threadHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';

/** Cards attached to an assistant message (meta.cards). Plain data in, plain UI out: nothing in a card is ever executed. */
export type ChatCard =
  | { type: 'mail'; id: string; thread_id: string; from: string; subject: string; snippet: string; date: string; attachments: string[]; account?: string; account_label?: string }
  | { type: 'calendar'; id: string; summary: string; location: string; start: string; end: string; attendees: string[] }
  | { type: 'finance'; currency: string; income: number; spending: number; net: number; period: { from: string; to: string }; categories: { category: string; cents: number; pct: number }[]; recurring: { merchant: string; cents: number }[] }
  | { type: 'document'; id: string; name: string; size: number; source: string; pages: number | null }
  | { type: 'review'; id: string; tool: string; risk: string; summary: string; reason: string; provenance: Record<string, string>; expires: string }
  | { type: 'goal'; id: number; title: string; progress: number; overdue: number; next: string; due: string }
  | { type: 'thread'; id: string; ref: string; title: string; stage: string; state: string; resolution: string; health: string; reason: string; next: string; progress: number; ask: { id: number; question: string; options: string[] } | null }
  | { type: 'routine'; id: number; name: string; summary: string; trigger: string; status: string };

const money = (cents: number, cur: string) => new Intl.NumberFormat(undefined, { style: 'currency', currency: cur || 'INR' }).format(cents / 100);
const when = (s: string) => (s.length > 10 ? `${s.slice(0, 10)} ${s.slice(11, 16)}` : s);

function ThreadAsk({ threadRef, ask }: { threadRef: string; ask: { id: number; question: string; options: string[] } }) {
  const answer = useAnswerAsk();
  return (
    <div className="space-y-1 text-warn">
      <div>Waiting for you: {ask.question}</div>
      <div className="flex flex-wrap gap-1.5">
        {(ask.options.length ? ask.options : ['Yes', 'No']).map((o) => (
          <Button key={o} size="sm" variant="outline" disabled={answer.isPending} onClick={() => answer.mutate({ ref: threadRef, askId: ask.id, answer: o })}>{o}</Button>
        ))}
      </div>
    </div>
  );
}

function Frame({ icon, title, children, to }: { icon: React.ReactNode; title: string; children?: React.ReactNode; to?: string }) {
  return (
    <div className="rounded-xl border border-line bg-bg p-2.5 text-sm">
      <div className="flex items-center gap-2 font-medium">
        {icon}
        <span className="min-w-0 flex-1 truncate">{title}</span>
        {to && <Link to={to} className="text-xs font-normal underline">Open</Link>}
      </div>
      {children && <div className="mt-1 space-y-0.5 text-xs text-muted">{children}</div>}
    </div>
  );
}

export function CardView({ card }: { card: ChatCard }) {
  switch (card.type) {
    case 'mail':
      return (
        <Frame icon={<Mail size={14} className="text-accent" />} title={card.subject || '(no subject)'} to="/mail">
          <div className="flex flex-wrap items-center gap-1.5">
            {card.account_label && <Badge tone="neutral">{card.account_label}</Badge>}
            <span>{card.from}</span>
          </div>
          <div className="line-clamp-2">{card.snippet}</div>
          {card.attachments.length > 0 && (
            <div className="flex flex-wrap gap-1 pt-0.5">
              {card.attachments.map((a) => (
                <Badge key={a}>
                  <Paperclip size={10} className="mr-1" />
                  {a}
                </Badge>
              ))}
            </div>
          )}
        </Frame>
      );
    case 'calendar':
      return (
        <Frame icon={<CalendarDays size={14} className="text-accent" />} title={card.summary} to="/calendar">
          <div>{when(card.start)} → {when(card.end).slice(-5)}</div>
          {card.location && <div>{card.location}</div>}
        </Frame>
      );
    case 'finance':
      return (
        <Frame icon={<Wallet size={14} className="text-accent" />} title={`Spending ${card.period.from} – ${card.period.to}`} to="/finance">
          <div>Income {money(card.income, card.currency)} · Spending {money(card.spending, card.currency)} · Net {money(card.net, card.currency)}</div>
          <div>{card.categories.map((c) => `${c.category} ${c.pct}%`).join(' · ')}</div>
          {card.recurring.length > 0 && <div>Repeating: {card.recurring.map((r) => `${r.merchant} ${money(r.cents, card.currency)}`).join(', ')}</div>}
        </Frame>
      );
    case 'document':
      return (
        <Frame icon={<FileText size={14} className="text-accent" />} title={card.name} to="/documents">
          <div>{card.source}{card.pages ? ` · ${card.pages} pages` : ''}</div>
        </Frame>
      );
    case 'review':
      return (
        <Frame icon={<ShieldCheck size={14} className="text-warn" />} title={`Needs your approval: ${card.tool}`} to="/activity">
          <div>{card.summary || card.reason}</div>
          {Object.values(card.provenance).includes('untrusted') && <div className="text-warn">A value came only from web/email content.</div>}
        </Frame>
      );
    case 'goal':
      return (
        <Frame icon={<Target size={14} className="text-accent" />} title={`${card.title} · ${Math.round(card.progress * 100)}%`} to="/threads">
          {card.next && <div>Next: {card.next}{card.due ? ` (due ${card.due})` : ''}</div>}
          {card.overdue > 0 && <div className="text-bad">{card.overdue} overdue</div>}
        </Frame>
      );
    case 'thread':
      return (
        <Frame icon={<Layers size={14} className="text-accent" />} title={`${card.ref} ${card.title}`} to={`/threads/${card.ref}`}>
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge tone={card.stage === 'pursued' ? 'accent' : 'neutral'}>{card.stage}</Badge>
            {card.state !== 'open' && <Badge>{card.state === 'resolved' && card.resolution ? `resolved: ${card.resolution}` : card.state}</Badge>}
            {card.health && <Badge tone={card.health === 'moving' ? 'ok' : 'warn'}>{card.health.replace('_', ' ')}</Badge>}
            {card.stage === 'pursued' && card.progress > 0 && <span>{Math.round(card.progress * 100)}%</span>}
          </div>
          {card.ask ? <ThreadAsk threadRef={card.ref} ask={card.ask} /> : card.next ? <div>Next: {card.next}</div> : card.reason ? <div>{card.reason}</div> : null}
        </Frame>
      );
    case 'routine':
      return (
        <Frame icon={<Clock size={14} className="text-accent" />} title={`Routine: ${card.name}`} to="/routines">
          {card.summary && <div>{card.summary}</div>}
          <div className="flex items-center gap-2 mt-1">
            {card.trigger && <span>Trigger: {card.trigger}</span>}
            <Badge tone={card.status === 'active' ? 'ok' : 'neutral'}>{card.status}</Badge>
          </div>
        </Frame>
      );
  }
}

export function Cards({ cards }: { cards: ChatCard[] }) {
  return (
    <div className="mt-2 space-y-1.5" aria-label="Results">
      {cards.slice(0, 8).map((c, i) => (
        <CardView key={i} card={c} />
      ))}
      {cards.length > 8 && <div className="text-xs text-muted">+{cards.length - 8} more</div>}
    </div>
  );
}
