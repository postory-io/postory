import type { MessageDescriptor } from "react-intl";

import { CONNECT_TAB_HREF } from "@/components/mcp/guide";
import { platformName } from "@/lib/platformNames";

import type { BandLoop } from "./bandMedia";
import type { BandFacts, BandMessage, BlockCta, BlockId, PanelArt, TileThumb } from "./board";

/**
 * Everything the start page's board can show, one entry per thing; `board.ts`
 * decides who sees what and where, the components how it looks. A launch is
 * ONE entry with the day it went live (`addedAt`: the "New" pill for 30 days,
 * the big tile for a user past setup) and, to advertise it, `pinUntil`: the
 * big tile for everyone past setup until that day.
 *
 * Every block can be closed, and a close lasts for good: when
 * the user has closed everything, the band is gone. To bring something to
 * everyone again, add it as a NEW entry with its own NEW `dismissKey` — no old
 * hide holds it, so it shows on its own (and can be closed in turn); never
 * reuse a key or reopen old hides. "Ask the agent" has one key for all its
 * cells: a `PANEL_TASKS` row with an `addedAt` later than the user's hide
 * brings the panel back.
 */

/** What a thing is: its eyebrow and its colour (setup and connect lime, try olive, new and news peach, ai sky). */
export type ItemKind = "setup" | "try" | "new" | "connect" | "ai" | "news";

export interface BoardItem {
  /** Its analytics entry_id, and what a test finds it by. */
  id: string;
  kind: ItemKind;
  /** Its analytics `block` (`start_band_viewed` / `start_band_clicked`), kept from the old band's rows. */
  block: BlockId;
  title: BandMessage;
  /** Its line as the big tile, which has room. */
  line: BandMessage;
  /** Its line as a small tile, two lines ending on a whole phrase; without, `line` (written to fit). */
  tileLine?: BandMessage;
  /** Its eyebrow when it wears no live "New"; without, its kind's. */
  eyebrow?: MessageDescriptor;
  /** The landing loop it shows: playing in the big tile, its poster in a small one. */
  media: BandLoop;
  /** A small tile's picture in place of the poster (a screenshot that would not read at that size). */
  thumb?: TileThumb;
  cta: BlockCta;
  /** Its visual as a cell of "Ask the agent" (a prompt item): what the message makes, real art only. */
  art?: PanelArt;
  /** Shown only to a user this is true for. */
  when?: (facts: BandFacts) => boolean;
  /** This user already does what it suggests: it goes. */
  done?: (facts: BandFacts) => boolean;
  /** The day it went live (YYYY-MM-DD). */
  addedAt?: string;
  /** It may be the big tile. */
  lead?: boolean;
  /** The big tile for everyone past setup until this day (YYYY-MM-DD). */
  pinUntil?: string;
  /** The key its Hide writes (`start_hidden_<key>`); without, it has no Hide. */
  dismissKey?: string;
  /** Keys written before that still hide it. */
  legacyKeys?: string[];
}

const CONNECT_CTA: BlockCta = {
  kind: "action",
  action: "connect_account",
  label: { id: "start.band.setup.connect.cta", defaultMessage: "Connect a channel" },
};

const DAY = 86_400_000;
/** "Create and schedule from ChatGPT or Claude" lapses this long after it first showed. */
export const AI_CONNECT_DAYS = 30;

const connected = (f: BandFacts) => f.setup?.account_connected === true;

/**
 * The catalogue, in the order the small tiles take (after the ones wearing a
 * live "New"): a second network, the AI app. What the agent makes is "Try
 * Postory"'s (`trySteps.ts`), never a tile beside it: its old "Plan your week",
 * "Turn a link into a thread" and "Plan next week" tiles went (
 */
export const CATALOG: readonly BoardItem[] = [
  {
    id: "add-network",
    kind: "connect",
    block: "new",
    title: { id: "start.band.add_network.title", defaultMessage: "Add another network" },
    // A tile only: its line is written to fit one.
    // Not "Write once…": that is the panel's "Write once for every network" (task a6).
    line: { id: "start.band.add_network.line", defaultMessage: "Connect one more channel and post to both." },
    media: "bento-calendar",
    cta: CONNECT_CTA,
    when: (f) => connected(f) && f.setup?.first_post === true && f.setup.connected_platforms?.length === 1,
    dismissKey: "add_network",
  },
  {
    id: "ai-connect",
    kind: "ai",
    block: "ai-connect",
    lead: true,
    title: { id: "start.band.ai.title", defaultMessage: "Create and schedule from ChatGPT or Claude" },
    line: { id: "start.band.ai.line", defaultMessage: "Connect once, then ask it for posts, images and videos, and to schedule them." },
    tileLine: { id: "start.band.ai.tile", defaultMessage: "Posts, images and videos from the chat you use." },
    media: "chatgpt",
    cta: { kind: "link", href: CONNECT_TAB_HREF, label: { id: "start.band.ai.cta", defaultMessage: "Connect an AI agent" } },
    when: (f) => {
      const firstShown = f.seen.get("ai_connect");
      return (
        f.verified &&
        f.setup?.first_post === true &&
        (firstShown === undefined || f.now - firstShown < AI_CONNECT_DAYS * DAY)
      );
    },
    done: (f) => f.setup?.ai_connected === true,
    dismissKey: "ai_connect",
  },
];

/** The big tile for a user who has not confirmed their email: nothing else can be done before it. */
export const VERIFY_ITEM: BoardItem = {
  id: "verify",
  kind: "setup",
  block: "setup",
  // Not the kind's "Get Postory ready": the checklist beside it is headed so.
  eyebrow: { id: "start.band.verify.eyebrow", defaultMessage: "Before you start" },
  title: { id: "start.band.verify.title", defaultMessage: "Confirm your email" },
  line: {
    id: "start.band.verify.line",
    defaultMessage: "Open the link we sent you (check spam too). Then connect a channel and post.",
  },
  media: "create",
  cta: {
    kind: "action",
    action: "resend_verification",
    label: { id: "start.band.verify.cta", defaultMessage: "Send the link again" },
  },
};

/** The verify tile once the address is known: named, and changeable where it may be. */
export const VERIFY_ADDRESS = {
  sentTo: {
    id: "start.band.verify.line_to",
    defaultMessage: "Open the link we sent to {email} (check spam too). Then connect a channel and post.",
    values: { email: "" },
  },
  title: { id: "start.band.verify.bounced.title", defaultMessage: "Check your email address" },
  line: {
    id: "start.band.verify.bounced.line",
    defaultMessage: "Our link to {email} bounced: that mailbox doesn’t exist.",
    values: { email: "" }, // `verifyLead` fills it
  },
  cta: {
    kind: "action",
    action: "change_email",
    label: { id: "start.band.verify.change.cta", defaultMessage: "Change email" },
  },
  alt: {
    kind: "action",
    action: "change_email",
    label: { id: "start.band.verify.change.alt", defaultMessage: "Wrong address?" },
  },
} satisfies Record<string, BandMessage | BlockCta>;

/** The connect step's words for a Google signup (they connect far less): the easy networks first. */
export const GOOGLE_CONNECT: { title: MessageDescriptor; line: MessageDescriptor } = {
  title: { id: "start.band.google.title", defaultMessage: "Connect your channel" },
  line: { id: "start.band.google.line", defaultMessage: "Threads or Bluesky connect in two taps. X works too." },
};

/**
 * "Write once for every network"'s own prompt, in place of the gallery's café
 * line: it names the user's own networks (the agent writes a version for each
 * network a message names; "each of my channels" names none), their news
 * selected for their own.
 */
const A6_TOPIC = { id: "start.band.task.a6.topic", defaultMessage: "my news" };
const a6Prompt = (f: BandFacts): BandMessage => ({
  id: "start.band.task.a6.prompt",
  defaultMessage: "Write a post for {networks} about my news",
  values: { networks: (f.setup?.connected_platforms ?? []).map((p) => platformName(p)) },
});

export interface PanelTask {
  id: string;
  title: MessageDescriptor;
  art: Extract<PanelArt, { result: string }>["result"];
  /** Its own words for this user, in place of the gallery task's (written for every user). */
  prompt?: (facts: BandFacts) => BandMessage;
  /** The part of `prompt` the user makes their own, selected on seed. */
  select?: MessageDescriptor;
  /** Shown only to a user this is true for. */
  when?: (facts: BandFacts) => boolean;
  /** The day it went live (YYYY-MM-DD): later than the user's hide of the panel, it brings the panel back. */
  addedAt?: string;
}

/**
 * "Ask the agent"'s fill: the agent tasks of "Made with Postory"
 * (`gallery/agentTasks.ts`), each with a cell title and the result it shows
 * (the gallery card's own visual), its prompt the gallery's unless it has its
 * own. Task a1 is left out: it is the plan items' own prompt; a2 ("Move
 * Thursday's post") fits only who has a Thursday post. They show once the user
 * has posted (before it, the first post is the panel's ask).
 */
export const PANEL_TASKS: readonly PanelTask[] = [
  {
    id: "a6",
    title: { id: "start.band.task.a6", defaultMessage: "Write once for every network" },
    art: "versions",
    prompt: a6Prompt,
    select: A6_TOPIC,
    when: (f) => (f.setup?.connected_platforms?.length ?? 0) >= 2,
  },
];

/** Newest first, the undated last; entries of the same day keep their place in the list. */
export function orderEntries<T extends { addedAt?: string }>(list: readonly T[]): T[] {
  return list
    .map((entry, index) => ({ entry, index }))
    .sort((a, b) => (b.entry.addedAt ?? "").localeCompare(a.entry.addedAt ?? "") || a.index - b.index)
    .map(({ entry }) => entry);
}
