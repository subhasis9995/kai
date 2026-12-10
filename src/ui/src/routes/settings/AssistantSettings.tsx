import { useEffect, useState } from 'react';
import { errorMessage } from '@/api/client';
import { AVATAR_COLORS, useIdentity, useSetIdentity } from '@/api/uxHooks';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Input, Label, Select } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { ErrorState, Skeleton } from '@/components/ui/states';
import { useUi } from '@/store/ui';

const TONES: [string, string][] = [
  ['', 'Default'],
  ['concise', 'Concise'],
  ['warm', 'Warm'],
  ['formal', 'Formal'],
  ['playful', 'Playful'],
];
const AVATARS = ['🪁', '🦫', '🤖', '🧠', '🐝', '🦉', '🌱', '⚡'];

function TerseReplies() {
  const id = useIdentity();
  const set = useSetIdentity();
  const toast = useUi((s) => s.toast);
  if (!id.data) return null;
  return (
    <Card className="max-w-xl space-y-2">
      <CardTitle>Terse replies</CardTitle>
      <p className="text-xs text-muted">
        Strip filler words (articles, hedging, pleasantries) from replies before showing them. Unlike the Concise tone above, this always takes effect —
        it is applied to the text itself, not left to the model to follow.
      </p>
      <Switch
        checked={id.data.terse}
        disabled={set.isPending}
        onCheckedChange={(v) => set.mutate({ terse: v }, { onError: (e) => toast({ title: 'Could not change', body: errorMessage(e), kind: 'error' }) })}
        label="Make replies terse"
      />
    </Card>
  );
}

export function AssistantSettings() {
  const id = useIdentity();
  const set = useSetIdentity();
  const toast = useUi((s) => s.toast);
  const [f, setF] = useState({ name: '', tone: '', avatar: '', color: 'sky' });
  useEffect(() => {
    if (id.data) setF({ name: id.data.name, tone: id.data.tone, avatar: id.data.avatar, color: id.data.color });
  }, [id.data]);
  if (id.isLoading) return <Skeleton variant="card" count={2} />;
  if (id.error || !id.data) return <ErrorState error={id.error} retry={() => void id.refetch()} />;
  return (
    <div className="space-y-4">
      <Card className="max-w-xl space-y-3">
        <CardTitle>Your assistant</CardTitle>
        <p className="text-xs text-muted">
          Give it a name and a manner. This changes how it introduces itself and how it words replies; it never changes what it is allowed to do.
        </p>
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            set.mutate(f, {
              onSuccess: () => toast({ title: 'Saved', kind: 'info' }),
              onError: (er) => toast({ title: 'Could not save', body: errorMessage(er), kind: 'error' }),
            });
          }}
        >
          <div>
            <Label htmlFor="aname">Name</Label>
            <Input id="aname" value={f.name} maxLength={30} onChange={(e) => setF({ ...f, name: e.target.value })} />
          </div>
          <div>
            <Label htmlFor="atone">Tone</Label>
            <Select id="atone" value={TONES.some(([v]) => v === f.tone) ? f.tone : ''} onChange={(e) => setF({ ...f, tone: e.target.value })}>
              {TONES.map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </Select>
          </div>
          <fieldset>
            <legend className="mb-1 text-xs text-muted">Avatar</legend>
            <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label="Avatar">
              {AVATARS.map((a) => (
                <button
                  key={a}
                  type="button"
                  role="radio"
                  aria-checked={f.avatar === a}
                  aria-label={`Avatar ${a}`}
                  onClick={() => setF({ ...f, avatar: a })}
                  className={`grid h-9 w-9 cursor-pointer place-items-center rounded-full text-lg ${f.avatar === a ? 'ring-2 ring-accent' : 'border border-line'}`}
                >
                  {a}
                </button>
              ))}
            </div>
          </fieldset>
          <fieldset>
            <legend className="mb-1 text-xs text-muted">Colour</legend>
            <div className="flex gap-2" role="radiogroup" aria-label="Colour">
              {id.data.colors.map((c) => (
                <button
                  key={c}
                  type="button"
                  role="radio"
                  aria-checked={f.color === c}
                  aria-label={`Colour ${c}`}
                  onClick={() => setF({ ...f, color: c })}
                  className={`h-7 w-7 cursor-pointer rounded-full ${f.color === c ? 'ring-2 ring-accent ring-offset-2' : ''}`}
                  style={{ background: AVATAR_COLORS[c] }}
                />
              ))}
            </div>
          </fieldset>
          <Button type="submit" variant="primary" disabled={set.isPending || !f.name.trim()}>
            Save
          </Button>
        </form>
      </Card>
      <TerseReplies />
    </div>
  );
}
