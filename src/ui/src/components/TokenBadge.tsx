import { useQuery } from '@tanstack/react-query';
import { get } from '@/api/client';
import { cn } from '@/lib/cn';

export interface TokenSide {
  in: number;
  out: number;
  total: number;
  calls: number;
  cost_usd: number;
}
/** What one job's model calls used, from the usage ledger: local models vs Claude. */
export interface JobTokens {
  local: TokenSide;
  claude: TokenSide;
  local_tokens: number;
  ext_tokens: number;
}

const compact = (n: number) => (n >= 1_000_000 ? `${(n / 1_000_000).toFixed(1)}M` : n >= 10_000 ? `${Math.round(n / 1000)}k` : n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n));

/** Per-job tokens for ids that have no tokens field of their own (blog posts, study courses, stock reviews). */
export const useJobTokens = (id: string | number | undefined) =>
  useQuery({
    queryKey: ['usage', 'ref', String(id)],
    enabled: id !== undefined && id !== '',
    queryFn: ({ signal }) => get<{ usage: Record<string, JobTokens> }>(`/api/usage/refs?refs=${encodeURIComponent(String(id))}`, signal).then((r) => r.usage[String(id)]),
    refetchInterval: 15000,
  });

/** "local 12k · Claude 3.4k tokens", with input, output, calls and cost in the tooltip. Shown even at zero: a missing number must never look like a free call. */
export function TokenBadge({ tokens, className }: { tokens?: JobTokens | null; className?: string }) {
  if (!tokens) return null;
  const tip = [
    `Local: ${tokens.local.in} in, ${tokens.local.out} out, ${tokens.local.calls} calls`,
    `Claude: ${tokens.claude.in} in, ${tokens.claude.out} out, ${tokens.claude.calls} calls${tokens.claude.cost_usd ? `, $${tokens.claude.cost_usd.toFixed(3)}` : ''}`,
  ].join('\n');
  return (
    <span className={cn('whitespace-nowrap font-mono text-xs tabular-nums text-muted', className)} title={tip} data-testid="token-badge" aria-label={`Tokens: local ${tokens.local_tokens}, Claude ${tokens.ext_tokens}`}>
      local {compact(tokens.local_tokens)} · Claude {compact(tokens.ext_tokens)}
    </span>
  );
}

/** Same badge, fetched by job id. */
export function JobTokenBadge({ id, className }: { id: string | number; className?: string }) {
  const q = useJobTokens(id);
  return <TokenBadge tokens={q.data} className={className} />;
}
