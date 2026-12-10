import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { CardTitle } from '@/components/ui/card';
import { LessonsPage, SkillsPage } from '@/routes/Library';
import { MemoryPage } from '@/routes/Memory';
import { EntitiesPanel, FeedbackPanel, HealthPanel, LessonsPanel, PreferencesPanel, RankPanel } from './BrainSettings';

/** One home for what Kai knows: how the brain is doing, the facts it remembers, what it learned, and its skills. */
export function BrainMemorySettings() {
  return (
    <Tabs defaultValue="overview">
      <TabsList aria-label="Brain and memory sections" className="mb-3">
        <TabsTrigger value="overview">Overview</TabsTrigger>
        <TabsTrigger value="memories">Memories</TabsTrigger>
        <TabsTrigger value="learned">Learned</TabsTrigger>
        <TabsTrigger value="skills">Skills</TabsTrigger>
      </TabsList>
      <TabsContent value="overview" className="space-y-4">
        <HealthPanel />
        <RankPanel />
      </TabsContent>
      <TabsContent value="memories">
        <MemoryPage />
      </TabsContent>
      <TabsContent value="learned" className="space-y-4">
        <LessonsPanel />
        <section aria-label="Lessons from finished tasks" className="space-y-2">
          <CardTitle>Lessons from finished tasks</CardTitle>
          <LessonsPage />
        </section>
        <FeedbackPanel />
        <PreferencesPanel />
        <EntitiesPanel />
      </TabsContent>
      <TabsContent value="skills">
        <SkillsPage />
      </TabsContent>
    </Tabs>
  );
}
