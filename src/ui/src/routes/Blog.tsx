import { Link, useParams } from '@tanstack/react-router';
import { Check, Circle, Download, Loader2, PenLine, RotateCcw, Square } from 'lucide-react';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import {
  BLOG_STAGES,
  isActiveBlog,
  isResumableBlog,
  useBlogPost,
  useBlogPosts,
  useCancelBlog,
  useResumeBlog,
  useReviseBlog,
  useStartBlog,
  type BlogPost,
  type BlogStatus,
} from '@/api/blogHooks';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { JobTokenBadge } from '@/components/TokenBadge';
import { Input } from '@/components/ui/input';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { cn } from '@/lib/cn';
import { Markdown } from '@/lib/markdown';
import { useUi } from '@/store/ui';
import { AddToChatButton } from '@/features/share/AddToChatButton';

const TONE: Record<BlogStatus, Tone> = { scoping: 'accent', researching: 'accent', visuals: 'accent', coding: 'accent', writing: 'accent', editing: 'accent', ready: 'ok', failed: 'bad', cancelled: 'neutral', interrupted: 'warn' };
const LABEL: Record<BlogStatus, string> = { scoping: 'Starting', researching: 'Researching', visuals: 'Designing', coding: 'Coding', writing: 'Writing', editing: 'Editing', ready: 'Ready', failed: 'Failed', cancelled: 'Cancelled', interrupted: 'Paused' };

const title = (p: BlogPost) => p.title || `Technical blog: ${p.topic}`;

export function BlogActions({ p }: { p: Pick<BlogPost, 'id' | 'status' | 'title' | 'topic'> }) {
  const resume = useResumeBlog();
  const cancel = useCancelBlog();
  const toast = useUi((s) => s.toast);
  const fail = (t: string) => (e: unknown) => toast({ title: t, body: errorMessage(e), kind: 'error' });
  return (
    <div className="flex items-center gap-2">
      {isResumableBlog(p.status) ? (
        <Button size="sm" aria-label={`Resume ${title(p as BlogPost)}`} disabled={resume.isPending} onClick={() => resume.mutate(p.id, { onError: fail('Could not resume') })}>
          <RotateCcw size={14} /> Resume
        </Button>
      ) : null}
      {isActiveBlog(p.status) ? (
        <Button size="sm" variant="ghost" aria-label={`Cancel ${title(p as BlogPost)}`} disabled={cancel.isPending} onClick={() => cancel.mutate(p.id, { onError: fail('Could not cancel') })}>
          <Square size={14} /> Cancel
        </Button>
      ) : null}
    </div>
  );
}

function Stages({ p }: { p: BlogPost }) {
  return (
    <ol className="space-y-1.5" aria-label="Pipeline stages">
      {BLOG_STAGES.map((s) => {
        const done = p.stage_done.includes(s.id);
        const running = !done && p.status === s.id;
        return (
          <li key={s.id} className="flex items-center gap-2 text-sm" data-state={done ? 'done' : running ? 'running' : 'todo'}>
            {done ? <Check size={14} className="text-ok" /> : running ? <Loader2 size={14} className="animate-spin text-accent" /> : <Circle size={14} className="text-muted" />}
            <span className={done ? 'text-fg' : running ? 'font-medium text-fg' : 'text-muted'}>{s.label}</span>
          </li>
        );
      })}
    </ol>
  );
}

export function BlogPage() {
  const q = useBlogPosts();
  const start = useStartBlog();
  const toast = useUi((s) => s.toast);
  const [topic, setTopic] = useState('');
  const posts = q.data?.posts ?? [];
  return (
    <Page title="Technical blog" width="read" bodyClassName="space-y-4 pb-16">
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (topic.trim().length < 2) return;
          start.mutate(topic.trim(), { onSuccess: () => setTopic(''), onError: (er) => toast({ title: 'Could not start', body: errorMessage(er), kind: 'error' }) });
        }}
      >
        <Input aria-label="What should the blog post be about?" placeholder="e.g. Kafka cooperative rebalancing" value={topic} onChange={(e) => setTopic(e.target.value)} />
        <Button type="submit" disabled={start.isPending || topic.trim().length < 2}><PenLine size={15} /> Write</Button>
      </form>
      {q.isLoading ? <Skeleton variant="card" count={3} /> : q.error ? <ErrorState error={q.error} retry={() => void q.refetch()} /> : posts.length === 0 ? (
        <Empty title="No posts yet." hint="Describe a topic above, or type /blog in any chat." />
      ) : (
        posts.map((p) => (
          <Card key={p.id} className="flex flex-col gap-2" aria-label={`Post ${title(p)}`}>
            <div className="flex items-start gap-2">
              <Link to="/blog/$postId" params={{ postId: p.id }} className="min-w-0 flex-1 truncate text-[15px] font-semibold text-fg no-underline hover:underline">{title(p)}</Link>
              <Badge tone={TONE[p.status]}>{LABEL[p.status]}</Badge>
            </div>
            {isActiveBlog(p.status) ? <div className="text-xs text-muted">{p.step}</div> : null}
            {p.error ? <div className="text-xs text-bad">{p.error}</div> : null}
            <div className="flex items-center justify-between text-xs text-muted">
              <span>{p.blog_type.replace('_', ' ')} · ${p.cost.toFixed(2)} · <JobTokenBadge id={p.id} /></span>
              <BlogActions p={p} />
            </div>
          </Card>
        ))
      )}
    </Page>
  );
}

function ReviseForm({ id }: { id: string }) {
  const revise = useReviseBlog();
  const toast = useUi((s) => s.toast);
  const [text, setText] = useState('');
  return (
    <form
      className="flex gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (text.trim().length < 3) return;
        revise.mutate({ id, instruction: text.trim() }, { onSuccess: () => setText(''), onError: (er) => toast({ title: 'Could not apply the change', body: errorMessage(er), kind: 'error' }) });
      }}
    >
      <Input aria-label="What should change?" placeholder="e.g. make it shorter, add a section on benchmarks" value={text} onChange={(e) => setText(e.target.value)} />
      <Button type="submit" size="sm" disabled={revise.isPending || text.trim().length < 3}>Revise</Button>
    </form>
  );
}

export function BlogPostPage({ postId }: { postId: string }) {
  const q = useBlogPost(postId);
  const [viewMode, setViewMode] = useState<'preview' | 'raw'>('preview');
  if (q.isLoading)
    return (
      <Page title="Technical blog" width="read">
        <Skeleton variant="card" count={3} label="Loading the post…" />
      </Page>
    );
  if (q.error || !q.data) return <ErrorState error={q.error ?? new Error('Not found')} retry={() => void q.refetch()} />;
  const p = q.data;
  const text = p.final_markdown || p.draft_markdown || '';
  return (
    <Page title={title(p)} width="read" bodyClassName="space-y-4 pb-16" actions={<Badge tone={TONE[p.status]}>{LABEL[p.status]}</Badge>}>
      <Card className="space-y-3">
        <Stages p={p} />
        {isActiveBlog(p.status) ? <div className="text-xs text-muted">{p.step}</div> : null}
        {p.error ? <div className="text-sm text-bad" role="alert">{p.error}</div> : null}
        <div className="flex items-center justify-between text-xs text-muted">
          <span>Cost so far ${p.cost.toFixed(2)} · <JobTokenBadge id={p.id} />{p.session ? <> · <Link to="/chat/$sid" params={{ sid: p.session }}>Open chat</Link></> : null}</span>
          <div className="flex items-center gap-2">
            <BlogActions p={p} />
            {text ? <AddToChatButton kind="blog" refId={p.id} /> : null}
            {text ? (
              <a className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line px-3 text-sm text-fg no-underline hover:bg-fg/5" href={`/api/blog/${p.id}/markdown`} download>
                <Download size={14} /> Markdown
              </a>
            ) : null}
          </div>
        </div>
      </Card>
      {p.status === 'ready' ? <ReviseForm id={p.id} /> : null}
      {text ? (
        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wider text-muted">Post Content</span>
            <div className="flex items-center gap-1 rounded-lg border border-line bg-panel p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setViewMode('preview')}
                className={cn('rounded-md px-2.5 py-1 font-medium transition-colors', viewMode === 'preview' ? 'bg-accent text-accent-fg' : 'text-muted hover:text-fg')}
              >
                Rendered
              </button>
              <button
                type="button"
                onClick={() => setViewMode('raw')}
                className={cn('rounded-md px-2.5 py-1 font-medium transition-colors', viewMode === 'raw' ? 'bg-accent text-accent-fg' : 'text-muted hover:text-fg')}
              >
                Raw Markdown
              </button>
            </div>
          </div>
          {viewMode === 'preview' ? (
            <div className="rounded-xl border border-line bg-panel p-6 shadow-sm">
              <Markdown>{text}</Markdown>
            </div>
          ) : (
            <pre className="whitespace-pre-wrap rounded-xl border border-line bg-fg/[0.03] p-4 text-sm leading-6 text-fg">{text}</pre>
          )}
        </div>
      ) : null}
    </Page>
  );
}


export function BlogPostRoute() {
  const { postId } = useParams({ strict: false }) as { postId?: string };
  return postId ? <BlogPostPage postId={postId} /> : null;
}
