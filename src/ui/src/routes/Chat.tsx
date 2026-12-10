import { useNavigate, useParams } from '@tanstack/react-router';
import { Archive, ChevronDown, Download, MessageSquare, PanelLeftClose, Pencil, Pin, Plus, RotateCcw, Search, Trash2 } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useSessions } from '@/api/hooks';
import { exportUrl, useArchived, useThreadActions, useThreads } from '@/api/uxHooks';
import { Dialog } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Menu } from '@/components/ui/menu';
import { Page } from '@/components/ui/page';
import { Empty, Skeleton } from '@/components/ui/states';
import { ChatPanel } from '@/features/chat/ChatPanel';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

/** Start a file download without leaving the page (menu items cannot be anchors). */
function download(href: string) {
  const a = document.createElement('a');
  a.href = href;
  a.download = '';
  document.body.appendChild(a);
  a.click();
  a.remove();
}

export function Chat() {
  const params = useParams({ strict: false }) as { sid?: string };
  const sid = params.sid ?? null;
  const navigate = useNavigate();
  const toast = useUi((s) => s.toast);
  const sessions = useSessions();
  const list = useMemo(() => sessions.data?.sessions ?? [], [sessions.data]);
  const threads = useThreads();
  const acts = useThreadActions();
  const mainId = threads.data?.main ?? null;
  const [showArchived, setShowArchived] = useState(false);
  const archived = useArchived(true);
  const [confirmClearActive, setConfirmClearActive] = useState(false);
  const [confirmClearArchived, setConfirmClearArchived] = useState(false);
  const [search, setSearch] = useState('');
  const [sidebarOpen, setSidebarOpen] = useState(() => {
    try {
      return localStorage.getItem('kai.chat.sidebar.collapsed') !== '1';
    } catch {
      return true;
    }
  });

  const toggleSidebar = () => {
    setSidebarOpen((prev) => {
      const next = !prev;
      try {
        localStorage.setItem('kai.chat.sidebar.collapsed', next ? '0' : '1');
      } catch {
        /* storage may be unavailable */
      }
      return next;
    });
  };

  // Keyboard shortcut Ctrl+Shift+S or Ctrl+B to toggle the chat sidebar
  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey && e.shiftKey && e.key.toLowerCase() === 's') || (e.ctrlKey && e.key.toLowerCase() === 'b' && !e.shiftKey && !e.altKey)) {
        e.preventDefault();
        toggleSidebar();
      }
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, []);

  // Filtered session list
  const filteredList = useMemo(() => {
    if (!search.trim()) return list;
    const q = search.toLowerCase();
    return list.filter((s) => s.title.toLowerCase().includes(q));
  }, [list, search]);

  // A chat created by the first message navigates to /chat/<id>; the panel must NOT remount then, or the live reply is aborted.
  const created = useRef<string | null>(null);
  const [fresh, setFresh] = useState(0);
  const [forever, setForever] = useState<{ id: string; title: string } | null>(null);
  const [renaming, setRenaming] = useState<{ id: string; title: string } | null>(null);
  const [deleting, setDeleting] = useState<{ id: string; title: string } | null>(null);

  const submitRename = () => {
    const t = renaming?.title.trim();
    if (!renaming || !t) return;
    acts.rename.mutate({ id: renaming.id, title: t }, { onSuccess: () => setRenaming(null), onError: (err) => toast({ title: 'Could not rename', body: String(err), kind: 'error' }) });
  };
  const confirmDelete = () => {
    if (!deleting) return;
    const d = deleting;
    acts.archive.mutate(d.id, {
      onSuccess: () => {
        setDeleting(null);
        toast({ title: 'Chat moved to Archived', body: `Restore “${d.title}” from Archived at the bottom of the chat list.`, kind: 'info' });
      },
      onError: (err) => toast({ title: 'Could not delete', body: String(err), kind: 'error' }),
    });
    if (d.id === sid) void navigate({ to: '/chat' });
  };

  const startNewChat = () => {
    created.current = null;
    setFresh((n) => n + 1);
    void navigate({ to: '/chat' });
  };

  const archivedThreads = archived.data?.threads ?? [];
  const archivedCount = archivedThreads.length;

  const handleClearAllActive = () => {
    acts.clearAll.mutate(undefined, {
      onSuccess: () => {
        setConfirmClearActive(false);
        if (sid) {
          void navigate({ to: '/chat' });
        }
        toast({
          title: 'Chats cleared',
          body: 'All active conversations were moved to archive.',
          kind: 'info',
        });
      },
      onError: (err) => {
        toast({
          title: 'Failed to clear chats',
          body: String(err),
          kind: 'error',
        });
      },
    });
  };

  const handleClearAllArchived = () => {
    acts.clearArchived.mutate(undefined, {
      onSuccess: () => {
        setConfirmClearArchived(false);
        toast({
          title: 'Archive cleared',
          body: 'All archived chats were permanently deleted.',
          kind: 'info',
        });
      },
      onError: (err) => {
        toast({
          title: 'Failed to clear archive',
          body: String(err),
          kind: 'error',
        });
      },
    });
  };

  return (
    <Page title="Chat" width="full" hideHeader>
    <div className="relative flex min-h-0 w-full flex-1 overflow-hidden bg-bg">
      {/* Mobile Backdrop */}
      {sidebarOpen && (
        <div
          className="fixed inset-0 z-30 bg-black/40 backdrop-blur-2xs md:hidden"
          onClick={() => setSidebarOpen(false)}
          aria-hidden
        />
      )}

      {/* Collapsible Sidebar */}
      <aside
        aria-label="Chats"
        className={cn(
          'flex min-h-0 flex-col border-r border-line bg-panel transition-[width,opacity,transform] duration-200 ease-in-out z-30 shrink-0 md:shrink',
          sidebarOpen ? 'w-64 sm:w-72 md:min-w-[12rem] opacity-100 translate-x-0' : 'w-0 opacity-0 overflow-hidden border-none pointer-events-none -translate-x-full md:translate-x-0',
          'max-md:fixed max-md:inset-y-0 max-md:left-0 max-md:z-40 max-md:w-72 max-md:shadow-2xl',
        )}
      >
        {/* Header with New Chat and Collapse Button */}
        <div className="flex items-center gap-1.5 p-2.5 border-b border-line/60">
          <Button
            variant="primary"
            className="flex-1 gap-1.5 rounded-xl shadow-xs justify-center font-medium"
            onClick={startNewChat}
          >
            <Plus size={16} /> New chat
          </Button>
          <Button
            variant="ghost"
            size="icon"
            onClick={toggleSidebar}
            title="Collapse chat sidebar (Ctrl+Shift+S)"
            aria-label="Collapse chat sidebar"
            className="h-9 w-9 shrink-0 text-muted hover:text-fg rounded-xl cursor-pointer"
          >
            <PanelLeftClose size={17} />
          </Button>
        </div>

        {/* Search filter if there are multiple chats */}
        {list.length > 3 && (
          <div className="px-2.5 pt-2 pb-1">
            <div className="relative flex items-center">
              <Search size={13} className="absolute left-2.5 text-muted pointer-events-none" />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search chats…"
                aria-label="Search chats"
                className="w-full rounded-lg border border-line/80 bg-bg pl-7 pr-2.5 py-1 text-xs text-fg placeholder:text-muted outline-none focus:border-accent focus-visible:ring-2 focus-visible:ring-accent/30 transition-colors"
              />
            </div>
          </div>
        )}

        {/* Sessions list */}
        <ul className="min-h-0 flex-1 overflow-auto px-2 py-2 space-y-0.5">
          {sessions.isLoading && <Skeleton variant="line" count={6} label="Loading chats…" />}
          {!sessions.isLoading && filteredList.length === 0 && (
            <Empty icon={<MessageSquare size={20} />} title={search ? 'No matching chats' : 'No chats yet'} hint={search ? 'Try a different term' : 'Click New chat to start'} />
          )}
          {filteredList.map((s) => (
            <li key={s.id} className="group">
              <div
                className={cn(
                  'flex items-center gap-1.5 rounded-xl px-2.5 py-2 text-sm transition-colors hover:bg-fg/8',
                  s.id === sid ? 'bg-accent/15 text-accent font-medium shadow-2xs' : 'text-fg/90',
                )}
              >
                <button
                  className="min-w-0 flex-1 cursor-pointer truncate rounded text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                  onClick={() => {
                    void navigate({ to: '/chat/$sid', params: { sid: s.id } });
                    if (window.innerWidth < 768) setSidebarOpen(false);
                  }}
                >
                  {s.id === mainId && <Pin size={11} className="mr-1 inline text-accent" aria-label="Main conversation" />}
                  {s.title}
                </button>
                {!s.running && s.unread && s.id !== sid && (
                  <span className="mr-1 h-2 w-2 rounded-full bg-accent" title="New reply" aria-label="New reply" />
                )}
                {s.running && (
                  <span className="flex items-center gap-1 text-xs text-accent font-medium mr-1" title="Generating reply…">
                    <span className="h-2 w-2 rounded-full bg-accent shadow-[0_0_0_3px_var(--color-accent-glow,transparent)]" />
                  </span>
                )}
                <Menu
                  label={`Chat actions for ${s.title}`}
                  className="h-7 w-7 md:opacity-0 md:group-hover:opacity-100 md:focus-visible:opacity-100 md:data-[state=open]:opacity-100"
                  items={[
                    { label: 'Rename', icon: <Pencil size={14} />, onSelect: () => setRenaming({ id: s.id, title: s.title }) },
                    {
                      label: s.id === mainId ? 'Main conversation' : 'Make main conversation',
                      icon: <Pin size={14} />,
                      disabled: s.id === mainId,
                      onSelect: () => acts.setMain.mutate(s.id),
                    },
                    { label: 'Export', icon: <Download size={14} />, onSelect: () => download(exportUrl(s.id)) },
                    { label: 'Delete', icon: <Trash2 size={14} />, danger: true, onSelect: () => setDeleting({ id: s.id, title: s.title }) },
                  ]}
                />
              </div>
            </li>
          ))}
        </ul>

        {/* Modern Minimalist Footer */}
        <div className="border-t border-line/60 bg-bg/40 backdrop-blur-xs p-2 text-xs space-y-1.5">
          {/* Archived Collapsible Accordion */}
          <div className="rounded-lg border border-line/30 bg-fg/[0.02] overflow-hidden transition-all duration-200">
            <button
              className="flex w-full cursor-pointer items-center justify-between px-2.5 py-1.5 text-left text-xs font-medium text-muted hover:bg-fg/5 hover:text-fg transition-colors"
              aria-expanded={showArchived}
              onClick={() => setShowArchived((v) => !v)}
            >
              <span className="flex items-center gap-1.5">
                <Archive size={13} className="text-muted/80" />
                <span>Archived</span>
              </span>
              <div className="flex items-center gap-1.5">
                {archivedCount > 0 && (
                  <span className="rounded-full bg-fg/8 px-1.5 py-0.2 text-xs font-mono text-muted">
                    {archivedCount}
                  </span>
                )}
                <ChevronDown
                  size={12}
                  className={cn('text-muted/60 transition-transform duration-200', showArchived && 'rotate-180')}
                />
              </div>
            </button>

            {showArchived && (
              <div className="border-t border-line/30 p-1.5 bg-bg/50 space-y-1">
                {archivedCount > 0 ? (
                  <>
                    <div className="flex items-center justify-between px-1.5 py-0.5 text-xs text-muted">
                      <span className="font-semibold uppercase tracking-wider text-muted/60">
                        {archivedCount} {archivedCount === 1 ? 'chat' : 'chats'}
                      </span>
                      <button
                        type="button"
                        className="flex items-center gap-1 text-xs text-muted hover:text-bad font-medium transition-colors cursor-pointer px-1.5 py-0.5 rounded hover:bg-bad/10"
                        onClick={() => setConfirmClearArchived(true)}
                        title="Permanently delete all archived chats"
                      >
                        <Trash2 size={11} />
                        <span>Clear archive</span>
                      </button>
                    </div>
                    <ul className="max-h-36 space-y-0.5 overflow-y-auto px-0.5" aria-label="Archived chats">
                      {archivedThreads.map((t) => (
                        <li
                          key={t.id}
                          className="group/arc flex items-center gap-1.5 rounded-md px-2 py-1 text-xs hover:bg-fg/5 transition-colors"
                        >
                          <span className="min-w-0 flex-1 truncate text-muted group-hover/arc:text-fg transition-colors">
                            {t.title}
                          </span>
                          <button
                            aria-label={`Restore chat ${t.title}`}
                            title="Restore"
                            className="cursor-pointer text-muted hover:text-fg p-0.5 rounded transition-colors"
                            onClick={() => acts.restore.mutate(t.id)}
                          >
                            <RotateCcw size={12} />
                          </button>
                          <button
                            aria-label={`Delete ${t.title} forever`}
                            title="Delete forever"
                            className="cursor-pointer text-muted hover:text-bad p-0.5 rounded transition-colors"
                            onClick={() => setForever({ id: t.id, title: t.title })}
                          >
                            <Trash2 size={12} />
                          </button>
                        </li>
                      ))}
                    </ul>
                  </>
                ) : (
                  <div className="px-2 py-2 text-center text-xs text-muted/60 italic">No archived chats</div>
                )}
              </div>
            )}
          </div>

          {/* Quick Minimalist Bulk Action Row */}
          {(list.length > 0 || archivedCount > 0) && (
            <div className="flex items-center gap-1 pt-0.5">
              {list.length > 0 && (
                <button
                  type="button"
                  onClick={() => setConfirmClearActive(true)}
                  className="flex flex-1 items-center justify-center gap-1.5 rounded-md py-1 px-2 text-xs font-medium text-muted/70 hover:text-bad hover:bg-bad/8 transition-colors cursor-pointer"
                  title="Archive all active conversations"
                >
                  <Trash2 size={11} className="opacity-70" />
                  <span>Clear all chats</span>
                </button>
              )}
              {archivedCount > 0 && !showArchived && (
                <button
                  type="button"
                  onClick={() => setConfirmClearArchived(true)}
                  className="flex items-center justify-center gap-1.5 rounded-md py-1 px-2 text-xs font-medium text-muted/70 hover:text-bad hover:bg-bad/8 transition-colors cursor-pointer"
                  title="Permanently remove all archived chats"
                >
                  <Trash2 size={11} className="opacity-70" />
                  <span>Clear archive</span>
                </button>
              )}
            </div>
          )}
        </div>

        {/* Rename Chat Dialog */}
        <Dialog open={!!renaming} onOpenChange={(v) => !v && setRenaming(null)} title="Rename chat">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              submitRename();
            }}
          >
            <Input autoFocus aria-label="Chat name" value={renaming?.title ?? ''} onChange={(e) => setRenaming((r) => (r ? { ...r, title: e.target.value } : r))} />
            <div className="flex justify-end gap-2 pt-3">
              <Button onClick={() => setRenaming(null)}>Cancel</Button>
              <Button type="submit" variant="primary" disabled={!renaming?.title.trim() || acts.rename.isPending}>
                {acts.rename.isPending ? 'Saving…' : 'Rename'}
              </Button>
            </div>
          </form>
        </Dialog>

        {/* Delete (archive) Chat Dialog */}
        <Dialog
          open={!!deleting}
          onOpenChange={(v) => !v && setDeleting(null)}
          title={`Delete “${deleting?.title ?? ''}”?`}
          description="The chat moves to Archived chats. You can restore it from there."
        >
          <div className="flex justify-end gap-2 pt-2">
            <Button onClick={() => setDeleting(null)}>Cancel</Button>
            <Button variant="danger" disabled={acts.archive.isPending} onClick={confirmDelete}>
              Delete
            </Button>
          </div>
        </Dialog>

        {/* Delete Single Chat Forever Dialog */}
        <Dialog
          open={!!forever}
          onOpenChange={(v) => !v && setForever(null)}
          title={`Delete “${forever?.title ?? ''}” forever?`}
          description="The chat and all its messages are removed. This cannot be undone."
        >
          <div className="flex justify-end gap-2 pt-2">
            <Button onClick={() => setForever(null)}>Cancel</Button>
            <Button
              variant="danger"
              disabled={acts.forever.isPending}
              onClick={() => forever && acts.forever.mutate(forever.id, { onSuccess: () => setForever(null) })}
            >
              {acts.forever.isPending ? 'Deleting…' : 'Delete forever'}
            </Button>
          </div>
        </Dialog>

        {/* Clear All Active Chats Dialog */}
        <Dialog
          open={confirmClearActive}
          onOpenChange={setConfirmClearActive}
          title="Clear all active chats?"
          description={`This will move all ${list.length} active conversation${list.length === 1 ? '' : 's'} to Archived chats. You can restore them anytime.`}
        >
          <div className="flex justify-end gap-2 pt-2">
            <Button onClick={() => setConfirmClearActive(false)}>Cancel</Button>
            <Button
              variant="danger"
              disabled={acts.clearAll.isPending}
              onClick={handleClearAllActive}
            >
              {acts.clearAll.isPending ? 'Clearing…' : 'Clear all chats'}
            </Button>
          </div>
        </Dialog>

        {/* Clear All Archived Chats Dialog */}
        <Dialog
          open={confirmClearArchived}
          onOpenChange={setConfirmClearArchived}
          title="Clear all archived chats?"
          description={`Permanently delete all ${archivedCount} archived chat${archivedCount === 1 ? '' : 's'}? All messages and attachments will be deleted. This cannot be undone.`}
        >
          <div className="flex justify-end gap-2 pt-2">
            <Button onClick={() => setConfirmClearArchived(false)}>Cancel</Button>
            <Button
              variant="danger"
              disabled={acts.clearArchived.isPending}
              onClick={handleClearAllArchived}
            >
              {acts.clearArchived.isPending ? 'Deleting…' : 'Delete all forever'}
            </Button>
          </div>
        </Dialog>
      </aside>

      {/* Main Chat Panel Container */}
      <div className="flex h-full min-h-0 min-w-0 flex-1 md:min-w-[18rem] flex-col overflow-hidden">
        <ChatPanel
          key={sid && sid === created.current ? `new-${fresh}` : (sid ?? `new-${fresh}`)}
          sessionId={sid}
          sidebarOpen={sidebarOpen}
          onToggleSidebar={toggleSidebar}
          onNewChat={startNewChat}
          onSession={(id) => {
            created.current = id;
            void navigate({ to: '/chat/$sid', params: { sid: id }, replace: true });
          }}
        />
      </div>
    </div>
    </Page>
  );
}
