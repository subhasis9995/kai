import { Pin, PinOff, Trash2, Pencil } from 'lucide-react';
import { useEffect, useState } from 'react';
import { errorMessage } from '@/api/client';
import { useMemory, useMemoryActions, useStyle, useStyleActions } from '@/api/hooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Dialog } from '@/components/ui/dialog';
import { Input, Select, Textarea } from '@/components/ui/input';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { Switch } from '@/components/ui/switch';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

const KINDS = ['fact', 'preference', 'habit', 'goal'];

export function MemoryPage() {
  const [q, setQ] = useState('');
  const [kind, setKind] = useState('');
  const mem = useMemory(q, kind);
  const act = useMemoryActions();
  const style = useStyle();
  const styleAct = useStyleActions();
  const toast = useUi((s) => s.toast);
  const [text, setText] = useState('');
  const [newKind, setNewKind] = useState('fact');
  const [styleText, setStyleText] = useState('');
  const [editing, setEditing] = useState<{ id: number; text: string } | null>(null);
  const [forget, setForget] = useState<{ id: number; text: string } | null>(null);
  useEffect(() => setStyleText(style.data?.text ?? ''), [style.data?.text]);
  const err = (e: unknown) => toast({ title: 'Action failed', body: errorMessage(e), kind: 'error' });

  return (
    <div className="space-y-4">
      <Card>
        <CardTitle>What Kai knows about you</CardTitle>
        <p className="mb-3 text-xs text-muted">Stored only on this PC. You can edit or forget anything.</p>
        <div className="mb-3 flex gap-2">
          <Input aria-label="Search memory" placeholder="Search memory…" value={q} onChange={(e) => setQ(e.target.value)} />
          <Select aria-label="Kind" className="w-40" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">all kinds</option>
            {KINDS.map((k) => (
              <option key={k}>{k}</option>
            ))}
          </Select>
        </div>
        {mem.isLoading ? (
          <Skeleton variant="line" count={4} />
        ) : mem.error ? (
          <ErrorState error={mem.error} />
        ) : mem.data?.memories.length === 0 ? (
          <Empty title="Nothing yet." hint="Kai learns from what you tell it in chat." />
        ) : (
          <ul>
            {mem.data?.memories.map((m) => (
              <li key={m.id} className="flex items-center gap-2 border-b border-line py-2 last:border-0">
                <span className={cn('flex-1', m.pinned && 'font-semibold')}>{m.text}</span>
                <Badge>{m.kind}</Badge>
                <Button size="sm" aria-label={m.pinned ? 'Unpin' : 'Pin'} onClick={() => act.pin.mutate({ id: m.id, value: !m.pinned }, { onError: err })}>
                  {m.pinned ? <PinOff size={13} /> : <Pin size={13} />}
                </Button>
                <Button size="sm" aria-label="Edit" onClick={() => setEditing({ id: m.id, text: m.text })}>
                  <Pencil size={13} />
                </Button>
                <Button size="sm" variant="danger" aria-label="Forget" onClick={() => setForget({ id: m.id, text: m.text })}>
                  <Trash2 size={13} />
                </Button>
              </li>
            ))}
          </ul>
        )}
        <form
          className="mt-3 flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            act.add.mutate({ text, kind: newKind }, { onSuccess: () => setText(''), onError: err });
          }}
        >
          <Input aria-label="Add a memory" placeholder="Add something to remember (e.g. User prefers vegetarian food)" value={text} onChange={(e) => setText(e.target.value)} />
          <Select aria-label="New memory kind" className="w-36" value={newKind} onChange={(e) => setNewKind(e.target.value)}>
            {KINDS.map((k) => (
              <option key={k}>{k}</option>
            ))}
          </Select>
          <Button type="submit" variant="primary" disabled={!text.trim() || act.add.isPending}>
            Add
          </Button>
        </form>
      </Card>

      <Card>
        <CardTitle>Style</CardTitle>
        <p className="mb-2 text-xs text-muted">How you like answers. Rewritten weekly from your messages unless you edit it (editing locks it).</p>
        <Textarea aria-label="Style" rows={4} maxLength={800} value={styleText} onChange={(e) => setStyleText(e.target.value)} />
        <div className="mt-2 flex items-center gap-4">
          <Button variant="primary" onClick={() => styleAct.save.mutate(styleText, { onSuccess: () => toast({ title: 'Style saved', kind: 'success' }), onError: err })}>
            Save
          </Button>
          <Switch checked={!!style.data?.locked} onCheckedChange={(v) => styleAct.lock.mutate(v, { onError: err })} label="Lock (do not rewrite automatically)" />
        </div>
      </Card>

      <Card>
        <Switch checked={!!mem.data?.share_claude} onCheckedChange={(v) => act.share.mutate(v, { onError: err })} label="Share memory with Claude" />
        <p className="mt-1 text-xs text-muted">Off by default: memory and style stay on this PC. When on, relevant memories are included in requests to Claude for harder questions.</p>
      </Card>

      <Dialog open={!!editing} onOpenChange={(o) => !o && setEditing(null)} title="Edit memory">
        <Textarea aria-label="Memory text" rows={3} value={editing?.text ?? ''} onChange={(e) => setEditing((s) => (s ? { ...s, text: e.target.value } : s))} />
        <div className="mt-3 flex justify-end gap-2">
          <Button onClick={() => setEditing(null)}>Cancel</Button>
          <Button variant="primary" onClick={() => editing && act.edit.mutate(editing, { onSuccess: () => setEditing(null), onError: err })}>
            Save
          </Button>
        </div>
      </Dialog>
      <Dialog open={!!forget} onOpenChange={(o) => !o && setForget(null)} title="Forget this for good?" description={forget?.text}>
        <div className="mt-2 flex justify-end gap-2">
          <Button onClick={() => setForget(null)}>Cancel</Button>
          <Button variant="danger" onClick={() => forget && act.forget.mutate(forget.id, { onSuccess: () => setForget(null), onError: err })}>
            Forget
          </Button>
        </div>
      </Dialog>
    </div>
  );
}
