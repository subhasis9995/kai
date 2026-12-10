import { Check } from 'lucide-react';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { cn } from '@/lib/cn';
import {
  useEndpointActions,
  useEndpoints,
  useRuntime,
  useSetRuntime,
  type RuntimeMode,
  useCatalog,
  useHardware,
  useInstalled,
  useLocalModels,
  useLocalStatus,
  useModelActions,
  useProviders,
  usePullJobs,
  useRoles,
  useGroundingConfig,
  useUpdateGroundingConfig,
} from '@/api/hooks';
import type { Fit } from '@/api/modelTypes';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Collapsible } from '@/components/ui/collapsible';
import { Input, Select } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/states';
import { ConfirmDialog } from '@/features/common/ConfirmDialog';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { bytes } from '@/lib/format';
import { useUi } from '@/store/ui';

export const fitTone = (f: Fit): Tone => (f.verdict === 'gpu' ? 'ok' : f.verdict === 'partial' ? 'warn' : 'bad');

function HardwareCard() {
  const hw = useHardware();
  const prov = useProviders();
  const h = hw.data;
  return (
    <Card>
      <CardTitle>Hardware</CardTitle>
      {h ? (
        <p className="mt-1 text-sm text-muted">
          {h.gpu ? `${h.gpu.name} · ${(h.gpu.vram_total_mb / 1024).toFixed(1)} GB VRAM (${(h.gpu.vram_free_mb / 1024).toFixed(1)} GB free)` : 'No GPU detected'}{' '}
          · RAM {h.ram_total_gb} GB ({h.ram_free_gb} GB free) · {h.cpu_threads} threads
        </p>
      ) : (
        <Skeleton variant="card" count={2} />
      )}
      <div className="mt-2 flex flex-wrap gap-2">
        {prov.data?.providers.map((p) => (
          <Badge key={p.id} tone={p.health.ok ? 'ok' : 'bad'} title={p.health.detail}>
            {p.id}: {p.health.ok ? 'up' : 'down'} · {p.health.detail}
          </Badge>
        ))}
      </div>
    </Card>
  );
}

/** Exported so the onboarding wizard (PC-38, `/welcome`) can embed the SAME per-tier model picker
 * (with its fit hints from `installed`/`fit.py`) instead of reimplementing model selection. */
export function RolesCard() {
  const roles = useRoles();
  const installedOllama = useInstalled('ollama');
  const localModels = useLocalModels();
  const a = useModelActions();
  const toast = useUi((s) => s.toast);
  const err = (e: unknown) => toast({ title: 'Could not change role', body: errorMessage(e), kind: 'error' });
  if (roles.isLoading) return <Skeleton variant="card" count={2} />;
  const options = (provider: string) =>
    provider === 'local' ? (localModels.data?.models ?? []).map((m) => m.name) : (installedOllama.data?.models ?? []).map((m) => m.name);
  return (
    <Card>
      <CardTitle>Which model does what</CardTitle>
      <p className="mb-3 mt-1 text-xs text-muted">
        Each job can use a different model. Changes apply immediately, and the app unloads models nothing uses any more.
      </p>
      <div className="space-y-3">
        {roles.data?.roles.map((r) => (
          <div key={r.role} className="grid items-center gap-2 sm:grid-cols-[180px_130px_1fr_auto]">
            <div>
              <b className="text-sm">{r.role}</b>
              <div className="text-xs text-muted">{r.description}</div>
            </div>
            <Select
              aria-label={`${r.role} provider`}
              value={r.provider}
              onChange={(e) => a.setRole.mutate({ role: r.role, provider: e.target.value, model: options(e.target.value)[0] ?? r.model }, { onError: err })}
            >
              {roles.data.providers.map((p) => (
                <option key={p}>{p}</option>
              ))}
            </Select>
            <Select
              aria-label={`${r.role} model`}
              value={r.model}
              onChange={(e) => a.setRole.mutate({ role: r.role, provider: r.provider, model: e.target.value }, { onError: err })}
            >
              {[...new Set([r.model, ...options(r.provider)])].map((m) => (
                <option key={m}>{m}</option>
              ))}
            </Select>
            <Button size="sm" onClick={() => a.resetRole.mutate(r.role, { onError: err })}>
              Reset
            </Button>
          </div>
        ))}
      </div>
    </Card>
  );
}

function InstalledCard() {
  const inst = useInstalled('ollama');
  const a = useModelActions();
  const toast = useUi((s) => s.toast);
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const err = (e: unknown) => toast({ title: 'Action failed', body: errorMessage(e), kind: 'error' });
  return (
    <Card>
      <CardTitle>Installed (Ollama)</CardTitle>
      <ConfirmDialog
        open={!!removing}
        title={`Delete ${removing ?? ''}?`}
        description="The model files are removed from this PC. You can download it again later."
        confirmLabel="Delete"
        danger
        onCancel={() => setRemoving(null)}
        onConfirm={() => {
          if (removing) a.remove.mutate({ model: removing, provider: 'ollama' }, { onError: err });
          setRemoving(null);
        }}
      />
      {inst.isLoading ? (
        <Skeleton variant="card" count={2} />
      ) : (
        <ul className="mt-2">
          {inst.data?.models.map((m) => (
            <li key={m.name} className="flex flex-wrap items-center gap-2 border-b border-line py-2 text-sm last:border-0">
              <b className="min-w-0">{m.name}</b>
              <span className="text-xs text-muted">
                {m.params} {m.quant} · {bytes(m.size_bytes)}
              </span>
              <Badge tone={fitTone(m.fit)} title={`needs ~${m.fit.needed_gb} GB`}>
                {m.fit.label}
              </Badge>
              {m.loaded && <Badge tone="accent">loaded</Badge>}
              {m.roles.length > 0 && <span className="text-xs text-muted">roles: {m.roles.join(', ')}</span>}
              <span className="ml-auto flex gap-1">
                <Button
                  size="sm"
                  disabled={a.test.isPending}
                  onClick={() => a.test.mutate({ model: m.name, provider: 'ollama' }, { onSuccess: setResult, onError: err })}
                >
                  Test
                </Button>
                {m.loaded && (
                  <Button size="sm" onClick={() => a.unload.mutate({ model: m.name, provider: 'ollama' }, { onError: err })}>
                    Unload
                  </Button>
                )}
                <Button size="sm" variant="danger" onClick={() => setRemoving(m.name)}>
                  Delete
                </Button>
              </span>
            </li>
          ))}
        </ul>
      )}
      {result && <pre className="mt-2 max-h-48 overflow-auto rounded-lg bg-fg/5 p-2 text-xs">{JSON.stringify(result, null, 2)}</pre>}
    </Card>
  );
}

function CatalogCard() {
  const cat = useCatalog();
  const jobs = usePullJobs();
  const a = useModelActions();
  const toast = useUi((s) => s.toast);
  const [q, setQ] = useState('');
  const [pulling, setPulling] = useState<{ id: string; size: number } | null>(null);
  const list = (cat.data?.models ?? []).filter((m) => `${m.id} ${m.family} ${m.desc}`.toLowerCase().includes(q.toLowerCase()));
  return (
    <Card>
      <CardTitle>Download a model</CardTitle>
      <ConfirmDialog
        open={!!pulling}
        title={`Download ${pulling?.id ?? ''}?`}
        description={pulling ? `About ${bytes(pulling.size)} will be downloaded and stored on this PC.` : undefined}
        confirmLabel="Download"
        onCancel={() => setPulling(null)}
        onConfirm={() => {
          const p = pulling;
          setPulling(null);
          if (p)
            a.pull.mutate(
              { model: p.id },
              {
                onSuccess: () => toast({ title: `Downloading ${p.id}`, kind: 'info' }),
                onError: (e) => toast({ title: 'Could not start', body: errorMessage(e), kind: 'error' }),
              },
            );
        }}
      />
      {jobs.data?.jobs
        .filter((j) => !['done', 'complete', 'cancelled'].includes(j.status))
        .map((j) => (
          <div key={j.id} className="mt-2 flex items-center gap-2 text-sm">
            <b>{j.model}</b> <span className="text-muted">{j.message || j.status}</span>
            <div className="h-1.5 flex-1 overflow-hidden rounded bg-fg/10">
              <div className="h-full bg-accent" style={{ width: `${j.percent ?? 0}%` }} />
            </div>
            <Button size="sm" onClick={() => a.cancel.mutate(j.id)}>
              Cancel
            </Button>
          </div>
        ))}
      <Input aria-label="Filter catalog" className="my-2 max-w-sm" placeholder="Filter…" value={q} onChange={(e) => setQ(e.target.value)} />
      {cat.isLoading ? (
        <Skeleton variant="card" count={2} />
      ) : (
        <ul className="max-h-96 overflow-auto">
          {list.map((m) => (
            <li key={m.id} className="flex flex-wrap items-center gap-2 border-b border-line py-2 text-sm last:border-0">
              <b>{m.id}</b>
              <span className="text-xs text-muted">
                {m.params} · {bytes(m.size_bytes)}
              </span>
              <Badge tone={fitTone(m.fit)}>{m.fit.label}</Badge>
              {m.capabilities.map((c) => (
                <Badge key={c}>{c}</Badge>
              ))}
              <span className="basis-full text-xs text-muted sm:basis-auto">{m.desc}</span>
              <span className="ml-auto">
                {m.installed ? (
                  <Badge tone="ok">installed</Badge>
                ) : (
                  <Button size="sm" variant="primary" disabled={a.pull.isPending} onClick={() => setPulling({ id: m.id, size: m.size_bytes })}>
                    Download
                  </Button>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function DirectCard() {
  const st = useLocalStatus();
  const models = useLocalModels();
  const a = useModelActions();
  const toast = useUi((s) => s.toast);
  const err = (e: unknown) => toast({ title: 'Action failed', body: errorMessage(e), kind: 'error' });
  const s = st.data;
  return (
    <div className="space-y-4">
      <Card>
        <CardTitle>llama.cpp runtime</CardTitle>
        {s ? (
          <div className="mt-2 space-y-1 text-sm">
            <div>
              Runtime:{' '}
              {s.runtime.installed ? (
                <Badge tone="ok">
                  {s.runtime.tag} · {s.runtime.variant}
                </Badge>
              ) : (
                <Badge tone="warn">not installed</Badge>
              )}
            </div>
            <div>
              Server:{' '}
              {s.server.running ? (
                <Badge tone="accent">
                  running {s.server.model} on port {s.server.port}
                </Badge>
              ) : (
                <Badge>stopped</Badge>
              )}
              {s.server.running && (
                <Button size="sm" className="ml-2" onClick={() => a.serverStop.mutate(undefined, { onError: err })}>
                  Stop server
                </Button>
              )}
            </div>
            {s.server.log_tail.length > 0 && (
              <Collapsible variant="subtle" title="Server log" className="mt-2 text-xs">
                <pre className="max-h-40 overflow-auto rounded-lg bg-code p-2.5 text-xs text-code-fg font-mono leading-relaxed">
                  {s.server.log_tail.join('\n')}
                </pre>
              </Collapsible>
            )}
          </div>
        ) : (
          <Skeleton variant="card" count={2} />
        )}
      </Card>
      <Card>
        <CardTitle>Local models (GGUF)</CardTitle>
        <ul className="mt-2">
          {models.data?.models.map((m) => (
            <li key={m.name} className="flex flex-wrap items-center gap-2 border-b border-line py-2 text-sm last:border-0">
              <b>{m.name}</b> <span className="text-xs text-muted">{bytes(m.size_bytes)}</span>
              <Badge tone={fitTone(m.fit)}>{m.fit.label}</Badge>
              {m.loaded && <Badge tone="accent">loaded</Badge>}
              <span className="ml-auto">
                {!m.loaded && (
                  <Button size="sm" disabled={a.serverStart.isPending} onClick={() => a.serverStart.mutate({ model: m.name }, { onError: err })}>
                    Start server
                  </Button>
                )}
              </span>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}

/** Gemini is an add-on, not a mode: it handles images, vision and live web grounding next to whichever mode is picked. */
export function GeminiCard() {
  const cfg = useGroundingConfig();
  const update = useUpdateGroundingConfig();
  const toast = useUi((s) => s.toast);
  const [key, setKey] = useState('');
  const [editing, setEditing] = useState(false);
  const data = cfg.data;
  const on = !!data?.google_enabled && !!data?.has_api_key;
  const fail = (e: unknown) => toast({ title: 'Could not update Gemini', body: errorMessage(e), kind: 'error' });
  const toggle = () => {
    if (!data) return;
    if (!data.has_api_key) return setEditing(true);   // no key yet: ask for it first
    update.mutate({ google_enabled: !data.google_enabled }, { onError: fail });
  };
  const save = () =>
    update.mutate(
      { google_api_key: key, google_enabled: true },
      {
        onSuccess: () => {
          setEditing(false);
          setKey('');
          toast({ title: 'Gemini key saved', kind: 'success' });
        },
        onError: fail,
      },
    );
  return (
    <Card>
      <div className="flex items-start justify-between gap-3">
        <div>
          <CardTitle>Add Gemini</CardTitle>
          <p className="mt-1 text-xs text-muted">Use Gemini for images, reading pictures and up-to-date web answers, alongside the choice above.</p>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={on}
          aria-label="Use Gemini"
          disabled={!data || update.isPending}
          onClick={toggle}
          className={cn('relative h-6 w-11 shrink-0 cursor-pointer rounded-full transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent', on ? 'bg-accent' : 'bg-fg/20')}
        >
          <span className={cn('absolute top-0.5 h-5 w-5 rounded-full bg-white transition-all', on ? 'left-[22px]' : 'left-0.5')} />
        </button>
      </div>
      {(editing || (on && data?.has_api_key)) && (
        <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
          {editing ? (
            <>
              <Input type="password" placeholder="Google API key (AIzaSy...)" value={key} onChange={(e) => setKey(e.target.value)} className="max-w-md" aria-label="Google API Key" />
              <Button variant="primary" disabled={update.isPending || !key.trim()} onClick={save}>
                Save key
              </Button>
              <Button onClick={() => setEditing(false)}>Cancel</Button>
            </>
          ) : (
            <>
              <Badge tone="ok">On{data?.model ? ` (${data.model})` : ''}</Badge>
              <Button size="sm" onClick={() => setEditing(true)}>
                Change key
              </Button>
            </>
          )}
        </div>
      )}
    </Card>
  );
}

/** ONE local model for every job. Per-job choices live under Advanced. */
export function LocalModelCard() {
  const roles = useRoles();
  const installed = useInstalled('ollama');
  const a = useModelActions();
  const toast = useUi((s) => s.toast);
  const models = (installed.data?.models ?? []).filter((m) => !m.capabilities.includes('embedding'));
  const cur = roles.data?.default?.model ?? roles.data?.roles.find((r) => r.role === 'chat')?.model ?? '';
  return (
    <Card>
      <CardTitle>Local model</CardTitle>
      <p className="mb-3 mt-1 text-xs text-muted">The model on this PC that answers everything that runs locally.</p>
      {installed.isLoading ? (
        <Skeleton variant="card" count={1} />
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <Select
            aria-label="Local model"
            className="w-64"
            value={cur}
            disabled={a.setDefaultLocal.isPending || !models.length}
            onChange={(e) =>
              a.setDefaultLocal.mutate(
                { provider: 'ollama', model: e.target.value },
                { onSuccess: () => toast({ title: 'Local model changed', kind: 'success' }), onError: (er) => toast({ title: 'Could not change', body: errorMessage(er), kind: 'error' }) },
              )
            }
          >
            {!models.some((m) => m.name === cur) && <option value={cur}>{cur || 'None installed'}</option>}
            {models.map((m) => (
              <option key={m.name} value={m.name}>
                {m.name} ({bytes(m.size_bytes)})
              </option>
            ))}
          </Select>
          {!models.length && <span className="text-xs text-muted">No local model yet. Install one below.</span>}
        </div>
      )}
      <div className="mt-3">
        <Collapsible title="Install a model" variant="subtle">
          <CatalogCard />
        </Collapsible>
      </div>
    </Card>
  );
}

/** The ONE place that decides where models run. Study, research, blog, chat, browser and background jobs all follow it. */
export function RuntimeCard() {
  const q = useRuntime();
  const set = useSetRuntime();
  const toast = useUi((s) => s.toast);
  const cur = q.data?.mode;
  const pick = (m: RuntimeMode) =>
    set.mutate(m, {
      onSuccess: () => toast({ title: 'Saved. Applies to the next request.', kind: 'success' }),
      onError: (e) => toast({ title: 'Could not change', body: errorMessage(e), kind: 'error' }),
    });
  return (
    <Card>
      <CardTitle>Where do the models run?</CardTitle>
      <p className="mb-3 mt-1 text-xs text-muted">
        One choice for the whole app. Chat, Study, Research, Blog, the browser agent and background jobs all follow it, so you never pick a model per feature.
      </p>
      {q.isLoading ? (
        <Skeleton variant="card" count={1} />
      ) : (
        <div role="radiogroup" aria-label="Where models run" className="grid gap-2 md:grid-cols-3">
          {q.data?.modes.map((m) => {
            const on = cur === m.id;
            return (
              <button
                key={m.id}
                type="button"
                role="radio"
                aria-checked={on}
                disabled={set.isPending}
                onClick={() => !on && pick(m.id)}
                className={cn(
                  'flex cursor-pointer flex-col items-start gap-1 rounded-xl border p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent',
                  on ? 'border-accent bg-accent/10' : 'border-line hover:border-accent/60',
                )}
              >
                <span className="flex items-center gap-2 text-sm font-semibold">
                  {m.label}
                  {on && <Check size={14} className="text-accent" aria-hidden />}
                </span>
                <span className="text-xs text-muted">{m.hint}</span>
                <span className="mt-1 flex gap-1.5">
                  <Badge tone={m.spends ? 'warn' : 'ok'}>{m.spends ? 'uses your Claude plan' : 'free'}</Badge>
                  {!m.needs_local && <Badge tone="accent">no local AI</Badge>}
                </span>
              </button>
            );
          })}
        </div>
      )}
      {cur === 'claude_only' && (
        <p role="note" className="mt-3 rounded-lg bg-fg/5 p-2.5 text-xs text-muted">
          Local models are switched off. Claude has no embeddings model, so memory search uses <b>{q.data?.embeddings.model}</b> if it is installed and falls
          back to keyword search if not. Replies arrive whole instead of word by word. Watch your spend under Activity &gt; Usage.
        </p>
      )}
      {cur === 'local_only' && (
        <p role="note" className="mt-3 rounded-lg bg-fg/5 p-2.5 text-xs text-muted">
          Nothing is sent to Claude. Long planning and writing jobs run on your local model, so expect lighter results.
        </p>
      )}
    </Card>
  );
}

/** Token-based models from other providers (OpenAI-compatible: OpenAI, OpenRouter, Groq, LM Studio, vLLM...). Once added they show up in the per-job picker. */
function EndpointsCard() {
  const eps = useEndpoints();
  const a = useEndpointActions();
  const toast = useUi((s) => s.toast);
  const [name, setName] = useState('');
  const [url, setUrl] = useState('');
  const [key, setKey] = useState('');
  const err = (e: unknown) => toast({ title: 'Failed', body: errorMessage(e), kind: 'error' });
  return (
    <Card>
      <CardTitle>API models (pay per token)</CardTitle>
      <p className="mb-3 mt-1 text-xs text-muted">
        Add any OpenAI-compatible service. It then appears as a provider in the per-job picker. Keys are stored on this PC and never shown again.
      </p>
      <ul className="mb-3">
        {eps.data?.endpoints.map((e) => (
          <li key={e.name} className="flex flex-wrap items-center gap-2 border-b border-line py-2 text-sm last:border-0">
            <b>{e.name}</b>
            <span className="text-xs text-muted">{e.base_url}</span>
            <Badge tone={e.has_key ? 'ok' : 'neutral'}>{e.has_key ? 'key saved' : 'no key'}</Badge>
            <span className="ml-auto flex gap-1">
              <Button
                size="sm"
                disabled={a.test.isPending}
                onClick={() =>
                  a.test.mutate(e.name, {
                    onSuccess: (r) =>
                      toast({
                        title: r.health.ok ? `${e.name} works (${r.models.length} models)` : `${e.name} is down`,
                        body: r.health.detail,
                        kind: r.health.ok ? 'success' : 'error',
                      }),
                    onError: err,
                  })
                }
              >
                Test
              </Button>
              <Button size="sm" variant="danger" onClick={() => a.remove.mutate(e.name, { onError: err })}>
                Remove
              </Button>
            </span>
          </li>
        ))}
        {eps.data && eps.data.endpoints.length === 0 && <li className="py-2 text-sm text-muted">None added yet.</li>}
      </ul>
      <form
        className="grid gap-2 sm:grid-cols-[120px_1fr_1fr_auto]"
        onSubmit={(e) => {
          e.preventDefault();
          a.add.mutate(
            { name: name.trim().toLowerCase(), base_url: url.trim(), ...(key ? { api_key: key } : {}) },
            {
              onSuccess: () => {
                setName('');
                setUrl('');
                setKey('');
              },
              onError: err,
            },
          );
        }}
      >
        <Input aria-label="Endpoint name" placeholder="openai" value={name} onChange={(e) => setName(e.target.value)} />
        <Input aria-label="Endpoint URL" placeholder="https://api.openai.com/v1" value={url} onChange={(e) => setUrl(e.target.value)} />
        <Input aria-label="API key" type="password" placeholder="API key (optional)" value={key} onChange={(e) => setKey(e.target.value)} />
        <Button type="submit" variant="primary" disabled={a.add.isPending || !name.trim() || !url.trim()}>
          Add
        </Button>
      </form>
    </Card>
  );
}

export function ModelsSettings() {
  const rt = useRuntime();
  const mode = rt.data?.mode;
  const idle = mode === 'claude_only' ? (
    <p role="note" className="mb-3 rounded-lg bg-warn/10 p-2.5 text-xs">
      Not used while "Claude only" is on. You can still manage models here for when you switch back.
    </p>
  ) : null;
  return (
    <div className="space-y-4">
      <RuntimeCard />
      {mode !== 'claude_only' && <LocalModelCard />}
      <GeminiCard />
      <Collapsible title="Advanced" subtitle="Per-job models, installed models, direct engine, API models" variant="card">
        <Tabs defaultValue="roles">
          <TabsList aria-label="Model sections" className="mb-3">
            <TabsTrigger value="roles">Per-job models</TabsTrigger>
            <TabsTrigger value="installed">Installed</TabsTrigger>
            <TabsTrigger value="direct">Direct (no Ollama)</TabsTrigger>
            <TabsTrigger value="api">API models</TabsTrigger>
          </TabsList>
          <TabsContent value="roles">
            {idle}
            <RolesCard />
          </TabsContent>
          <TabsContent value="installed">
            {idle}
            <div className="space-y-4">
              <HardwareCard />
              <InstalledCard />
            </div>
          </TabsContent>
          <TabsContent value="direct">
            {idle}
            <DirectCard />
          </TabsContent>
          <TabsContent value="api">
            <EndpointsCard />
          </TabsContent>
        </Tabs>
      </Collapsible>
    </div>
  );
}
