import type { ConnectorResponse } from "@/types/connector"
import type { StudioSource, StudioSurface } from "@/types/studio"
import { postsListUrl } from "@/lib/postsListUrl"
import { START_PATH } from "@/components/studio/agentRoutes"

/**
 * A react-intl message, written as a literal `{ id, defaultMessage }` object so
 * `locales/callSites.test.ts` checks every id against `en.json` byte for byte.
 */
export interface TipMessage {
  id: string
  defaultMessage: string
  /** Values the bubble fills at render: `networks`, the user's catalog's networks ("X, Threads … or Facebook"). */
  values?: { networks?: true }
}

export interface TipContent {
  text: TipMessage
  link?: { label: TipMessage; href: string }
  image?: string
}

/** Where a tip may appear: the Post Studio chat ("posts"). */
export type TipSurface = StudioSurface

/**
 * What the chat host tells the tip engine about itself. `ChatSessionView` passes
 * it; read-only and landing-demo `MessageList`s pass nothing and get no tips.
 */
export interface TipScope {
  surface: TipSurface
  studioSource: StudioSource | null
  connectors: ConnectorResponse[]
  /** Posts this chat holds; omitted counts as none. */
  postCount?: number
}

/**
 * Everything a tip condition may read.
 *
 * The `boolean | null` fields come from a request made once per chat, and only
 * when a tip is actually being picked. `null` means "unknown" (the request
 * failed): a condition compares with
 * `=== true` / `=== false`, so an unknown signal hides every tip that reads it,
 * whichever way round the tip asks.
 */
export interface TipContext {
  surface: TipSurface
  studioSource: StudioSource | null
  /** An account on a network the user may post to is connected (their catalog's, not paused). */
  hasPublishAccount: boolean
  /** An X, Threads or Bluesky account is connected — what a channel refresh reads. */
  hasDataAccount: boolean
  /** Some connected X, Threads or Bluesky account was refreshed in the last 7 days. */
  dataRefreshedRecently: boolean
  /** At least one saved/imported post exists in a connected account archive. */
  hasImportedPosts: boolean
  /** Posts this chat holds when the run starts. */
  chatPostCount: number
  /** Accounts currently available for publishing. */
  publishAccountsCount: number
  /** A publishing account has its posting slots on: the Queue exists for it. */
  hasSlotsAccount: boolean
  /** At least one active AI app grant (`/api/mcp/grants`). */
  hasAiApp: boolean | null
  telegramConnected: boolean | null
}

export interface TipDefinition {
  id: number | string
  content: TipContent
  /** Surfaces the tip may show on. Missing means any Studio surface. Checked before `condition`. */
  surfaces?: TipSurface[]
  condition?: (ctx: TipContext) => boolean | Promise<boolean>
  maxShows: number
  cooldownHours: number
  /**
   * Shown once, ignoring the probability roll and the global cooldown. At most one
   * per chat, and the first eligible one in the order of `TIPS` wins, so a new
   * user meets them in declaration order.
   */
  guaranteed?: boolean
}

export const GLOBAL_COOLDOWN_HOURS = 12
export const SHOW_PROBABILITY = 0.3

const STUDIO: TipSurface[] = ["posts"]

/**
 * Retired ids are never reused: 8–10, 12–16, 18, 22, 23, 25, 26, 31, 33, 34.
 * New meanings get new ids so established users can discover them without
 * resetting the tracker or repeating tips they already know.
 */
export const TIPS: TipDefinition[] = [
  {
    id: 1,
    content: {
      text: {
        id: "chat_tips.connect_account.text",
        defaultMessage: "Connect your {networks} channel to publish and schedule the posts you create in Studio.",
        values: { networks: true },
      },
      link: {
        label: { id: "chat_tips.connect_account.link", defaultMessage: "Connect now" },
        href: "/settings/channels",
      },
    },
    surfaces: STUDIO,
    condition: (ctx) => !ctx.hasPublishAccount,
    maxShows: 5,
    cooldownHours: 24,
    guaranteed: true,
  },
  {
    id: 4,
    content: {
      text: {
        id: "chat_tips.ai_instructions.text",
        defaultMessage: "Set your preferred tone, language and writing rules in Settings → AI Instructions.",
      },
      link: {
        label: { id: "chat_tips.ai_instructions.link", defaultMessage: "AI Instructions" },
        href: "/settings/ai-instructions",
      },
    },
    surfaces: STUDIO,
    maxShows: 1,
    cooldownHours: 48,
  },
  {
    id: 36,
    content: {
      text: {
        id: "chat_tips.media_library.text",
        defaultMessage: "Reuse images and videos you already uploaded: open a post in the editor and choose From library beside the upload button.",
      },
    },
    surfaces: STUDIO,
    maxShows: 2,
    cooldownHours: 48,
  },
  {
    id: 20,
    content: {
      text: {
        id: "chat_tips.web_search.text",
        defaultMessage: "Ask the agent to search the web for sources before you turn an idea into posts.",
      },
    },
    surfaces: STUDIO,
    condition: (ctx) => ctx.studioSource === "assist",
    maxShows: 2,
    cooldownHours: 48,
  },
  {
    id: 11,
    content: {
      text: {
        id: "chat_tips.drafts.text",
        defaultMessage: "Find saved drafts and scheduled posts in the Calendar's list. Switch to Scheduled to check what is due to go out.",
      },
      link: {
        label: { id: "chat_tips.drafts.link", defaultMessage: "Drafts" },
        href: postsListUrl(),
      },
    },
    surfaces: STUDIO,
    // Where drafts are kept fits a chat that has one: after an image-only first turn it was off topic.
    condition: (ctx) => ctx.chatPostCount > 0,
    maxShows: 3,
    cooldownHours: 48,
    guaranteed: true,
  },
  {
    id: 37,
    content: {
      text: {
        id: "chat_tips.studio_plan.text",
        defaultMessage: "Open the Plan tab beside this chat to see scheduled posts, dated drafts and free posting slots for its channels.",
      },
    },
    surfaces: STUDIO,
    condition: (ctx) => ctx.hasPublishAccount,
    maxShows: 2,
    cooldownHours: 48,
  },
  {
    id: 50,
    content: {
      text: {
        id: "chat_tips.elements.text",
        defaultMessage: "Save a character, product, place, your brand or a ready text in Elements, then type @ and its name in any chat or prompt to use it.",
      },
      link: {
        label: { id: "chat_tips.elements.link", defaultMessage: "Elements" },
        href: "/settings/elements",
      },
    },
    surfaces: STUDIO,
    maxShows: 2,
    cooldownHours: 72,
  },
  {
    id: 17,
    content: {
      text: {
        id: "chat_tips.scheduling.text",
        defaultMessage: "Use the arrow beside a post's main button to pick a publication time or publish now. Scheduled posts go out even when you close Postory.",
      },
      link: {
        label: { id: "chat_tips.scheduling.link", defaultMessage: "Calendar" },
        href: "/calendar",
      },
    },
    surfaces: STUDIO,
    condition: (ctx) => ctx.hasPublishAccount,
    maxShows: 2,
    cooldownHours: 72,
  },
  {
    id: 38,
    content: {
      text: {
        id: "chat_tips.past_posts.text",
        defaultMessage: "Ask me to use your recent posts, for example: “Take my last 10 posts and write 3 new ones on the same topics.”",
      },
    },
    surfaces: STUDIO,
    condition: (ctx) => ctx.hasImportedPosts,
    maxShows: 2,
    cooldownHours: 48,
  },
  {
    id: 19,
    content: {
      text: {
        id: "chat_tips.telegram.text",
        defaultMessage: "Connect Telegram in notification settings to receive Postory notifications on your phone.",
      },
      link: {
        label: { id: "chat_tips.telegram.link", defaultMessage: "Connect Telegram" },
        href: "/settings/general?tab=notifications",
      },
    },
    surfaces: STUDIO,
    condition: (ctx) => ctx.telegramConnected === false,
    maxShows: 3,
    cooldownHours: 48,
  },
  {
    id: 30,
    content: {
      text: {
        id: "chat_tips.ai_apps.text",
        defaultMessage: "Connect Postory to ChatGPT, Claude or another compatible AI agent to draft, schedule and publish on your channels from that agent.",
      },
      link: {
        label: { id: "chat_tips.ai_apps.link", defaultMessage: "Connect an AI agent" },
        href: "/settings/ai-apps",
      },
    },
    surfaces: STUDIO,
    condition: (ctx) => ctx.hasPublishAccount && ctx.hasAiApp === false,
    maxShows: 3,
    cooldownHours: 48,
    guaranteed: true,
  },
  {
    id: 49,
    content: {
      text: {
        id: "chat_tips.ai_apps_replies.text",
        defaultMessage: "Your connected AI agent can find replies to your posts on X, Threads, Bluesky, Instagram and Facebook, draft answers and publish the replies you approve.",
      },
      link: {
        label: { id: "chat_tips.ai_apps_replies.link", defaultMessage: "AI agents" },
        href: "/settings/ai-apps",
      },
    },
    surfaces: STUDIO,
    condition: (ctx) => ctx.hasPublishAccount && ctx.hasAiApp === true,
    maxShows: 2,
    cooldownHours: 72,
  },
  {
    id: 32,
    content: {
      text: {
        id: "chat_tips.x_import.text",
        defaultMessage: "Refresh a channel's data so the agent's drafts fit its latest posts.",
      },
      link: {
        label: { id: "chat_tips.x_import.link", defaultMessage: "Channel data" },
        href: "/settings/channels?data=first",
      },
    },
    surfaces: STUDIO,
    condition: (ctx) => ctx.hasDataAccount && !ctx.dataRefreshedRecently,
    maxShows: 3,
    cooldownHours: 48,
  },
  {
    id: 39,
    content: {
      text: {
        id: "chat_tips.queue.text",
        defaultMessage: "Queue puts a post in each selected channel’s next free posting slot. Set weekly posting slots on the connected channel’s page; times follow your calendar timezone.",
      },
      link: {
        label: { id: "chat_tips.queue.link", defaultMessage: "Channels" },
        href: "/settings/channels",
      },
    },
    surfaces: STUDIO,
    condition: (ctx) => ctx.hasPublishAccount && ctx.hasSlotsAccount,
    maxShows: 2,
    cooldownHours: 48,
  },
  {
    id: 40,
    content: {
      text: {
        id: "chat_tips.account_versions.text",
        defaultMessage: "Select several channels before generating posts to fit each post to every network: one text where it fits all, adapted where a network needs it. Edit each on the post's channel tabs.",
      },
    },
    surfaces: STUDIO,
    condition: (ctx) => ctx.publishAccountsCount > 1,
    maxShows: 2,
    cooldownHours: 72,
  },
  {
    id: 41,
    content: {
      text: {
        id: "chat_tips.assistant_data.text",
        defaultMessage: "Ask the agent what is already scheduled or where you have free slots.",
      },
    },
    surfaces: STUDIO,
    condition: (ctx) => ctx.studioSource === "assist" && ctx.hasDataAccount,
    maxShows: 2,
    cooldownHours: 48,
  },
  {
    id: 42,
    content: {
      text: {
        id: "chat_tips.ai_images.text",
        defaultMessage: "Use Generate image beside a post’s upload controls to create an image. Add a description with the ALT button on an attached image.",
      },
    },
    surfaces: STUDIO,
    maxShows: 2,
    cooldownHours: 48,
  },
  {
    id: 43,
    content: {
      text: {
        id: "chat_tips.tags.text",
        defaultMessage: "Organize posts with Tags in the post editor or calendar card menu, then filter the Calendar by those tags.",
      },
      link: {
        label: { id: "chat_tips.tags.link", defaultMessage: "Calendar" },
        href: "/calendar",
      },
    },
    surfaces: STUDIO,
    maxShows: 2,
    cooldownHours: 48,
  },
  {
    id: 44,
    content: {
      text: {
        id: "chat_tips.analytics.text",
        defaultMessage: "Open Analytics to compare your channel’s top posts, posting hours and formats over the last 7, 30 or 90 days. Its numbers come from the channel’s last refresh.",
      },
      link: {
        label: { id: "chat_tips.analytics.link", defaultMessage: "Analytics" },
        href: "/analytics",
      },
    },
    surfaces: STUDIO,
    condition: (ctx) => ctx.hasDataAccount,
    maxShows: 2,
    cooldownHours: 48,
  },
  {
    id: 45,
    content: {
      text: {
        id: "chat_tips.share_preview.text",
        defaultMessage: "Need feedback before publishing? In the Calendar, open a post’s menu and choose Share preview to create a read-only link that works without a Postory login.",
      },
    },
    surfaces: STUDIO,
    maxShows: 2,
    cooldownHours: 48,
  },
  {
    id: 46,
    content: {
      text: {
        id: "chat_tips.feeds.text",
        defaultMessage: "Follow an RSS or Atom feed in Settings → Feeds to turn new articles into post drafts for your selected channels.",
      },
      link: {
        label: { id: "chat_tips.feeds.link", defaultMessage: "Feeds" },
        href: "/settings/feeds",
      },
    },
    surfaces: STUDIO,
    condition: (ctx) => ctx.hasPublishAccount,
    maxShows: 2,
    cooldownHours: 72,
  },
  {
    id: 47,
    content: {
      text: {
        id: "chat_tips.chat_schedule.text",
        defaultMessage: "Ask in chat: “Schedule the second post tomorrow at 9” or “Move it to Friday at 10”. Publishing immediately requires the Publish now confirmation button.",
      },
      link: {
        label: { id: "chat_tips.chat_schedule.link", defaultMessage: "Calendar" },
        href: "/calendar",
      },
    },
    surfaces: STUDIO,
    condition: (ctx) => ctx.hasPublishAccount,
    maxShows: 2,
    cooldownHours: 72,
  },
  {
    id: 48,
    content: {
      text: {
        id: "chat_tips.link_source.text",
        defaultMessage: "Turn an article or YouTube video into posts: paste the link into the composer of a new chat and say which angle or idea you want to use.",
      },
      link: {
        label: { id: "chat_tips.link_source.link", defaultMessage: "New chat" },
        href: START_PATH,
      },
    },
    surfaces: STUDIO,
    condition: (ctx) => ctx.studioSource !== "link",
    maxShows: 2,
    cooldownHours: 48,
  },
]
