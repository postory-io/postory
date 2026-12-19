import {
  Cloud, KeyRound, Layers, Plug, Rss, ScrollText, SlidersHorizontal, SquareSlash, Webhook, type LucideIcon,
} from "lucide-react";

import { ChannelsIcon, ElementsIcon, McpIcon } from "@/components/layout/app-nav";
import { CLOUD_LINK_PAGE, PLAN_TABS } from "@/components/settings/editionTabs";

/* The Settings sections: the workspace's panel lists them, and the tab title
   names the open one ("Channels | Postory", AppDocumentTitle). */

/**
 * How a tab's content sits: `contained` — the narrow column the form tabs read
 * best in; `full` — the whole width beside the panel, for the tabs that hold
 * card grids and lists (Channels, MCP).
 */
export type SettingsTabLayout = "contained" | "full";

export interface SettingsTab {
  href: string;
  label: { id: string; defaultMessage: string };
  icon: LucideIcon | typeof McpIcon | typeof ChannelsIcon | typeof ElementsIcon;
  layout: SettingsTabLayout;
}

export const SETTINGS_TABS: SettingsTab[][] = [
  [
    { href: "/settings/general", label: { id: "settings.tabs.general", defaultMessage: "General" }, icon: SlidersHorizontal, layout: "contained" },
    // Channels (the old Accounts page) and MCP (the old /ai-apps) moved here
    // from the sidebar's Integrations section.
    { href: "/settings/channels", label: { id: "settings.tabs.channels", defaultMessage: "Channels" }, icon: ChannelsIcon, layout: "full" },
    // This copy's link to Postory Cloud: the open edition's alone.
    ...(CLOUD_LINK_PAGE ? [
      { href: "/settings/cloud", label: { id: "cloud_link.title", defaultMessage: "Postory Cloud" }, icon: Cloud, layout: "contained" },
    ] satisfies SettingsTab[] : []),
    { href: "/settings/ai-apps", label: { id: "mcp.manage.title", defaultMessage: "AI agents" }, icon: McpIcon, layout: "full" },
    { href: "/settings/ai-instructions", label: { id: "settings.tabs.ai_instructions", defaultMessage: "AI Instructions" }, icon: ScrollText, layout: "contained" },
    // Skills: saved instructions called by / in the chat.
    { href: "/settings/skills", label: { id: "settings.tabs.skills", defaultMessage: "Skills" }, icon: SquareSlash, layout: "full" },
    // Elements: saved names, colors and images put in the chat by @.
    { href: "/settings/elements", label: { id: "settings.tabs.elements", defaultMessage: "Elements" }, icon: ElementsIcon, layout: "full" },
    // Sets: saved accounts and setup a new post starts from.
    { href: "/settings/sets", label: { id: "settings.tabs.sets", defaultMessage: "Sets" }, icon: Layers, layout: "full" },
    // Connectors: the outside services the Postory Agent reads over MCP;
    // the code says toolConnectors, as "connectors" there means social channels.
    { href: "/settings/connectors", label: { id: "tool_connectors.title", defaultMessage: "Connectors" }, icon: Plug, layout: "full" },
    { href: "/settings/feeds", label: { id: "settings.tabs.feeds", defaultMessage: "Feeds" }, icon: Rss, layout: "contained" },
    { href: "/settings/api-keys", label: { id: "mcp.manage.api_keys", defaultMessage: "API keys" }, icon: KeyRound, layout: "contained" },
    { href: "/settings/webhooks", label: { id: "mcp.manage.webhooks", defaultMessage: "Webhooks" }, icon: Webhook, layout: "contained" },
  ],
  ...PLAN_TABS,
];

export const isSettingsTabOpen = (pathname: string | null, href: string) => pathname === href || !!pathname?.startsWith(`${href}/`);

/** A page under a tab that needs another width than the tab: the whole history is a wide table. */
const PAGE_LAYOUTS: Record<string, SettingsTabLayout> = { "/settings/usage-history/all": "full" };

/** The open page's layout: its own, else its tab's; a path no tab names (a legacy alias on its way out) stays contained. */
export const settingsLayout = (pathname: string | null): SettingsTabLayout =>
  (pathname ? PAGE_LAYOUTS[pathname] : undefined) ??
  SETTINGS_TABS.flat().find((tab) => isSettingsTabOpen(pathname, tab.href))?.layout ??
  "contained";
