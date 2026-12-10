import { Link } from '@tanstack/react-router';
import {
  CheckCheck,
  CheckCircle2,
  Clock,
  ExternalLink,
  Eye,
  Layers,
  Settings,
  ShieldAlert,
  Target,
  Trash2,
  Zap,
} from 'lucide-react';
import { useMemo, useState } from 'react';
import { useInbox, useInboxAction, type InboxItem } from '@/api/autoHooks';
import { Badge } from '@/components/ui/badge';
import { Button, buttonClass } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Page } from '@/components/ui/page';
import { ErrorState, Skeleton } from '@/components/ui/states';
import { cn } from '@/lib/cn';

const CATEGORY_TABS = [
  { id: '', label: 'All Reviews', icon: Layers },
  { id: 'needs_you', label: 'Approvals & Hand-offs', icon: ShieldAlert, tone: 'warn' },
  { id: 'routine', label: 'Routines', icon: Zap, tone: 'accent' },
  { id: 'watch', label: 'Watches', icon: Eye, tone: 'ok' },
  { id: 'goal', label: 'Goals', icon: Target, tone: 'neutral' },
  { id: 'system', label: 'System', icon: Settings, tone: 'neutral' },
] as const;

function ReviewCard({ item }: { item: InboxItem }) {
  const act = useInboxAction();

  const isUrgent = !!item.urgent || item.category === 'needs_you';
  const tabInfo = CATEGORY_TABS.find((t) => t.id === item.category);
  const Icon = tabInfo?.icon ?? Layers;

  return (
    <li
      className={cn(
        'group flex flex-col gap-3 rounded-xl border border-line bg-panel p-4 transition-all duration-150 sm:flex-row sm:items-start sm:justify-between',
        !item.read ? 'border-line/90 shadow-sm' : 'opacity-75',
        isUrgent && !item.read && 'border-warn/40 bg-warn/5',
      )}
    >
      <div className="flex items-start gap-3 min-w-0 flex-1">
        <div
          className={cn(
            'mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-fg',
            item.category === 'needs_you'
              ? 'bg-warn/15 text-warn-fg'
              : item.category === 'routine'
                ? 'bg-cat-4/15 text-accent'
                : item.category === 'watch'
                  ? 'bg-ok/15 text-ok-fg'
                  : 'bg-fg/5 text-muted',
          )}
        >
          <Icon size={18} />
        </div>

        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className={cn('text-sm text-fg', !item.read ? 'font-semibold' : 'font-medium')}>
              {item.title}
            </h3>
            {isUrgent && <Badge tone="warn">Needs Review</Badge>}
            <Badge tone="neutral">{item.category.replace('_', ' ')}</Badge>
            <span className="flex items-center gap-1 text-xs text-muted">
              <Clock size={11} />
              {new Date(item.ts).toLocaleString([], {
                month: 'short',
                day: 'numeric',
                hour: '2-digit',
                minute: '2-digit',
              })}
            </span>
          </div>

          {item.body && <p className="text-xs text-muted leading-relaxed">{item.body}</p>}

          {item.link && (
            <div className="pt-1">
              <Link
                to={item.link}
                aria-label="Open"
                className="inline-flex items-center gap-1.5 rounded-md bg-accent/10 px-2.5 py-1 text-xs font-medium text-accent transition-colors hover:bg-accent/20 no-underline"
                onClick={() => !item.read && act.mutate({ id: item.id, action: 'read' })}
              >
                <span>Open & Resolve</span>
                <ExternalLink size={12} />
              </Link>
            </div>
          )}
        </div>
      </div>

      <div className="flex items-center gap-1.5 self-end sm:self-center shrink-0 pt-2 sm:pt-0 border-t sm:border-t-0 border-line">
        {!item.read && (
          <Button
            size="sm"
            variant="ghost"
            className="h-8 gap-1 text-xs"
            onClick={() => act.mutate({ id: item.id, action: 'read' })}
          >
            <CheckCheck size={14} />
            <span>Mark read</span>
          </Button>
        )}
        <Button
          size="sm"
          variant="ghost"
          aria-label={`Dismiss ${item.title}`}
          className="h-8 gap-1 text-xs text-muted hover:text-bad"
          onClick={() => act.mutate({ id: item.id, action: 'dismiss' })}
        >
          <Trash2 size={13} />
          <span>Dismiss</span>
        </Button>
      </div>
    </li>
  );
}

export function ReviewsPage() {
  const [selectedCat, setSelectedCat] = useState('');
  const [unreadOnly, setUnreadOnly] = useState(false);

  const inbox = useInbox(selectedCat, unreadOnly);
  const act = useInboxAction();

  // Exclude legacy "mail" items so Reviews strictly handles hand-offs, watches, routines, goals, and system alerts
  const items = useMemo(() => {
    return (inbox.data?.items ?? []).filter((i) => i.category !== 'mail');
  }, [inbox.data?.items]);

  const unreadCount = items.filter((i) => !i.read).length;

  if (inbox.isLoading)
    return (
      <Page title="Reviews & Approvals">
        <Skeleton variant="line" count={5} label="Loading the inbox…" />
      </Page>
    );
  if (inbox.error || !inbox.data) {
    return <ErrorState error={inbox.error} retry={() => void inbox.refetch()} />;
  }

  return (
    <Page
      title="Reviews & Approvals"
      bodyClassName="space-y-6"
      subtitle={
        <span className="flex flex-wrap items-center gap-2">
          <Badge tone={unreadCount > 0 ? 'accent' : 'neutral'}>{unreadCount} unread</Badge>
          Actions requiring your input, automation hand-offs, and critical system alerts.
        </span>
      }
      actions={
        <>
          <label className="flex items-center gap-1.5 text-xs text-muted cursor-pointer select-none">
            <input
              type="checkbox"
              checked={unreadOnly}
              onChange={(e) => setUnreadOnly(e.target.checked)}
              className="rounded border-line text-accent focus:ring-accent"
            />
            <span>Pending only</span>
          </label>
          <Button
            size="sm"
            variant="outline"
            className="text-xs gap-1.5"
            disabled={unreadCount === 0 || act.isPending}
            onClick={() => act.mutate({ action: 'read-all' })}
          >
            <CheckCheck size={14} />
            <span>Mark all read</span>
          </Button>
          <Link
            to="/settings/notifications"
            className={buttonClass('outline', 'sm', 'no-underline')}
            title="Configure Notification Preferences"
          >
            <Settings size={13} />
            <span className="hidden sm:inline">Alert Settings</span>
          </Link>
        </>
      }
    >

      {/* Category Navigation Pills */}
      <div className="flex flex-wrap gap-1.5 border-b border-line pb-3">
        {CATEGORY_TABS.map((tab) => {
          const Icon = tab.icon;
          const isActive = selectedCat === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => setSelectedCat(tab.id)}
              className={cn(
                'flex items-center gap-1.5 rounded-full px-3.5 py-1 text-xs font-medium transition-colors cursor-pointer',
                isActive
                  ? 'bg-accent text-accent-fg'
                  : 'bg-panel border border-line text-muted hover:border-fg/20 hover:text-fg',
              )}
            >
              <Icon size={13} />
              <span>{tab.label}</span>
            </button>
          );
        })}
      </div>

      {/* Items List */}
      {items.length > 0 ? (
        <ul className="space-y-2.5">
          {items.map((i) => (
            <ReviewCard key={i.id} item={i} />
          ))}
        </ul>
      ) : (
        <Card className="flex flex-col items-center justify-center p-12 text-center space-y-3">
          <div className="flex h-12 w-12 items-center justify-center rounded-full bg-ok/10 text-ok">
            <CheckCircle2 size={24} />
          </div>
          <div>
            <h3 className="text-sm font-semibold text-fg">All Caught Up</h3>
            <p className="text-xs text-muted max-w-sm mt-1">
              No pending approvals, automation hand-offs, or system alerts at this time.
            </p>
          </div>
        </Card>
      )}

      {/* Clean Notification Settings Banner */}
      <div className="flex items-center justify-between rounded-xl border border-line/70 bg-panel/50 p-4 text-xs text-muted">
        <div className="flex items-center gap-2.5">
          <Settings size={15} className="text-muted shrink-0" />
          <span>
            Looking to configure Quiet Hours or adjust delivery channels for routines and watches?
          </span>
        </div>
        <Link
          to="/settings/notifications"
          className="shrink-0 font-medium text-accent hover:underline no-underline ml-4"
        >
          Open Notifications Settings →
        </Link>
      </div>
    </Page>
  );
}

// Re-export for compatibility with legacy Inbox route import
export { ReviewsPage as InboxPage };
