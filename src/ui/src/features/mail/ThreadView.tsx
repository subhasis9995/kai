import { Clock, ExternalLink, Paperclip, User } from 'lucide-react';
import { useThread } from '@/api/googleHooks';
import { Badge } from '@/components/ui/badge';
import { ErrorState, Skeleton } from '@/components/ui/states';
import { cleanTrackerText } from './cleanTrackerText';

// -------------------------------------------------------------------------------------
// Color-Coded Human-Readable Thread Inspector
// -------------------------------------------------------------------------------------
export function ThreadView({ threadId, accountId = '', fallbackSubject }: { threadId: string; accountId?: string; fallbackSubject?: string }) {
  const t = useThread(threadId, accountId);
  if (t.isLoading) return <Skeleton variant="line" count={3} label="Loading the thread…" />;
  if (t.error || !t.data) return <ErrorState error={t.error} retry={() => void t.refetch()} />;

  return (
    <div className="space-y-4 pt-3 border-t border-line mt-3">
      {t.data.messages.map((m, idx) => {
        const { cleanText, actionLinks } = cleanTrackerText(m.body || m.snippet || '');
        const paragraphs = cleanText.split(/\n\s*\n/).filter((p) => p.trim());

        return (
          <div
            key={m.id || idx}
            className="rounded-xl border border-line bg-panel/80 p-4 space-y-3 shadow-2xs text-xs"
          >
            {/* Header: Color-coded chips for From, To, and Date */}
            <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-line">
              <div className="flex flex-wrap items-center gap-2">
                {/* From pill - Indigo/Blue */}
                <div className="inline-flex items-center gap-1.5 rounded-md bg-cat-3/10 px-2 py-1 text-fg font-medium border border-cat-3/30">
                  <User size={12} className="text-cat-3" />
                  <span className="text-xs uppercase font-bold tracking-wider opacity-75">From:</span>
                  <span className="font-semibold text-fg">{m.from}</span>
                </div>

                {/* To pill - Emerald/Teal */}
                {m.to && (
                  <div className="inline-flex items-center gap-1.5 rounded-md bg-ok/10 px-2 py-1 text-ok-fg font-medium border border-ok/20">
                    <span className="text-xs uppercase font-bold tracking-wider opacity-75">To:</span>
                    <span className="text-fg/90">{m.to}</span>
                  </div>
                )}
              </div>

              {/* Timestamp chip */}
              {m.date && (
                <div className="inline-flex items-center gap-1 text-xs text-muted rounded-md bg-fg/5 px-2 py-0.5 border border-line">
                  <Clock size={11} />
                  <span>{m.date}</span>
                </div>
              )}
            </div>

            {/* Subject line chip */}
            {(m.subject || fallbackSubject) && (
              <div className="font-semibold text-sm text-fg flex items-center gap-1.5 pt-0.5">
                <span className="text-accent text-xs uppercase tracking-wider font-bold">Subject:</span>
                <span>{m.subject || fallbackSubject}</span>
              </div>
            )}

            {/* Clean, Human-Readable Message Body with proper line height */}
            <div className="space-y-2.5 text-fg/90 leading-relaxed font-sans text-xs">
              {paragraphs.map((p, pIdx) => (
                <p key={pIdx} className="whitespace-pre-wrap leading-relaxed">
                  {p}
                </p>
              ))}
            </div>

            {/* Actionable buttons extracted from tracking links */}
            {actionLinks.length > 0 && (
              <div className="pt-2.5 border-t border-line/60 flex flex-wrap items-center gap-2">
                <span className="text-xs uppercase font-bold text-muted tracking-wider">
                  Action Links:
                </span>
                {actionLinks.slice(0, 4).map((link, lIdx) => (
                  <a
                    key={lIdx}
                    href={link.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 rounded-lg border border-accent/40 bg-accent/10 px-2.5 py-1 text-xs font-medium text-accent hover:bg-accent/20 transition-colors"
                  >
                    <span>{link.label || 'Open Link'}</span>
                    <ExternalLink size={11} />
                  </a>
                ))}
              </div>
            )}

            {/* Attachments */}
            {m.attachments.length > 0 && (
              <div className="flex flex-wrap gap-1.5 pt-2 border-t border-line/40">
                {m.attachments.map((a) => (
                  <Badge key={a.id} tone="neutral" className="text-xs">
                    <Paperclip size={10} className="mr-1" />
                    {a.filename}
                  </Badge>
                ))}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
