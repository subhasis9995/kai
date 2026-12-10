import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { useMcpActions, useMcpServerConfig, useMcpServers } from '@/api/hooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Dialog } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { useUi } from '@/store/ui';

export function McpSettings() {
  const servers = useMcpServers();
  const serverConfig = useMcpServerConfig();
  const act = useMcpActions();
  const toast = useUi((s) => s.toast);

  const [addOpen, setAddOpen] = useState(false);
  const [name, setName] = useState('');
  const [transport, setTransport] = useState<'stdio' | 'http'>('stdio');
  const [commandStr, setCommandStr] = useState('');
  const [url, setUrl] = useState('');
  const [readOnly, setReadOnly] = useState(false);
  const [defaultRisk] = useState('WRITE_EXTERNAL');
  const [testResult, setTestResult] = useState<string | null>(null);

  const err = (e: unknown) => toast({ title: 'Error', body: errorMessage(e), kind: 'error' });

  const handleTest = () => {
    setTestResult(null);
    const cmd = commandStr.trim() ? commandStr.split(' ') : [];
    act.testServer.mutate(
      {
        id: name.toLowerCase().replace(/\s+/g, '_') || 'test',
        name,
        transport,
        command: cmd,
        url: url.trim() || undefined,
        read_only: readOnly,
      },
      {
        onSuccess: (res) => {
          if (res.ok) {
            setTestResult(`Success! Discovered ${res.tools?.length ?? 0} tool(s).`);
          } else {
            setTestResult(`Failed: ${res.error ?? 'Connection error'}`);
          }
        },
        onError: (e) => setTestResult(`Test error: ${errorMessage(e)}`),
      }
    );
  };

  const handleAdd = () => {
    const sId = name.toLowerCase().replace(/[^a-z0-9_-]/g, '_');
    const cmd = commandStr.trim() ? commandStr.split(' ') : [];
    act.addServer.mutate(
      {
        id: sId,
        name,
        transport,
        command: cmd,
        url: url.trim() || null,
        default_risk: defaultRisk,
        read_only: readOnly,
        enabled: true,
      },
      {
        onSuccess: () => {
          toast({ title: 'MCP Server added', kind: 'success' });
          setAddOpen(false);
          setName('');
          setCommandStr('');
          setUrl('');
          setTestResult(null);
        },
        onError: err,
      }
    );
  };

  const copyConfigSnippet = () => {
    if (!serverConfig.data) return;
    const snippet = JSON.stringify(
      {
        mcpServers: {
          kai: {
            url: `http://127.0.0.1:8787/api/mcp?token=${serverConfig.data.token}`,
            headers: {
              Authorization: `Bearer ${serverConfig.data.token}`,
            },
          },
        },
      },
      null,
      2
    );
    void navigator.clipboard.writeText(snippet);
    toast({ title: 'Copied config snippet to clipboard', kind: 'success' });
  };

  return (
    <div className="space-y-6">
      {/* 1. External MCP Servers (Client) */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-base font-semibold">External MCP Servers</h2>
            <p className="text-xs text-muted">
              Connect external Model Context Protocol servers to give Kai additional tools.
            </p>
          </div>
          <Button variant="primary" size="sm" onClick={() => setAddOpen(true)}>
            Add Server
          </Button>
        </div>

        {servers.isLoading ? (
          <Skeleton variant="card" count={2} />
        ) : servers.error ? (
          <ErrorState error={servers.error} />
        ) : servers.data?.servers.length === 0 ? (
          <Empty title="No external MCP servers configured" hint="Click 'Add Server' to connect an MCP server via stdio or HTTP." />
        ) : (
          <div className="space-y-2">
            {servers.data?.servers.map((s) => (
              <Card key={s.id} className="space-y-2 py-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="font-medium">{s.name}</span>
                    <Badge tone={s.connected ? 'ok' : s.enabled ? 'warn' : 'neutral'}>
                      {s.connected ? 'connected' : s.enabled ? 'offline' : 'disabled'}
                    </Badge>
                    <span className="text-xs text-muted">
                      {s.transport} · {s.read_only ? 'Read-only' : s.default_risk}
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Button
                      size="sm"
                      onClick={() => act.toggleServer.mutate(s.id, { onError: err })}
                    >
                      {s.enabled ? 'Disable' : 'Enable'}
                    </Button>
                    <Button
                      size="sm"
                      variant="danger"
                      onClick={() => act.removeServer.mutate(s.id, { onError: err })}
                    >
                      Delete
                    </Button>
                  </div>
                </div>

                {s.last_error && (
                  <p className="text-xs text-bad-fg">Error: {s.last_error}</p>
                )}

                {s.tools && s.tools.length > 0 && (
                  <div className="flex flex-wrap gap-1 pt-1">
                    {s.tools.map((t) => (
                      <span
                        key={t}
                        className="rounded bg-panel-alt px-1.5 py-0.5 font-mono text-xs text-fg"
                      >
                        {t}
                      </span>
                    ))}
                  </div>
                )}
              </Card>
            ))}
          </div>
        )}
      </section>

      {/* 2. Kai Loopback Server */}
      <section className="space-y-3 pt-4 border-t border-line">
        <div>
          <h2 className="text-base font-semibold">Kai MCP Server</h2>
          <p className="text-xs text-muted">
            Expose Kai tools on loopback (127.0.0.1) with bearer token auth to Claude Desktop, Claude Code, or other agents.
          </p>
        </div>

        {serverConfig.isLoading ? (
          <Skeleton variant="card" count={2} />
        ) : serverConfig.error ? (
          <ErrorState error={serverConfig.error} />
        ) : (
          <Card className="space-y-3 py-3">
            <div className="flex items-center justify-between">
              <div>
                <span className="text-sm font-medium">Loopback JSON-RPC Endpoint</span>
                <p className="font-mono text-xs text-muted">http://127.0.0.1:8787/api/mcp</p>
              </div>
              <Badge tone={serverConfig.data?.enabled ? 'ok' : 'neutral'}>
                {serverConfig.data?.enabled ? 'active' : 'disabled'}
              </Badge>
            </div>

            <div className="space-y-1">
              <label htmlFor="bearer-token" className="text-xs text-muted">Bearer Token</label>
              <div className="flex items-center gap-2">
                <Input
                  id="bearer-token"
                  aria-label="Bearer Token"
                  readOnly
                  type="password"
                  value={serverConfig.data?.token ?? ''}
                  className="font-mono text-xs"
                />
                <Button size="sm" onClick={() => {
                  void navigator.clipboard.writeText(serverConfig.data?.token ?? '');
                  toast({ title: 'Token copied', kind: 'success' });
                }}>
                  Copy
                </Button>
                <Button
                  size="sm"
                  onClick={() => act.regenerateToken.mutate(undefined, {
                    onSuccess: () => toast({ title: 'New token generated', kind: 'success' }),
                    onError: err,
                  })}
                >
                  Regenerate
                </Button>
              </div>
            </div>

            <div className="pt-2 flex justify-end gap-2">
              <Button size="sm" onClick={copyConfigSnippet}>
                Copy Claude Desktop Config Snippet
              </Button>
            </div>
          </Card>
        )}
      </section>

      {/* Add Server Dialog */}
      <Dialog
        open={addOpen}
        onOpenChange={(o) => {
          setAddOpen(o);
          setTestResult(null);
        }}
        title="Add MCP Server"
        description="Configure an MCP server over stdio (command line) or HTTP."
      >
        <div className="space-y-3 pt-2">
          <div>
            <label htmlFor="server-name" className="block text-xs text-muted">Name</label>
            <Input
              id="server-name"
              placeholder="e.g. GitHub Tools"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>

          <div>
            <span className="block text-xs text-muted">Transport</span>
            <div className="flex gap-4 pt-1">
              <label className="flex items-center gap-1.5 text-xs">
                <input
                  type="radio"
                  name="transport"
                  checked={transport === 'stdio'}
                  onChange={() => setTransport('stdio')}
                />
                stdio (local command)
              </label>
              <label className="flex items-center gap-1.5 text-xs">
                <input
                  type="radio"
                  name="transport"
                  checked={transport === 'http'}
                  onChange={() => setTransport('http')}
                />
                HTTP (JSON-RPC)
              </label>
            </div>
          </div>

          {transport === 'stdio' ? (
            <div>
              <label htmlFor="server-command" className="block text-xs text-muted">Command Line</label>
              <Input
                id="server-command"
                placeholder="e.g. npx -y @modelcontextprotocol/server-github"
                value={commandStr}
                onChange={(e) => setCommandStr(e.target.value)}
              />
            </div>
          ) : (
            <div>
              <label htmlFor="server-url" className="block text-xs text-muted">URL</label>
              <Input
                id="server-url"
                placeholder="e.g. http://127.0.0.1:9000/mcp"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
              />
            </div>
          )}

          <div className="flex items-center gap-2">
            <input
              type="checkbox"
              id="readOnly"
              checked={readOnly}
              onChange={(e) => setReadOnly(e.target.checked)}
            />
            <label htmlFor="readOnly" className="text-xs">
              Mark all discovered tools as read-only (tier READ)
            </label>
          </div>

          {testResult && (
            <div className="rounded bg-panel-alt p-2 text-xs">
              {testResult}
            </div>
          )}

          <div className="flex justify-between gap-2 pt-3">
            <Button
              size="sm"
              disabled={!name.trim() || act.testServer.isPending}
              onClick={handleTest}
            >
              {act.testServer.isPending ? 'Testing...' : 'Test Connection'}
            </Button>
            <div className="flex gap-2">
              <Button size="sm" onClick={() => setAddOpen(false)}>
                Cancel
              </Button>
              <Button
                variant="primary"
                size="sm"
                disabled={!name.trim() || act.addServer.isPending}
                onClick={handleAdd}
              >
                Add Server
              </Button>
            </div>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
