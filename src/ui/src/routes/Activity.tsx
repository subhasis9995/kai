import { Link } from '@tanstack/react-router';
import { Bell, Check, Pause, Play, X } from 'lucide-react';
import { useAgentState, useNeedsYouQueue, usePause, useReceipts, useReviews, useUndo } from '@/api/agentHooks';
import { useInbox, useInboxAction } from '@/api/autoHooks';
import { errorMessage } from '@/api/client';
import { useActivity } from '@/api/uxHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { BrowserRunsTab } from '@/features/browser/BrowserRunsTab';
import { ReviewCard } from '@/features/reviews/ReviewCard';
import { TasksTab } from '@/features/work/TasksTab';
import { UsagePage } from '@/routes/Usage';
import { useUi } from '@/store/ui';

const TABS = ['needs-you', 'running', 'history', 'alerts', 'usage'];

export function ActivityPage() {
  const wanted = new URLSearchParams(window.location.search).get('tab');
  const initialTab = wanted && TABS.includes(wanted) ? wanted : 'needs-you';
  const state = useAgentState();
  const needsYou = useNeedsYouQueue();
  const activity = useActivity();
  const reviews = useReviews();
  const receipts = useReceipts();
  const inbox = useInbox('', false);
  const inboxAct = useInboxAction();
  const pause = usePause();
  const undo = useUndo();
  const toast = useUi((s) => s.toast);

  if (reviews.isLoading || receipts.isLoading)
    return (
      <Page title="Activity">
        <Skeleton variant="line" count={5} />
      </Page>
    );
  if (reviews.error) return <ErrorState error={reviews.error} retry={() => void reviews.refetch()} />;

  const paused = !!state.data?.paused;
  const reviewList = needsYou.data?.reviews ?? reviews.data?.reviews ?? [];
  const otherNeeds = (needsYou.data?.items ?? []).filter((i) => i.kind !== 'review');
  const needsCount = needsYou.data?.count ?? reviewList.length;
  const runningList = activity.data?.running ?? [];
  const alertItems = (inbox.data?.items ?? []).filter((it) => it.category !== 'needs_you');

  return (
    <Page
      title="Activity"
      subtitle={paused ? <Badge tone="bad">agent paused</Badge> : undefined}
      actions={
        <Button
          variant={paused ? 'primary' : 'danger'}
          disabled={pause.isPending}
          onClick={() =>
            pause.mutate(!paused, {
              onError: (e) => toast({ title: 'Failed', body: errorMessage(e), kind: 'error' }),
            })
          }
        >
          {paused ? <Play size={14} /> : <Pause size={14} />} {paused ? 'Resume agent' : 'Pause agent'}
        </Button>
      }
    >
      <Tabs defaultValue={initialTab} className="space-y-3">
        <TabsList aria-label="Activity sections">
          <TabsTrigger value="needs-you">Needs you{needsCount ? ` (${needsCount})` : ''}</TabsTrigger>
          <TabsTrigger value="running">Running{runningList.length ? ` (${runningList.length})` : ''}</TabsTrigger>
          <TabsTrigger value="history">History</TabsTrigger>
          <TabsTrigger value="alerts">Alerts{alertItems.length ? ` (${alertItems.length})` : ''}</TabsTrigger>
          <TabsTrigger value="usage">Usage</TabsTrigger>
        </TabsList>

        <TabsContent value="needs-you" className="space-y-4">
          <section aria-label="Needs you" className="space-y-2">
            <CardTitle>Needs you</CardTitle>
            {reviewList.map((r) => (
              <ReviewCard key={r.id} review={r} />
            ))}
            {otherNeeds.map((item) => (
              <Card key={`${item.kind}-${item.id}`} className="flex flex-wrap items-center justify-between gap-3 p-3">
                <div className="min-w-0 space-y-0.5">
                  <div className="flex items-center gap-2">
                    <Badge tone="warn">{item.kind.replace('_', ' ')}</Badge>
                    {item.account_label && <Badge tone="neutral">{item.account_label}</Badge>}
                  </div>
                  <div className="text-sm font-medium text-fg truncate">{item.title}</div>
                </div>
                <Link
                  to={item.link || '/activity'}
                  className="rounded-lg border border-line px-3 py-1.5 text-xs font-medium text-fg hover:bg-fg/5 no-underline"
                >
                  Open
                </Link>
              </Card>
            ))}
            {!reviewList.length && !otherNeeds.length && (
              <Empty
                title="Nothing waiting"
                hint="Approvals, browser hand-offs, thread questions, and form inputs appear here."
              />
            )}
          </section>
        </TabsContent>

        <TabsContent value="running" className="space-y-3">
          <CardTitle>Running</CardTitle>
          {runningList.length ? (
            <Card className="divide-y divide-line p-0">
              {runningList.map((item) => (
                <div key={`${item.kind}-${item.id}`} className="flex items-center justify-between gap-2 px-3 py-2.5 text-sm">
                  <div className="flex items-center gap-2 min-w-0">
                    <Badge tone="accent">{item.kind}</Badge>
                    <span className="truncate font-medium text-fg">{item.title}</span>
                    {item.step && <span className="text-xs text-muted truncate">· {item.step}</span>}
                  </div>
                  <Link to={item.link || '/activity'} className="text-xs text-accent hover:underline shrink-0">
                    View
                  </Link>
                </div>
              ))}
            </Card>
          ) : (
            <Empty title="Nothing running" hint="Background tasks, browser runs, and research jobs appear here while active." />
          )}
        </TabsContent>

        <TabsContent value="history" className="space-y-6">
          <section aria-label="Receipts" className="space-y-2">
            <CardTitle>Receipts</CardTitle>
            {receipts.data?.receipts.length ? (
              <Card className="divide-y divide-line p-0">
                {receipts.data.receipts.map((r) => (
                  <div key={r.id} className="flex items-center gap-2 px-3 py-2 text-sm">
                    <Badge tone={r.outcome === 'ok' ? 'ok' : r.outcome === 'uncertain' ? 'warn' : 'bad'}>{r.outcome}</Badge>
                    <b>{r.tool}</b>
                    <span className="truncate text-muted">{r.summary}</span>
                    <span className="ml-auto shrink-0 text-xs text-muted">{new Date(r.ts).toLocaleString()}</span>
                    {r.undo && !r.undone && (
                      <Button
                        size="sm"
                        onClick={() =>
                          undo.mutate(r.id, {
                            onError: (e) => toast({ title: 'Undo failed', body: errorMessage(e), kind: 'error' }),
                          })
                        }
                      >
                        Undo
                      </Button>
                    )}
                    {r.outcome === 'uncertain' && <span className="text-xs text-warn-fg">check the provider before retrying</span>}
                  </div>
                ))}
              </Card>
            ) : (
              <Empty title="No actions yet" />
            )}
          </section>

          <section aria-label="Tasks history" className="space-y-2">
            <CardTitle>Tasks</CardTitle>
            <TasksTab />
          </section>

          <section aria-label="Browser history" className="space-y-2">
            <CardTitle>Browser</CardTitle>
            <BrowserRunsTab />
          </section>
        </TabsContent>

        <TabsContent value="alerts" className="space-y-3">
          <div className="flex items-center justify-between gap-2">
            <CardTitle className="flex items-center gap-2">
              <Bell size={15} className="text-accent" />
              Alerts
            </CardTitle>
            {alertItems.length > 0 && (
              <Button size="sm" variant="outline" onClick={() => inboxAct.mutate({ action: 'read-all' })}>
                Mark all read
              </Button>
            )}
          </div>
          {alertItems.length ? (
            <Card className="divide-y divide-line p-0">
              {alertItems.map((it) => (
                <div key={it.id} className="flex items-center justify-between gap-2 px-3 py-2.5 text-sm">
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex items-center gap-2">
                      <Badge tone="neutral">{it.category}</Badge>
                      <span className="font-medium text-fg truncate">{it.title}</span>
                    </div>
                    {it.body && <p className="text-xs text-muted truncate">{it.body}</p>}
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    {!it.read && (
                      <Button
                        size="sm"
                        variant="ghost"
                        aria-label="Mark read"
                        onClick={() => inboxAct.mutate({ id: it.id, action: 'read' })}
                      >
                        <Check size={13} />
                      </Button>
                    )}
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label="Dismiss alert"
                      onClick={() => inboxAct.mutate({ id: it.id, action: 'dismiss' })}
                    >
                      <X size={13} />
                    </Button>
                  </div>
                </div>
              ))}
            </Card>
          ) : (
            <Empty title="No alerts" hint="Routine runs, watch alerts, and system notices appear here." />
          )}
        </TabsContent>

        <TabsContent value="usage">
          <UsagePage />
        </TabsContent>
      </Tabs>
    </Page>
  );
}
