import type { IntlShape, MessageDescriptor } from "react-intl";

import { AGENT_TASKS } from "@/components/start/gallery/agentTasks";
import type { GalleryPlatform } from "@/components/start/gallery/galleryData";

import type { BandLoop } from "./bandMedia";
import {
  CATALOG,
  GOOGLE_CONNECT,
  orderEntries,
  PANEL_TASKS,
  VERIFY_ADDRESS,
  VERIFY_ITEM,
  type BoardItem,
  type ItemKind,
  type PanelTask,
} from "./catalog";
import {
  setupProgress,
  setupSteps,
  STEP_TEXT,
  stepCta,
  VOICE_BLOCKED_LINE,
  VOICE_READY_LINE,
  type HomeSetup,
  type SetupStep,
  type SetupStepId,
} from "./setupSteps";
import { strips } from "./strips";
import { tryProgress, type TryProgress } from "./trySteps";

/**
 * The start page's board under the composer: slim strips on top, then ONE
 * section of three forms — a big lead tile, a list panel (the setup checklist
 * or messages for the agent) and 2–4 small tiles —
 * chosen by `pickBoard`, a pure function of what we know about the user
 * (`BandFacts`). What can show is `catalog.ts`; how it looks, the components.
 * Every block but "Confirm your email" can be hidden, for good, per user (its
 * flag, `flags.ts`); with everything hidden the board is empty and the band
 * shows nothing.
 */

/**
 * What a button does: seed the composer, open a page, or act in place. A
 * prompt's `select` is the part the user makes their own, selected on seed:
 * its link, or a placeholder phrase it holds word for word (the plan's topic).
 */
export type BlockCta =
  | { kind: "prompt"; prompt: BandMessage; label?: MessageDescriptor; select?: "link" | MessageDescriptor }
  | { kind: "link"; href: string; label: MessageDescriptor }
  | { kind: "action"; action: BlockAction; label: MessageDescriptor };

/** The in-place actions a button may ask for (`StartBand` performs them). */
export type BlockAction = "connect_account" | "resend_verification" | "change_email";

/** A message, with the values its placeholders need when it has any (a list: joined in the reader's language). */
/** A value is a word, a list, or a list read when the message is shown (one that loads later). */
export type BandMessage = MessageDescriptor & { values?: Record<string, string | readonly string[] | (() => readonly string[])> };

/** A band message's values for `formatMessage`: each list as "X, Threads and Bluesky" in the reader's language. */
export function bandValues(intl: Pick<IntlShape, "formatList">, message: BandMessage): Record<string, string> | undefined {
  if (!message.values) return undefined;
  return Object.fromEntries(
    Object.entries(message.values).map(([k, v]) => [
      k,
      typeof v === "string" ? v : intl.formatList(typeof v === "function" ? v() : v, { type: "conjunction" }),
    ]),
  );
}

/**
 * The analytics `block` of what was seen or pressed (`start_band_viewed`,
 * `start_band_clicked`, the composer's `band-<block>-<entry>` scene): the old
 * band's row names, kept by meaning so the numbers compare before and after.
 */
export type BlockId = "mcp-approval" | "setup" | "try-this" | "ai-connect" | "new";

/** Which form it was seen or pressed in (the analytics `form`). */
export type BoardForm = "lead" | "list" | "tile" | "strip" | "row";

export interface Strip {
  id: "mcp-approval";
  icon: "approval";
  title: MessageDescriptor;
  cta: BlockCta;
}

/** A tile's eyebrow: setup's progress ("Next step · 1 of 4 done", the checklist's own count), a live "New", the item's own label, or its kind. */
// "pill": the live "New" pill — not the kind "new", whose label is "In Postory".
export type Eyebrow = { done: number; total: number } | { label: MessageDescriptor } | "pill" | ItemKind;

export interface LeadTile {
  /** The item or step id (the analytics entry_id). */
  id: string;
  block: BlockId;
  kind: ItemKind;
  eyebrow: Eyebrow;
  title: BandMessage;
  line: BandMessage;
  media: BandLoop;
  /** What the loop shows, for its label; absent: the title. */
  mediaLabel?: MessageDescriptor;
  /** Null: no button. */
  cta: BlockCta | null;
  /** Present: the round Hide. A setup step's writes the checklist's key: it hides both. */
  dismissKey?: string;
  /** An optional setup step leading: its quiet Skip beside the button. */
  skip?: SetupStepId;
  /** A quiet second action beside the button (the verify tile's "Wrong address?"). */
  alt?: BlockCta;
}

export interface MiniTile {
  id: string;
  block: BlockId;
  kind: ItemKind;
  /** The "New" pill. */
  isNew: boolean;
  eyebrow: Eyebrow;
  title: BandMessage;
  line: BandMessage;
  media: BandLoop;
  /** Drawn in place of the loop's poster (a screenshot too small to read at a tile's size). */
  thumb?: TileThumb;
  cta: BlockCta;
  dismissKey?: string;
}

/** A small tile's picture when its loop's poster would not read: a showcase photo. */
export type TileThumb = { photo: `/images/${string}` };

/**
 * What an "Ask the agent" cell shows above its title: an agent task's result
 * as the gallery draws it (`gallery/AgentTaskCard.tsx`; a move on
 * its network), or a showcase photo, with a video's play mark or a post's hint over it.
 */
export type PanelArt =
  | { result: "plan" | "move" | "versions"; platform?: GalleryPlatform }
  | { photo: `/images/${string}`; badge?: "video" | "post" };

export interface PanelRow {
  /** The step or item id, or `task-<id>` (the analytics entry_id). */
  id: string;
  block: BlockId;
  title: BandMessage;
  /** A prompt row's sub is the words it sends, as the user would type them. */
  sub: BandMessage;
  /** A prompt cell's visual. */
  art?: PanelArt;
  cta: BlockCta | null;
  /** False: the lead shows the same thing, and its view counts there. */
  view: boolean;
  /**
   * A checklist row's step: `n` its place, `skippable` an optional step open
   * (its quiet Skip), `skipped` struck through with Undo, `blocked` muted with
   * no button (the writing style before any account).
   */
  step?: {
    n: number;
    done: boolean;
    next: boolean;
    optional: boolean;
    skippable: boolean;
    skipped: boolean;
    blocked: boolean;
  };
}

export type Panel =
  | { kind: "checklist"; done: number; total: number; dismissKey: string | null; rows: PanelRow[] }
  | { kind: "prompts"; dismissKey: string; rows: PanelRow[] };

export interface Board {
  strips: Strip[];
  lead: LeadTile | null;
  panel: Panel | null;
  tiles: MiniTile[];
  /** "Try Postory" under the board: every step and where it stands (`trySteps.ts`); no step open, no section. */
  tries: TryProgress;
}

/** A pending AI-app approval, as the rules read it. */
export interface BandApproval {
  proposal_id: string;
  expires_at?: string | null;
}

/** What the rules read. A read not asked for (or failed) is null: what needs it stays out. */
export interface BandFacts {
  /** Epoch ms. */
  now: number;
  verified: boolean;
  /** The unverified user's address, whether it may be changed, and whether mail to it bounced. */
  verification?: { email: string; canChange: boolean; bounced: boolean };
  setup: HomeSetup | null;
  /** Every setup step was done or skipped once (`start_setup_done`). */
  setupDone: boolean;
  /** The optional setup steps this user skipped (absent: none). */
  skipped?: ReadonlySet<SetupStepId>;
  /** Each hidden dismiss key and when it was hidden (null: before hides were dated). A hide lasts. */
  hidden: ReadonlyMap<string, number | null>;
  /** When the band first showed each thing that lapses (`start_seen_<key>`). */
  seen: ReadonlyMap<string, number>;
  approvals: readonly BandApproval[] | null;
  /** The "Try Postory" steps whose ask this user sent (`start_tried_<id>`; absent: none). */
  tried?: ReadonlySet<string>;
}

const DAY = 86_400_000;

export const SETUP_KEY = "setup";
export const PROMPTS_KEY = "prompts";
/** How long a launch wears its "New" pill, and may lead the board. */
export const NEW_PILL_DAYS = 30;
/** A panel's rows. */
export const PANEL_ROWS = 4;
/** "Ask the agent" with fewer cells is no choice: the tiles take its place. */
export const MIN_PROMPT_ROWS = 2;

/** The key is hidden: a hide never lapses (something new comes back under a new key). */
export function isHidden(facts: Pick<BandFacts, "hidden">, key: string): boolean {
  return facts.hidden.has(key);
}

/** The checklist may show: the setup read is worth making for it. */
export function wantsSetup(facts: Pick<BandFacts, "verified" | "setupDone" | "hidden">): boolean {
  return facts.verified && !facts.setupDone && !isHidden(facts, SETUP_KEY);
}

/** The first link in a prompt, as a selection: where the user puts their own. */
export function linkRange(text: string): [number, number] | null {
  const match = /(?:https?:\/\/)?[\w-]+(?:\.[\w-]+)+\/\S*/.exec(text);
  return match ? [match.index, match.index + match[0].length] : null;
}

/** Where `part` sits in a prompt, as a selection; null if the prompt does not hold it. */
export function partRange(text: string, part: string): [number, number] | null {
  const at = part ? text.indexOf(part) : -1;
  return at < 0 ? null : [at, at + part.length];
}

/** The board shows nothing at all: the band takes no room. */
export function boardEmpty(board: Board): boolean {
  return board.strips.length === 0 && !board.lead && !board.panel && board.tiles.length === 0 && board.tries.open.length === 0;
}

/** The board shows this item in any form. */
export function boardShows(board: Board, id: string): boolean {
  return (
    board.lead?.id === id ||
    board.tiles.some((t) => t.id === id) ||
    !!board.panel?.rows.some((r) => r.id === id) ||
    board.tries.open.some((s) => s.id === id)
  );
}

/** Hidden by the key its Hide writes now, or by one written before. */
function itemHidden(facts: BandFacts, item: BoardItem): boolean {
  return [item.dismissKey, ...(item.legacyKeys ?? [])].some((key) => key !== undefined && isHidden(facts, key));
}

/** The item may show: it is for this user, not done, not hidden. */
function eligible(facts: BandFacts, item: BoardItem): boolean {
  return (
    (item.when?.(facts) ?? true) &&
    !item.done?.(facts) &&
    !itemHidden(facts, item)
  );
}

/** Live for less than 30 days (a day still to come is not live yet). */
function isNew(facts: BandFacts, item: BoardItem): boolean {
  if (item.addedAt === undefined) return false;
  const age = facts.now - Date.parse(item.addedAt);
  return age >= 0 && age < NEW_PILL_DAYS * DAY;
}

/** A live "New" first, then the item's own eyebrow, then its kind's. */
function itemEyebrow(facts: BandFacts, item: BoardItem): Eyebrow {
  if (isNew(facts, item)) return "pill";
  return item.eyebrow ? { label: item.eyebrow } : item.kind;
}

function itemLead(facts: BandFacts, item: BoardItem): LeadTile {
  return {
    id: item.id,
    block: item.block,
    kind: item.kind,
    eyebrow: itemEyebrow(facts, item),
    title: item.title,
    line: item.line,
    media: item.media,
    cta: item.cta,
    dismissKey: item.dismissKey,
  };
}

/**
 * "Confirm your email", naming the address the link went to. A typed-address X
 * sign-up may change it; when mail to it bounced, changing it is the button
 * (sending again would reach nothing).
 */
function verifyLead(facts: BandFacts): LeadTile {
  const lead = itemLead(facts, VERIFY_ITEM);
  const at = facts.verification;
  if (!at) return lead;
  const values = { email: at.email };
  if (at.bounced && at.canChange) {
    return {
      ...lead,
      title: VERIFY_ADDRESS.title,
      line: { ...VERIFY_ADDRESS.line, values },
      cta: VERIFY_ADDRESS.cta,
    };
  }
  return {
    ...lead,
    line: { ...VERIFY_ADDRESS.sentTo, values },
    alt: at.canChange ? VERIFY_ADDRESS.alt : undefined,
  };
}

function itemTile(facts: BandFacts, item: BoardItem): MiniTile {
  return {
    id: item.id,
    block: item.block,
    kind: item.kind,
    isNew: isNew(facts, item),
    eyebrow: itemEyebrow(facts, item),
    title: item.title,
    line: item.tileLine ?? item.line,
    media: item.media,
    thumb: item.thumb,
    cta: item.cta,
    dismissKey: item.dismissKey,
  };
}

/**
 * The first `count` of `pool` not already on the board, each once, and none
 * showing the lead's own picture (the connect step and a second network share one).
 */
function pickTiles(
  facts: BandFacts,
  pool: readonly BoardItem[],
  taken: ReadonlySet<string>,
  count: number,
  leadMedia: BandLoop | undefined,
): MiniTile[] {
  const seen = new Set(taken);
  const tiles: MiniTile[] = [];
  for (const item of pool) {
    if (tiles.length === count) break;
    if (seen.has(item.id) || item.media === leadMedia) continue;
    seen.add(item.id);
    tiles.push(itemTile(facts, item));
  }
  return tiles;
}

/** A checklist row's line: the writing style says when it is ready, or what it waits for. */
function rowSub(s: SetupStep): MessageDescriptor {
  if (s.id === "voice" && s.done) return VOICE_READY_LINE;
  if (s.blocked) return VOICE_BLOCKED_LINE;
  return STEP_TEXT[s.id].short;
}

/** Setup is open: its next step leads, the checklist beside it. Null once it is finished. */
function setupBoard(facts: BandFacts, setup: HomeSetup): { lead: LeadTile; panel: Panel } | null {
  const steps = setupSteps(setup, facts.skipped);
  const progress = setupProgress(steps);
  const next = progress.next;
  if (progress.finished || next === null) return null;
  const step = steps.find((s) => s.id === next)!;
  const voiceId = setup.voice_connection_id ?? null;
  const google = next === "connect" && setup.signup_method === "google" && !isHidden(facts, "connect_google");
  const leadCta = stepCta(step, voiceId);
  const lead: LeadTile = {
    id: next,
    block: "setup",
    kind: "setup",
    eyebrow: { done: progress.done, total: progress.total },
    title: google ? GOOGLE_CONNECT.title : STEP_TEXT[next].title,
    line: google ? GOOGLE_CONNECT.line : STEP_TEXT[next].line,
    media: step.loop,
    mediaLabel: STEP_TEXT[next].loop,
    cta: leadCta,
    skip: step.optional ? next : undefined,
    // The checklist's own key: the step and the checklist go together.
    dismissKey: SETUP_KEY,
  };
  const rows: PanelRow[] = steps.map((s, index) => {
    let cta: BlockCta | null = s.skipped ? null : stepCta(s, voiceId);
    // A done step has no button, but a ready writing style offers a post in it.
    if (s.done && s.id !== "voice") cta = null;
    // The lead carries the one connect button; the next step's row is the lead's button again (for the mouse only).
    if (s.id !== next && cta?.kind === "action" && leadCta?.kind === "action" && cta.action === leadCta.action) cta = null;
    return {
      id: s.id,
      block: "setup",
      title: STEP_TEXT[s.id].title,
      sub: rowSub(s),
      cta,
      view: s.id !== next,
      step: {
        n: index + 1,
        done: s.done,
        next: s.id === next,
        optional: s.optional,
        skippable: s.optional && !s.done && !s.skipped,
        skipped: s.skipped,
        blocked: s.blocked,
      },
    };
  });
  return {
    lead,
    panel: {
      kind: "checklist",
      done: progress.done,
      total: progress.total,
      dismissKey: SETUP_KEY,
      rows,
    },
  };
}

/** Before the email is confirmed: what setup will be, its four steps open and with no buttons. */
const PREVIEW_STEPS: readonly SetupStepId[] = ["connect", "post", "ai", "voice"];
const OPTIONAL_STEPS: ReadonlySet<SetupStepId> = new Set(["ai", "voice"]);
function previewPanel(): Panel {
  return {
    kind: "checklist",
    done: 0,
    total: PREVIEW_STEPS.length,
    dismissKey: null,
    rows: PREVIEW_STEPS.map((id, index) => ({
      id,
      block: "setup",
      title: STEP_TEXT[id].title,
      sub: STEP_TEXT[id].short,
      cta: null,
      view: true,
      step: {
        n: index + 1,
        done: false,
        next: false,
        optional: OPTIONAL_STEPS.has(id),
        skippable: false,
        skipped: false,
        blocked: false,
      },
    })),
  };
}

/** The first post's prompt as the cell shows it: the seed ends where the user's own topic starts. */
const POST_SAID: MessageDescriptor = { id: "start.band.setup.post.said", defaultMessage: "Write a post about …" };
const POST_ART: PanelArt = { photo: "/images/app/showcase/sketchbook.webp", badge: "post" };

/**
 * "Ask the agent", to four cells, each a message the agent takes (its words
 * the row's sub) shown as what it makes (its art): no first post yet, the setup's "Write a post about" first,
 * then the untried try items the lead is not; past the first post, the agent tasks
 * (what the agent makes is "Try Postory"'s, under the board). Fewer than two: none
 * (one card is no choice; the tiles take its place). Hidden, it comes back only
 * for a task added after the hide (an undated hide is older than any).
 */
function promptsPanel(
  facts: BandFacts,
  ok: readonly BoardItem[],
  leadId: string | null,
  panelTasks: readonly PanelTask[],
): Panel | null {
  const posted = facts.setup?.first_post === true;
  const tasks = posted ? panelTasks.filter((t) => t.when?.(facts) ?? true) : [];
  if (isHidden(facts, PROMPTS_KEY)) {
    const at = facts.hidden.get(PROMPTS_KEY) ?? null;
    if (!tasks.some((t) => t.addedAt && (at === null || Date.parse(t.addedAt) > at))) return null;
  }
  const rows: PanelRow[] = [];
  if (!posted && leadId !== "post") {
    const cta = stepCta({ id: "post", done: false, optional: false, skipped: false, blocked: false, loop: "create" }, null);
    rows.push({ id: "post", block: "setup", title: STEP_TEXT.post.title, sub: POST_SAID, art: POST_ART, cta, view: true });
  }
  for (const item of ok) {
    if (item.block !== "try-this" || item.id === leadId || item.cta.kind !== "prompt") continue;
    // Past the first post: the tasks; a try item is a tile.
    if (posted) continue;
    rows.push({
      id: item.id,
      block: item.block,
      title: item.title,
      sub: item.cta.prompt,
      art: item.art,
      cta: item.cta,
      view: true,
    });
  }
  for (const { id, title, art, prompt: own, select: ownSelect } of tasks) {
    const task = AGENT_TASKS.find((t) => t.id === id);
    if (!task) continue;
    const prompt: BandMessage = own ? own(facts) : task.prompt;
    const select = own ? ownSelect : task.select;
    rows.push({
      id: `task-${id}`,
      block: "try-this",
      title,
      sub: prompt,
      // A result shows on the network the gallery's task card did it on.
      art: { result: art, platform: task.platform },
      cta: { kind: "prompt", prompt, ...(select ? { select } : {}) },
      view: true,
    });
  }
  return rows.length < MIN_PROMPT_ROWS ? null : { kind: "prompts", dismissKey: PROMPTS_KEY, rows: rows.slice(0, PANEL_ROWS) };
}

const AI_CONNECT = "ai-connect";

/**
 * Past setup, the lead is the first of: an item pinned to advertise it; the
 * newest launch of the last 30 days; the AI app; the first untried try item.
 * None left (each done or hidden): no lead.
 */
function closedLead(facts: BandFacts, ok: readonly BoardItem[]): LeadTile | null {
  const leadable = ok.filter((i) => i.lead || i.pinUntil);
  const pick =
    orderEntries(leadable.filter((i) => i.pinUntil && Date.parse(i.pinUntil) > facts.now))[0] ??
    orderEntries(leadable.filter((i) => isNew(facts, i)))[0] ??
    leadable.find((i) => i.id === AI_CONNECT) ??
    leadable.find((i) => i.block === "try-this");
  return pick ? itemLead(facts, pick) : null;
}

/**
 * The board for these facts.
 *
 * - Strip: an AI app's publish waiting for the user's OK (`mcp-approval`).
 * - Email not confirmed: "Confirm your email" leads (no Hide: nothing works
 *   before it); the checklist as a preview; tiles if any are for them.
 * - Setup open (`wantsSetup`, not finished): its next step ALWAYS leads (a
 *   launch goes to the tiles), the checklist beside it; tiles: with no account
 *   the newest launches, else the untried try items, then a second network.
 * - Past setup (done, or hidden): `closedLead`; the panel is "Ask the
 *   agent"; the tiles take the live "New" ones, then the catalogue's order.
 *   Any of the three may be missing, all of them too (everything hidden).
 *
 * Two tiles beside a panel, four without; never the same thing twice.
 * `catalog`, `panelTasks`: the catalogue's own entries (a test passes a launch of its own).
 */
export function pickBoard(
  facts: BandFacts,
  catalog: readonly BoardItem[] = CATALOG,
  panelTasks: readonly PanelTask[] = PANEL_TASKS,
): Board {
  const top = strips(facts);
  const ok = catalog.filter((i) => eligible(facts, i));
  const tries = tryProgress({ tried: facts.tried ?? new Set(), hidden: facts.hidden, setup: facts.setup });

  if (!facts.verified) {
    return {
      strips: top,
      lead: verifyLead(facts),
      panel: previewPanel(),
      tiles: pickTiles(facts, ok, new Set<string>(), 2, VERIFY_ITEM.media),
      tries: tryProgress({ tried: new Set(), hidden: facts.hidden, setup: null }, []),
    };
  }

  const open = wantsSetup(facts) && facts.setup ? setupBoard(facts, facts.setup) : null;
  if (open && facts.setup) {
    // The AI app is the lead's own step while setup is open.
    const pool = ok.filter((i) => i.id !== AI_CONNECT);
    const ordered = facts.setup.account_connected ? pool : [...orderEntries(pool.filter((i) => i.addedAt)), ...pool];
    return { strips: top, ...open, tiles: pickTiles(facts, ordered, new Set<string>(), 2, open.lead.media), tries };
  }

  const lead = closedLead(facts, ok);
  const panel = promptsPanel(facts, ok, lead?.id ?? null, panelTasks);
  const taken = new Set([...(lead ? [lead.id] : []), ...(panel?.rows.map((r) => r.id) ?? [])]);
  const pool = [...orderEntries(ok.filter((i) => isNew(facts, i))), ...ok];
  return { strips: top, lead, panel, tiles: pickTiles(facts, pool, taken, panel ? 2 : 4, lead?.media), tries };
}
