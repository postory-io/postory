import type { McpActivityEvent } from "@/services/mcp";

/** What an AI agent's call cost, on its activity row: nothing is priced in this edition. */
export function ActivityCredits(props: { metadata: McpActivityEvent["metadata"] }): null {
  void props;
  return null;
}
