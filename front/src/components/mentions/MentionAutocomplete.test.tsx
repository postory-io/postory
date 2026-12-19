import { useRef, useState } from "react"
import { describe, expect, it } from "vitest"
import { fireEvent, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { http, HttpResponse } from "msw"
import { server } from "@/test/msw/server"
import { api } from "@/test/msw/base"
import { renderWithProviders } from "@/test/render"
import { MentionAutocomplete, wantsExactLookup } from "./MentionAutocomplete"
import { insertMention, mentionQueryAt } from "./mentionText"

const CONN = "11111111-1111-1111-1111-111111111111"

function Harness({ connectionId = CONN, initial = "" }: { connectionId?: string; initial?: string }) {
  const ref = useRef<HTMLTextAreaElement>(null)
  const [text, setText] = useState(initial)
  return (
    <>
      <textarea aria-label="post" ref={ref} value={text} onChange={(e) => setText(e.target.value)} />
      <output data-testid="owner-state">{text}</output>
      <MentionAutocomplete textareaRef={ref} connectionId={connectionId} />
    </>
  )
}

function answer(results: Array<Record<string, unknown>>, state = "available", platform = "bluesky") {
  const asked: string[] = []
  server.use(
    http.get(api(`/api/accounts/${CONN}/mentions`), ({ request }) => {
      const params = new URL(request.url).searchParams
      asked.push((params.get("q") ?? "") + (params.get("exact") ? "!exact" : ""))
      return HttpResponse.json({ connection_id: CONN, platform, state, query: "", results })
    }),
  )
  return asked
}

const ALICE = {
  handle: "alice.bsky.social", display_name: "Alice", avatar_url: null, verified: true, source: "search",
}
const ALFRED = {
  handle: "alfred.bsky.social", display_name: "Alfred", avatar_url: null, verified: null, source: "search",
}

describe("mentionText", () => {
  it("finds the @query before the caret, only at a word start", () => {
    expect(mentionQueryAt("hi @al", 6)).toEqual({ start: 3, end: 6, query: "al" })
    expect(mentionQueryAt("@a", 2)).toEqual({ start: 0, end: 2, query: "a" })
    expect(mentionQueryAt("(@bob.bsky", 10)?.query).toBe("bob.bsky")
    expect(mentionQueryAt("mail me@al", 10)).toBeNull()
    expect(mentionQueryAt("hi @", 4)).toBeNull()
    expect(mentionQueryAt("hi @al there", 12)).toBeNull()
  })

  it("replaces the query with @handle and one space", () => {
    const at = mentionQueryAt("hi @al and", 6)!
    expect(insertMention("hi @al and", at, "alice.bsky.social")).toEqual({
      value: "hi @alice.bsky.social and", caret: 22,
    })
  })
})

describe("MentionAutocomplete", () => {
  it("lists accounts for @ + characters and inserts the full handle with Enter", async () => {
    const asked = answer([ALICE, ALFRED])
    const user = userEvent.setup()
    renderWithProviders(<Harness />)
    const box = screen.getByRole("textbox", { name: "post" })

    await user.type(box, "Hello @al")

    const list = await screen.findByRole("listbox", { name: "Accounts to mention" })
    const options = await screen.findAllByRole("option")
    expect(options).toHaveLength(2)
    expect(options[0]).toHaveTextContent("Alice")
    expect(options[0]).toHaveTextContent("@alice.bsky.social")
    expect(options[0].querySelector('[aria-label="Verified"]')).not.toBeNull()
    expect(options[1]).toHaveTextContent("@alfred.bsky.social")
    expect(options[0]).toHaveAttribute("aria-selected", "true")
    expect(box).toHaveAttribute("aria-controls", list.id)
    expect(asked.at(-1)).toBe("al")

    await user.keyboard("{ArrowDown}")
    expect(screen.getAllByRole("option")[1]).toHaveAttribute("aria-selected", "true")
    await user.keyboard("{ArrowUp}{Enter}")

    // The owner's onChange ran: its state holds the inserted handle.
    expect(screen.getByTestId("owner-state")).toHaveTextContent(/^Hello @alice\.bsky\.social$/)
    expect((box as HTMLTextAreaElement).value).toBe("Hello @alice.bsky.social ")
    expect((box as HTMLTextAreaElement).selectionStart).toBe("Hello @alice.bsky.social ".length)
    expect(screen.queryByRole("listbox")).toBeNull()
  })

  it("Tab picks the active one; Escape closes without changing the text", async () => {
    answer([ALICE, ALFRED])
    const user = userEvent.setup()
    renderWithProviders(<Harness />)
    const box = screen.getByRole("textbox", { name: "post" }) as HTMLTextAreaElement

    await user.type(box, "@al")
    await screen.findAllByRole("option")
    await user.keyboard("{Escape}")
    expect(screen.queryByRole("listbox")).toBeNull()
    expect(box.value).toBe("@al")

    await user.type(box, "f")
    await waitFor(() => expect(screen.getAllByRole("option")).toHaveLength(2))
    await user.keyboard("{ArrowDown}{Tab}")
    expect(box.value).toBe("@alfred.bsky.social ")
  })

  it("never offers the last query's results for a new one still being searched", async () => {
    answer([ALICE, ALFRED])
    const user = userEvent.setup()
    renderWithProviders(<Harness />)
    const box = screen.getByRole("textbox", { name: "post" }) as HTMLTextAreaElement

    await user.type(box, "@al")
    await screen.findAllByRole("option")
    // A new query, Enter before its debounced answer: the old candidate is not inserted.
    await user.type(box, "x")
    expect(screen.queryAllByRole("option")).toHaveLength(0)
    expect(screen.getByText("Searching…")).toBeInTheDocument()
    await user.keyboard("{Enter}")
    expect(box.value).not.toContain("alice")
  })

  it("a click on an option inserts it", async () => {
    answer([ALICE])
    const user = userEvent.setup()
    renderWithProviders(<Harness />)
    const box = screen.getByRole("textbox", { name: "post" }) as HTMLTextAreaElement

    await user.type(box, "@ali")
    const option = await screen.findByRole("option")
    fireEvent.mouseDown(option)
    fireEvent.click(option)

    expect(box.value).toBe("@alice.bsky.social ")
  })

  it("shows that nothing matched", async () => {
    answer([])
    const user = userEvent.setup()
    renderWithProviders(<Harness />)

    await user.type(screen.getByRole("textbox", { name: "post" }), "@zz")

    expect(await screen.findByText("No accounts found")).toBeInTheDocument()
  })

  it("a network without mention search shows nothing and stops asking", async () => {
    const asked = answer([], "not_available_yet")
    const user = userEvent.setup()
    renderWithProviders(<Harness />)
    const box = screen.getByRole("textbox", { name: "post" })

    await user.type(box, "@ab")
    await waitFor(() => expect(asked.length).toBe(1))
    await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull())
    await user.type(box, " @cd")
    await new Promise((r) => setTimeout(r, 400))

    expect(asked).toHaveLength(1)
    expect(screen.queryByRole("listbox")).toBeNull()
  })

  it("Enter with the list closed is an ordinary newline", async () => {
    const user = userEvent.setup()
    renderWithProviders(<Harness />)
    const box = screen.getByRole("textbox", { name: "post" }) as HTMLTextAreaElement

    await user.type(box, "one{Enter}two")

    expect(box.value).toBe("one\ntwo")
  })

  it("asks once typing pauses, and X's paid exact check only after a longer pause on a whole handle", async () => {
    const asked = answer([], "available", "x")
    const user = userEvent.setup()
    renderWithProviders(<Harness />)
    const box = screen.getByRole("textbox", { name: "post" })

    await user.type(box, "@jack")
    // Typed straight through: no request per prefix, then one for the whole query.
    await waitFor(() => expect(asked).toEqual(["jack"]))
    await waitFor(() => expect(asked).toEqual(["jack", "jack!exact"]))
  })

  it("Bluesky never asks for the exact check", async () => {
    const asked = answer([ALICE], "available", "bluesky")
    const user = userEvent.setup()
    renderWithProviders(<Harness />)

    await user.type(screen.getByRole("textbox", { name: "post" }), "@alice")
    await screen.findAllByRole("option")
    await new Promise((r) => setTimeout(r, 900))
    // A prefix asked when a loaded run stalled typing past the debounce is not
    // this test's subject: no exact check is.
    expect(asked.filter((q) => q.endsWith("!exact"))).toEqual([])
    expect(asked.at(-1)).toBe("alice")
  })

  it("X: no exact check while a free answer starts with the query", async () => {
    const asked = answer([{ ...ALICE, handle: "alice_archive" }], "available", "x")
    const user = userEvent.setup()
    renderWithProviders(<Harness />)

    await user.type(screen.getByRole("textbox", { name: "post" }), "@alic")
    await screen.findAllByRole("option")
    await new Promise((r) => setTimeout(r, 1200))
    expect(asked.filter((q) => q.endsWith("!exact"))).toEqual([])
    expect(asked.at(-1)).toBe("alic")
  })
})

describe("wantsExactLookup", () => {
  const x = (handles: string[]) => ({
    platform: "x",
    results: handles.map((handle) => ({ handle, display_name: null, avatar_url: null, verified: null, source: "archive" as const })),
  })
  const none = new Set<string>()

  it("needs X and 4+ handle characters", () => {
    expect(wantsExactLookup(x([]), "bob", none)).toBe(false)
    expect(wantsExactLookup(x([]), "bobby", none)).toBe(true)
    expect(wantsExactLookup({ ...x([]), platform: "bluesky" }, "bobby", none)).toBe(false)
    expect(wantsExactLookup(x([]), "two words", none)).toBe(false)
  })

  it("skips a query a free answer starts with", () => {
    expect(wantsExactLookup(x(["Alice_archive"]), "alice", none)).toBe(false)
    expect(wantsExactLookup(x(["bob"]), "alice", none)).toBe(true)
  })

  it("skips a prefix of a handle already checked this session", () => {
    const checked = new Set(["alice"])
    expect(wantsExactLookup(x([]), "alic", checked)).toBe(false)
    expect(wantsExactLookup(x([]), "alice", checked)).toBe(false)
    expect(wantsExactLookup(x([]), "alicex", checked)).toBe(true)
  })
})

describe("MentionAutocomplete placement", () => {
  it("follows the caret when the page or the composer's pane scrolls", async () => {
    answer([ALICE])
    const user = userEvent.setup()
    renderWithProviders(<Harness />)
    const box = screen.getByRole("textbox", { name: "post" })
    await user.type(box, "@al")
    const list = await screen.findByRole("listbox", { name: "Accounts to mention" })
    const before = list.style.top

    // The pane scrolled 120 px up: the textarea now sits higher on screen.
    const rect = box.getBoundingClientRect()
    box.getBoundingClientRect = () => ({
      x: rect.x, y: rect.y - 120, left: rect.left, right: rect.right, width: rect.width, height: rect.height,
      top: rect.top - 120, bottom: rect.bottom - 120, toJSON: () => ({}),
    })
    fireEvent.scroll(document.body)

    await waitFor(() => expect(list.style.top).not.toBe(before))
    expect(parseFloat(list.style.top)).toBe(parseFloat(before) - 120)
  })
})
