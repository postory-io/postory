import type { useAuth } from "@/hooks/useAuth"
import type { useReferenceData } from "@/hooks/useReferenceData"
import type { useIsMobile } from "@/hooks/useIsMobile"
import type { ConnectorResponse } from "@/types/connector"
import type { Post, PartInput } from "@/types/post"
import type { ConnectionPlatformSettingsInput, MediaSwap } from "@/services/posts"
import type { ScheduledPost } from "@/types/scheduled-post"
import type { MediaAsset } from "@/services/mediaLibrary"
import type { AssistantEditRequest } from "@/services/assistant"
import type { useComposerState } from "@/components/post/useComposerState"
import type { useComposerExtras } from "@/components/post/useComposerExtras"
import type { useComposerQueue } from "@/components/post/useComposerQueue"
import type { useComposerPlatformSettings } from "@/components/post/useComposerPlatformSettings"
import type {
  useComposerAssistantState,
  useComposerAssistant,
  useComposerAssistantScope,
} from "@/components/post/useComposerAssistant"
import type { useComposerMedia } from "@/components/post/useComposerMedia"
import type { useComposerLifecycle } from "@/components/post/useComposerLifecycle"
import type { useComposerPlanRows } from "@/components/post/useComposerPlanRows"
import type { useComposerSavedRepeat } from "@/components/post/useComposerSavedRepeat"
import type { useComposerVariants } from "@/components/post/useComposerVariants"
import type { useComposerValidation } from "@/components/post/useComposerValidation"
import type { useComposerSave } from "@/components/post/useComposerSave"
import type { useComposerScheduleSubmit } from "@/components/post/useComposerScheduleSubmit"
import type { useComposerPublish } from "@/components/post/useComposerPublish"
import type { useComposerRowActions } from "@/components/post/useComposerRowActions"
import type { useComposerArchive } from "@/components/post/useComposerArchive"
import type { useComposerPrimary } from "@/components/post/useComposerPrimary"
import type { useComposerThread } from "@/components/post/useComposerThread"
import type { useComposerScheduleControls } from "@/components/post/useComposerScheduleControls"
import type { useComposerChannels } from "@/components/post/useComposerChannels"
import type { useComposerFooter } from "@/components/post/useComposerFooter"
import type { useComposerSplitActions } from "@/components/post/useComposerSplitActions"
import type { useComposerAssistantFlow } from "@/components/post/useComposerAssistantFlow"

/** Where a composer opened from a card's quick button starts (`CreatePostModalProps.initialStep`). */
export type ComposerInitialStep = "media" | "add_part" | "move_link"

export interface CreatePostModalProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  connectors: ConnectorResponse[]
  filterConnectionId: string | null
  /**
   * Fired after a post is created/saved/scheduled. Receives the resulting
   * post id. Zero-arg callers remain valid — the arg is optional.
   */
  onPostCreated: (postId?: string) => void
  initialContent?: string
  /** When provided, the modal runs in "edit" mode against this post. */
  initialPost?: Post
  /** Studio session owning an editable shadow post, for mutation locking. */
  sessionId?: string
  /** Opened from a chat: the board post it edits, so "From this chat" is in its media menus. Nowhere else. */
  chatPostId?: string
  /** Opened from a chat's card: the saved draft it is, for Open in chat (the card's own post is hidden). */
  savedDraftId?: string | null
  /** Identifies the modal source for edit QA; omitted callers use other. */
  assistantCaller?: AssistantEditRequest["caller"]
  /**
   * Edit-log ref: the Studio session id for a studio_modal opened without
   * `sessionId` (the Plan tab).
   */
  assistantRefId?: string | null
  /**
   * Edit mode only — focus the composer on this account instead of the post's
   * primary connection (a multi-account post renders one calendar card per
   * target; clicking the Threads card should open the composer as Threads).
   * Per-account settings hydrate from `initialPost.perConnectionSettings`.
   */
  initialActiveConnectionId?: string
  /** Opens on this account's tab when it has its own version, its delivery plan left as it is
   *  (`initialActiveConnectionId` makes the account the post's active one too). */
  initialCopyConnectionId?: string
  /**
   * Edit intent used by Schedule actions: when the post has no existing rows,
   * preselect its active account with a default time. The schedule panel itself
   * is always available; selected schedule accounts are its source of truth.
   */
  initialScheduleMode?: boolean
  /**
   * "Pick a time…" (the Studio card): every account the post is for opens under
   * Schedule at a default time — none under Publish now — and the first time
   * field takes focus. Only with `initialScheduleMode` and no existing rows.
   */
  initialScheduleAll?: boolean
  /**
   * An explicit Publish now opened the modal (the Studio card's "Publish to N
   * accounts…", the calendar's "Publish — choose accounts"): the accounts a
   * multi-account post is for open under Publish now. Without it they open
   * under Schedule — the modal never pre-checks an account to go out now.
   */
  initialPublishNow?: boolean
  /**
   * Edit mode: the step the composer opens on, for a posts-list card's quick
   * buttons: `media` opens part 1's Media menu (upload or the
   * library); `add_part` adds a part — the next post of a thread, or a comment —
   * as the editor's own add button does, the cursor in it; `move_link` runs the
   * "Move link to a reply" fix of an X account's link in its main post (the card's
   * Queue refused it: "Make it a thread").
   */
  initialStep?: ComposerInitialStep
  /**
   * The caller's rows for `initialPost`: a refresh of them makes the composer
   * read the post's whole plan again (it plans only from its own read).
   */
  initialScheduledPosts?: ScheduledPost[]
  /**
   * ISO datetime to pre-fill into the auto-seeded primary account's schedule
   * row. Used by the scheduler's empty-cell-click flow. Supplying this value is
   * sufficient to seed the row; no separate schedule-mode toggle exists.
   */
  initialScheduledAt?: string
  /**
   * Create mode only: the accounts ticked as it opens, and no other (a Studio Plan
   * slot's) — neither the filter's nor the calendar's remembered one.
   */
  initialConnectionIds?: string[]
  /**
   * Create mode only: library files the new post opens with (the Media page's
   * Create post), copied onto its draft as the From library picker does.
   */
  initialLibraryAssets?: MediaAsset[]
  /**
   * Called after a schedule was created, updated, or removed. Receives the
   * affected post id when available (zero-arg callers stay valid).
   */
  onScheduledChange?: (postId?: string, outcome?: { title: string; kind?: "published" | "scheduled" }) => void
  /**
   * When provided (calendar "+ Schedule" flow only), shows a "Pick existing post"
   * button in create mode that hands off to a post picker instead of writing a
   * new post. Hidden in edit mode.
   */
  onPickExistingPost?: () => void
  /**
   * Create mode: open another post in the composer (the opener's edit modal). Given, a new untouched composer
   * offers "Start from a set": the draft is made from the Set and opens here.
   */
  onOpenPost?: (postId: string) => void
  /**
   * Opened from Settings → Sets: the same composer, titled "Create Set", its footer Save set alone — no date, repeat,
   * Save draft or Schedule. The draft a Set is read from goes with the save: nothing of it stays in the calendar.
   */
  setMode?: boolean
  /**
   * Session context (chat page): `initialPost` is a hidden session_shadow row,
   * so plain "Save as Draft" would add nothing to Drafts. Relabels the button
   * to "Add to Drafts" and makes it persist the edits to the shadow, then
   * duplicate it into an independent draft — same effect as the card's
   * "Add to drafts" bookmark button.
   */
  addToDraftsMode?: boolean
  /**
   * Suppress the modal's own "Post scheduled!" success toast. For callers that
   * already surface their own scheduling toast via `onScheduledChange` (e.g. the
   * chat SessionPostCard, which shows a richer "check it on the Calendar" toast),
   * so we don't stack two toasts for one action.
   */
  suppressScheduleToast?: boolean
  /**
   * Chat/session context: apply the edited text back to the in-chat session post
   * (updates the visible card) instead of only persisting to the DB shadow. When
   * provided, the footer offers "Apply changes" (no schedule selected) and makes
   * "Save as Draft" also sync the session post. Not passed on the Drafts page.
   */
  onApplyContent?: (
    content: string,
    parts: PartInput[] | null,
    contentOverrides: Record<string, string>,
    partsOverrides: Record<string, PartInput[]>,
    settings?: {
      topicTag: string | null
      communityId: string | null
      shareWithFollowers: boolean
      isGhost: boolean
      socialConnectionId?: string | null
      connectionPlatformSettings: Record<string, ConnectionPlatformSettingsInput>
      eventDate?: string
      /** The accounts the user ticked, when they changed them in this opening (else the card keeps its own). */
      targetConnectionIds?: string[]
      /** Images put on a background (or back off it) in this opening: each takes its attachment's picture. */
      mediaSwaps?: MediaSwap[]
      /**
       * The composer's own accounts, read again after a connect or reconnect:
       * the payload's scope, so an account connected from the composer is
       * never dropped by a list the caller read before it.
       */
      connectors?: readonly { id: string }[]
    },
  ) => Promise<void> | void
}

// The composer's hooks run in a fixed order (their effects must keep the order
// they had inline). Each hook reads the values produced before it, so its
// input is the stage that precedes it.
export type ComposerBase = Omit<CreatePostModalProps, "addToDraftsMode" | "suppressScheduleToast"> & {
  addToDraftsMode: boolean
  suppressScheduleToast: boolean
  user: ReturnType<typeof useAuth>["user"]
  referenceData: ReturnType<typeof useReferenceData>["data"]
  isMobile: ReturnType<typeof useIsMobile>
  isEditMode: boolean
  /** True once per opening, for the `initialStep` it names: the step runs then, never again. */
  takeInitialStep: (step: ComposerInitialStep) => boolean
}
export type ComposerStateStage = ComposerBase & ReturnType<typeof useComposerState>
export type ComposerExtrasStage = ComposerStateStage & ReturnType<typeof useComposerExtras>
export type ComposerPlatformSettingsStage = ComposerExtrasStage & ReturnType<typeof useComposerPlatformSettings>
export type ComposerAssistantStateStage = ComposerPlatformSettingsStage & ReturnType<typeof useComposerAssistantState>
export type ComposerMediaStage = ComposerAssistantStateStage & ReturnType<typeof useComposerMedia>
  & ReturnType<typeof useComposerPlanRows>
  & ReturnType<typeof useComposerSavedRepeat>
export type ComposerLifecycleStage = ComposerMediaStage & ReturnType<typeof useComposerLifecycle>
export type ComposerAssistantStage = ComposerLifecycleStage & ReturnType<typeof useComposerAssistant>
export type ComposerVariantsStage = ComposerAssistantStage & ReturnType<typeof useComposerVariants>
export type ComposerAssistantScopeStage = ComposerVariantsStage & ReturnType<typeof useComposerAssistantScope>
export type ComposerValidationStage = ComposerAssistantScopeStage & ReturnType<typeof useComposerValidation>
export type ComposerSaveStage = ComposerValidationStage & ReturnType<typeof useComposerSave>
export type ComposerScheduleSubmitStage = ComposerSaveStage & ReturnType<typeof useComposerScheduleSubmit>
export type ComposerQueueStage = ComposerScheduleSubmitStage & ReturnType<typeof useComposerQueue>
export type ComposerPublishStage = ComposerQueueStage & ReturnType<typeof useComposerPublish>
export type ComposerRowActionsStage = ComposerPublishStage & ReturnType<typeof useComposerRowActions>
export type ComposerArchiveStage = ComposerRowActionsStage & ReturnType<typeof useComposerArchive>
export type ComposerPrimaryStage = ComposerArchiveStage & ReturnType<typeof useComposerPrimary>
export type ComposerThreadStage = ComposerPrimaryStage & ReturnType<typeof useComposerThread>
export type ComposerScheduleControlsStage = ComposerThreadStage & ReturnType<typeof useComposerScheduleControls>
export type ComposerChannelsStage = ComposerScheduleControlsStage & ReturnType<typeof useComposerChannels>
export type ComposerFooterStage = ComposerChannelsStage & ReturnType<typeof useComposerFooter>
export type ComposerSplitActionsStage = ComposerFooterStage & ReturnType<typeof useComposerSplitActions>
export type ComposerAssistantFlowStage = ComposerSplitActionsStage & ReturnType<typeof useComposerAssistantFlow>
export type ComposerView = ComposerAssistantFlowStage
