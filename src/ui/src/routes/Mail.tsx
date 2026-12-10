import { Link } from '@tanstack/react-router';
import { Archive, Inbox, Mail, Plus, RefreshCw, Search, Sparkles, Trash2, X } from 'lucide-react';
import { useMemo, useState } from 'react';
import { errorMessage } from '@/api/client';
import {
  type CategorizedMailItem,
  type MailAccount,
  useCategorizedMail,
  useDeleteMailAccount,
  useLoadOlderMail,
  useMailSync,
  useMailSyncState,
  useMailAccounts,
  useMailBatchAction,
  useUnifiedMail,
} from '@/api/googleHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input, Select } from '@/components/ui/input';
import { MicButton } from '@/components/MicButton';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';
import { type CategoryFilter, CATEGORY_META } from '@/features/mail/meta';
import { AddMailboxDialog } from '@/features/mail/AddMailboxDialog';
import { AiReplyDialog } from '@/features/mail/AiReplyDialog';
import { EmailCard } from '@/features/mail/EmailCard';

const SCOPE_STORAGE_KEY = 'kai.mail.scope';

function readInitialScope(): string {
  try {
    const params = new URLSearchParams(window.location.search);
    const box = params.get('box');
    if (box) return box;
    const saved = window.localStorage.getItem(SCOPE_STORAGE_KEY);
    if (saved) return saved;
  } catch {
    // ignore storage/location errors in tests
  }
  return 'all';
}

// -------------------------------------------------------------------------------------
// Main Mail Page
// -------------------------------------------------------------------------------------
export function MailPage() {
  const accountsQuery = useMailAccounts();
  const deleteAccount = useDeleteMailAccount();
  const batchAct = useMailBatchAction();
  const toast = useUi((s) => s.toast);

  const [scope, setScope] = useState<string>(readInitialScope);
  const [addOpen, setAddOpen] = useState(false);
  const [replyTarget, setReplyTarget] = useState<CategorizedMailItem | null>(null);
  const [replyOpen, setReplyOpen] = useState(false);
  const [filterCategory, setFilterCategory] = useState<CategoryFilter>('all');
  const [period, setPeriod] = useState<'today' | '2d' | '7d' | 'all'>('today');
  const [searchQuery, setSearchQuery] = useState('');
  const [activeSearch, setActiveSearch] = useState('');
  const [askInput, setAskInput] = useState('');
  const [askQuery, setAskQuery] = useState('');
  const [actionedIds, setActionedIds] = useState<Set<string>>(new Set());

  const accounts = useMemo(() => accountsQuery.data?.accounts || [], [accountsQuery.data]);
  const activeAccountId = accountsQuery.data?.active_account_id || accounts[0]?.id || '';

  const effectiveScope = useMemo(() => {
    if (scope === 'all') return 'all';
    if (accounts.some((a) => a.id === scope)) return scope;
    // Also match by label (e.g. ?box=work)
    const byLabel = accounts.find((a) => (a.label || '').toLowerCase() === scope.toLowerCase());
    return byLabel ? byLabel.id : 'all';
  }, [accounts, scope]);

  const scopedAccount = useMemo(
    () => (effectiveScope === 'all' ? null : accounts.find((a) => a.id === effectiveScope) || null),
    [accounts, effectiveScope],
  );

  const selectScope = (next: string) => {
    setScope(next);
    try {
      window.localStorage.setItem(SCOPE_STORAGE_KEY, next);
      const url = new URL(window.location.href);
      if (next === 'all') url.searchParams.delete('box');
      else url.searchParams.set('box', next);
      window.history.replaceState({}, '', url.toString());
    } catch {
      // ignore in non-browser test envs
    }
  };

  const categorizedQuery = useCategorizedMail(
    effectiveScope,
    period,
    activeSearch,
    accounts.length > 0,
  );

  const syncState = useMailSyncState();
  const syncNow = useMailSync();
  const loadOlder = useLoadOlderMail();
  const syncRows = (syncState.data?.accounts ?? []).filter((a) => a.syncable && (effectiveScope === 'all' || a.account === effectiveScope));
  const syncing = syncRows.some((a) => a.phase === 'backfilling');
  const lastSynced = syncRows.map((a) => a.last_sync_ts).filter(Boolean).sort().at(-1) ?? '';
  const allLoaded = syncRows.length > 0 && syncRows.every((a) => a.complete);
  const olderMsg = loadOlder.data
    ? Object.values(loadOlder.data.results).some((r) => r.limit === 'retention')
      ? 'Reached the retention limit.'
      : `Loaded ${Object.values(loadOlder.data.results).reduce((n, r) => n + (r.added ?? 0), 0)} older.`
    : '';

  const askUnifiedQuery = useUnifiedMail(effectiveScope, askQuery, period, Boolean(askQuery));

  const items = useMemo(() => categorizedQuery.data?.items || [], [categorizedQuery.data]);
  const counts = useMemo(() => {
    const rawCounts = categorizedQuery.data?.counts || {
      total: 0,
      needs_reply: 0,
      promotional: 0,
      no_reply: 0,
      ignore: 0,
    };
    if (!actionedIds.size) return rawCounts;
    const remaining = items.filter((i) => !actionedIds.has(i.id));
    const next: Record<string, number> = {
      total: remaining.length,
      needs_reply: 0,
      promotional: 0,
      no_reply: 0,
      ignore: 0,
    };
    for (const it of remaining) {
      if (it.category in next) {
        next[it.category] = (next[it.category] ?? 0) + 1;
      }
    }
    return next as typeof rawCounts;
  }, [categorizedQuery.data?.counts, items, actionedIds]);

  const filteredItems = useMemo(() => {
    const visible = items.filter((i) => !actionedIds.has(i.id));
    if (filterCategory === 'all') return visible;
    return visible.filter((i) => i.category === filterCategory);
  }, [items, filterCategory, actionedIds]);

  const handleActionComplete = (itemId: string) => {
    setActionedIds((prev) => new Set(prev).add(itemId));
  };

  const handleBatchClean = (action: 'archive' | 'delete' | 'dismiss') => {
    const ids = filteredItems.map((i) => i.id);
    if (!ids.length) return;
    setActionedIds((prev) => {
      const next = new Set(prev);
      ids.forEach((id) => next.add(id));
      return next;
    });
    batchAct.mutate(
      { account_id: effectiveScope === 'all' ? activeAccountId : effectiveScope, message_ids: ids, action },
      {
        onSuccess: (r) => {
          toast({
            title: `Batch ${action} completed`,
            body: `Processed ${r.count} email(s)`,
            kind: 'info',
          });
        },
        onError: (e) =>
          toast({ title: 'Batch action failed', body: errorMessage(e), kind: 'error' }),
      },
    );
  };

  const handleOpenReply = (item: CategorizedMailItem) => {
    setReplyTarget(item);
    setReplyOpen(true);
  };

  if (accountsQuery.isLoading)
    return (
      <Page title="Mail">
        <Skeleton variant="line" count={6} label="Loading your mailboxes…" />
      </Page>
    );

  if (!accounts.length) {
    return (
      <Page title="Mail">
        <Empty
          icon={<Mail size={20} />}
          title="Connect a mailbox"
          hint="Connect your Gmail accounts and other mailboxes. Kai reads today’s emails, sorts offers, automated notices and mail that needs you, and helps you draft replies."
          action={
            <Button variant="primary" onClick={() => setAddOpen(true)}>
              <Plus size={15} className="mr-1.5" />
              Connect Mailbox
            </Button>
          }
          secondary={
            <Link to="/settings/connections" className="underline hover:text-fg">
              Configure mailboxes
            </Link>
          }
        />
        <AddMailboxDialog open={addOpen} onOpenChange={setAddOpen} />
      </Page>
    );
  }

  const scopeLabel = scopedAccount
    ? scopedAccount.label || scopedAccount.name || scopedAccount.email
    : 'All inboxes';
  const fyiCount = counts.no_reply + counts.ignore;
  const handledCount = counts.promotional;

  return (
    <Page title="Mail" bodyClassName="overflow-hidden rounded-xl border border-line bg-panel">
      <div className="flex flex-col md:flex-row min-h-[32rem]">
        {/* Mailbox Rail */}
        <aside
          aria-label="Mailboxes"
          className="border-b md:border-b-0 md:border-r border-line bg-fg/[0.02] p-3 md:w-56 shrink-0 space-y-2"
        >
          <div className="flex items-center justify-between px-1">
            <span className="text-xs font-semibold uppercase tracking-wider text-muted">
              Mailboxes
            </span>
            <button
              type="button"
              onClick={() => setAddOpen(true)}
              aria-label="Add Mailbox"
              title="Add Mailbox"
              className="inline-flex items-center gap-1 rounded-lg px-1.5 py-0.5 text-[11px] font-medium text-muted hover:bg-fg/10 hover:text-fg cursor-pointer"
            >
              <Plus size={12} />
              <span>Add Mailbox</span>
            </button>
          </div>

          <div className="flex flex-wrap md:flex-col gap-1">
            <button
              type="button"
              onClick={() => selectScope('all')}
              className={cn(
                'flex items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-xs font-medium transition-colors cursor-pointer text-left',
                effectiveScope === 'all'
                  ? 'bg-accent/15 text-accent font-semibold'
                  : 'text-muted hover:bg-fg/5 hover:text-fg',
              )}
            >
              <span className="flex items-center gap-2 truncate">
                <Inbox size={13} />
                All inboxes
              </span>
              <span className="rounded-full bg-fg/10 px-1.5 text-[11px] font-bold">
                {accounts.length}
              </span>
            </button>

            {accounts.map((acct: MailAccount) => {
              const isSelected = effectiveScope === acct.id;
              const display = acct.label || acct.name || acct.email;
              return (
                <button
                  key={acct.id}
                  type="button"
                  onClick={() => selectScope(acct.id)}
                  className={cn(
                    'flex items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-xs font-medium transition-colors cursor-pointer text-left',
                    isSelected
                      ? 'bg-accent/15 text-accent font-semibold'
                      : 'text-muted hover:bg-fg/5 hover:text-fg',
                  )}
                >
                  <span className="flex items-center gap-2 truncate">
                    <span
                      className="h-2 w-2 rounded-full shrink-0"
                      style={{
                        backgroundColor:
                          acct.color || (acct.type === 'gmail' ? '#2563EB' : '#16A34A'),
                      }}
                    />
                    <span className="truncate">{display}</span>
                  </span>
                </button>
              );
            })}
          </div>
        </aside>

        {/* Main Triage Area */}
        <div className="flex-1 min-w-0 flex flex-col">
          {/* Header: Scope Pill, Triage Brief, Controls */}
          <header className="border-b border-line px-4 py-3 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="accent" className="text-xs font-semibold">
                  Viewing: {scopeLabel}
                </Badge>
                <span className="text-xs text-muted">
                  Since yesterday: <strong className="text-fg">{counts.needs_reply}</strong> need you,{' '}
                  <strong className="text-fg">{fyiCount}</strong> FYI,{' '}
                  <strong className="text-fg">{handledCount}</strong> handled
                </span>
              </div>

              <div className="flex items-center gap-2">
                {scopedAccount && (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => deleteAccount.mutate(scopedAccount.id)}
                    title="Disconnect this mailbox"
                    className="text-xs text-muted hover:text-bad-fg"
                  >
                    Disconnect
                  </Button>
                )}
                <Button
                  size="sm"
                  variant="outline"
                  disabled={categorizedQuery.isFetching}
                  onClick={() => void categorizedQuery.refetch()}
                  className="text-xs"
                >
                  <RefreshCw
                    size={13}
                    className={cn('mr-1.5', categorizedQuery.isFetching && 'motion-safe:animate-spin')}
                  />
                  Refresh
                </Button>
              </div>
            </div>

            {/* Ask Your Mail Bar */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                setAskQuery(askInput.trim());
              }}
              className="flex items-center gap-2"
            >
              <div className="relative flex-1">
                <Sparkles
                  size={13}
                  className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-accent"
                />
                <Input
                  aria-label="Ask your mail"
                  placeholder={`Ask your mail (${scopeLabel})…`}
                  value={askInput}
                  onChange={(e) => setAskInput(e.target.value)}
                  className="h-8 pl-8 text-xs"
                />
              </div>
              <MicButton
                label="Speak mail search"
                className="h-8 px-2.5"
                onTranscript={(text) => {
                  setAskInput(text);
                  setAskQuery(text);
                }}
              />
              <Button type="submit" size="sm" variant="outline" className="h-8 text-xs">
                <Search size={12} className="mr-1" />
                Ask
              </Button>
              {askQuery && (
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    setAskInput('');
                    setAskQuery('');
                  }}
                  className="h-8 px-2 text-xs text-muted"
                >
                  Clear
                </Button>
              )}
            </form>

            {/* Cited Ask Results */}
            {askQuery && (
              <div className="rounded-xl border border-accent/30 bg-accent/5 p-3 space-y-2 text-xs">
                <div className="font-semibold text-fg flex items-center gap-1.5">
                  <Sparkles size={12} className="text-accent" />
                  Matches in {scopeLabel} for “{askQuery}”
                </div>
                {askUnifiedQuery.isLoading ? (
                  <div className="text-muted">Searching…</div>
                ) : askUnifiedQuery.data?.messages?.length ? (
                  <ul className="space-y-1.5">
                    {askUnifiedQuery.data.messages.slice(0, 5).map((m) => (
                      <li
                        key={`${m.account || ''}-${m.id}`}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-panel px-2.5 py-1.5 border border-line"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="truncate">
                            <span className="font-semibold text-fg">{m.subject}</span>
                            <span className="text-muted"> — {m.from}</span>
                          </div>
                          {m.snippet && <div className="text-[11px] text-muted truncate">{m.snippet}</div>}
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          {m.account_label && <Badge tone="neutral">{m.account_label}</Badge>}
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className="h-7 text-xs"
                            onClick={() =>
                              handleOpenReply({
                                id: m.id,
                                thread_id: m.thread_id,
                                account: m.account,
                                account_label: m.account_label,
                                account_color: m.account_color,
                                from: m.from,
                                to: m.to,
                                subject: m.subject,
                                date: m.date,
                                snippet: m.snippet,
                                body: m.body,
                                category: 'needs_reply',
                                category_label: 'Needs Reply',
                                is_manager: false,
                                urgency: 'medium',
                                attention_reason: '',
                                summary: m.snippet || m.subject,
                                allowed_actions: ['reply', 'archive', 'dismiss'],
                              })
                            }
                          >
                            Reply
                          </Button>
                        </div>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <div className="text-muted">No matching threads found.</div>
                )}
              </div>
            )}
          </header>

          {/* Category Pills & Filters Bar */}
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line bg-fg/[0.02] px-4 py-2.5">
            <div className="flex flex-wrap items-center gap-1.5">
              {[
                { id: 'all' as const, label: 'All', count: counts.total },
                { id: 'needs_reply' as const, label: 'Needs Reply', count: counts.needs_reply },
                { id: 'promotional' as const, label: 'Offers & Promo', count: counts.promotional },
                { id: 'no_reply' as const, label: 'No-Reply', count: counts.no_reply },
                { id: 'ignore' as const, label: 'Informational', count: counts.ignore },
              ].map((c) => {
                const isSel = filterCategory === c.id;
                return (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => setFilterCategory(c.id)}
                    className={cn(
                      'flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium border transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent',
                      isSel
                        ? 'border-accent bg-accent/15 text-accent'
                        : 'border-transparent text-muted hover:bg-fg/5 hover:text-fg',
                    )}
                  >
                    <span>{c.label}</span>
                    <span
                      className={cn(
                        'rounded-full px-1.5 py-0.2 text-xs font-bold',
                        isSel ? 'bg-accent text-accent-fg' : 'bg-fg/10 text-muted',
                      )}
                    >
                      {c.count}
                    </span>
                  </button>
                );
              })}
            </div>

            <div className="flex items-center gap-2">
              <span className="text-xs text-muted" data-testid="mail-last-synced">
                {syncing ? 'Syncing…' : lastSynced ? `Synced ${new Date(lastSynced).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}` : ''}
              </span>
              <Button
                size="sm"
                variant="ghost"
                aria-label="Refresh mail"
                disabled={syncNow.isPending}
                onClick={() => syncNow.mutate(effectiveScope === 'all' ? '' : effectiveScope)}
                className="h-8 px-2 text-muted"
              >
                <RefreshCw size={12} className={syncNow.isPending ? 'animate-spin' : ''} />
              </Button>
              <Select
                aria-label="Period"
                value={period}
                onChange={(e) => setPeriod(e.target.value as typeof period)}
                className="w-32 text-xs h-8"
              >
                <option value="today">Today's Mail</option>
                <option value="2d">Past 2 Days</option>
                <option value="7d">Past Week</option>
                <option value="all">All Recent</option>
              </Select>

              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  setActiveSearch(searchQuery.trim());
                }}
                className="flex items-center gap-1"
              >
                <Input
                  aria-label="Search categorized mail"
                  placeholder="Filter inbox..."
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="w-36 text-xs h-8"
                />
                {activeSearch && (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => {
                      setSearchQuery('');
                      setActiveSearch('');
                    }}
                    className="h-8 px-2 text-muted"
                  >
                    <X size={12} />
                  </Button>
                )}
              </form>
            </div>
          </div>

          {/* Category Action Strip (Batch Operations) */}
          {filterCategory !== 'all' && filterCategory !== 'needs_reply' && filteredItems.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-fg/5 px-4 py-2 text-xs">
              <span className="text-muted font-medium">
                Showing {filteredItems.length} {CATEGORY_META[filterCategory].label.toLowerCase()}{' '}
                emails
              </span>
              <div className="flex items-center gap-2">
                {filterCategory === 'promotional' && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={batchAct.isPending}
                    onClick={() => handleBatchClean('delete')}
                    className="text-xs text-bad-fg hover:text-bad-fg"
                  >
                    <Trash2 size={12} className="mr-1" />
                    Delete All Offers
                  </Button>
                )}
                <Button
                  size="sm"
                  variant="outline"
                  disabled={batchAct.isPending}
                  onClick={() => handleBatchClean('archive')}
                  className="text-xs"
                >
                  <Archive size={12} className="mr-1" />
                  Archive All ({filteredItems.length})
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={batchAct.isPending}
                  onClick={() => handleBatchClean('dismiss')}
                  className="text-xs text-muted hover:text-fg"
                >
                  Dismiss All
                </Button>
              </div>
            </div>
          )}

          {/* Email Cards Feed */}
          <div className="p-4 md:p-6">
            <div className="mx-auto max-w-4xl space-y-4">
              {categorizedQuery.isLoading ? (
                <Skeleton variant="card" count={4} label="Sorting your mail…" />
              ) : categorizedQuery.error ? (
                <ErrorState
                  error={categorizedQuery.error}
                  retry={() => void categorizedQuery.refetch()}
                />
              ) : filteredItems.length > 0 ? (
                <div className="space-y-3">
                  {filteredItems.map((item) => (
                    <EmailCard
                      key={`${item.account || ''}-${item.id}`}
                      item={item}
                      accountId={item.account || (effectiveScope === 'all' ? activeAccountId : effectiveScope)}
                      onReply={handleOpenReply}
                      onActionComplete={handleActionComplete}
                    />
                  ))}
                </div>
              ) : (
                <Empty
                  icon={<Mail size={20} />}
                  title={
                    filterCategory === 'all'
                      ? 'No emails found'
                      : `No ${CATEGORY_META[filterCategory].label} emails`
                  }
                  hint={
                    filterCategory === 'needs_reply'
                      ? "You're all caught up! No emails currently require attention or replies."
                      : 'Try selecting another period or another mailbox from the rail.'
                  }
                />
              )}
              {syncRows.length > 0 && !allLoaded && (
                <div className="flex items-center justify-center gap-2 pt-3 text-xs text-muted">
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={loadOlder.isPending}
                    onClick={() => {
                      for (const a of syncRows) loadOlder.mutate({ accountId: a.account, days: 30 });
                    }}
                  >
                    {loadOlder.isPending ? 'Loading older mail…' : 'Load older mail'}
                  </Button>
                  {olderMsg && <span>{olderMsg}</span>}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>

      {/* Dialogs */}
      <AddMailboxDialog open={addOpen} onOpenChange={setAddOpen} />
      <AiReplyDialog
        item={replyTarget}
        open={replyOpen}
        onOpenChange={setReplyOpen}
        accountId={replyTarget?.account || (effectiveScope === 'all' ? activeAccountId : effectiveScope)}
      />
    </Page>
  );
}
