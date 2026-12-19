import type { Metadata } from "next";

import { PRICED_TAG_SUMMARIES } from "@/content/api/editionDocs";
import { sharePreview } from "@/lib/shareCard";

import { DOCS_BASE, DOCS_SITE } from "./docsRoutes";

export const DOCS_TITLE = "Postory API documentation";

/** A docs page's metadata: its absolute title, one plain sentence, its canonical and the docs' share card. */
export function docsMetadata({
  path,
  title,
  description,
  index = true,
}: {
  /** The URL path, `/docs/api/quickstart`. */
  path: string;
  title: string;
  description: string;
  index?: boolean;
}): Metadata {
  const url = `${DOCS_SITE}${path}`;
  return {
    title: { absolute: title },
    description,
    alternates: { canonical: url },
    ...sharePreview({ title, description, url }),
    robots: { index, follow: true },
  };
}

/**
 * What each reference tag's page covers, in its search description. English
 * like every docs title; a tag the contract gains without a line here still
 * gets the plain fallback below (docsNav.test.ts asserts each tag has one).
 */
export const TAG_SUMMARIES: Record<string, string> = {
  Account: "Who the key acts for and what it may do, the user's emails and Telegram alerts, and a ticket to Postory support",
  Accounts: "List connected accounts on every network, set the default, read posting slots and disconnect an account",
  Archive: "Read and search saved posts and replies, their media and summary",
  Deliveries: "List, reschedule, cancel and remove scheduled and published deliveries",
  Drafts: "Create, edit, archive, restore, duplicate, share, schedule and publish drafts and threads",
  Feeds: "List, preview, add, change, check and remove the RSS feeds whose new articles become drafts",
  Generation: "Have Postory's AI write posts into drafts, read a run, and list the models",
  Images: "Quote and start an AI image, poll its result, and attach it to a draft part or the media library",
  Voices: "Make a character's voice with the user's connected ElevenLabs or MiniMax, its samples saved to the library",
  Videos: "Quote and start an AI video, poll its result, edit videos and audio, save them to the library or a draft",
  Imports: "Start, follow and cancel an account refresh",
  Instructions: "Read and change the AI instructions: how Postory writes posts, how its chat answers, and each account's own",
  Insights: "Post stats, performance, mentions, the account's post profile and its rebuild, and network rules",
  Media: "Upload media, attach it to drafts, set alt text, use the media library",
  Posts: "Draft, schedule, queue or publish a post in one call, answer replies, edit or delete a sent post on its network",
  Labels: "List, create, rename, recolour and delete the user's post labels (the app's tags)",
  "Elements": "List, read, create, change and delete the user's saved texts and images that @slug stands for",
  Skills: "List, read, create, change and delete the user's saved writing and image instructions",
  Sets: "List, make, change and delete the user's saved sets of accounts and setup a new post starts from",
  "Tool connectors": "List tool connectors (Notion, Canva…) and their activity, link to connect one, switch, rename or disconnect it",
  Webhooks: "Create, test, rotate and remove webhook endpoints and read their deliveries",
  ...PRICED_TAG_SUMMARIES,
};

/** A reference tag page's description: its own summary and endpoint count. */
export function tagDescription(tag: string, count: number): string {
  const summary = TAG_SUMMARIES[tag] ?? `The ${tag} endpoints of the Postory API`;
  return `${summary} — ${count} endpoint${count === 1 ? "" : "s"} with parameters, curl and answers.`;
}

/**
 * Home › API documentation › … . No "Docs" crumb: /docs has no page (404), and
 * a breadcrumb item must be a URL that resolves.
 */
export function docsBreadcrumbs(trail: { name: string; path: string }[]) {
  const items = [
    { name: "Home", item: DOCS_SITE },
    { name: "API documentation", item: `${DOCS_SITE}${DOCS_BASE}` },
    ...trail.map(({ name, path }) => ({ name, item: `${DOCS_SITE}${path}` })),
  ];
  return {
    "@type": "BreadcrumbList",
    itemListElement: items.map((crumb, i) => ({ "@type": "ListItem", position: i + 1, ...crumb })),
  };
}
