import { Link } from '@tanstack/react-router';
import { Telescope } from 'lucide-react';
import { useResearchReport } from '@/api/researchHooks';

/** The chat card for a research report (message meta `research_report`): an Open button once there is something to read, next to the live work card. */
export function ResearchReportCard({ id }: { id: string }) {
  const q = useResearchReport(id);
  const r = q.data;
  if (!r || (r.version === 0 && r.status !== 'awaiting_plan')) return null;
  return (
    <div className="mt-1 flex w-full max-w-xl items-center gap-2 rounded-xl border border-line bg-panel p-3 shadow-xs" data-testid="research-card">
      <Telescope size={15} className="shrink-0 text-accent" />
      <span className="min-w-0 flex-1 truncate text-sm font-medium">{r.title || r.topic}</span>
      <Link to="/research/$reportId" params={{ reportId: id }} className="shrink-0 text-sm">
        {r.status === 'awaiting_plan' ? 'Review plan' : r.version > 0 ? `Open report${r.version > 1 ? ` (v${r.version})` : ''}` : 'Open'}
      </Link>
    </div>
  );
}
