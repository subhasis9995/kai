import { Files } from '@/features/computer/Files';
import { Terminal } from '@/features/computer/Terminal';
import { fmtBytes, useComputerStatus, useHistory } from '@/api/computerHooks';
import { Badge } from '@/components/ui/badge';
import { Card, CardTitle } from '@/components/ui/card';
import { Collapsible } from '@/components/ui/collapsible';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';

function History() {
  const h = useHistory();
  if (h.isLoading) return <Skeleton variant="line" count={5} />;
  if (h.error) return <ErrorState error={h.error} retry={() => void h.refetch()} />;
  if (!h.data?.commands.length) return <Empty title="No commands yet" hint="Every command the agent or you run is saved here with its result." />;
  return (
    <Card className="divide-y divide-line p-2">
      {h.data.commands.map((c) => (
        <Collapsible
          key={c.id}
          variant="ghost"
          badge={<Badge tone={c.exit_code === 0 ? 'ok' : 'bad'}>{c.timed_out ? 'timeout' : `exit ${c.exit_code}`}</Badge>}
          title={<code className="font-mono text-xs truncate max-w-md block">{c.command}</code>}
          actions={<span className="text-xs text-muted tabular-nums">{c.duration_ms} ms · {new Date(c.ts).toLocaleTimeString()}</span>}
        >
          <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap rounded-lg bg-code p-2.5 font-mono text-xs text-code-fg leading-relaxed">
            {(c.stdout_tail + (c.stderr_tail ? `\nstderr: ${c.stderr_tail}` : '')).trim() || '(no output)'}
          </pre>
        </Collapsible>
      ))}
    </Card>
  );
}

export function ComputerPage() {
  const s = useComputerStatus();
  return (
    <Page
      title="Computer"
      bodyClassName="space-y-4"
      subtitle={
        <span className="flex flex-wrap items-center gap-2">
        {s.data?.active && (
          <Badge tone={s.data.backends.find((b) => b.name === s.data?.active)?.isolation === 'kernel' ? 'ok' : 'warn'} title="How code is isolated">
            {s.data.active === 'appcontainer' ? 'kernel-isolated · no network' : `${s.data.active} · limited isolation`}
          </Badge>
        )}
        {s.data && <span className="text-xs text-muted">workspace {fmtBytes(s.data.used_bytes)} of {fmtBytes(s.data.quota_bytes)}</span>}
        </span>
      }
    >
      {s.data && !s.data.active && (
        <Card>
          <CardTitle>The sandbox is not available on this PC</CardTitle>
          <p className="mt-1 text-sm text-muted">{s.data.backends.map((b) => `${b.name}: ${b.reason}`).join(' · ')}</p>
        </Card>
      )}
      <Tabs defaultValue="files">
        <TabsList aria-label="Computer sections">
          <TabsTrigger value="files">Files</TabsTrigger>
          <TabsTrigger value="terminal">Terminal</TabsTrigger>
          <TabsTrigger value="history">Commands</TabsTrigger>
        </TabsList>
        <TabsContent value="files" className="mt-3">
          <Files />
        </TabsContent>
        <TabsContent value="terminal" className="mt-3">
          <Terminal />
        </TabsContent>
        <TabsContent value="history" className="mt-3">
          <History />
        </TabsContent>
      </Tabs>
    </Page>
  );
}
