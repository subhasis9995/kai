import { useQuery } from '@tanstack/react-query';
import { get } from './client';

/** `GET /api/health/capabilities` (C-T3 / C-U8, src/kai/health_api.py): {tool_name: reason} for every
 * tool whose registration probe failed (ADR-008 D5 - never register a tool that cannot really perform
 * its action; let it degrade honestly instead). Settings > General renders this so the user sees "image
 * generation is not configured: ..." instead of the agent silently faking success. */
export interface Capabilities {
  degraded: Record<string, string>;
}

export const useCapabilities = () =>
  useQuery({ queryKey: ['capabilities'], queryFn: ({ signal }) => get<Capabilities>('/api/health/capabilities', signal) });
