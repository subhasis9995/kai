import { Check, Copy, ExternalLink, FileText, FolderOpen, Terminal, X } from 'lucide-react';
import { useMemo, useState, type ReactNode } from 'react';
import { Link } from '@tanstack/react-router';
import { post } from '@/api/client';
import { useTask, useTaskFile, useTaskFiles, useTrace } from '@/api/hooks';
import { CodeView } from '@/components/CodeView';
import { Badge, statusTone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Collapsible } from '@/components/ui/collapsible';
import { Empty, ErrorState, Spinner } from '@/components/ui/states';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { cn } from '@/lib/cn';
import { num } from '@/lib/format';
import { Markdown } from '@/lib/markdown';
import { useUi } from '@/store/ui';

interface PlanStep {
  step?: string;
  weight?: string;
}

function TraceStepItem({
  r,
  defaultOpen,
}: {
  r: { seq: number; agent?: string | null; thought?: string | null; action?: string | null; observation?: string | null };
  defaultOpen: boolean;
}) {
  const [copied, setCopied] = useState(false);
  const textContent = [
    r.thought ? `Thought: ${r.thought}` : '',
    r.action ? `Action: ${r.action}` : '',
    r.observation ? `Observation: ${r.observation}` : '',
  ]
    .filter(Boolean)
    .join('\n\n');

  const copy = () => {
    void navigator.clipboard?.writeText(textContent).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    });
  };

  const preview = r.thought?.slice(0, 90) || r.action?.slice(0, 90) || r.observation?.slice(0, 90) || '';

  return (
    <Collapsible
      variant="subtle"
      defaultOpen={defaultOpen}
      className="border-line/80 shadow-2xs"
      icon={<Terminal size={14} className="text-accent" />}
      title={
        <span className="font-mono text-xs">
          Step #{r.seq} <span className="font-semibold text-fg">[{r.agent}]</span>
        </span>
      }
      subtitle={preview}
      actions={
        <Button
          size="sm"
          variant="ghost"
          className="h-6 px-1.5 text-xs text-muted hover:text-fg"
          title="Copy step details"
          onClick={copy}
        >
          {copied ? <Check size={12} className="text-ok" /> : <Copy size={12} />}
        </Button>
      }
    >
      <div className="space-y-2 text-xs">
        {r.thought && (
          <div className="rounded-lg bg-bg/80 border border-line/50 p-2.5">
            <span className="text-xs font-bold uppercase tracking-wider text-muted">Thought</span>
            <p className="mt-1 text-fg whitespace-pre-wrap leading-relaxed">{r.thought}</p>
          </div>
        )}
        {r.action && (
          <div className="rounded-lg bg-code border border-line/60 p-2.5 text-code-fg font-mono">
            <span className="text-xs font-semibold text-muted">Action</span>
            <pre className="mt-1 whitespace-pre-wrap break-words text-[12px] leading-snug">{r.action}</pre>
          </div>
        )}
        {r.observation && (
          <div className="rounded-lg bg-fg/[0.03] border border-line/50 p-2.5">
            <span className="text-xs font-bold uppercase tracking-wider text-muted">Observation</span>
            <pre className="mt-1 max-h-56 overflow-auto whitespace-pre-wrap break-words font-mono text-xs leading-relaxed text-muted">
              {r.observation}
            </pre>
          </div>
        )}
      </div>
    </Collapsible>
  );
}

export function TaskLog({ id }: { id: number }) {
  const task = useTask(id);
  const trace = useTrace(id, task.data?.status);
  const [copiedResult, setCopiedResult] = useState(false);
  const plan = useMemo<(PlanStep | string)[]>(() => {
    try {
      return task.data?.plan ? (JSON.parse(task.data.plan) as (PlanStep | string)[]) : [];
    } catch {
      return [];
    }
  }, [task.data?.plan]);

  if (task.isLoading) return <Spinner />;
  if (task.error) return <ErrorState error={task.error} retry={() => void task.refetch()} />;
  const t = task.data;
  if (!t) return null;

  const traceSteps = trace.data ?? [];

  return (
    <div className="space-y-3.5 p-4 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={statusTone(t.status)}>{t.status}</Badge>
        <span className="text-xs text-muted tabular-nums font-mono">{num(t.cloud_tokens)} tokens</span>
        <Link
          to="/tasks/$id"
          params={{ id: String(id) }}
          className="ml-auto inline-flex items-center gap-1 text-xs text-accent hover:underline font-medium"
        >
          Full page <ExternalLink size={12} />
        </Link>
      </div>

      <div className="whitespace-pre-wrap rounded-xl border border-line bg-panel p-3 text-sm shadow-xs font-medium">
        {t.message}
      </div>

      {plan.length > 0 && (
        <Collapsible
          variant="card"
          defaultOpen
          icon={<FileText size={15} className="text-muted" />}
          title="Execution Plan"
          badge={<Badge tone="neutral">{plan.length} steps</Badge>}
        >
          <ol className="list-decimal space-y-1.5 pl-5 text-xs text-fg">
            {plan.map((s, i) => (
              <li key={i} className="leading-relaxed">
                {typeof s !== 'string' && s.weight && (
                  <em className="mr-1.5 rounded-full border border-line bg-bg px-2 py-0.5 text-xs not-italic text-muted font-mono">
                    {s.weight}
                  </em>
                )}
                {typeof s === 'string' ? s : s.step}
              </li>
            ))}
          </ol>
        </Collapsible>
      )}

      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <h4 className="text-xs font-bold uppercase tracking-wider text-muted">
            Execution Log {traceSteps.length > 0 && `(${traceSteps.length})`}
          </h4>
        </div>
        {traceSteps.length === 0 && <div className="text-xs text-muted py-2">No steps logged yet.</div>}
        <div className="space-y-2">
          {traceSteps.map((r, i) => (
            <TraceStepItem
              key={r.seq}
              r={r}
              defaultOpen={i === traceSteps.length - 1} // Keep the most recent step expanded
            />
          ))}
        </div>
      </section>

      {t.result && (
        <div className="rounded-xl border border-ok/30 bg-ok-subtle/30 p-3.5 shadow-xs">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-xs font-bold uppercase tracking-wider text-ok">Result</span>
            <Button
              size="sm"
              variant="outline"
              className="h-6 px-2 text-xs"
              onClick={() => {
                void navigator.clipboard?.writeText(t.result || '').then(() => {
                  setCopiedResult(true);
                  setTimeout(() => setCopiedResult(false), 1200);
                });
              }}
            >
              {copiedResult ? <Check size={12} className="text-ok mr-1" /> : <Copy size={12} className="mr-1" />}
              {copiedResult ? 'Copied' : 'Copy'}
            </Button>
          </div>
          <pre className="max-h-72 overflow-auto whitespace-pre-wrap rounded-lg bg-panel border border-line/60 p-2.5 font-mono text-xs leading-relaxed text-fg">
            {t.result}
          </pre>
        </div>
      )}
    </div>
  );
}

function FileViewer({ id, path }: { id: number; path: string }) {
  const f = useTaskFile(id, path);
  const [source, setSource] = useState(false);
  if (f.isLoading) return <Spinner />;
  if (f.error || !f.data) return <Empty title="Cannot read this file." />;
  const raw = `/api/tasks/${id}/raw?path=${encodeURIComponent(path)}`;
  const d = f.data;
  const scroll = (n: ReactNode) => <div className="h-full min-h-0 overflow-auto">{n}</div>;
  if (d.kind === 'html') return scroll(<iframe title={path} sandbox="" src={raw} className="h-full min-h-[300px] w-full border-0 bg-white" />);
  if (d.kind === 'image') return scroll(<img alt={path} src={raw} className="max-w-full p-3" />);
  if (d.kind === 'binary') return scroll(<Empty title={`Binary file (${d.size} bytes)`} action={<a className="text-accent underline" href={raw} download>Download</a>} />);
  const code = (
    <CodeView code={d.content} filename={path} rawHref={raw} truncatedNote={d.truncated ? 'File larger than 512 KB, the rest is not shown.' : undefined} />
  );
  if (d.kind !== 'markdown') return code;
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 justify-end gap-1 border-b border-line px-2 py-1">
        <Button size="sm" variant={source ? 'ghost' : 'outline'} aria-pressed={!source} className="h-6 px-2 text-xs" onClick={() => setSource(false)}>Rendered</Button>
        <Button size="sm" variant={source ? 'outline' : 'ghost'} aria-pressed={source} className="h-6 px-2 text-xs" onClick={() => setSource(true)}>Source</Button>
      </div>
      <div className="min-h-0 flex-1 overflow-auto">{source ? code : <div className="p-4"><Markdown>{d.content}</Markdown></div>}</div>
    </div>
  );
}

function Files({ id }: { id: number }) {
  const files = useTaskFiles(id);
  const [open, setOpen] = useState<string | null>(null);
  if (files.isLoading) return <Spinner />;
  const list = files.data?.files ?? [];
  if (list.length === 0) return <Empty title="This task has not produced files yet." />;
  return (
    <div className="grid h-full min-h-0 grid-cols-[170px_1fr]">
      <ul className="overflow-auto border-r border-line py-1 text-[13px]">
        {list.map((f) => (
          <li key={f.path}>
            <button title={f.path} onClick={() => setOpen(f.path)} className={cn('block w-full cursor-pointer truncate px-2.5 py-1 text-left hover:bg-fg/10', open === f.path && 'bg-accent/15')}>
              {f.path}
            </button>
          </li>
        ))}
      </ul>
      <div className="min-h-0 overflow-hidden">{open ? <FileViewer id={id} path={open} /> : <Empty title="Select a file." />}</div>
    </div>
  );
}

/** Right-hand panel: task log + output files. Opened from any task link/card; never navigates away. */
export function TaskPanel() {
  const id = useUi((s) => s.taskPanel);
  const close = useUi((s) => s.openTask);
  const files = useTaskFiles(id);
  if (id === null) return null;
  return (
    <aside aria-label={`Task ${id}`} className="flex h-full min-h-0 min-w-0 flex-col border-l border-line bg-panel shadow-sm">
      <div className="flex items-center gap-2 border-b border-line px-3.5 py-2.5">
        <b className="text-sm font-semibold text-fg">Task #{id}</b>
        <span className="min-w-0 flex-1 truncate text-xs text-muted font-mono">{files.data?.workspace}</span>
        <Button size="sm" onClick={() => void post(`/api/tasks/${id}/open-folder`)} title="Open folder in Explorer">
          <FolderOpen size={13} /> Open folder
        </Button>
        <Button size="icon" variant="ghost" className="h-7 w-7" aria-label="Close task panel" onClick={() => close(null)}>
          <X size={16} />
        </Button>
      </div>
      <Tabs defaultValue="log" className="flex min-h-0 flex-1 flex-col" key={id}>
        <TabsList className="border-b border-line p-2">
          <TabsTrigger value="log">Log</TabsTrigger>
          <TabsTrigger value="files">Files{files.data ? ` (${files.data.files.length})` : ''}</TabsTrigger>
        </TabsList>
        <TabsContent value="log" className="min-h-0 flex-1 overflow-auto">
          <TaskLog id={id} />
        </TabsContent>
        <TabsContent value="files" className="min-h-0 flex-1">
          <Files id={id} />
        </TabsContent>
      </Tabs>
    </aside>
  );
}
