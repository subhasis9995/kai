import { useEffect, useState } from 'react';
import { errorMessage } from '@/api/client';
import { useProfile, useProfileOptions, useSaveProfile } from '@/api/hooks';
import type { Profile } from '@/api/schema';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input, Label, Select } from '@/components/ui/input';
import { ErrorState, Skeleton } from '@/components/ui/states';
import { useUi } from '@/store/ui';

const csv = (s: string) => s.split(',').map((x) => x.trim()).filter(Boolean);

export function ProfileSettings() {
  const prof = useProfile();
  const opts = useProfileOptions();
  const save = useSaveProfile();
  const toast = useUi((s) => s.toast);
  const [f, setF] = useState<Profile | null>(null);
  const [interests, setInterests] = useState('');
  const [topics, setTopics] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    if (prof.data) {
      setF(prof.data);
      setInterests(prof.data.interests.join(', '));
      setTopics(prof.data.topics.join(', '));
    }
  }, [prof.data]);
  if (prof.isLoading || opts.isLoading) return <Skeleton variant="card" count={2} />;
  if (prof.error || !f || !opts.data) return <ErrorState error={prof.error ?? opts.error} retry={() => void prof.refetch()} />;
  const set = <K extends keyof Profile>(k: K, v: Profile[K]) => setF({ ...f, [k]: v });
  const langs = opts.data.languages;
  return (
    <Card>
      <form
        className="grid max-w-2xl gap-3 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          setError('');
          save.mutate({ ...f, interests: csv(interests), topics: csv(topics) }, { onSuccess: () => toast({ title: 'Profile saved', kind: 'success' }), onError: (er) => setError(errorMessage(er)) });
        }}
      >
        <div><Label htmlFor="p-name">Your name</Label><Input id="p-name" value={f.name} onChange={(e) => set('name', e.target.value)} /></div>
        <div><Label htmlFor="p-city">City / locality</Label><Input id="p-city" placeholder="e.g. Kolkata" value={f.city} onChange={(e) => set('city', e.target.value)} /></div>
        <div><Label htmlFor="p-state">State</Label><Input id="p-state" value={f.state} onChange={(e) => set('state', e.target.value)} /></div>
        <div><Label htmlFor="p-country">Country</Label><Input id="p-country" value={f.country} onChange={(e) => set('country', e.target.value)} /></div>
        <div>
          <Label htmlFor="p-tz">Time zone</Label>
          <Select id="p-tz" value={f.timezone} onChange={(e) => set('timezone', e.target.value)}>
            {opts.data.timezones.map((t) => <option key={t}>{t}</option>)}
          </Select>
        </div>
        <div><Label htmlFor="p-time">Briefing time (24h)</Label><Input id="p-time" placeholder="07:30" value={f.brief_time} onChange={(e) => set('brief_time', e.target.value)} /></div>
        <fieldset className="sm:col-span-2">
          <legend className="mb-1 text-xs text-muted">Languages I may use</legend>
          <div className="flex gap-4">
            {Object.entries(langs).map(([k, name]) => (
              <label key={k} className="flex items-center gap-1.5 text-sm">
                <input type="checkbox" checked={f.languages.includes(k)} onChange={(e) => set('languages', e.target.checked ? [...f.languages, k] : f.languages.filter((x) => x !== k))} /> {name}
              </label>
            ))}
          </div>
        </fieldset>
        <div>
          <Label htmlFor="p-bl">Briefing language</Label>
          <Select id="p-bl" value={f.brief_language} onChange={(e) => set('brief_language', e.target.value)}>
            {Object.entries(langs).map(([k, name]) => <option key={k} value={k}>{name}</option>)}
          </Select>
        </div>
        <div>
          <Label htmlFor="p-tone">Briefing tone</Label>
          <Select id="p-tone" value={f.tone} onChange={(e) => set('tone', e.target.value)}>
            {opts.data.tones.map((t) => <option key={t}>{t}</option>)}
          </Select>
          <p className="mt-1 text-xs text-muted">For your daily briefing and ideas. How chat replies sound is set under Assistant &gt; Tone.</p>
        </div>
        <div className="sm:col-span-2"><Label htmlFor="p-int">Interests (comma separated)</Label><Input id="p-int" placeholder="AI, cricket, travel" value={interests} onChange={(e) => setInterests(e.target.value)} /></div>
        <div className="sm:col-span-2"><Label htmlFor="p-top">News topics (comma separated)</Label><Input id="p-top" placeholder="local, politics, business, tech, ai" value={topics} onChange={(e) => setTopics(e.target.value)} /></div>
        <div className="flex items-center gap-3 sm:col-span-2">
          <Button type="submit" variant="primary" disabled={save.isPending}>Save profile</Button>
          {error && <span role="alert" className="text-sm text-bad">{error}</span>}
        </div>
      </form>
    </Card>
  );
}
