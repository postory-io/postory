import { threadMode } from "@/lib/networkLimits"
import type { CardStatusKind } from "@/components/calendar/cards/cardStatus"
import type { SessionPostPlacement } from "@/types/session"

/**
 * One post card's actions, on every surface that draws a post (
 * `calendar/docs/post-card-standard.md`): the Postory Agent's chat card,
 * the posts list's card (Calendar → List, Cards) and its Compact row. Each
 * surface asks this model what to show and in what order, so they never drift:
 *
 *   quick    — the buttons bottom-left, in this order: Add media · Recreate · Format (Fix & format,
 *              on a post that can still change) · Copy · Add post/comment
 *   primary  — one button bottom-right, by status: Queue ▾ · Reschedule ▾ · Retry · none
 *   top      — icon buttons at the card's top: Open in editor, the chat's Save as draft while
 *              its post is not saved yet, then the move that removes it
 *              (Delete on the chat, Archive or Delete permanently on the list)
 *   menu     — the "⋯" for the rest, shown only when it holds any: `main` above, the published
 *              post's own rows, then `end` past a line
 */
export type PostCardSurface = "chat" | "list" | "compact"

/** Where a post stands, as its card acts on it. */
export type PostCardPhase = "draft" | "scheduled" | "publishing" | "published" | "failed"

export type PostCardQuickAction = "media" | "recreate" | "format" | "copy" | "add_part"
export type PostCardPrimaryAction = "queue" | "reschedule" | "retry"
export type PostCardMenuAction =
  | "open"
  /** The chat card's Save as draft, while it is no draft yet. */
  | "save"
  /** Publish now…, on a post still to go out (the chat card's and the list card's primary ▾ hold it too). */
  | "publish_now"
  /** The post in the Postory Agent's chat, while it can still change. */
  | "open_in_chat"
  | "duplicate"
  /** The post's address in the app, its owner's only. */
  | "copy_link"
  | "ghost"
  /** The rows only a post that went out has: Stats, Edit on X, Add a comment, Delete from X (read when the menu opens). */
  | "published"
  /** Going out now: stop the rest of a thread, or an upload not started (read when the menu opens). */
  | "stop"
  | "to_drafts"
  | "restore"
  | "archive"
  | "delete"
  | "delete_permanently"
  /** Curation: Feature on site, on the examples account's posts only (`PostCardListMenu`). */
  | "feature"

export interface PostCardActionInput {
  surface: PostCardSurface
  phase: PostCardPhase
  /** Publishing, with a part already live and the next one waiting: it takes a comment as a published post does. */
  partlyOut?: boolean
  /** Something of it may still wait and be stopped (`StopWaitingDialog`). */
  canStop?: boolean
  /** In the Archive (a post that went out lives there too). */
  archived?: boolean
  /** Its network takes a ghost post (Threads). */
  canGhost?: boolean
  /** Its network takes a second part (a thread's post, or a comment). */
  canAddPart?: boolean
  /** Media can be added from here (not a thread's card, whose parts carry their own). */
  canMedia?: boolean
  /** A saved post to copy (a chat card the user has not saved yet has none). */
  canDuplicate?: boolean
  /** Not saved yet (a chat card): Save as draft is offered. */
  canSave?: boolean
}

export interface PostCardActionModel {
  quick: PostCardQuickAction[]
  primary: PostCardPrimaryAction | null
  /** Icon buttons at the card's top, in this order (a Compact row has none: its "⋯" holds them). */
  top: PostCardMenuAction[]
  menu: { main: PostCardMenuAction[]; end: PostCardMenuAction[] }
}

const present = <T,>(list: (T | false | null | undefined)[]): T[] => list.filter((x): x is T => !!x)

/**
 * What each surface shows: its quick buttons and top icons or
 * not, and the moves its cards offer at all. The chat card has no Duplicate,
 * Ghost (its settings strip holds it), Move to Drafts (its Reschedule ▾ does)
 * or Archive (its Delete removes the post from the chat).
 */
const SURFACE: Record<PostCardSurface, { buttons: boolean; actions: ReadonlySet<PostCardMenuAction> }> = {
  chat: { buttons: true, actions: new Set(["open", "save", "published", "stop", "delete"]) },
  list: {
    buttons: true,
    actions: new Set(["open", "publish_now", "open_in_chat", "duplicate", "copy_link", "ghost", "published", "stop", "to_drafts", "restore", "archive", "delete_permanently"]),
  },
  // The Compact row: no buttons, every move in its "⋯", none it would edit in place (Ghost).
  compact: {
    buttons: false,
    actions: new Set(["open", "publish_now", "open_in_chat", "duplicate", "copy_link", "published", "stop", "to_drafts", "restore", "archive", "delete_permanently"]),
  },
}

export function postCardActions({
  surface, phase, partlyOut = false, archived = false, canGhost = false, canAddPart = false, canMedia = true, canDuplicate = true,
  canSave = false, canStop = false,
}: PostCardActionInput): PostCardActionModel {
  const { buttons, actions } = SURFACE[surface]
  const wentOut = phase === "published"
  const sending = phase === "publishing"
  // What can still change before it goes out; a post that went out (or is going) is a record.
  const editable = !archived && (phase === "draft" || phase === "scheduled" || phase === "failed")
  const quick: PostCardQuickAction[] = !buttons ? [] : present([
    editable && canMedia && "media",
    "recreate",
    // Fix & format, one fast formatter: a chat turn on the chat card, the assistant's edit on the list's.
    editable && "format",
    "copy",
    editable && canAddPart && "add_part",
  ])
  const primary: PostCardPrimaryAction | null = !buttons || archived ? null
    : phase === "draft" ? "queue"
    : phase === "scheduled" ? "reschedule"
    : phase === "failed" ? "retry"
    : null
  const offered = (list: (PostCardMenuAction | false)[]) => present(list).filter((key) => actions.has(key))
  // A chat card that went out opens its published post, never the chat's own copy; one still going out opens nothing.
  const open = !(surface === "chat" && sending)
  // The move that removes the post: the chat's Delete, the list's Archive, the Archive's Delete permanently.
  const remove = offered([
    "delete",
    archived ? "delete_permanently" : !wentOut && !sending && "archive",
  ])
  const all = {
    main: offered([
      open && "open",
      // A failed post goes out again by its Retry, as on the calendar.
      editable && phase !== "failed" && "publish_now",
      editable && "open_in_chat",
      // A copy as a new draft: only of a post that is saved somewhere.
      canDuplicate && "duplicate",
      !archived && "copy_link",
      canGhost && editable && "ghost",
      (wentOut || (sending && partlyOut)) && "published",
      canStop && "stop",
    ]),
    end: offered([
      phase === "scheduled" && !archived && "to_drafts",
      archived && !wentOut && "restore",
      ...remove,
    ]),
  }
  // The card's top icons take Open, Save as draft and the remove; a Compact row keeps them in its "⋯".
  const top = !buttons ? [] : offered([open && "open", canSave && phase === "draft" && "save", ...remove])
  const main = all.main.filter((key) => !top.includes(key))
  const end = all.end.filter((key) => !top.includes(key))
  return { quick, primary, top, menu: { main, end } }
}

/**
 * A posts-list card's phase from its status (`listCardStatus`), whether it went
 * out, and whether the post itself is scheduled (its rows not read yet still say so).
 */
export function listCardPhase(kind: CardStatusKind, wentOut: boolean, scheduled = false): PostCardPhase {
  if (wentOut || kind === "published" || kind === "tiktokInbox" || kind === "deleted") return "published"
  if (kind === "draft" && scheduled) return "scheduled"
  if (kind === "draft" || kind === "archived") return "draft"
  if (kind === "publishing") return "publishing"
  if (kind === "failed") return "failed"
  return "scheduled"
}

/** A chat card's phase from its placement (none yet: a draft). */
export function placementPhase(placement: Pick<SessionPostPlacement, "state"> | null | undefined): PostCardPhase {
  switch (placement?.state) {
    case "queued":
    case "scheduled":
      return "scheduled"
    case "publishing":
      return "publishing"
    case "published":
      return "published"
    case "failed":
      return "failed"
    default:
      return "draft"
  }
}

/** A chat card's status word, in the list's words (`CardStatusPill`). */
export function placementStatusKind(placement: Pick<SessionPostPlacement, "state" | "deleted"> | null | undefined): CardStatusKind {
  if (placement?.state === "published" && placement.deleted) return "deleted"
  switch (placement?.state) {
    case "queued":
    case "scheduled":
      return "scheduled"
    case "publishing":
      return "publishing"
    case "published":
      return "published"
    case "failed":
      return "failed"
    default:
      return "draft"
  }
}

/**
 * What "Add post" adds on this card, in the composer's words: the next post of
 * a thread, a comment under the post (a network that comments), or either on a
 * card for several networks.
 */
export function addPartMode(platform: string | null | undefined): "thread" | "comment" | "mixed" {
  if (!platform) return "mixed"
  return threadMode(platform) === "comment" ? "comment" : "thread"
}
