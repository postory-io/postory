/**
 * UI shapes of the Studio's work panel, receipts and composer row.
 *
 * The components under `components/studio/workspace/` and `components/chat/cards/`
 * take these as props and fetch nothing; the session payload is mapped onto them
 * by the page that wires them. A `ConnectorResponse` is a `StudioAccountRef` as is.
 */
import type { ConnectorResponse } from "@/types/connector";
import { accountLabel } from "@/lib/platformNames";
import type { PlanRowFacts } from "@/services/studioPlan";
import type { PublishPreview, StudioPaceWarning } from "@/types/session";

export type StudioAccountRef = Pick<
  ConnectorResponse,
  "id" | "platform" | "platform_username" | "platform_display_name" | "platform_avatar_url"
>;

/** Where one network's version of a post stands. */
export type PostVersionState = "draft" | "queued" | "scheduled" | "publishing" | "published" | "failed";

export interface PostVersionView {
  accountId: string;
  /** One entry per thread part; a single post has one. */
  parts: string[];
  state: PostVersionState;
  /** The account's own per-post limit (a free X account: 280). */
  charLimit: number;
  /** The account has its own text, other than the shared one: its tab carries the composer's marker. */
  custom?: boolean;
}

/** What happened to the post after it was placed: the card's status line. */
export interface PostPlacementView {
  state: "queued" | "scheduled" | "publishing" | "published" | "draft_saved" | "failed";
  /** ISO time it goes out (or went out); null for a saved draft. */
  at: string | null;
  accountIds: string[];
  /** Each account's own time; shown per account when they differ. */
  times?: { connectionId: string; at: string }[];
  /** Published, then deleted from its platform by Postory: "Deleted from X". */
  deleted?: boolean;
}

export type ActionReceiptKind =
  | "queued" | "scheduled" | "draft_saved" | "moved" | "cancelled" | "archived" | "restored" | "opened" | "deleted" | "published"
  | "publishing" | "failed";

/** One line under an assistant reply that did something. */
export interface ActionReceiptView {
  id: string;
  kind: ActionReceiptKind;
  at: string | null;
  accountIds: string[];
  postId: string;
  /** Cancel shown while the action can still be taken back (a queued post not yet sent). */
  undoable: boolean;
  /** Which tab of the work panel a click opens. */
  target: StudioWorkTab;
  /** No longer what it said (cancelled or sent since): drawn muted. */
  settled?: boolean;
  /** Each still-queued account's time now; shown per account when they differ. */
  times?: { connectionId: string; at: string }[];
  /** Its accounts that settled while the others still stand: "Cancelled on X". */
  outcomes?: { connectionId: string; status: "cancelled" | "publishing" | "published" | "failed" }[];
  /** The acted-on post's start: shown as a compact post card above the line. */
  preview?: string | null;
  /** Where that post stands now (the card's badge). */
  status?: "draft" | "scheduled" | "archived" | null;
}

/** The one big card in the chat: the confirmation before an immediate publish. */
export interface PublishOfferView {
  offerId: string;
  postId: string;
  accountIds: string[];
  previewText: string;
  /** Each version when the accounts get different ones: shown block by block instead of `previewText`. */
  previews?: PublishPreview[];
  credits: number;
  /** Accounts posted to too recently: shown as a warning, Publish now still works. */
  paceWarnings?: StudioPaceWarning[];
  /** When every warned account is paced again: the gentler "Schedule at" button. */
  scheduleAt?: string | null;
}

export type PlanItemKind = "slot" | "scheduled" | "draft";

/** One entry of the Plan tab's week: a free slot, a scheduled post or a dated draft. */
export interface PlanItemView extends PlanRowFacts {
  id: string;
  kind: PlanItemKind;
  accountId: string;
  at: string;
  text?: string;
  /** A post this chat wrote: highlighted in the week. */
  fromThisChat?: boolean;
  postId?: string;
  /** The delivery a move re-times; none for a draft or slot. */
  scheduledPostId?: string | null;
  /** A delivery's status (`pending`, `reminded`, `publishing`, `published`, `failed`); none for a draft or slot. */
  status?: string | null;
}

/** A post of the chat with no time yet, as a free slot's menu offers it. */
export interface PlanSlotPost {
  id: string;
  /** Its number on the board. */
  n: number;
  accountIds: string[];
  /** Why it cannot be scheduled now, whatever the slot; none: it can. */
  blocked?: string | null;
}

export interface FormatOption {
  slug: string;
  name: string;
  /** The pill's word for it ("Sonnet", "EN"); `name` when omitted. */
  short?: string;
}

/** The four fields of the composer's one format pill. */
export interface StudioFormatValue {
  postType: FormatOption | null;
  length: FormatOption | null;
  language: FormatOption | null;
  model: FormatOption | null;
}

export interface StudioFormatChoices {
  postTypes: FormatOption[];
  lengths: FormatOption[];
  languages: FormatOption[];
  models: FormatOption[];
  /** Local subscription models that cannot be newly picked now (their section is not
   * ready): a chat holding one still shows it. Absent when there are none. */
  heldModels?: FormatOption[];
}

/** The Plan tab's views. */
export type PlanViewMode = "day" | "week";

export type StudioWorkTab = "posts" | "plan" | "media";

/** An account's handle with its network's prefix from the catalog ("@me"; a Facebook
 *  Page or a LinkedIn member bare), or its display name when it has no handle. */
export function accountHandle(account: StudioAccountRef | undefined): string {
  if (!account) return "";
  return account.platform_username ? accountLabel(account) : (account.platform_display_name ?? "");
}
