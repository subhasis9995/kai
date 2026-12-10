import { AssistantSettings } from './AssistantSettings';
import { GeneralSettings } from './GeneralSettings';
import { NotificationsSettings } from './NotificationsSettings';
import { ProfileSettings } from './ProfileSettings';

function Block({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section aria-label={title} className="space-y-3">
      <h3 className="text-sm font-semibold text-fg">{title}</h3>
      {children}
    </section>
  );
}

/** You: who you are, how your assistant looks and talks, how the app looks and starts, and how alerts reach you. */
export function YouSettings() {
  return (
    <div className="space-y-8">
      <Block title="About you">
        <ProfileSettings />
      </Block>
      <Block title="Your assistant">
        <AssistantSettings />
      </Block>
      <Block title="Look & start">
        <GeneralSettings />
      </Block>
      <Block title="Notifications">
        <NotificationsSettings />
      </Block>
    </div>
  );
}
