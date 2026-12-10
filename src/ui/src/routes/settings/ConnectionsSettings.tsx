import { Collapsible } from '@/components/ui/collapsible';
import { GoogleCard, TasksSyncCard } from './ConnectorsSettings';
import { MailSettings } from './MailSettings';
import { McpSettings } from './McpSettings';

/** Everything Kai connects to: Google, mailboxes, and external tool servers (MCP). */
export function ConnectionsSettings() {
  return (
    <div className="space-y-4">
      <section aria-label="Accounts" className="space-y-4">
        <h3 className="text-sm font-semibold text-fg">Accounts</h3>
        <GoogleCard />
        <TasksSyncCard />
        <MailSettings />
      </section>
      <section aria-label="Tools (MCP)" className="space-y-2">
        <Collapsible title="Tools (MCP)" subtitle="External tool servers, and letting Claude Desktop use Kai" variant="card">
          <McpSettings />
        </Collapsible>
      </section>
    </div>
  );
}
