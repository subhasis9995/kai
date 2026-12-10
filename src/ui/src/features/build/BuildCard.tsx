import { Link } from '@tanstack/react-router';
import { Hammer } from 'lucide-react';
import { useBuildJob } from '@/api/buildHooks';
import { STATUS_LABEL, titleOf } from './BuildParts';

/** The chat card for a build job (message meta `build_job`): status line and a link to the Build page. */
export function BuildJobCard({ id }: { id: string }) {
  const j = useBuildJob(id).data;
  if (!j) return null;
  return (
    <div className="mt-1 flex w-full max-w-xl items-center gap-2 rounded-xl border border-line bg-panel p-3 shadow-xs" data-testid="build-card">
      <Hammer size={15} className="shrink-0 text-accent" />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-medium">{titleOf(j)}</span>
        <span className="block truncate text-xs text-muted">{STATUS_LABEL[j.status]}{j.step ? ` · ${j.step}` : ''}</span>
      </span>
      <Link to="/build/$jobId" params={{ jobId: id }} className="shrink-0 text-sm">{j.status === 'awaiting_approval' ? 'Review' : 'Open'}</Link>
    </div>
  );
}
