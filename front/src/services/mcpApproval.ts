import { apiRequest } from "./api";
import type { components } from "@/types/api.generated";

export type McpApproval = components["schemas"]["McpApprovalResponse"];

export function getMcpApproval(proposalId: string): Promise<McpApproval> {
  return apiRequest<McpApproval>(`/api/mcp/approvals/${encodeURIComponent(proposalId)}`);
}

export function decideMcpApproval(proposalId: string, allow: boolean): Promise<McpApproval> {
  return apiRequest<McpApproval>(`/api/mcp/approvals/${encodeURIComponent(proposalId)}/decision`, {
    method: "POST", body: { allow },
  });
}
