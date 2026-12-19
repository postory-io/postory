/**
 * The writer chip ("Writing with <model>...") was the one chip outside the
 * catalogue: a Ukrainian chat read every other chip in Ukrainian and this one
 * in English. It is a descriptor with its model name as a value.
 */
import { createIntl } from "react-intl"
import { describe, expect, it } from "vitest"

import en from "@/locales/en.json"

import { chipText, drawingAspect, getToolInfo } from "./toolInfo"

const MODELS = { "gemini-flash-3.5": "Gemini Flash", "grok-4": "Grok 4" }

describe("the writer chip", () => {
  const writer = getToolInfo("writer_gemini_flash_3_5", MODELS)

  it("names the model in the chip", () => {
    expect(chipText(writer.label, createIntl({ locale: "en", messages: en }))).toBe("Writing with Gemini Flash...")
  })

  it("still names the model outside an IntlProvider", () => {
    expect(chipText(writer.label, null)).toBe("Writing with Gemini Flash...")
  })

  it("shows only while it writes: a finished or stopped turn never reads as still writing", () => {
    expect(writer.transient).toBe(true)
  })

  it("matches the writer name exactly, never a slug prefix", () => {
    expect(getToolInfo("writer_grok_4", MODELS).category).toBe("create")
    // An unknown writer is the generic writing chip, never a near model's name.
    expect(getToolInfo("writer_grok_4_fast", MODELS).label).toEqual({ id: "chat.tool.hand_off_to_writer.running", defaultMessage: "Writing your post..." })
  })
})

/**
 * Graph-engine names that reach the transcript as chips: internal node authors
 * (back/app/agents/graph/workflow.py _INTERNAL_AUTHORS) and progress markers
 * (progress_event(...) calls). One without an entry showed a raw English
 * "Manage Planner" in a Ukrainian chat.
 */
const GRAPH_CHIPS = [
  "intent_router",
  "post_planner",
  "edit_planner",
  "thread_planner",
  "manage_planner",
  "schedule_planner",
  "web_search",
  "get_my_posts",
  "extract_link_content",
]

describe("graph chips", () => {
  it.each(GRAPH_CHIPS)("%s reads from the catalogue", (name) => {
    const { label } = getToolInfo(name, MODELS)
    expect(typeof label).toBe("object")
    const id = (label as { id: string }).id
    expect(en).toHaveProperty([id])
  })

  it.each(["intent_router", "format_router", "post_planner", "edit_planner", "thread_planner", "manage_planner", "hand_off_to_writer", "extract_link_content"])(
    "%s is a running-only progress line, so a finished turn never reads as at work",
    (name) => {
      expect(getToolInfo(name, MODELS).transient).toBe(true)
    },
  )
})

/**
 * Every name the back can put in a transcript as a chip: the consultant's tools
 * (back/app/agents/graph/consultant.py `tools=[…]`), the graph's progress markers
 * (`progress_event(...)`, incl. pipeline/history.py `progress_tool`) and its internal
 * authors (agents/shared/event_authors.py `_INTERNAL_AUTHORS`). A chip that stays on
 * a finished or reloaded turn says what happened: "Getting your posts..." with its
 * dot stayed over a finished turn and after reload.
 */
const BACK_CHIPS = [
  "web_search", "get_my_posts", "get_my_performance", "get_received_replies", "refresh_channel", "get_calendar",
  "get_replies_to_answer", "propose_replies", "get_free_slots", "hand_off_to_writer",
  "extract_link_content", "read_photos", "read_videos", "watch_video", "draw_image",
  "intent_router", "post_planner", "edit_planner", "thread_planner", "thread_renumberer",
  "manage_planner", "schedule_planner", "image_planner",
]

describe("a chip after its turn", () => {
  it.each(BACK_CHIPS)("%s is running-only, or says done and failed", (name) => {
    const info = getToolInfo(name, MODELS)
    if (info.transient) return
    for (const text of [info.done, info.failed]) {
      expect(typeof text).toBe("object")
      const id = (text as { id: string }).id
      expect(en).toHaveProperty([id])
    }
  })

  it("says the posts read is done", () => {
    const { done, failed } = getToolInfo("get_my_posts", MODELS)
    expect(chipText(done!, createIntl({ locale: "en", messages: en }))).toBe("Got your posts")
    expect(chipText(failed!, createIntl({ locale: "en", messages: en }))).toBe("Couldn't get your posts")
  })
})

// The drawing chip names the shape it draws (`draw_image_16x9`): the same chip, a placeholder in that shape.
describe("draw_image_<w>x<h>", () => {
  it("is the drawing chip, and its shape is read", () => {
    expect(getToolInfo("draw_image_16x9", {})).toBe(getToolInfo("draw_image", {}))
    expect(drawingAspect("draw_image_16x9")).toBe("16:9")
    expect(drawingAspect("draw_image")).toBeNull()
  })
})

// A connected tool's call (`<slug>__<tool>`) names its connector, never the raw tool name.
describe("connector calls", () => {
  it("a catalog connector's call reads its name; a custom one's a plain line", () => {
    const intl = createIntl({ locale: "en", messages: en })
    const notion = getToolInfo("notion__notion-create-pages", {})
    expect(chipText(notion.label, intl)).toBe("Using Notion...")
    expect(chipText(notion.done!, intl)).toBe("Used Notion")
    expect(chipText(getToolInfo("custom1a2b3c__search", {}).done!, intl)).toBe("Used your connected tool")
    expect(chipText(getToolInfo("custom1a2b3c__search", {}, "DeepWiki").done!, intl)).toBe("Used DeepWiki")
    expect(chipText(getToolInfo("notion__notion-fetch", {}, "My notes").done!, intl)).toBe("Used Notion")
    expect(chipText(getToolInfo("use_connector", {}).done!, intl)).toBe("Opened a connector")
    expect(chipText(getToolInfo("get_my_posts", {}).label, intl)).not.toContain("Using")
  })
})
