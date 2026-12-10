import { useQueryClient } from '@tanstack/react-query';
import { useEffect } from 'react';
import { useUi } from '@/store/ui';
import type { ChatMessages, EventMap } from './schema';

type Handlers = { [K in keyof EventMap]?: (data: EventMap[K]) => void };

/** Open /api/events (SSE) once for the whole app and push updates into the query cache. The browser reconnects by itself. */
export function useEventStream(extra: Handlers = {}): void {
  const qc = useQueryClient();
  const toast = useUi((s) => s.toast);

  useEffect(() => {
    if (typeof EventSource === 'undefined') return;
    const es = new EventSource('/api/events', { withCredentials: true });
    let lastRunning = new Set<string>();

    const on = <K extends keyof EventMap>(name: K, fn: (d: EventMap[K]) => void) =>
      es.addEventListener(name, (ev) => {
        try {
          fn(JSON.parse((ev as MessageEvent<string>).data) as EventMap[K]);
        } catch {
          /* ignore a malformed frame */
        }
      });

    on('jobs', (jobs) => {
      qc.setQueryData(['jobs'], { jobs });
      const running = new Set(jobs.filter((j) => j.running).map((j) => j.name));
      if ([...lastRunning].some((n) => !running.has(n))) {
        void qc.invalidateQueries({ queryKey: ['cards'] }); // a job just finished: new cards
        void qc.invalidateQueries({ queryKey: ['card-days'] });
      }
      lastRunning = running;
      extra.jobs?.(jobs);
    });
    on('work', (rows) => {
      qc.setQueryData(['work'], { work: rows });                       // PW: every long-running job, pushed when it changes
      void qc.invalidateQueries({ queryKey: ['activity'] });
      void qc.invalidateQueries({ queryKey: ['stock-review'] });
      void qc.invalidateQueries({ queryKey: ['study'] });               // a course gained a lesson or changed state
      void qc.invalidateQueries({ queryKey: ['sessions'] });
    });
    on('message_view', (d) => {
      // ADR-013: the local model finished laying out a reply; patch it in place (the 5 s poll would also pick it up)
      qc.setQueryData<ChatMessages>(['messages', d.session], (old) =>
        old ? { ...old, messages: old.messages.map((m) => (m.id === d.id ? { ...m, meta: { ...(m.meta ?? {}), view: d.view } } : m)) } : old,
      );
    });
    // PCH-06: titles follow the conversation; a finished turn also changes order, unread and running state in the sidebar
    on('chat_session_updated', () => void qc.invalidateQueries({ queryKey: ['sessions'] }));
    on('chat_turn_done', () => void qc.invalidateQueries({ queryKey: ['sessions'] }));
    on('meter', (m) => qc.setQueryData(['meter'], m));
    on('models', (m) => qc.setQueryData(['resident-models'], m));
    on('tasks', (tasks) => {
      qc.setQueryData(['task-summary'], tasks);
      void qc.invalidateQueries({ queryKey: ['task-list'] });
      void qc.invalidateQueries({ queryKey: ['messages'] });
      extra.tasks?.(tasks);
    });
    on('notification', (n) => {
      toast({ title: n.title, body: n.body, kind: 'info' });
      void qc.invalidateQueries({ queryKey: ['cards'] });
      extra.notification?.(n);
    });
    return () => es.close();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qc, toast]);
}
