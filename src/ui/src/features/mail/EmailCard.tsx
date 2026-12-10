import { Archive, ChevronDown, ChevronUp, Sparkles, Trash2 } from 'lucide-react';
import { useMemo, useState } from 'react';
import { errorMessage } from '@/api/client';
import { type CategorizedMailItem, useMailAction } from '@/api/googleHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { useUi } from '@/store/ui';
import { CATEGORY_META } from './meta';
import { ThreadView } from './ThreadView';

// -------------------------------------------------------------------------------------
// Email Card Component
// -------------------------------------------------------------------------------------
export function EmailCard({
  item,
  accountId,
  onReply,
  onActionComplete,
}: {
  item: CategorizedMailItem;
  accountId: string;
  onReply: (item: CategorizedMailItem) => void;
  onActionComplete?: (itemId: string, action: 'archive' | 'delete' | 'dismiss') => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const act = useMailAction();
  const toast = useUi((s) => s.toast);

  const meta = CATEGORY_META[item.category];
  const Icon = meta.icon;

  const effectiveAccountId = item.account || accountId;

  const handleAction = (action: 'archive' | 'delete' | 'dismiss') => {
    // Optimistically remove card immediately
    onActionComplete?.(item.id, action);
    act.mutate(
      { account_id: effectiveAccountId, message_id: item.id, action },
      {
        onSuccess: () => {
          const actionLabels: Record<string, string> = {
            archive: 'Archived email',
            delete: 'Deleted email',
            dismiss: 'Dismissed from feed',
          };
          toast({
            title: actionLabels[action] || 'Action completed',
            body: item.subject,
            kind: 'info',
          });
        },
        onError: (e) =>
          toast({ title: 'Action failed', body: errorMessage(e), kind: 'error' }),
      },
    );
  };

  // Generate sender avatar initials
  const initials = useMemo(() => {
    const clean = item.from.replace(/<.*>/, '').trim();
    const parts = clean.split(/\s+/).filter(Boolean);
    const p1 = parts[0]?.charAt(0) || 'M';
    const p2 = parts[1]?.charAt(0) || '';
    return `${p1}${p2}`.toUpperCase();
  }, [item.from]);

  return (
    <Card className="p-4 space-y-3 transition-shadow hover:shadow-md border border-line bg-panel">
      {/* Top Meta Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={meta.tone} className="flex items-center gap-1 font-semibold text-xs">
            <Icon size={12} />
            {meta.label}
          </Badge>
          {item.account_label && (
            <Badge tone="neutral" className="flex items-center gap-1.5 text-xs">
              <span
                className="h-2 w-2 rounded-full shrink-0"
                style={{ backgroundColor: item.account_color || '#64748B' }}
              />
              {item.account_label}
            </Badge>
          )}
          {item.is_manager && (
            <Badge tone="warn" className="text-xs">
              Manager / Lead
            </Badge>
          )}
          {item.attention_reason && (
            <span className="text-xs text-muted font-normal">· {item.attention_reason}</span>
          )}
        </div>
        <span className="text-xs text-muted">{item.date}</span>
      </div>

      {/* Sender & Subject Header */}
      <div className="flex items-start gap-3">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-accent/15 text-xs font-bold text-accent">
          {initials}
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline justify-between gap-2">
            <span className="font-semibold text-sm text-fg truncate">
              {item.from.replace(/<.*>/, '').trim()}
            </span>
          </div>
          <h3 className="font-medium text-sm text-fg/90 truncate">{item.subject}</h3>
        </div>
      </div>

      {/* 1-2 Liner AI Summary Box */}
      <div className="rounded-xl border border-accent/20 bg-accent/5 p-3 space-y-1">
        <div className="flex items-center gap-1.5 text-xs font-semibold text-accent">
          <Sparkles size={13} />
          Executive Summary
        </div>
        <p className="text-xs text-fg/90 leading-relaxed">{item.summary}</p>
      </div>

      {/* Expanded Color-Coded Thread Preview */}
      {expanded && <ThreadView threadId={item.thread_id} accountId={effectiveAccountId} fallbackSubject={item.subject} />}

      {/* Card Action Footer */}
      <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-line/60">
        <button
          type="button"
          onClick={() => setExpanded(!expanded)}
          className="flex items-center gap-1 text-xs text-muted hover:text-fg cursor-pointer transition-colors"
        >
          {expanded ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
          {expanded ? 'Hide formatted email' : 'Read formatted email'}
        </button>

        {(() => {
          const allowed = item.allowed_actions ?? (item.category === 'needs_reply' ? ['reply', 'archive', 'dismiss'] : ['archive', 'delete', 'dismiss']);
          return (
            <div className="flex flex-wrap items-center gap-1.5 ml-auto">
              {/* Action: Reply (AI) for needs_reply */}
              {allowed.includes('reply') && (
                <Button
                  size="sm"
                  variant="primary"
                  onClick={() => onReply(item)}
                  className="text-xs font-medium"
                >
                  <Sparkles size={13} className="mr-1.5" />
                  Reply (AI)
                </Button>
              )}

              {/* Action: Archive */}
              {allowed.includes('archive') && (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={act.isPending}
                  onClick={() => handleAction('archive')}
                  title="Archive this message"
                  className="text-xs"
                >
                  <Archive size={13} className="mr-1" />
                  Archive
                </Button>
              )}

              {/* Action: Delete */}
              {allowed.includes('delete') && (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={act.isPending}
                  onClick={() => handleAction('delete')}
                  title="Delete this message"
                  className="text-xs text-bad hover:text-bad"
                >
                  <Trash2 size={13} className="mr-1" />
                  Delete
                </Button>
              )}

              {/* Action: Dismiss */}
              {allowed.includes('dismiss') && (
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={act.isPending}
                  onClick={() => handleAction('dismiss')}
                  title="Dismiss card"
                  className="text-xs text-muted hover:text-fg"
                >
                  Dismiss
                </Button>
              )}
            </div>
          );
        })()}
      </div>
    </Card>
  );
}
