import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError, post } from '@/api/client';
import { reattachChat, streamChat, type ChatEvent } from '@/api/chatStream';
import { useMessages } from '@/api/hooks';
import type { ChatMessage } from '@/api/schema';

export interface OptimisticUser {
  clientId: string;
  text: string;
}

function uuid(): string {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `c${Date.now()}${Math.random().toString(16).slice(2)}`;
}

/**
 * Chat state for one session: server messages (polled), an optimistic user bubble, live status text and the streamed reply.
 * Sending is idempotent (client_id), never double-sends while streaming, and Stop keeps the partial reply on the server.
 */
export function useChat(sid: string | null, opts: { onSession?: (id: string) => void; onFinal?: (m: ChatMessage) => void } = {}) {
  const qc = useQueryClient();
  const q = useMessages(sid);
  const [pending, setPending] = useState<OptimisticUser | null>(null);
  const [status, setStatus] = useState('');
  const [partial, setPartial] = useState('');
  const [livePlan, setLivePlan] = useState<{ source: string; id: string | number } | null>(null);   // steps card of a planned turn
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState<{ text: string; clientId: string; message: string } | null>(null);
  const abort = useRef<AbortController | null>(null);
  const busy = useRef(false);
  const optsRef = useRef(opts);
  optsRef.current = opts;

  // Drop the optimistic bubble once the server has the message.
  const serverHas = pending && q.data?.messages.some((m) => m.client_id === pending.clientId);
  useEffect(() => {
    if (serverHas) setPending(null);
  }, [serverHas]);

  // If the query returns a 404 error for the current session, clear the stale session ID
  useEffect(() => {
    if (q.error instanceof ApiError && q.error.status === 404) {
      optsRef.current.onSession?.('');
    }
  }, [q.error]);

  // Coming back to a chat whose reply is still being written: tail it instead of showing a frozen page.
  useEffect(() => {
    if (!sid || busy.current) return;
    const ctl = new AbortController();
    let attached = false;
    void reattachChat(
      sid,
      (e: ChatEvent) => {
        if (busy.current) return;
        if (!attached) {
          attached = true;
          setStreaming(true);
        }
        if (e.type === 'status') setStatus(e.text);
        else if (e.type === 'plan') setLivePlan(e.work);
        else if (e.type === 'delta') {
          setStatus('');
          setPartial((p) => p + e.text);
        } else if (e.type === 'final') {
          setPartial('');
          optsRef.current.onFinal?.(e.message);
        }
      },
      ctl.signal,
    )
      .catch(() => undefined)
      .finally(() => {
        if (!attached) return;
        setStreaming(false);
        setStatus('');
        setPartial('');
        setLivePlan(null);
        void qc.invalidateQueries({ queryKey: ['messages', sid] });
        void qc.invalidateQueries({ queryKey: ['sessions'] });
      });
    return () => ctl.abort();
  }, [sid, qc]);

  const run = useCallback(
    async (text: string, clientId: string) => {
      let id = sid;
      setError(null);
      setPending({ clientId, text });
      setStreaming(true);
      setStatus('Thinking…');
      setPartial('');
      const ctl = new AbortController();
      abort.current = ctl;
      try {
        if (!id) {
          const s = await post<{ id: string }>('/api/chat/sessions');
          id = s.id;
          optsRef.current.onSession?.(id);
          void qc.invalidateQueries({ queryKey: ['sessions'] });
        }
        const sessionId = id;
        try {
          await streamChat(
            sessionId,
            text,
            clientId,
            (e: ChatEvent) => {
              if (e.type === 'user') void qc.invalidateQueries({ queryKey: ['sessions'] }); // PCH-06: the first message titles the chat
              else if (e.type === 'status') setStatus(e.text);
        else if (e.type === 'plan') setLivePlan(e.work);
              else if (e.type === 'delta') {
                setStatus('');
                setPartial((p) => p + e.text);
              } else if (e.type === 'final') {
                setPartial(''); // a turn can end in two messages (answer, then a prepared action)
                optsRef.current.onFinal?.(e.message);
              }
            },
            ctl.signal,
          );
        } catch (streamErr) {
          if (streamErr instanceof ApiError && streamErr.status === 404) {
            // Stale session (e.g. from previous run / local storage): auto-recover by starting a fresh session
            const s = await post<{ id: string }>('/api/chat/sessions');
            id = s.id;
            optsRef.current.onSession?.(id);
            void qc.invalidateQueries({ queryKey: ['sessions'] });
            await streamChat(
              id,
              text,
              clientId,
              (e: ChatEvent) => {
                if (e.type === 'user') void qc.invalidateQueries({ queryKey: ['sessions'] }); // PCH-06: the first message titles the chat
              else if (e.type === 'status') setStatus(e.text);
        else if (e.type === 'plan') setLivePlan(e.work);
                else if (e.type === 'delta') {
                  setStatus('');
                  setPartial((p) => p + e.text);
                } else if (e.type === 'final') {
                  setPartial(''); // a turn can end in two messages (answer, then a prepared action)
                  optsRef.current.onFinal?.(e.message);
                }
              },
              ctl.signal,
            );
          } else {
            throw streamErr;
          }
        }
      } catch (e) {
        if (e instanceof DOMException && e.name === 'AbortError') {
          await new Promise((r) => setTimeout(r, 350)); // the server saves the partial reply on disconnect
        } else {
          setError({ text, clientId, message: e instanceof ApiError ? e.message : 'Could not get a reply.' });
        }
      } finally {
        setStreaming(false);
        setStatus('');
        setPartial('');
        setLivePlan(null);
        abort.current = null;
        busy.current = false;
        if (id) await qc.invalidateQueries({ queryKey: ['messages', id] });
        void qc.invalidateQueries({ queryKey: ['sessions'] });
      }
    },
    [qc, sid],
  );

  const send = useCallback(
    (text: string, retryId?: string) => {
      const t = text.trim();
      if (!t || busy.current) return false; // gate: never two sends in flight
      busy.current = true;
      void run(t, retryId ?? uuid());
      return true;
    },
    [run],
  );
  const stop = useCallback(() => {
    abort.current?.abort();
    if (sid) void post(`/api/chat/sessions/${sid}/stop`).catch(() => {});
  }, [sid]);

  return { data: q.data, isLoading: q.isLoading && !!sid, error, pending, status, partial, livePlan, streaming, send, stop, clearError: () => setError(null) };
}
