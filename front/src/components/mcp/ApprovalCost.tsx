import type { McpApproval } from "@/services/mcpApproval";

/** What the deliveries under one approval cost: nothing is priced in this edition. */
export function ApprovalCost(props: { cost: McpApproval["cost"] | undefined; count: number; batch: boolean }): null {
  void props;
  return null;
}
