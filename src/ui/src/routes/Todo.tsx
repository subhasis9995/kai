import { useState } from 'react';
import { BookOpen, CheckSquare, ExternalLink, RefreshCw, Sparkles, Trash2 } from 'lucide-react';
import { errorMessage } from '@/api/client';
import { useSyncTasksNow } from '@/api/googleHooks';
import {
  useAddNote,
  useDeleteNote,
  useNotes,
  useNoteAction,
  usePromoteNote,
  useSyncNotes,
  type NoteItem,
} from '@/api/noteHooks';
import { useAddTodo, useDoneTodo, useRemoveTodo, useTodos, type TodoItem } from '@/api/todoHooks';
import { useCancelWork, useWork } from '@/api/workHooks';
import { BlogActions } from '@/routes/Blog';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Input, Textarea } from '@/components/ui/input';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { ProgressView } from '@/features/work/WorkCard';
import { useUi } from '@/store/ui';

export function TodoRow({ item }: { item: TodoItem }) {
  const done = useDoneTodo();
  const remove = useRemoveTodo();
  const toast = useUi((s) => s.toast);
  const fail = (t: string) => (e: unknown) => toast({ title: t, body: errorMessage(e), kind: 'error' });
  return (
    <li className="flex items-center gap-2 text-sm">
      <input
        type="checkbox"
        aria-label={`Mark "${item.title}" done`}
        checked={item.done}
        disabled={item.done}
        onChange={() => done.mutate(item.id, { onError: fail('Could not mark the to-do done') })}
      />
      <span className={item.done ? 'flex-1 text-muted line-through' : 'flex-1'}>{item.title}</span>
      {item.due && <span className="text-xs text-muted">due {item.due}</span>}
      <Button
        size="sm"
        variant="ghost"
        aria-label={`Remove "${item.title}"`}
        onClick={() => remove.mutate(item.id, { onError: fail('Could not remove the to-do') })}
      >
        Remove
      </Button>
    </li>
  );
}

export function NoteCard({ note }: { note: NoteItem }) {
  const promote = usePromoteNote();
  const act = useNoteAction();
  const remove = useDeleteNote();
  const toast = useUi((s) => s.toast);
  const fail = (t: string) => (e: unknown) => toast({ title: t, body: errorMessage(e), kind: 'error' });

  return (
    <Card className="space-y-3 p-4">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            {Boolean(note.pinned) && <span className="text-xs" title="Pinned">📌</span>}
            <h3 className="font-semibold text-fg">{note.title}</h3>
          </div>
          {note.body && <p className="mt-1 whitespace-pre-wrap text-sm text-muted">{note.body}</p>}
        </div>
        <Button
          size="sm"
          variant="ghost"
          aria-label={`Delete note "${note.title}"`}
          onClick={() => remove.mutate(note.id, { onError: fail('Could not delete note') })}
        >
          <Trash2 size={14} />
        </Button>
      </div>

      {note.urls && note.urls.length > 0 && (
        <div className="flex flex-wrap gap-1.5 text-xs">
          {note.urls.map((u, i) => (
            <a
              key={i}
              href={u}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 rounded border border-line bg-panel px-2 py-0.5 text-accent hover:underline"
            >
              <ExternalLink size={11} />
              <span className="max-w-[200px] truncate">{u}</span>
            </a>
          ))}
        </div>
      )}

      {note.tags && note.tags.length > 0 && (
        <div className="flex flex-wrap gap-1 text-xs">
          {note.tags.map((t, i) => (
            <Badge key={i} tone="neutral">#{t}</Badge>
          ))}
        </div>
      )}

      {note.linked_job_id ? (
        <div className="text-xs text-accent">
          ⚡ {note.job ? `${note.linked_job_kind} job ${note.job.status}${note.job.step ? ` — ${note.job.step}` : ''}` : 'Linked job'}: <span className="font-mono">{note.linked_job_id}</span>
          {note.job?.link ? <> · <a href={note.job.link}>Open</a></> : null}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-2 border-t border-line pt-2 text-xs">
        <Button
          size="sm"
          variant="ghost"
          disabled={promote.isPending}
          onClick={() =>
            promote.mutate(
              { id: note.id },
              {
                onSuccess: (res) => toast({ title: 'Turned into task', body: res.message, kind: 'success' }),
                onError: fail('Could not promote note to task'),
              }
            )
          }
        >
          <CheckSquare size={13} className="mr-1" />
          Turn to Task
        </Button>
        <Button
          size="sm"
          variant="ghost"
          disabled={act.isPending}
          onClick={() =>
            act.mutate(
              { id: note.id, action: 'blog' },
              {
                onSuccess: (res) => toast({ title: 'Blog writer started', body: res.message, kind: 'success' }),
                onError: fail('Could not launch blog writer'),
              }
            )
          }
        >
          <Sparkles size={13} className="mr-1" />
          Write Blog
        </Button>
        <Button
          size="sm"
          variant="ghost"
          disabled={act.isPending}
          onClick={() =>
            act.mutate(
              { id: note.id, action: 'study' },
              {
                onSuccess: (res) => toast({ title: 'Study course started', body: res.message, kind: 'success' }),
                onError: fail('Could not launch study course'),
              }
            )
          }
        >
          <BookOpen size={13} className="mr-1" />
          Study Course
        </Button>
      </div>
    </Card>
  );
}

export function NotesSection() {
  const [search, setSearch] = useState('');
  const [newTitle, setNewTitle] = useState('');
  const [newBody, setNewBody] = useState('');
  const [newUrls, setNewUrls] = useState('');
  const [newTags, setNewTags] = useState('');
  const [showAddForm, setShowAddForm] = useState(false);

  const notesQuery = useNotes({ query: search });
  const addNote = useAddNote();
  const syncNotes = useSyncNotes();
  const toast = useUi((s) => s.toast);

  const handleAdd = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTitle.trim()) return;
    const urls = newUrls.split(',').map((u) => u.trim()).filter(Boolean);
    const tags = newTags.split(',').map((t) => t.trim().replace(/^#/, '')).filter(Boolean);

    addNote.mutate(
      { title: newTitle.trim(), body: newBody.trim(), urls, tags },
      {
        onSuccess: () => {
          setNewTitle('');
          setNewBody('');
          setNewUrls('');
          setNewTags('');
          setShowAddForm(false);
          toast({ title: 'Note created', kind: 'success' });
        },
        onError: (err) => toast({ title: 'Could not create note', body: errorMessage(err), kind: 'error' }),
      }
    );
  };

  const handleSync = () => {
    syncNotes.mutate(undefined, {
      onSuccess: () => toast({ title: 'Synced with Google Tasks', kind: 'success' }),
      onError: (err) => toast({ title: 'Sync failed', body: errorMessage(err), kind: 'error' }),
    });
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-2">
        <Input
          placeholder="Search notes & bookmarks…"
          aria-label="Search notes"
          className="max-w-xs"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant="ghost"
            disabled={syncNotes.isPending}
            onClick={handleSync}
            title="Sync notes with Google Tasks"
          >
            <RefreshCw size={14} className={syncNotes.isPending ? 'animate-spin mr-1' : 'mr-1'} />
            Sync Tasks
          </Button>
          <Button
            size="sm"
            variant="primary"
            onClick={() => setShowAddForm(!showAddForm)}
          >
            {showAddForm ? 'Cancel' : '+ New Note'}
          </Button>
        </div>
      </div>

      {showAddForm && (
        <Card className="space-y-3 p-4">
          <CardTitle>Add Note or Link</CardTitle>
          <form className="space-y-2.5" onSubmit={handleAdd}>
            <Input
              placeholder="Title or thought summary…"
              aria-label="Note title"
              value={newTitle}
              onChange={(e) => setNewTitle(e.target.value)}
            />
            <Textarea
              placeholder="Details, raw thoughts, or markdown…"
              aria-label="Note body"
              rows={3}
              value={newBody}
              onChange={(e) => setNewBody(e.target.value)}
            />
            <Input
              placeholder="URLs (comma-separated, optional)"
              aria-label="Note URLs"
              value={newUrls}
              onChange={(e) => setNewUrls(e.target.value)}
            />
            <Input
              placeholder="Tags (comma-separated, e.g. ai, study, ideas)"
              aria-label="Note tags"
              value={newTags}
              onChange={(e) => setNewTags(e.target.value)}
            />
            <div className="flex justify-end gap-2 pt-1">
              <Button type="button" variant="ghost" onClick={() => setShowAddForm(false)}>
                Cancel
              </Button>
              <Button type="submit" variant="primary" disabled={addNote.isPending || !newTitle.trim()}>
                Save Note
              </Button>
            </div>
          </form>
        </Card>
      )}

      {notesQuery.isLoading ? (
        <Skeleton variant="card" count={3} />
      ) : notesQuery.error ? (
        <ErrorState error={notesQuery.error} retry={() => void notesQuery.refetch()} />
      ) : (notesQuery.data?.notes.length ?? 0) === 0 ? (
        <Empty
          title="No notes yet"
          hint="Capture thoughts, voice transcripts, or URLs above, or type /thread in chat."
        />
      ) : (
        <div className="space-y-2.5">
          {notesQuery.data?.notes.map((n) => (
            <NoteCard key={n.id} note={n} />
          ))}
        </div>
      )}
    </div>
  );
}

export function AgentWorkSection() {
  const workQuery = useWork();
  const cancelWork = useCancelWork();
  const toast = useUi((s) => s.toast);

  if (workQuery.isLoading) return <Skeleton variant="line" count={3} />;
  if (workQuery.error) return <ErrorState error={workQuery.error} retry={() => void workQuery.refetch()} />;

  const items = workQuery.data?.work ?? [];

  return (
    <div className="space-y-3">
      {items.length === 0 ? (
        <Empty
          title="No active agent runs"
          hint="Launch a technical blog post or study course from any note or bookmark."
        />
      ) : (
        items.map((item) => (
          <div key={`${item.source}-${item.id}`}>
          <ProgressView
            title={item.title}
            status={item.status}
            step={item.step}
            progress={item.progress}
            started={item.started ?? (typeof item.started_at === 'string' ? item.started_at : null)}
            finished={item.finished ?? (typeof item.finished_at === 'string' ? item.finished_at : null)}
            steps={item.steps}
            plan={item.plan ?? undefined}
            planStatus={item.plan_status ?? undefined}
            error={typeof item.error === 'string' ? item.error : null}
            onCancel={() =>
              cancelWork.mutate(
                { source: item.source, id: item.id },
                {
                  onSuccess: () => toast({ title: 'Cancelled run', kind: 'success' }),
                  onError: (err) => toast({ title: 'Could not cancel', body: errorMessage(err), kind: 'error' }),
                }
              )
            }
            cancelling={cancelWork.isPending}
          />
          {item.source === 'blog' && item.status === 'failed' ? (
            <div className="mt-1.5 flex items-center gap-3 text-xs">
              <BlogActions p={{ id: String(item.id), status: 'failed', title: item.title, topic: item.title }} />
              <a href={item.link ?? `/blog/${item.id}`}>Open</a>
            </div>
          ) : null}
          </div>
        ))
      )}
    </div>
  );
}

export function TodoPage() {
  const [hubTab, setHubTab] = useState<'tasks' | 'notes' | 'work'>('tasks');
  const [todoTab, setTodoTab] = useState<'open' | 'done'>('open');
  const todos = useTodos(todoTab === 'done');
  const add = useAddTodo();
  const syncTasks = useSyncTasksNow();
  const toast = useUi((s) => s.toast);
  const [title, setTitle] = useState('');
  const [due, setDue] = useState('');

  const list = todos.data?.todo ?? [];

  return (
    <Page
      title="To-do & Mind Hub"
      width="read"
      bodyClassName="space-y-4"
      actions={
        hubTab === 'tasks' && (
          <Button
            size="sm"
            variant="ghost"
            disabled={syncTasks.isPending}
            onClick={() =>
              syncTasks.mutate(undefined, {
                onSuccess: (res) => toast({
                  title: 'Google Tasks synced',
                  body: `${res.created_remote + res.updated_remote} pushed, ${res.created_local + res.updated_local} pulled`,
                  kind: 'success',
                }),
                onError: (err) => toast({ title: 'Sync failed', body: errorMessage(err), kind: 'error' }),
              })
            }
            title="Sync with Google Tasks"
          >
            <RefreshCw size={13} className={syncTasks.isPending ? 'animate-spin mr-1' : 'mr-1'} />
            Sync Tasks
          </Button>
        )
      }
    >

      <Tabs value={hubTab} onValueChange={(v) => setHubTab(v as typeof hubTab)}>
        <TabsList aria-label="Mind Hub Sections" className="mb-3">
          <TabsTrigger value="tasks">Tasks</TabsTrigger>
          <TabsTrigger value="notes">Notes & Bookmarks</TabsTrigger>
          <TabsTrigger value="work">Agent Work</TabsTrigger>
        </TabsList>

        <TabsContent value="tasks" className="space-y-4">
          <Card>
            <form
              className="flex flex-wrap gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                if (!title.trim()) return;
                add.mutate(
                  { title: title.trim(), due },
                  {
                    onSuccess: () => {
                      setTitle('');
                      setDue('');
                    },
                    onError: (er) => toast({ title: 'Could not add the to-do', body: errorMessage(er), kind: 'error' }),
                  }
                );
              }}
            >
              <Input
                aria-label="New to-do"
                placeholder="Add a to-do"
                className="min-w-[10rem] flex-1"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
              />
              <Input
                aria-label="Due date"
                type="date"
                className="w-40"
                value={due}
                onChange={(e) => setDue(e.target.value)}
              />
              <Button type="submit" variant="primary" disabled={add.isPending || !title.trim()}>
                Add
              </Button>
            </form>
          </Card>

          <Tabs value={todoTab} onValueChange={(v) => setTodoTab(v as typeof todoTab)}>
            <TabsList aria-label="Filter to-dos">
              <TabsTrigger value="open">Open</TabsTrigger>
              <TabsTrigger value="done">Done</TabsTrigger>
            </TabsList>
            <TabsContent value={todoTab}>
              <Card className="mt-3">
                <CardTitle className="mb-2">{todoTab === 'open' ? 'Open' : 'Done'}</CardTitle>
                {todos.isLoading ? (
                  <Skeleton variant="line" count={4} />
                ) : todos.error ? (
                  <ErrorState error={todos.error} retry={() => void todos.refetch()} />
                ) : list.length ? (
                  <ul className="space-y-1.5">
                    {list.map((t) => (
                      <TodoRow key={t.id} item={t} />
                    ))}
                  </ul>
                ) : (
                  <Empty
                    title={todoTab === 'open' ? 'Nothing open' : 'Nothing done yet'}
                    hint={todoTab === 'open' ? 'Add one above.' : ''}
                  />
                )}
              </Card>
            </TabsContent>
          </Tabs>
        </TabsContent>

        <TabsContent value="notes">
          <p className="mb-2 text-xs text-muted">Pending, started and finished notes, the day to do them, Google sync and goals: <a href="/app/threads">open Threads</a>.</p>
          <NotesSection />
        </TabsContent>

        <TabsContent value="work">
          <AgentWorkSection />
        </TabsContent>
      </Tabs>
    </Page>
  );
}
