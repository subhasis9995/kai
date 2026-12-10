import { AlertTriangle, ShieldCheck } from 'lucide-react';
import { errorMessage } from '@/api/client';
import { useDecide, type Review } from '@/api/agentHooks';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { useUi } from '@/store/ui';

const riskTone = (r: string): Tone => (r === 'READ' ? 'ok' : r === 'WRITE_LOCAL' ? 'neutral' : r === 'WRITE_EXTERNAL' ? 'warn' : 'bad');

export function expiresIn(iso: string, now = Date.now()): string {
  const ms = Date.parse(iso) - now;
  if (Number.isNaN(ms)) return '';
  if (ms <= 0) return 'expired';
  const h = Math.floor(ms / 3.6e6);
  const m = Math.floor((ms % 3.6e6) / 6e4);
  return h ? `expires in ${h}h ${m}m` : `expires in ${m}m`;
}

/** Shows the exact action, where each sensitive value came from, and Approve / Reject. */
export function ReviewCard({ review, compact = false, onDecided }: { review: Review; compact?: boolean; onDecided?: (approved: boolean) => void }) {
  const decide = useDecide();
  const toast = useUi((s) => s.toast);
  const untrusted = Object.entries(review.provenance).filter(([, v]) => v === 'untrusted');
  const offer = !!review.allow_domain_offer && !!review.domain;
  const act = (approve: boolean, allowDomain = false) =>
    decide.mutate(
      { id: review.id, approve, version: review.version, allowDomain },
      {
        onSuccess: (r) => {
          const body = r.granted_domain ? `${r.reason ? `${r.reason} · ` : ''}Allowed ${r.granted_domain} for this agent` : r.reason || undefined;
          toast({ title: approve ? (r.status === 'ok' ? 'Done' : `Result: ${r.status}`) : 'Rejected', body, kind: r.status === 'error' || r.status === 'uncertain' ? 'error' : 'info' });
          onDecided?.(approve);
        },
        onError: (e) => toast({ title: 'Could not decide', body: errorMessage(e), kind: 'error' }),
      },
    );
  return (
    <Card className="space-y-2" aria-label={`Review ${review.tool}`}>
      <div className="flex flex-wrap items-center gap-2">
        <ShieldCheck size={16} className="text-accent" />
        <b className="text-sm">{review.tool}</b>
        <Badge tone={riskTone(review.risk)}>{review.risk.toLowerCase().replace('_', ' ')}</Badge>
        {review.account_label && (
          <Badge tone="neutral" className="flex items-center gap-1.5 text-xs">
            <span
              className="h-2 w-2 rounded-full shrink-0"
              style={{ backgroundColor: review.account_color || '#64748B' }}
            />
            {review.account_label}
          </Badge>
        )}
        <span className="ml-auto text-xs text-muted">{expiresIn(review.expires)}</span>
      </div>
      {review.reason && <div className="text-xs text-muted">{review.reason}</div>}
      {review.summary && !review.summary.startsWith(`${review.tool} [`) && <div className="text-sm font-medium">{review.summary}</div>}
      {untrusted.length > 0 && (
        <div role="alert" className="flex items-start gap-2 rounded-lg border border-warn/40 p-2 text-xs text-warn">
          <AlertTriangle size={14} className="mt-0.5 shrink-0" />
          <span>
            {untrusted.map(([k]) => k).join(', ')} came only from web/email content, not from you. Check it carefully.
          </span>
        </div>
      )}
      <dl className="grid grid-cols-[max-content_1fr] gap-x-3 gap-y-1 text-sm">
        {Object.entries(review.args).map(([k, v]) => (
          <div key={k} className="contents">
            <dt className="text-muted">
              {k}
              {review.provenance[k] && <Badge className="ml-1" tone={review.provenance[k] === 'user' ? 'ok' : review.provenance[k] === 'untrusted' ? 'bad' : 'warn'}>{review.provenance[k]}</Badge>}
            </dt>
            <dd className="whitespace-pre-wrap break-words font-mono text-xs">{typeof v === 'string' ? v : JSON.stringify(v)}</dd>
          </div>
        ))}
      </dl>
      {!compact && review.account && <div className="text-xs text-muted">Account: {review.account}</div>}
      <div className="flex gap-2 pt-1">
        <Button variant={offer ? 'outline' : 'primary'} size="sm" disabled={decide.isPending} onClick={() => act(true)}>
          {offer ? 'Approve once' : 'Approve'}
        </Button>
        {offer && (
          <Button variant="primary" size="sm" disabled={decide.isPending} onClick={() => act(true, true)} title="Interactions on this site stop asking each time. Purchases, sign-ins and form submits are still always reviewed.">
            Approve and allow {review.domain}
          </Button>
        )}
        <Button variant="danger" size="sm" disabled={decide.isPending} onClick={() => act(false)}>
          Reject
        </Button>
      </div>
    </Card>
  );
}
