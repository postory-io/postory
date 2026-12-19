/**
 * The docs site's pages and names, without the contract: what client
 * components import (the contract, 330 KB, stays on the server: `docsNav.ts`).
 * Pure, server-safe.
 */
import type { MessageDescriptor } from "react-intl";

import { SITE_URL } from "@/edition/site";

// Plain descriptors, not react-intl's defineMessages: the server pages read
// them for their English titles, and defineMessages is client-only there.

export const DOCS_BASE = "/docs/api";
export const DOCS_SITE = SITE_URL;

/** The hand-written pages, in reading order. */
export const GUIDE_PAGES = [
  "overview",
  "quickstart",
  "authentication",
  "idempotency",
  "post-modes",
  "errors",
  "rate-limits",
  "webhooks",
  "reference",
] as const;

export type DocsPageKey = (typeof GUIDE_PAGES)[number];
export type DocsGroupKey = "start" | "guides" | "reference";

export const GROUP_OF: Record<DocsPageKey, DocsGroupKey> = {
  overview: "start",
  quickstart: "start",
  authentication: "start",
  idempotency: "start",
  "post-modes": "start",
  errors: "guides",
  "rate-limits": "guides",
  webhooks: "guides",
  reference: "reference",
};

/** Page and group names: the sidebar, each H1, prev/next — and, English, the metadata titles. */
export const PAGE_LABELS: Record<DocsPageKey, MessageDescriptor> = {
  overview: { id: "docs_api.overview", defaultMessage: "Overview" },
  quickstart: { id: "docs_api.quickstart", defaultMessage: "Quickstart" },
  authentication: { id: "docs_api.auth", defaultMessage: "Authentication" },
  idempotency: { id: "docs_api.idempotency", defaultMessage: "Idempotency" },
  "post-modes": { id: "docs_api.modes", defaultMessage: "Post modes" },
  errors: { id: "docs_api.errors", defaultMessage: "Errors" },
  "rate-limits": { id: "docs_api.rate_limits", defaultMessage: "Rate limits" },
  webhooks: { id: "docs_api.webhooks", defaultMessage: "Webhooks" },
  reference: { id: "docs_api.reference", defaultMessage: "API reference" },
};

export const GROUP_LABELS: Record<DocsGroupKey, MessageDescriptor> = {
  start: { id: "docs_api.group_start", defaultMessage: "Getting started" },
  guides: { id: "docs_api.group_guides", defaultMessage: "Guides" },
  reference: { id: "docs_api.group_reference", defaultMessage: "API reference" },
};

/** The contract's tags, named for readers; a tag missing here shows as the contract names it. */
export const TAG_LABELS: Record<string, MessageDescriptor> = {
  Account: { id: "docs_api.tag_account", defaultMessage: "Account" },
  Accounts: { id: "docs_api.tag_accounts", defaultMessage: "Social accounts" },
  Archive: { id: "docs_api.tag_archive", defaultMessage: "Archive" },
  "Elements": { id: "docs_api.tag_elements", defaultMessage: "Elements" },
  Deliveries: { id: "docs_api.tag_deliveries", defaultMessage: "Deliveries" },
  Drafts: { id: "docs_api.tag_drafts", defaultMessage: "Drafts" },
  Feeds: { id: "docs_api.tag_feeds", defaultMessage: "RSS feeds" },
  Generation: { id: "docs_api.tag_generation", defaultMessage: "AI post generation" },
  Imports: { id: "docs_api.tag_imports", defaultMessage: "Imports" },
  Insights: { id: "docs_api.tag_insights", defaultMessage: "Insights" },
  Instructions: { id: "docs_api.tag_instructions", defaultMessage: "AI instructions" },
  Labels: { id: "docs_api.tag_labels", defaultMessage: "Post labels" },
  Media: { id: "docs_api.tag_media", defaultMessage: "Media" },
  Posts: { id: "docs_api.tag_posts", defaultMessage: "Posts" },
  Sets: { id: "docs_api.tag_sets", defaultMessage: "Sets" },
  Skills: { id: "docs_api.tag_skills", defaultMessage: "Skills" },
  Voices: { id: "docs_api.tag_voices", defaultMessage: "Voices" },
  "Tool connectors": { id: "docs_api.tag_tool_connectors", defaultMessage: "Tool connectors" },
  // Not the guide's name: the guide page is "Webhooks", these are the calls that manage endpoints.
  Webhooks: { id: "docs_api.tag_webhooks", defaultMessage: "Webhook endpoints" },
};

/** A tag's English name (metadata, the server's titles). */
export function tagNameEn(tag: string): string {
  return String(TAG_LABELS[tag]?.defaultMessage ?? tag);
}

/** `Accounts` → `accounts`: the reference page's last path segment. */
export function tagSlug(tag: string): string {
  return tag.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
}

export function pageHref(key: DocsPageKey): string {
  return key === "overview" ? DOCS_BASE : `${DOCS_BASE}/${key}`;
}

export function tagHref(tag: string): string {
  return `${DOCS_BASE}/reference/${tagSlug(tag)}`;
}

/** `post.published` → `event-post-published`, the anchor of its section. */
export function webhookEventAnchor(name: string): string {
  return `event-${name.replace(/\./g, "-")}`;
}

/** One sidebar link: a hand-written page (`page`) or a reference tag (`tag`). */
export type DocsNavItem = { href: string; page?: DocsPageKey; tag?: string };
export type DocsNavGroup = { group: DocsGroupKey; items: DocsNavItem[] };
