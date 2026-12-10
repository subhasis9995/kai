import { ListChecks } from 'lucide-react';
import { MiniSection } from './MiniSection';
import { errorMessage } from '@/api/client';
import { useDoneTodo, useTodos } from '@/api/todoHooks';
import { useUi } from '@/store/ui';

/** Compact "next few to-dos" block for Today's Day tile (C-U4, PC-39); a handful of open items plus a link to the
 * full /todo page. Same shape as AgendaWidget. */
export function TodoWidget() {
  const todos = useTodos(false);
  const done = useDoneTodo();
  const toast = useUi((s) => s.toast);
  const upcoming = (todos.data?.todo ?? []).slice(0, 5);

  if (todos.isLoading) return null;

  return (
    <MiniSection icon={<ListChecks size={13} />} title="To-do" count={upcoming.length} to="/todo" linkLabel="View all">
      {upcoming.length ? (
        <ul className="space-y-1">
          {upcoming.map((t) => (
            <li key={t.id} className="flex items-center gap-2 text-xs">
              <input
                type="checkbox"
                aria-label={`Mark "${t.title}" done`}
                checked={false}
                className="cursor-pointer rounded border-line text-accent focus:ring-accent"
                onChange={() =>
                  done.mutate(t.id, {
                    onError: (e) => toast({ title: 'Could not mark the to-do done', body: errorMessage(e), kind: 'error' }),
                  })
                }
              />
              <span className="min-w-0 flex-1 truncate font-medium text-fg">{t.title}</span>
              {t.due && <span className="shrink-0 text-muted tabular-nums">due {t.due}</span>}
            </li>
          ))}
        </ul>
      ) : (
        <div className="text-xs text-muted">Nothing open.</div>
      )}
    </MiniSection>
  );
}
