import { Link } from '@tanstack/react-router';
import { GraduationCap } from 'lucide-react';
import { useDueCards, useStudyCourses } from '@/api/studyHooks';
import { MiniSection } from '@/features/dashboard/MiniSection';

/** "Continue studying" for Today's Day tile: the course you read last, how far you are, and how many flashcards are due. Shows nothing when there is no course. */
export function StudyWidget() {
  const courses = useStudyCourses();
  const due = useDueCards();
  const list = (courses.data?.courses ?? []).filter((c) => c.ready_count > 0);
  const c = list[0];
  if (!c) return null;
  const done = c.done_count ?? 0;
  const next = c.status === 'done' && done >= c.lesson_count && c.lesson_count > 0;
  return (
    <MiniSection icon={<GraduationCap size={13} />} title="Study" count={due.data?.count ?? 0} to="/study" linkLabel="All courses">
      <div className="space-y-1 text-xs">
        <Link to="/study/$courseId" params={{ courseId: c.id }} className="block truncate font-medium text-fg no-underline hover:text-accent">
          {next ? 'Review' : done ? 'Continue' : 'Start'}: {c.title}
        </Link>
        <div className="flex items-center gap-2 text-muted">
          <div className="h-1 flex-1 overflow-hidden rounded-full bg-fg/10" role="progressbar" aria-label="Course progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={c.lesson_count ? Math.round((done / c.lesson_count) * 100) : 0}>
            <div className="h-full bg-accent" style={{ width: `${c.lesson_count ? (done / c.lesson_count) * 100 : 0}%` }} />
          </div>
          <span className="tabular-nums">{done}/{c.lesson_count}</span>
        </div>
        {!!due.data?.count && due.data.cards[0] && (
          <Link to="/study/$courseId/cards" params={{ courseId: due.data.cards[0].course }} className="block text-accent no-underline hover:underline">
            {due.data.count} flashcard{due.data.count === 1 ? '' : 's'} due
          </Link>
        )}
      </div>
    </MiniSection>
  );
}
