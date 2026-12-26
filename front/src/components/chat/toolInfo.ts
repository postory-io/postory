/**
 * What a `tool_call` chip in the transcript says: a label while the tool runs,
 * an optional past-tense `done`, an optional `failed` for a refusal, and the
 * refusal codes that render no chip at all (`silentOn`).
 *
 * Split out of `MessageList.tsx` when that file reached its line
 * cap; `MessageList` is the only reader.
 *
 * Each chip's words are react-intl descriptors (`chat.tool.<tool>.running|done|failed`),
 * formatted by the chip, so a Ukrainian chat reads Ukrainian chips. A name with no
 * entry reads "Working..." while it runs.
 */
import type { IntlShape, MessageDescriptor } from "react-intl"

export type ToolCategory = "create" | "update" | "archive" | "default"

/** A chip's words: a catalogue descriptor (with its placeholder values), or a string shown as is. */
export type ChipText = string | (MessageDescriptor & { values?: Record<string, string> })

export interface ToolInfo {
  label: ChipText
  category: ToolCategory
  /** Past tense for a finished call — a tool_call is persisted, so a reload shows it. */
  done?: ChipText
  /** Shown when the backend marked the call's response a refusal (`toolFailed`). */
  failed?: ChipText
  /**
   * A graph step's progress line ("Analyzing request..."): shown only while it is
   * the step running. Once the turn moves on, ends or is stopped it says nothing —
   * a past tense would be false for a stopped step, and the running label left a
   * finished or reloaded turn reading as still at work.
   */
  transient?: boolean
  /** An image tool: its chip shows the AI image icon. */
  image?: boolean
}

/** The older graph's link and search markers: the first opens to the chat's own read page or search (`ToolSourceChip`). */
export const EXTRACT_TOOLS = new Set(["extract_link_content"])
export const WEB_SEARCH_TOOLS = new Set(["web_search"])

const DIRECT_TOOLS: Record<string, ToolInfo> = {
  // Older chats' agent tools (no emitter today): their chips still read on reload.
  create_post: {
    label: { id: "chat.tool.create_post.running", defaultMessage: "Creating post..." },
    category: "create",
    done: { id: "chat.tool.create_post.done", defaultMessage: "Created the post" },
  },
  update_post: {
    label: { id: "chat.tool.update_post.running", defaultMessage: "Updating post..." },
    category: "update",
    done: { id: "chat.tool.update_post.done", defaultMessage: "Updated the post" },
  },
  archive_post: {
    label: { id: "chat.tool.archive_post.running", defaultMessage: "Archiving post..." },
    category: "archive",
    done: { id: "chat.tool.archive_post.done", defaultMessage: "Archived the post" },
  },
  // A graph progress marker (link_context_node), never a tool with a result: once the
  // turn moves on it says nothing — "Reading the link..." over a finished turn.
  // `done`: only a chip that opens to the page it read shows once the turn moved on (ToolSourceChip).
  extract_link_content: { label: { id: "chat.tool.extract_link_content.running", defaultMessage: "Reading the link..." }, category: "default", transient: true,
    done: { id: "chat.tool.read_link.done", defaultMessage: "Read the link" } },
  // A graph progress marker (chat_photos_node): the turn's photos read once by the vision reader.
  read_photos: { label: { id: "chat.tool.read_photos.running", defaultMessage: "Looking at the photos..." }, category: "default", transient: true },
  // The same for a short video sent with no words (agent_v2/nodes.py).
  read_videos: { label: { id: "chat.tool.watch_video.running", defaultMessage: "Watching the video..." }, category: "default", transient: true },
  // A graph progress marker (image_run): the image turn's model is drawing;
  // the result card under the reply says what came of it.
  draw_image: { label: { id: "chat.tool.draw_image.running", defaultMessage: "Drawing the image..." }, category: "default", transient: true, image: true },
  // The consultant's tool and the create path's progress marker (pipeline/dispatch.py).
  // `done`: a finished or reloaded turn otherwise read "Searching the web...".
  // The agent loading a connected tool's tools into the chat.
  use_connector: {
    label: { id: "chat.tool.use_connector.running", defaultMessage: "Opening a connector..." },
    done: { id: "chat.tool.use_connector.done", defaultMessage: "Opened a connector" },
    category: "default",
  },
  web_search: {
    label: { id: "chat.tool.web_search.running", defaultMessage: "Searching the web..." },
    category: "default",
    done: { id: "chat.tool.web_search.done", defaultMessage: "Searched the web" },
    failed: { id: "chat.tool.web_search.failed", defaultMessage: "Couldn't search the web" },
  },
  // The consultant's tool and the history progress marker (pipeline/history.py progress_tool).
  // `done`: a finished or reloaded turn otherwise read "Getting your posts...".
  get_my_posts: {
    label: { id: "chat.tool.get_my_posts.running", defaultMessage: "Getting your posts..." },
    category: "default",
    done: { id: "chat.tool.get_my_posts.done", defaultMessage: "Got your posts" },
    failed: { id: "chat.tool.get_my_posts.failed", defaultMessage: "Couldn't get your posts" },
  },
  // The consultant's account-data reads (agents/tools/data_tools.py).
  get_my_performance: {
    label: { id: "chat.tool.get_my_performance.running", defaultMessage: "Reading your numbers..." },
    category: "default",
    done: { id: "chat.tool.get_my_performance.done", defaultMessage: "Read your numbers" },
    failed: { id: "chat.tool.get_my_performance.failed", defaultMessage: "Couldn't read your numbers" },
  },
  get_received_replies: {
    label: { id: "chat.tool.get_received_replies.running", defaultMessage: "Reading replies you received..." },
    category: "default",
    done: { id: "chat.tool.get_received_replies.done", defaultMessage: "Read replies you received" },
    failed: { id: "chat.tool.get_received_replies.failed", defaultMessage: "Couldn't read your replies" },
  },
  // The consultant's explicit "refresh my channel": up to 25 s.
  refresh_channel: {
    label: { id: "chat.tool.refresh_channel.running", defaultMessage: "Refreshing your channel data..." },
    category: "default",
    done: { id: "chat.tool.refresh_channel.done", defaultMessage: "Checked your channel data" },
    failed: { id: "chat.tool.refresh_channel.failed", defaultMessage: "Couldn't refresh your channel data" },
  },
  // The consultant's comment replies (agents/tools/reply_tools.py).
  get_replies_to_answer: {
    label: { id: "chat.tool.get_replies_to_answer.running", defaultMessage: "Reading comments..." },
    category: "default",
    done: { id: "chat.tool.get_replies_to_answer.done", defaultMessage: "Read the comments" },
    failed: { id: "chat.tool.get_replies_to_answer.failed", defaultMessage: "Couldn't read the comments" },
  },
  propose_replies: {
    label: { id: "chat.tool.propose_replies.running", defaultMessage: "Preparing replies..." },
    category: "default",
    done: { id: "chat.tool.propose_replies.done", defaultMessage: "Prepared replies" },
    failed: { id: "chat.tool.propose_replies.failed", defaultMessage: "Couldn't prepare the replies" },
  },
  get_calendar: {
    label: { id: "chat.tool.get_calendar.running", defaultMessage: "Checking your calendar..." },
    category: "default",
    done: { id: "chat.tool.get_calendar.done", defaultMessage: "Checked your calendar" },
    failed: { id: "chat.tool.get_calendar.failed", defaultMessage: "Couldn't check your calendar" },
  },
  get_free_slots: {
    label: { id: "chat.tool.get_free_slots.running", defaultMessage: "Finding free slots..." },
    category: "default",
    done: { id: "chat.tool.get_free_slots.done", defaultMessage: "Found free slots" },
    failed: { id: "chat.tool.get_free_slots.failed", defaultMessage: "Couldn't find free slots" },
  },
  // Agent v2's reads (back/app/agents/graph/agent_v2/tools.py).
  find_calendar_posts: {
    label: { id: "chat.tool.find_calendar_posts.running", defaultMessage: "Finding your posts..." },
    category: "default",
    done: { id: "chat.tool.find_calendar_posts.done", defaultMessage: "Found your posts" },
    failed: { id: "chat.tool.find_calendar_posts.failed", defaultMessage: "Couldn't find your posts" },
  },
  look_at_photo: {
    label: { id: "chat.tool.look_at_photo.running", defaultMessage: "Looking at the photo..." },
    category: "default",
    done: { id: "chat.tool.look_at_photo.done", defaultMessage: "Looked at the photo" },
    failed: { id: "chat.tool.look_at_photo.failed", defaultMessage: "Couldn't look at the photo" },
  },
  watch_video: {
    label: { id: "chat.tool.watch_video.running", defaultMessage: "Watching the video..." },
    category: "default",
    done: { id: "chat.tool.watch_video.done", defaultMessage: "Watched the video" },
    failed: { id: "chat.tool.watch_video.failed", defaultMessage: "Couldn't watch the video" },
  },
  // The agent's own link read: the link chip while it reads; its reply says what came of it.
  read_link: { label: { id: "chat.tool.extract_link_content.running", defaultMessage: "Reading the link..." }, category: "default", transient: true,
    done: { id: "chat.tool.read_link.done", defaultMessage: "Read the link" } },
  get_post_setup: {
    label: { id: "chat.tool.get_post_setup.running", defaultMessage: "Checking the post's setup..." },
    category: "default",
    done: { id: "chat.tool.get_post_setup.done", defaultMessage: "Checked the post's setup" },
    failed: { id: "chat.tool.get_post_setup.failed", defaultMessage: "Couldn't check the post's setup" },
  },
  get_postory_help: {
    label: { id: "chat.tool.get_postory_help.running", defaultMessage: "Checking Postory's help..." },
    category: "default",
    done: { id: "chat.tool.get_postory_help.done", defaultMessage: "Checked Postory's help" },
    failed: { id: "chat.tool.get_postory_help.failed", defaultMessage: "Couldn't check Postory's help" },
  },
  // A skill the agent takes for the turn: the reply's chip names it.
  use_skill: { label: { id: "chat.tool.chat_agent.running", defaultMessage: "Thinking..." }, category: "default", transient: true },
  // Agent v2's one mutation tool (agent_v2/apply_tool.py): its actions' own chips follow.
  apply_actions: { label: { id: "chat.tool.apply_actions.running", defaultMessage: "Getting to work..." }, category: "create", transient: true },
  hand_off_to_writer: { label: { id: "chat.tool.hand_off_to_writer.running", defaultMessage: "Writing your post..." }, category: "create", transient: true },
  // Graph-engine node authors surfaced as activity chips while their step runs.
  intent_router: { label: { id: "chat.tool.intent_router.running", defaultMessage: "Thinking..." }, category: "default", transient: true },
  // Agent v2's progress chip before its one agent answers (agent_v2/nodes.py).
  chat_agent: { label: { id: "chat.tool.chat_agent.running", defaultMessage: "Thinking..." }, category: "default", transient: true },
  post_planner: { label: { id: "chat.tool.post_planner.running", defaultMessage: "Planning posts..." }, category: "create", transient: true },
  edit_planner: { label: { id: "chat.tool.edit_planner.running", defaultMessage: "Planning edits..." }, category: "update", transient: true },
  thread_planner: { label: { id: "chat.tool.thread_planner.running", defaultMessage: "Planning thread edits..." }, category: "update", transient: true },
  thread_renumberer: { label: { id: "chat.tool.thread_renumberer.running", defaultMessage: "Checking the numbering..." }, category: "update", transient: true },
  manage_planner: { label: { id: "chat.tool.manage_planner.running", defaultMessage: "Planning changes..." }, category: "archive", transient: true },
  schedule_planner: { label: { id: "chat.tool.schedule_planner.running", defaultMessage: "Checking your calendar..." }, category: "default", transient: true },
  // The IMAGE branch's planner: its offer cards say what came of it.
  image_planner: { label: { id: "chat.tool.image_planner.running", defaultMessage: "Planning the image..." }, category: "default", transient: true, image: true },
}

/** The catalog connectors' names by slug (`tool_connectors/catalog.py`), each with its logo under the same key
 *  (`ToolConnectorLogo`); any other slug is a custom server. */
const CONNECTOR_NAMES: Record<string, string> = {
  socialscraper: "Social Scraper", notion: "Notion", canva: "Canva", airtable: "Airtable", miro: "Miro", trello: "Trello",
  beehiiv: "beehiiv", descript: "Descript", zapier: "Zapier", higgsfield: "Higgsfield", heygen: "HeyGen", suno: "Suno",
  elevenlabs: "ElevenLabs", minimax: "MiniMax", make: "Make", clickup: "ClickUp", monday: "monday.com", readwise: "Readwise",
  wordpress: "WordPress.com", webflow: "Webflow", wix: "Wix", granola: "Granola", fireflies: "Fireflies",
  cloudinary: "Cloudinary", apify: "Apify",
}

/** The catalog connector a `<slug>__<tool>` call went to ("Notion"), "" for a custom server's, else null. */
export function connectorOfTool(toolName: string): string | null {
  const match = /^([A-Za-z0-9-]+)__.+$/.exec(toolName)
  if (!match) return null
  return CONNECTOR_NAMES[match[1].toLowerCase()] ?? ""
}

const UNKNOWN_TOOL: ChipText = { id: "chat.tool.unknown.running", defaultMessage: "Working..." }

/** A chip's words in the reader's language; English outside an IntlProvider. */
export function chipText(text: ChipText, intl: IntlShape | null | undefined): string {
  if (typeof text === "string") return text
  const { values, ...descriptor } = text
  if (intl) return intl.formatMessage(descriptor, values)
  const fallback = String(text.defaultMessage ?? text.id)
  return fallback.replace(/\{(\w+)\}/g, (whole, key: string) => values?.[key] ?? whole)
}

/** Map raw tool/function names to what the chip shows. */
/** `connectorName`: a custom connector call's saved connection name (the chip's `connectorName`). */
export function getToolInfo(toolName: string, modelNames: Record<string, string>, connectorName?: string): ToolInfo {
  // writer_<model> (unified writer agents). Tool/agent names use underscores
  // (Gemini function-name constraint), so the slug's dashes/dots are converted
  // to underscores. Match EXACTLY — not via includes() — otherwise a prefix
  // slug like "gemini-flash" wrongly matches "writer_gemini_flash_3_5".
  for (const [slug, name] of Object.entries(modelNames)) {
    const writerName = `writer_${slug.replace(/[-.]/g, "_")}`
    if (toolName === writerName) {
      return {
        label: { id: "chat.tool.writer.running", defaultMessage: "Writing with {model}...", values: { model: name } },
        category: "create",
        // A graph step like the planners: a finished turn's posts say what was written.
        transient: true,
      }
    }
  }

  if (toolName in DIRECT_TOOLS) return DIRECT_TOOLS[toolName]
  // A connected tool's call (`<slug>__<tool>`): the connector it went to, never the raw name.
  const connector = connectorOfTool(toolName) || (connectorOfTool(toolName) === "" ? connectorName || "" : null)
  if (connector) {
    return {
      label: { id: "chat.tool.connector.running", defaultMessage: "Using {connector}...", values: { connector } },
      done: { id: "chat.tool.connector.done", defaultMessage: "Used {connector}", values: { connector } },
      category: "default",
    }
  }
  if (connector === "") {
    return {
      label: { id: "chat.tool.custom_connector.running", defaultMessage: "Using your connected tool..." },
      done: { id: "chat.tool.custom_connector.done", defaultMessage: "Used your connected tool" },
      category: "default",
    }
  }
  // A carousel's slides being drawn (`draw_slides_5`).
  const slides = drawingSlides(toolName)
  if (slides) {
    return {
      label: { id: "chat.tool.draw_slides.running", defaultMessage: "Drawing {count} slides...", values: { count: String(slides) } },
      category: "default", transient: true, image: true,
    }
  }
  // The image model drawing one shape (`draw_image_16x9`): the same chip.
  if (drawingAspect(toolName)) return DIRECT_TOOLS.draw_image
  // A writer whose model the page does not know (the models still loading, a retired one).
  if (toolName.startsWith("writer_")) return { ...DIRECT_TOOLS.hand_off_to_writer, category: "create" }

  // A name with no entry (a new tool, an old chat's retired one): a plain "Working...",
  // shown only while it runs — never a raw "Get Foo Bar" nor a finished turn at work.
  return { label: UNKNOWN_TOOL, category: "default", transient: true }
}

/** The shape a `draw_image_<w>x<h>` chip names ("16:9"), a carousel's slides theirs (4:5 unnamed), else null (plain `draw_image`: square). */
export function drawingAspect(toolName: string): string | null {
  const slides = SLIDES_CHIP.exec(toolName)
  if (slides) return slides[2] ? `${slides[2]}:${slides[3]}` : "4:5"
  const match = /^draw_image_(\d+)x(\d+)$/.exec(toolName)
  return match ? `${match[1]}:${match[2]}` : null
}

/** How many slides a `draw_slides_<n>` chip draws, else null. */
export function drawingSlides(toolName: string): number | null {
  const match = SLIDES_CHIP.exec(toolName)
  return match ? Number(match[1]) : null
}

/** The logo key of the catalog connector a call went to ("notion"), null for any other tool or a custom server's. */
export function connectorLogoOfTool(toolName: string): string | null {
  return connectorOfTool(toolName) ? toolName.split("__")[0].toLowerCase() : null
}

/** `draw_slides_<n>`, or `draw_slides_<n>_<w>x<h>` for slides in another shape than 4:5 (16:9 on X and Bluesky). */
const SLIDES_CHIP = /^draw_slides_(\d+)(?:_(\d+)x(\d+))?$/

