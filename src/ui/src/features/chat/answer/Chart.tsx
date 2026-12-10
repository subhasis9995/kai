import type { AnswerBlock } from './types';

type ChartBlock = Extract<AnswerBlock, { type: 'chart' }>;

const PALETTE = ['var(--color-accent)', 'var(--color-ok)', 'var(--color-warn)', 'var(--color-bad)', 'var(--color-muted)', '#8b5cf6'];
const fmt = (v: number) => new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(v);

/** Inline SVG bar / line / donut. No chart library; theme colours; every value has a <title> and the data is also
 * in a <details> table for screen readers (AV-5). */
export function Chart({ b }: { b: ChartBlock }) {
  return (
    <figure className="my-1">
      {b.kind === 'donut' ? <Donut b={b} /> : <XY b={b} />}
      {b.series.length > 1 && b.kind !== 'donut' && (
        <div className="mt-1 flex flex-wrap gap-3 text-xs text-muted">
          {b.series.map((s, i) => (
            <span key={s.name} className="inline-flex items-center gap-1">
              <span className="inline-block h-2 w-2 rounded-sm" style={{ background: PALETTE[i % PALETTE.length] }} />
              {s.name}
            </span>
          ))}
        </div>
      )}
      {b.caption && <figcaption className="mt-1 text-xs text-muted">{b.caption}</figcaption>}
      <details className="mt-1 text-xs text-muted">
        <summary className="cursor-pointer">Data</summary>
        <table className="mt-1">
          <thead>
            <tr>
              <th className="pr-3 text-left font-medium" />
              {b.series.map((s) => (
                <th key={s.name} className="pr-3 text-right font-medium">{s.name}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {b.labels.map((l, i) => (
              <tr key={l + i}>
                <td className="pr-3">{l}</td>
                {b.series.map((s) => (
                  <td key={s.name} className="pr-3 text-right tabular-nums">{fmt(s.values[i] ?? 0)}{b.unit ? ` ${b.unit}` : ''}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}

function XY({ b }: { b: ChartBlock }) {
  const W = 420, H = 190, L = 40, R = 10, T = 18, B = 28;
  const all = b.series.flatMap((s) => s.values);
  // bars start at zero; a line zooms to its own range so a small change is still visible
  const lo = Math.min(...all), hi = Math.max(...all), pad = (hi - lo || Math.abs(hi) || 1) * 0.15;
  const max = b.kind === 'bar' ? Math.max(0, hi) : hi + pad;
  const min = b.kind === 'bar' ? Math.min(0, lo) : lo - pad;
  const span = max - min || 1;
  const label = (v: number) => `${fmt(v)}${b.unit === '%' ? '%' : ''}`;
  const one = b.series.length === 1 && b.labels.length <= 12;
  const y = (v: number) => T + (H - T - B) * (1 - (v - min) / span);
  const n = b.labels.length;
  const band = (W - L - R) / n;
  const x = (i: number) => L + band * i + band / 2;
  const ticks = [min, min + span / 2, max];
  const every = Math.ceil(n / 8);
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full max-w-xl" role="img" aria-label={b.caption || `${b.kind} chart of ${b.series.map((s) => s.name).join(', ')}`}>
      {ticks.map((t) => (
        <g key={t}>
          <line x1={L} x2={W - R} y1={y(t)} y2={y(t)} stroke="var(--color-line)" strokeWidth="1" />
          <text x={L - 6} y={y(t) + 3} textAnchor="end" fontSize="11" fill="var(--color-muted)">{label(t)}</text>
        </g>
      ))}
      {b.labels.map((l, i) =>
        i % every === 0 ? (
          <text key={l + i} x={x(i)} y={H - B + 14} textAnchor="middle" fontSize="11" fill="var(--color-muted)">{l.length > 10 ? l.slice(0, 9) + '…' : l}</text>
        ) : null,
      )}
      {b.kind === 'bar'
        ? b.series.map((s, si) => {
            const w = (band * 0.7) / b.series.length;
            return s.values.map((v, i) => {
              const x0 = L + band * i + band * 0.15 + w * si;
              return (
                <g key={`${si}-${i}`}>
                <rect x={x0} width={Math.max(w - 2, 1)} y={Math.min(y(v), y(0))} height={Math.max(Math.abs(y(v) - y(0)), 1)} rx="2" fill={PALETTE[si % PALETTE.length]}>
                  <title>{`${b.labels[i]} · ${s.name}: ${fmt(v)}${b.unit ? ` ${b.unit}` : ''}`}</title>
                </rect>
                {one && <text x={x0 + w / 2} y={Math.min(y(v), y(0)) - 4} textAnchor="middle" fontSize="11" fontWeight="600" fill="var(--color-fg)">{label(v)}</text>}
                </g>
              );
            });
          })
        : b.series.map((s, si) => (
            <g key={s.name}>
              <polyline fill="none" stroke={PALETTE[si % PALETTE.length]} strokeWidth="2" points={s.values.map((v, i) => `${x(i)},${y(v)}`).join(' ')} />
              {s.values.map((v, i) => (
                <g key={i}>
                  <circle cx={x(i)} cy={y(v)} r="3.5" fill={PALETTE[si % PALETTE.length]}>
                    <title>{`${b.labels[i]} · ${s.name}: ${fmt(v)}${b.unit ? ` ${b.unit}` : ''}`}</title>
                  </circle>
                  {one && <text x={x(i)} y={y(v) - 8} textAnchor="middle" fontSize="11" fontWeight="600" fill="var(--color-fg)">{label(v)}</text>}
                </g>
              ))}
            </g>
          ))}
    </svg>
  );
}

function Donut({ b }: { b: ChartBlock }) {
  const vals = b.series[0]?.values ?? [];
  const total = vals.reduce((a, v) => a + v, 0) || 1;
  const r = 60, c = 2 * Math.PI * r;
  let acc = 0;
  return (
    <div className="flex flex-wrap items-center gap-4">
      <svg viewBox="0 0 160 160" className="h-36 w-36 shrink-0" role="img" aria-label={b.caption || 'share chart'}>
        <g transform="rotate(-90 80 80)">
          {vals.map((v, i) => {
            const len = (v / total) * c;
            const el = (
              <circle key={i} cx="80" cy="80" r={r} fill="none" stroke={PALETTE[i % PALETTE.length]} strokeWidth="22" strokeDasharray={`${len} ${c - len}`} strokeDashoffset={-acc}>
                <title>{`${b.labels[i]}: ${fmt(v)}${b.unit ? ` ${b.unit}` : ''} (${Math.round((v / total) * 100)}%)`}</title>
              </circle>
            );
            acc += len;
            return el;
          })}
        </g>
      </svg>
      <ul className="space-y-1 text-xs">
        {b.labels.map((l, i) => (
          <li key={l + i} className="flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: PALETTE[i % PALETTE.length] }} />
            <span>{l}</span>
            <span className="tabular-nums text-muted">{Math.round(((vals[i] ?? 0) / total) * 100)}%</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
