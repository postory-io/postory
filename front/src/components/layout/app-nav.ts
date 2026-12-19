import { CalendarCheck, ChartLine, Images, Settings } from "lucide-react";
import { MdAlternateEmail, PiPenNibStraightLight, PiUsers, VscMcp } from "@/components/ui/reactIconsSubset";
import type { IconBaseProps } from "react-icons/lib";
import { createElement } from "react";
import type { MessageDescriptor } from "react-intl";

import { BILLING_NAV } from "@/components/layout/billingNav";

export type NavItem = {
  /** Stable key for React keys, matching and tests — never shown. */
  href: string;
  /** Formatted at render (`intl.formatMessage(item.label)`). */
  label: MessageDescriptor;
  icon: React.ComponentType<{ className?: string; strokeWidth?: number }>;
  /** Override for rows whose href is only one of several paths they stand for. */
  isActiveFor?: (pathname: string) => boolean;
};

/**
 * The app's one MCP icon: VS Code's MCP mark (`VscMcp`, —
 * it replaced the lucide Plug and the Simple Icons MCP logo everywhere). The
 * sidebars pass `strokeWidth` for their Lucide line icons; on this filled mark
 * that turns on an outline and thickens it, so the outline is forced off here.
 * Use it wherever a Lucide icon slot shows MCP.
 */
export function McpIcon(props: IconBaseProps) {
  return createElement(VscMcp, { ...props, strokeWidth: 0 });
}

/**
 * The app's one Channels icon: Phosphor's `PiUsers` (— it
 * replaced the lucide Share2 on the rail and the Settings tab). A filled mark,
 * so the sidebars' Lucide `strokeWidth` is forced off as on McpIcon.
 */
export function ChannelsIcon(props: IconBaseProps) {
  return createElement(PiUsers, { ...props, strokeWidth: 0 });
}

/**
 * AI Studio's icon: the pen nib the site's products menu draws for AI Post
 * Studio. A filled mark, so `strokeWidth` is forced off.
 */
export function AiStudioIcon(props: IconBaseProps) {
  return createElement(PiPenNibStraightLight, { ...props, strokeWidth: 0 });
}

/**
 * The app's one Elements icon: Material's `MdAlternateEmail`, an @ — the sign
 * that calls an element in chat (it replaced Brand kit's SwatchBook).
 * A filled mark, so `strokeWidth` is forced off.
 */
export function ElementsIcon(props: IconBaseProps) {
  return createElement(MdAlternateEmail, { ...props, strokeWidth: 0 });
}

/** The paths the Channels rail item stands for (Settings does not light on them). */
function isChannelsPath(p: string): boolean {
  return p === "/settings/channels" || p.startsWith("/settings/channels/") || p.startsWith("/accounts/");
}

/**
 * The compact rail's main items, top to bottom: an icon over its label, no
 * section headings. Channels is a
 * rail item again, right after Analytics; it opens the
 * Settings → Channels page. MCP stays a Settings tab only.
 *
 * Labels are message descriptors, formatted where they render, so the arrays
 * stay plain data. Kept in its own module so the arrays stay testable and
 * AppSidebar stays under the 500-line file limit.
 */
export const APP_NAV: NavItem[] = [
  // AI Studio: the agent's start page, where a new chat begins (
  // was Home). Lit on /app itself only — a chat (`/studio/<id>`) is not this
  // page, and the chat panel shows which it is.
  {
    href: "/app",
    label: { id: "nav.home", defaultMessage: "AI Studio" },
    icon: AiStudioIcon,
    isActiveFor: (p) => p === "/app",
  },
  { href: "/calendar", label: { id: "nav.calendar", defaultMessage: "Calendar" }, icon: CalendarCheck },
  { href: "/media-library", label: { id: "nav.media_library", defaultMessage: "Media" }, icon: Images },
  { href: "/analytics", label: { id: "nav.analytics", defaultMessage: "Analytics" }, icon: ChartLine },
  // Channels: the Settings → Channels page, and every /accounts/* page (one
  // channel's page, its data, the connect callbacks) — all of them channels.
  {
    href: "/settings/channels",
    label: { id: "nav.channels", defaultMessage: "Channels" },
    icon: ChannelsIcon,
    isActiveFor: isChannelsPath,
  },
];

/** Billing, at the foot of the rail right above Settings, where the edition sells (`billingNav`). */
export { BILLING_NAV };

/**
 * Settings, pinned at the foot of the rail, above the account menu. Every
 * Settings tab lights it except Channels and Billing (where there is one),
 * which light their own rail items, as do the /accounts/* channel pages.
 */
export const SETTINGS_NAV: NavItem = {
  href: "/settings/general",
  label: { id: "nav.settings", defaultMessage: "Settings" },
  icon: Settings,
  isActiveFor: (p) => p.startsWith("/settings") && !isChannelsPath(p) && !BILLING_NAV?.isActiveFor?.(p),
};

/**
 * The rail's width (the page column's `md:ml-[92px]` in AppShell matches it).
 */
export const RAIL_WIDTH_CLASS = "md:w-[92px]";

/** Whether `item` is the page `pathname` shows. */
export function isNavItemActive(item: NavItem, pathname: string | null): boolean {
  if (!pathname) return false;
  if (item.isActiveFor) return item.isActiveFor(pathname);
  return pathname === item.href || pathname.startsWith(item.href + "/");
}
