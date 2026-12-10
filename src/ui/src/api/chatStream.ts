import { ApiError } from './client';
import type { ChatMessage } from './schema';

export type ChatEvent =
  | { type: 'user'; message: ChatMessage }
  | { type: 'status'; text: string }
  | { type: 'plan'; work: { source: string; id: string | number } }   // a planned turn: the steps card to show while it runs
  | { type: 'delta'; text: string }
  | { type: 'final'; message: ChatMessage };

/** POST a message and read the NDJSON stream. Aborting keeps the partial reply on the server (it saves "(stopped)"). */
export async function streamChat(
  sid: string,
  text: string,
  clientId: string,
  onEvent: (e: ChatEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`/api/chat/sessions/${encodeURIComponent(sid)}/messages`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text, client_id: clientId }),
    credentials: 'same-origin',
    signal,
  });
  if (!res.ok || !res.body) throw new ApiError(`Could not send (HTTP ${res.status})`, res.status);
  await readNdjson(res.body, onEvent);
}

/** Re-attach to the reply that is still being written for this chat (the turn runs on the server, detached from any page). */
export async function reattachChat(sid: string, onEvent: (e: ChatEvent) => void, signal?: AbortSignal): Promise<void> {
  const res = await fetch(`/api/chat/sessions/${encodeURIComponent(sid)}/stream`, { credentials: 'same-origin', signal });
  if (!res.ok || !res.body) return;
  await readNdjson(res.body, onEvent);
}

async function readNdjson(body: ReadableStream<Uint8Array>, onEvent: (e: ChatEvent) => void): Promise<void> {
  const reader = body.getReader();
  const dec = new TextDecoder();
  let buf = '';
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i: number;
      while ((i = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, i).trim();
        buf = buf.slice(i + 1);
        if (line) onEvent(JSON.parse(line) as ChatEvent);
      }
    }
    if (buf.trim()) onEvent(JSON.parse(buf) as ChatEvent);
  } finally {
    // release the connection even when the consumer throws or aborts mid-stream
    reader.cancel().catch(() => undefined);
  }
}
