import { Check, CircleDashed, Loader2, Minus, X } from 'lucide-react';
import { useContext } from 'react';
import { AnswerSend } from './answer/AnswerView';

export interface TeamMember { id: string; title: string; status: string; step?: string; origin?: string; skills?: string[] }
export interface TeamCardData {
  id: string;
  status: string;
  task: string;
  shape?: string;
  cost_usd?: number;
  members: TeamMember[];
  offers?: { kind: string; text: string; command: string }[];
  actions?: { label: string; send: string }[];
}

const ORIGIN: Record<string, string> = { drafted: 'drafted for this run', adapted: 'adapted from yours' };

function Icon({ status }: { status: string }) {
  if (status === 'done') return <Check size={13} className="text-emerald-600" aria-label="done" />;
  if (status === 'running') return <Loader2 size={13} className="animate-spin text-accent" aria-label="running" />;
  if (status === 'failed') return <X size={13} className="text-red-600" aria-label="failed" />;
  if (status === 'skipped' || status === 'cancelled') return <Minus size={13} className="text-muted" aria-label={status} />;
  return <CircleDashed size={13} className="text-muted" aria-label="queued" />;
}

/** Under a team reply: the roster with one live status per agent (drafted ones are tagged), the Start / Cancel buttons, and the "save this?" offers.
 *  Buttons are ordinary chat commands; saving an agent or a skill is only ever the person's click. */
export function TeamCard({ team }: { team: TeamCardData }) {
  const send = useContext(AnswerSend);
  const acts = (team.actions ?? []).filter((a) => !a.send.includes('<'));
  const offers = (team.offers ?? []).filter((o) => !o.command.includes('<'));
  if (!team.members?.length && !acts.length) return null;
  return (
    <div className="mt-2 space-y-2" data-testid="team-card">
      <ul className="space-y-1">
        {team.members.map((m) => (
          <li key={m.id} className="flex items-center gap-2 text-xs">
            <Icon status={m.status} />
            <span className="font-medium">{m.title}</span>
            {m.origin && ORIGIN[m.origin] && <span className="rounded-full border border-line px-1.5 text-[10px] text-muted">{ORIGIN[m.origin]}</span>}
            {m.skills?.length ? <span className="text-muted">· {m.skills.join(', ')}</span> : null}
            {m.status === 'running' && m.step ? <span className="text-muted">· {m.step}</span> : null}
          </li>
        ))}
      </ul>
      {team.cost_usd ? <div className="text-[11px] text-muted">So far about ${team.cost_usd.toFixed(2)}</div> : null}
      {send && (acts.length > 0 || offers.length > 0) && (
        <div className="flex flex-wrap gap-1.5">
          {acts.map((a) => (
            <button key={a.send} type="button" onClick={() => send(a.send)}
              className={`cursor-pointer rounded-full px-3 py-1 text-xs font-medium ${a.label === 'Start' ? 'bg-accent text-accent-fg hover:brightness-110' : 'border border-accent/40 bg-accent/[0.06] text-accent hover:bg-accent/15'}`}>
              {a.label}
            </button>
          ))}
          {offers.map((o) => (
            <button key={o.command} type="button" title={o.text} onClick={() => send(o.command)}
              className="cursor-pointer rounded-full border border-accent/40 bg-accent/[0.06] px-3 py-1 text-xs font-medium text-accent hover:bg-accent/15">
              {o.kind === 'skill' ? 'Save as a skill' : o.kind === 'improve' ? 'Improve it' : 'Save this agent'}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
