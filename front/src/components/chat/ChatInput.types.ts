import type { ImageReferenceFacts } from "@/components/media/useAiImageForm"
import type * as React from "react"
import type { UnsentComposer } from "@/hooks/chat/useUnsentDraft"
import type { ChatInputStateResult } from "@/hooks/useChatInputState"
import type { DropdownOption, ModelOption } from "@/types/reference"
import type { Skill } from "@/types/skill"
import type { Element } from "@/types/elements"
import type { ConnectorResponse } from "@/types/connector"
import type { PostPreview } from "@/types/attachedPost"
import type { ChatPhoto, ImageDefaults, ImageTurnRequest, TurnIntent, VideoDefaults } from "@/types/session"
import type { StudioFormatValue } from "@/components/studio/workspace/types"
import type { ChatAttachmentsController } from "./attachments/useChatAttachments"
import type { ComposerImageSettings, RecreateTurn } from "./imageMode/useComposerImageSettings"
import type { ComposerVideoSettings } from "./videoMode/useComposerVideoSettings"

export interface ChatInputOptions {
  message: string
  mode: DropdownOption
  postType: DropdownOption | null
  charLimit: number | null
  model: ModelOption | null
  /** `model` is this turn's alone ("Recreate with Grok"): the chat keeps its own. */
  modelOnce?: boolean
  languages: DropdownOption[]
  socialConnectionId?: string
  /** Every account the chat writes for, the main one first. */
  socialConnectionIds?: string[]
  /** A button's request (Recreate sends "recreate", the Translate quick action
   *  "translate"); typed sends carry none. */
  intent?: TurnIntent
  /** With `intent: "translate"`: the languages the quick action picked. */
  translateLanguages?: DropdownOption[]
  /** The message is the quick actions' ready sentences alone, none of the user's words: the reply keeps the chat's language. */
  readyText?: boolean
  /** The confirmed photos this turn sends (a composer with `photos` on); a failed send puts them back. */
  photos?: ChatPhoto[]
  /** The saved posts it brings, sent as `draft_ids`; a failed send puts them back. */
  attachedPosts?: PostPreview[]
  /** The composer's image settings: an image the message asks for is drawn with them. */
  imageDefaults?: ImageDefaults
  /** The composer's video settings, set only by a post video's Edit: the post and video the new clip replaces. */
  videoDefaults?: VideoDefaults
  /** A card's image turn (Regenerate) whose words were sent unchanged: the host sends exactly it. */
  imageTurn?: ImageTurnRequest
  /** Resolved image references used for the host's credit check; never sent to the server. */
  imagePricing?: ImageReferenceFacts
  /** A Recreate… (a post card's, the quick action's) whose words were sent unchanged: the host sends that Recreate. */
  recreateTurn?: RecreateTurn
  /** The skills on this message (its chips and exact typed `/slug`s), sent as `skill_ids` for this turn. */
  skills?: Skill[]
  /** The elements its text names by `@slug`; the server reads them from the text itself. */
  elementItems?: Element[]
}

export interface ChatInputProps extends ChatInputStateResult {
  /** False: nothing was sent (a refused Recreate select) — the words and skills stay in the box. */
  onSubmit?: (options: ChatInputOptions) => void | boolean | Promise<void | boolean>
  placeholder?: string
  className?: string
  /** Simple mode - only shows textarea and submit button */
  simple?: boolean
  /** Whether the input is currently sending */
  isLoading?: boolean
  /** Number of rows for the textarea */
  rows?: number
  /** Controlled message value (overrides internal state) */
  value?: string
  /** Controlled message change handler */
  onValueChange?: (value: string) => void
  /** Session mode slug (used in simple mode to select quick actions) */
  modeSlug?: string | null
  /** Optional row rendered inside the card top, separated by a border */
  header?: React.ReactNode
  /** Called when user clicks stop button during loading */
  onStop?: () => void
  /** Stop was pressed and the turn is still closing: the button reads "Stopping…". */
  isStopping?: boolean
  /** What the quick action's Recreate… replaces: the selected post (its board number), or every post (null, 0);
   * `postNumbers`: several ticked posts, their Recreate a plain message. */
  recreateTarget?: { postId: string | null; postNumber: number; postNumbers?: number[] }
  /** Connected social accounts */
  connectors?: ConnectorResponse[]
  /** The format pill's fields (default all four); the Post assistant start shows language and model. */
  formatFields?: Array<keyof StudioFormatValue>
  /**
   * Require text before submitting even in "auto" mode. Studio always has a
   * source card selected, so an empty "Create" project is never what was meant.
   */
  requireMessage?: boolean
  /**
   * Replaces the bottom bar entirely — the config dropdowns in full mode, the
   * quick-actions bar in simple mode. The Formatter uses this: none of post
   * type / length / language / account mean anything to a one-shot text
   * transform, so its own actions take that row instead.
   */
  footer?: React.ReactNode
  /** Hide the model picker (e.g. the Formatter, which runs on a fixed model). */
  hideModelDropdown?: boolean
  /**
   * Just a textarea and a send button: no model picker, no account bar, no
   * config row. Unlike `hideModelDropdown` this does NOT pin the model — the
   * chat still runs on whatever the user's default is, it simply isn't a
   * decision put in front of them. Off everywhere today.
   */
  bare?: boolean
  /**
   * Photos in this composer: the attach tile, paste, drop and the strip above the
   * text (the start page and the Studio chat; `useChatAttachments`, held by the
   * host so a start that fails before navigating can put its photos back).
   * Absent for the Formatter. A message of photos alone may be sent.
   */
  attachments?: ChatAttachmentsController
  /**
   * The image settings: the icon after the format row opens them
   * (model, shape, where); every message carries them. Held by the host, which also
   * puts a card's photo or words here (a result's Edit, a post card's buttons). Shown
   * where the attach tile is.
   */
  imageSettings?: ComposerImageSettings
  /** The video settings, held by the host where something else shows them too (the Create video window's panel):
   * one state for both. Left out, the composer holds its own. */
  videoSettings?: ComposerVideoSettings
  /** No post-editing quick actions (Recreate, Translate, …): the chat has no post to act on. */
  hideQuickActions?: boolean
  /**
   * The host holds the send, saying why (the start page at 0 credits): Send is disabled
   * with this as its hint, Enter does nothing, and the typed text stays.
   */
  sendBlockedReason?: string | null
  /** The composer whose typed, unsent message outlives a reload; absent, none is kept. */
  unsent?: UnsentComposer
  /** Only this kind's settings pill (the Create image / Create video window, whose panel above says the kind);
   * absent, both. */
  media?: "image" | "video"
  /** Send as a worded button where it does more than send (the Create window's "Continue in chat"); absent, the arrow. */
  sendLabel?: string
}

