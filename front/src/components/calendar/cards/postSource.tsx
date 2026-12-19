"use client";
import type { ReactNode } from "react";
import { KeyRound, Repeat, Rss } from "lucide-react";
import type { IntlShape } from "react-intl";
import { AiClientLogo } from "@/components/mcp/AiClientLogo";
import { BRANDS, type BrandKey } from "@/components/mcp/aiClientBrands";
import { kindFromCreatedVia, resolveClient } from "@/components/mcp/clientIdentity";
import { isAgentWrite } from "@/lib/provenance";
import type { CalendarPostItem } from "@/types/calendar";

/**
 * Who wrote a post, as a calendar card names it. `agent` is Postory's own
 * Studio (`chat`) and its sessions; `ai_app` an MCP client (its approved
 * brand, `aiClientBrands.ts`); then an API key, a repeating series' copy and
 * an RSS draft; `manual` the user at the web (`web`, a `duplicate` they made,
 * or no provenance): "You", with the P on a near-white with a whisper of
 * green.
 */
export type PostSourceKind = "agent" | "ai_app" | "api" | "repeat" | "rss" | "manual";

/** A card header's fill and the ink on it. */
export interface SourceTint {
  background: string;
  color: string;
}

export interface PostSource {
  kind: PostSourceKind;
  icon: ReactNode;
  /** The strip's words ("Claude", "API key · n8n"). */
  short: string;
  /**
   * The tooltip's words: the exact client — its brand, and its own label
   * where that says more ("Claude Code", "Claude · claude-ai (desktop)",
   * "API key · n8n", "Postory agent (Studio)", "RSS · <feed>"), or "An AI app".
   */
  full: string;
  /** An AI app's brand, for the header's tint. */
  brandKey?: BrandKey;
  /** The card header's fill and ink (`sourceTint`). */
  tint: SourceTint;
}

type SourceFields = Pick<CalendarPostItem, "createdVia" | "clientKind" | "clientLabel">;

/** The Studio and its sessions: Postory's agent wrote it. */
const AGENT_SOURCES = new Set(["chat", "session"]);
/** The user's own writes: the web composer and a duplicate they made (`services/posts/crud.py` `CREATED_VIA`). */
const MANUAL_SOURCES = new Set(["web", "duplicate"]);

/**
 * Each kind's header: Postory's lime for its agent, an AI app's own brand
 * colour (`Brand.tint`, else its saturated tile; an unknown app the theme's
 * ink), and a calm pastel each for API, RSS and Repeat; the user's own posts
 * read "You" on their own near-white (`--source-manual`).
 */
const TINTS: Record<Exclude<PostSourceKind, "ai_app">, SourceTint> = {
  agent: { background: "var(--spot)", color: "var(--spot-ink)" },
  api: { background: "var(--surface-lavender)", color: "var(--surface-lavender-foreground)" },
  rss: { background: "var(--surface-sage)", color: "var(--surface-sage-foreground)" },
  repeat: { background: "var(--surface-mint)", color: "var(--surface-mint-foreground)" },
  manual: { background: "var(--source-manual)", color: "var(--source-manual-ink)" },
};

function brandTint(brandKey: BrandKey): SourceTint {
  if (brandKey === "mcp") return { background: "var(--ink)", color: "var(--background)" };
  const brand = BRANDS[brandKey];
  const { bg, fg } = brand.tint ?? brand.active;
  return { background: bg, color: fg };
}

/**
 * The source of a row, read only from its structured fields.
 * `withAgent` adds Postory's own agent and the user's own posts, which the
 * calendar card names and the older meta-row badge (`PostSourceBadge`) does
 * not; a `created_via` it does not know is null.
 */
export function resolvePostSource(
  item: SourceFields,
  intl: IntlShape,
  { withAgent = true, iconSize = "size-3" }: { withAgent?: boolean; iconSize?: string } = {},
): PostSource | null {
  const via = item.createdVia;
  if (withAgent && via && AGENT_SOURCES.has(via)) {
    const short = intl.formatMessage({ id: "calendar.card.source_agent", defaultMessage: "Agent" });
    const full =
      via === "chat"
        ? intl.formatMessage({ id: "calendar.card.source_agent_studio", defaultMessage: "Postory agent (Studio)" })
        : intl.formatMessage({ id: "calendar.card.source_agent_session", defaultMessage: "Postory agent (session)" });
    return { kind: "agent", icon: null, short, full, tint: TINTS.agent };
  }
  if (withAgent && (via == null || MANUAL_SOURCES.has(via))) {
    return {
      kind: "manual",
      icon: null,
      short: intl.formatMessage({ id: "calendar.card.source_manual", defaultMessage: "You" }),
      full: intl.formatMessage({ id: "calendar.card.source_manual_tooltip", defaultMessage: "Added by you" }),
      tint: TINTS.manual,
    };
  }
  if (via === "repeat") {
    return {
      kind: "repeat",
      icon: <Repeat className={`${iconSize} shrink-0`} aria-hidden />,
      short: intl.formatMessage({ id: "calendar.source.repeat", defaultMessage: "Repeat" }),
      full: intl.formatMessage({
        id: "calendar.source.repeat_tooltip",
        defaultMessage: "A copy made by a repeating post",
      }),
      tint: TINTS.repeat,
    };
  }
  if (via === "rss") {
    return {
      kind: "rss",
      icon: <Rss className={`${iconSize} shrink-0`} aria-hidden />,
      short: intl.formatMessage({ id: "calendar.source.rss", defaultMessage: "RSS" }),
      full: item.clientLabel?.trim()
        ? intl.formatMessage({ id: "calendar.source.rss_named", defaultMessage: "RSS · {feed}" }, { feed: item.clientLabel.trim() })
        : intl.formatMessage({
            id: "calendar.source.rss_tooltip",
            defaultMessage: "Drafted from an RSS feed",
          }),
      tint: TINTS.rss,
    };
  }
  if (!isAgentWrite(via)) return null;
  // The chip's resolution: the grant's kind, else what created_via proves.
  const kind = item.clientKind ?? kindFromCreatedVia(via);
  const client = resolveClient({ kind, label: item.clientLabel }, intl, "");
  const own = item.clientLabel?.trim() ?? "";
  // The brand, then the client's own name where it says more than the brand.
  const full = !client.label
    ? intl.formatMessage({ id: "calendar.source.ai_app_unknown", defaultMessage: "An AI agent" })
    : kind !== "api_key" && client.known && own && own.toLowerCase() !== client.label.toLowerCase()
      ? `${client.label} · ${own}`
      : client.label;
  if (kind === "api_key") {
    return {
      kind: "api",
      icon: <KeyRound className={`${iconSize} shrink-0`} aria-hidden />,
      short: intl.formatMessage({ id: "calendar.source.api", defaultMessage: "API" }),
      full,
      tint: TINTS.api,
    };
  }
  return {
    kind: "ai_app",
    icon: <AiClientLogo brandKey={client.brandKey} size="xs" />,
    short: client.label || intl.formatMessage({ id: "calendar.source.ai_app", defaultMessage: "AI agent" }),
    full,
    brandKey: client.brandKey,
    tint: brandTint(client.brandKey),
  };
}
