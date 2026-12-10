import { useEffect, useState } from 'react';
import { errorMessage } from '@/api/client';
import {
  useLessons,
  useSkill,
  useSkillActions,
  useSkillDiff,
  useSkills,
  useSkillVersions,
} from '@/api/hooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Dialog } from '@/components/ui/dialog';
import { Textarea } from '@/components/ui/input';
import { Empty, ErrorState, Skeleton, Spinner } from '@/components/ui/states';
import { useUi } from '@/store/ui';
import { AgentsSection } from './AgentsSection';

export function SkillsPage() {
  const skills = useSkills();
  const act = useSkillActions();
  const toast = useUi((s) => s.toast);

  const [open, setOpen] = useState<string | null>(null);
  const [historyOpen, setHistoryOpen] = useState<string | null>(null);
  const [idea, setIdea] = useState('');
  const [authored, setAuthored] = useState<{ title: string; body: string } | null>(null);
  const [testResult, setTestResult] = useState<{ title: string; body: string } | null>(null);

  const skill = useSkill(open);
  const versions = useSkillVersions(historyOpen);
  const [diffV1, setDiffV1] = useState<number | undefined>();
  const [diffV2, setDiffV2] = useState<number | undefined>();
  const diff = useSkillDiff(historyOpen, diffV1, diffV2);

  const [text, setText] = useState('');
  useEffect(() => setText(skill.data?.text ?? ''), [skill.data?.text]);

  const err = (e: unknown) => toast({ title: 'Action failed', body: errorMessage(e), kind: 'error' });

  const handleTestRun = (skillName: string) => {
    act.testRun.mutate(skillName, {
      onSuccess: (res) => {
        setTestResult({
          title: `Test Run: ${skillName}`,
          body: res.ok
            ? `Verified OK${res.sandbox ? ' (Ran in AppContainer Sandbox)' : ''}:\n${res.output ?? 'Success'}`
            : `Failed:\n${res.error ?? 'Error during test run'}`,
        });
      },
      onError: err,
    });
  };

  const create = () =>
    act.author.mutate(idea.trim(), {
      onSuccess: (r) => {
        setAuthored({ title: r.name ? `Skill draft: ${r.name}` : 'Skill', body: r.text ?? r.message ?? '' });
        setIdea('');
      },
      onError: err,
    });

  return (
    <div className="space-y-3">
      <AgentsSection />
      <p className="text-sm text-muted">Versioned, diffable skills with provenance and sandboxed test execution.</p>
      <Card className="space-y-2 py-3">
        <label className="text-sm font-medium" htmlFor="skill-idea">New skill with Claude</label>
        <Textarea id="skill-idea" aria-label="What should the skill do?" rows={2} value={idea} onChange={(e) => setIdea(e.target.value)}
          placeholder="e.g. summarise my standup notes into done, next and blockers" />
        <div className="flex items-center gap-2">
          <Button variant="primary" size="sm" disabled={act.author.isPending || idea.trim().length < 3} onClick={create}>
            {act.author.isPending ? 'Claude is writing and testing it…' : 'Create with Claude'}
          </Button>
          <span className="text-xs text-muted">It is checked and trial-run first, and goes live only when you approve it.</span>
        </div>
      </Card>

      {skills.isLoading ? (
        <Skeleton variant="card" count={3} />
      ) : skills.error ? (
        <ErrorState error={skills.error} />
      ) : skills.data?.skills.length === 0 ? (
        <Empty title="No skills yet." hint="Add one in chat: /skill add <name>" />
      ) : (
        <ul className="space-y-2">
          {skills.data?.skills.map((s) => (
            <li key={s.name}>
              <Card className="flex flex-wrap items-center gap-2 py-3">
                <b>{s.name}</b> <span className="text-xs text-muted">v{s.version}</span>
                <Badge tone={s.status === 'active' ? 'ok' : 'neutral'}>{s.status}</Badge>
                {s.kind && <Badge tone="neutral">{s.kind}</Badge>}
                <span className="text-xs text-muted">
                  {s.uses} uses · {Math.round(s.success_rate * 100)}% success
                </span>
                {s.hash && (
                  <span className="font-mono text-xs text-muted" title={s.hash}>
                    hash:{s.hash.slice(0, 8)}
                  </span>
                )}
                <span className="basis-full text-sm text-muted">{s.description}</span>
                {s.provenance && (
                  <span className="basis-full text-xs text-muted">
                    Created by {s.provenance.created_by ?? 'user'}
                    {s.provenance.source_task_id ? ` · task #${s.provenance.source_task_id}` : ''}
                  </span>
                )}
                <span className="ml-auto flex gap-1.5 pt-1">
                  {s.status === 'draft' && (
                    <>
                      <Button size="sm" variant="primary" disabled={act.approve.isPending} onClick={() => act.approve.mutate(s.name, { onError: err, onSuccess: (r) => toast({ title: 'Skill approved', body: r.message, kind: 'success' }) })}>
                        Approve
                      </Button>
                      <Button size="sm" onClick={() => act.discard.mutate(s.name, { onError: err })}>
                        Discard
                      </Button>
                    </>
                  )}
                  <Button size="sm" onClick={() => handleTestRun(s.name)}>
                    Test-run
                  </Button>
                  <Button size="sm" onClick={() => {
                    setHistoryOpen(s.name);
                    setDiffV1(undefined);
                    setDiffV2(undefined);
                  }}>
                    History & Diff
                  </Button>
                  <Button size="sm" onClick={() => setOpen(s.name)}>
                    View / Edit
                  </Button>
                  <Button
                    size="sm"
                    onClick={() =>
                      act.status.mutate(
                        { name: s.name, status: s.status === 'active' ? 'archived' : 'active' },
                        { onError: err }
                      )
                    }
                  >
                    {s.status === 'active' ? 'Disable' : 'Enable'}
                  </Button>
                  {s.status !== 'draft' && (
                    <Button size="sm" onClick={() => {
                      if (window.confirm(`Delete the skill ${s.name}? It stays in the trash for 30 days.`))
                        act.remove.mutate({ name: s.name, builtin: s.source === 'hand' }, { onError: err });
                    }}>
                      Delete
                    </Button>
                  )}
                </span>
              </Card>
            </li>
          ))}
        </ul>
      )}

      <Dialog open={!!authored} onOpenChange={(o) => !o && setAuthored(null)} title={authored?.title ?? ''} description="Approve it here on the list, or in chat with /skill approve.">
        <pre className="max-h-80 overflow-auto whitespace-pre-wrap text-xs">{authored?.body}</pre>
        <div className="mt-3 flex justify-end"><Button onClick={() => setAuthored(null)}>Close</Button></div>
      </Dialog>

      {/* Edit Dialog */}
      <Dialog
        open={!!open}
        onOpenChange={(o) => !o && setOpen(null)}
        title={open ?? ''}
        description="SKILL.md (saving archives previous version in history with signed hash)."
      >
        {skill.isLoading ? (
          <Spinner />
        ) : (
          <Textarea
            aria-label="Skill text"
            rows={14}
            className="font-mono text-xs"
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        )}
        <div className="mt-3 flex justify-end gap-2">
          <Button onClick={() => setOpen(null)}>Close</Button>
          <Button
            variant="primary"
            disabled={act.edit.isPending || !text.trim()}
            onClick={() =>
              open &&
              act.edit.mutate(
                { name: open, text },
                {
                  onSuccess: () => {
                    toast({ title: 'Skill saved and version bumped', kind: 'success' });
                    setOpen(null);
                  },
                  onError: err,
                }
              )
            }
          >
            Save
          </Button>
        </div>
      </Dialog>

      {/* History & Diff Dialog */}
      <Dialog
        open={!!historyOpen}
        onOpenChange={(o) => !o && setHistoryOpen(null)}
        title={`Version History: ${historyOpen ?? ''}`}
        description="View past versions, compare diffs, and rollback."
      >
        <div className="space-y-4">
          <div className="space-y-2">
            <h3 className="text-xs font-semibold uppercase text-muted">Versions</h3>
            {versions.isLoading ? (
              <Spinner />
            ) : (
              <div className="space-y-1.5">
                {versions.data?.versions.map((v) => (
                  <div key={v.version} className="flex items-center justify-between rounded border border-line bg-panel p-2 text-xs">
                    <div className="flex items-center gap-2">
                      <span className="font-semibold">v{v.version}</span>
                      {v.is_current && <Badge tone="ok">current</Badge>}
                      <span className="font-mono text-xs text-muted">{v.hash.slice(0, 12)}...</span>
                    </div>
                    {!v.is_current && (
                      <div className="flex items-center gap-1.5">
                        <Button
                          size="sm"
                          onClick={() => {
                            setDiffV1(v.version);
                            setDiffV2(undefined);
                          }}
                        >
                          Diff vs Current
                        </Button>
                        <Button
                          size="sm"
                          variant="danger"
                          onClick={() => {
                            if (historyOpen) {
                              act.rollback.mutate(
                                { name: historyOpen, target_version: v.version },
                                {
                                  onSuccess: () => {
                                    toast({ title: `Rolled back to v${v.version}`, kind: 'success' });
                                    setHistoryOpen(null);
                                  },
                                  onError: err,
                                }
                              );
                            }
                          }}
                        >
                          Rollback
                        </Button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="space-y-2">
            <h3 className="text-xs font-semibold uppercase text-muted">Diff</h3>
            {diff.isLoading ? (
              <Spinner />
            ) : diff.data?.diff ? (
              <pre className="max-h-60 overflow-auto rounded bg-panel-alt p-3 font-mono text-xs">
                {diff.data.diff}
              </pre>
            ) : (
              <p className="text-xs text-muted">No changes between selected versions.</p>
            )}
          </div>

          <div className="flex justify-end">
            <Button size="sm" onClick={() => setHistoryOpen(null)}>
              Close
            </Button>
          </div>
        </div>
      </Dialog>

      {/* Test Run Result Dialog */}
      <Dialog
        open={!!testResult}
        onOpenChange={(o) => !o && setTestResult(null)}
        title={testResult?.title ?? 'Test Run'}
        description="Execution verification result."
      >
        <pre className="max-h-64 overflow-auto rounded bg-panel-alt p-3 font-mono text-xs whitespace-pre-wrap">
          {testResult?.body}
        </pre>
        <div className="mt-3 flex justify-end">
          <Button size="sm" onClick={() => setTestResult(null)}>
            Dismiss
          </Button>
        </div>
      </Dialog>
    </div>
  );
}

export function LessonsPage() {
  const lessons = useLessons();
  return (
    <div className="space-y-3">
      {lessons.isLoading ? (
        <Skeleton variant="card" count={3} />
      ) : lessons.error ? (
        <ErrorState error={lessons.error} />
      ) : lessons.data?.lessons.length === 0 ? (
        <Empty title="No lessons yet." hint="Lessons are learned from finished tasks." />
      ) : (
        <ul className="space-y-2">
          {lessons.data?.lessons.map((l) => (
            <li key={l.id}>
              <Card className="py-3 text-sm">
                <span className="text-xs text-muted">
                  task #{l.task_id ?? '-'} · skill {l.skill_name ?? '-'}
                </span>
                <div>{l.text}</div>
              </Card>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
