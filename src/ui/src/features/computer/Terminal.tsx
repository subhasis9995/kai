import { useEffect, useRef, useState } from 'react';
import { errorMessage } from '@/api/client';
import { jobInfo, jobInput, startJob, stopJob, useRunCommand, type JobInfo } from '@/api/computerHooks';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useUi } from '@/store/ui';

const REPLS: Record<string, string> = { Python: 'python -i -u', Node: 'node -i' };

/** Sandboxed terminal. Two modes: run one command, or a live Python/Node REPL (keyboard input piped to the process). */
export function Terminal() {
  const toast = useUi((s) => s.toast);
  const run = useRunCommand();
  const [cmd, setCmd] = useState('');
  const [log, setLog] = useState<string[]>([]);
  const [job, setJob] = useState<JobInfo | null>(null);
  const [line, setLine] = useState('');
  const since = useRef(0);
  const box = useRef<HTMLPreElement>(null);
  const fail = (title: string) => (e: unknown) => toast({ title, body: errorMessage(e), kind: 'error' });

  useEffect(() => {
    if (!job || job.status !== 'running') return;
    const t = setInterval(() => {
      jobInfo(job.id, since.current)
        .then((j) => {
          since.current = j.next;
          if (j.output.length) setLog((l) => [...l, ...j.output.map((o) => o.text)]);
          if (j.status !== 'running') {
            setJob(j);
            setLog((l) => [...l, `\n[terminal ${j.status}${j.exit_code != null ? `, exit ${j.exit_code}` : ''}]\n`]);
          }
        })
        .catch(() => undefined);
    }, 500);
    return () => clearInterval(t);
  }, [job]);
  useEffect(() => {
    box.current?.scrollTo({ top: box.current.scrollHeight });
  }, [log]);

  const open = (name: string) =>
    startJob(REPLS[name]!, true)
      .then((j) => {
        since.current = 0;
        setLog([`[${name} terminal: no network, files limited to the workspace]\n`]);
        setJob(j);
      })
      .catch(fail('Could not start the terminal'));

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        {Object.keys(REPLS).map((n) => (
          <Button key={n} size="sm" disabled={job?.status === 'running'} onClick={() => void open(n)}>
            Open {n} terminal
          </Button>
        ))}
        {job?.status === 'running' && (
          <Button size="sm" variant="danger" onClick={() => void stopJob(job.id).then((j) => setJob(j)).catch(fail('Could not stop'))}>
            Stop
          </Button>
        )}
      </div>
      <pre ref={box} aria-label="Terminal output" className="h-72 overflow-auto whitespace-pre-wrap break-words rounded-xl border border-line bg-code p-3 font-mono text-xs text-code-fg">
        {log.join('') || 'Run a command below, or open a terminal.'}
      </pre>
      {job?.status === 'running' ? (
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void jobInput(job.id, line + '\n').catch(fail('Could not send input'));
            setLog((l) => [...l, line + '\n']);
            setLine('');
          }}
        >
          <Input aria-label="Terminal input" className="font-mono" value={line} onChange={(e) => setLine(e.target.value)} autoFocus />
          <Button type="submit">Send</Button>
        </form>
      ) : (
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (!cmd.trim()) return;
            const c = cmd.trim();
            run.mutate(c, {
              onSuccess: (r) => setLog((l) => [...l, `$ ${c}\n${r.stdout}${r.stderr ? `stderr: ${r.stderr}` : ''}${r.timed_out ? '[timed out]\n' : ''}[exit ${r.exit_code} · ${r.duration_ms} ms · ${r.backend}]\n\n`]),
              onError: (e) => setLog((l) => [...l, `$ ${c}\n${errorMessage(e)}\n\n`]),
            });
            setCmd('');
          }}
        >
          <Input aria-label="Command" className="font-mono" placeholder="python script.py" value={cmd} onChange={(e) => setCmd(e.target.value)} />
          <Button type="submit" variant="primary" disabled={run.isPending}>
            Run
          </Button>
        </form>
      )}
      <p className="text-xs text-muted">Allowed programs: python, node, git. One program per command (no pipes). Nothing here can reach the internet or files outside the workspace.</p>
    </div>
  );
}
