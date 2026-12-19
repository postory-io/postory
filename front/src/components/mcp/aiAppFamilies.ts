import type { McpGrant } from "@/services/mcp";

import type { BrandKey } from "./aiClientBrands";
import { resolveAiClient } from "./resolveAiClient";

/**
 * Connected apps, one group per AI app ("if we connect the
 * same Claude twice, don't show it twice").
 *
 * The server says which family a grant belongs to (`app_family`, from the DCR
 * registration's name and redirect — `back/app/mcp/client_family.py`) and which
 * grants are older: superseded by a newer connection of the same app and idle
 * for 30 days (`services/mcp_grant_groups.py`). This module only arranges them.
 *
 * Labels say what can truly be told apart. claude.ai web, Claude Desktop and
 * the Claude mobile apps share one connector, and ChatGPT's surfaces share
 * one too: nothing the server receives separates them, so the label names all
 * three (`surfaces`) instead of guessing one.
 */
export interface AiAppFamily {
  brandKey: BrandKey;
  label: string;
  /** One connection serves the web, desktop and mobile apps alike. */
  surfaces?: boolean;
}

export const AI_APP_FAMILIES: Record<string, AiAppFamily> = {
  claude: { brandKey: "claude", label: "Claude", surfaces: true },
  claude_code: { brandKey: "claudeCode", label: "Claude Code" },
  chatgpt: { brandKey: "chatgpt", label: "ChatGPT", surfaces: true },
  codex: { brandKey: "codex", label: "Codex" },
  gemini: { brandKey: "gemini", label: "Gemini" },
  gemini_cli: { brandKey: "geminiCli", label: "Gemini CLI" },
  grok: { brandKey: "grok", label: "Grok" },
  cursor: { brandKey: "cursor", label: "Cursor" },
  vscode: { brandKey: "vscode", label: "VS Code" },
  windsurf: { brandKey: "windsurf", label: "Windsurf" },
  make: { brandKey: "make", label: "Make" },
  n8n: { brandKey: "n8n", label: "n8n" },
  zapier: { brandKey: "zapier", label: "Zapier" },
};

/** The same key the server's prune takes (`mcp_grant_groups.group_key`). */
export function groupKey(grant: Pick<McpGrant, "app_family" | "client_name">): string {
  const family = grant.app_family ?? "other";
  if (family !== "other") return family;
  return `other:${(grant.client_name ?? "").trim()}`;
}

export interface AiAppGroup {
  key: string;
  family: AiAppFamily;
  /** Shown first, most recently active first. */
  current: McpGrant[];
  /** Folded under "Older connections". */
  older: McpGrant[];
  /** The latest tool call across the group, or null when none ever called. */
  lastUsedAt: string | null;
}

const time = (iso: string | null | undefined) => (iso ? Date.parse(iso) || 0 : 0);

function latest(grant: McpGrant): number {
  return Math.max(time(grant.created_at), time(grant.last_used_at));
}

function familyFor(grant: McpGrant): AiAppFamily {
  const known = AI_APP_FAMILIES[grant.app_family ?? ""];
  if (known) return known;
  // An app the server does not know: its own name and, if the name matches a
  // brand we draw, that logo.
  const { brandKey, label } = resolveAiClient(grant.client_name);
  return { brandKey, label };
}

/** Group the list, most recently active app first. */
export function groupGrants(grants: McpGrant[]): AiAppGroup[] {
  const groups = new Map<string, AiAppGroup>();
  const ordered = [...grants].sort((a, b) => latest(b) - latest(a));
  for (const grant of ordered) {
    const key = groupKey(grant);
    let group = groups.get(key);
    if (!group) {
      group = { key, family: familyFor(grant), current: [], older: [], lastUsedAt: null };
      groups.set(key, group);
    }
    (grant.older ? group.older : group.current).push(grant);
    if (grant.last_used_at && time(grant.last_used_at) > time(group.lastUsedAt)) {
      group.lastUsedAt = grant.last_used_at;
    }
  }
  return [...groups.values()];
}
