/**
 * The elements in the composer: the `@` menu lists them first, a
 * letter searches them, a pick puts `@slug` in the text in colour, the gallery's tile toggles it,
 * the skills an item brings take room, and the server's refusals keep the text.
 */
import { http, HttpResponse } from "msw";
import { toast } from "sonner";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useChatInputState } from "@/hooks/useChatInputState";
import { announceElementsChanged } from "@/hooks/useElements";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { ApiError } from "@/services/api";
import { networksCatalog } from "@/test/factories/networks";
import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { screen, userEvent, waitFor, within } from "@/test/render";
import { renderWith } from "@/test/render/providers";

import { ChatInput, type ChatInputOptions } from "./ChatInput";

vi.mock("@/hooks/useAccessState", () => ({ useAccessState: () => ({ state: "active", isReadOnly: false, plan: "pro", planFirst: () => false }) }));
vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }));

const wireItem = (slug: string, name: string, text: string) => ({
  id: `b-${slug}`, slug, name, category: "other", text, images: [], order: 0, last_used_at: null,
  created_at: "2026-11-30T08:00:00Z", updated_at: "2026-11-30T08:00:00Z",
});
const wireSkill = (n: number) => ({
  id: `s-${n}`, slug: `skill-${n}`, name: `Skill ${n}`, kind: "general", description: "d", instructions: "i", always: false,
  is_default: false, enabled: true, order: n, last_used_at: null, created_at: "2026-11-22T08:00:00Z", updated_at: "2026-11-22T08:00:00Z",
});
const NAME = wireItem("brand-name", "Назва бренду", "Postory");
const LOUD = wireItem("loud", "Loud voice", "Be loud /skill-1 /skill-2");

type Submit = (options: ChatInputOptions) => Promise<void>;

function Composer({ onSubmit }: { onSubmit: Submit }) {
  const state = useChatInputState({ scope: "posts" });
  return <ChatInput {...state} simple modeSlug="auto" onSubmit={onSubmit} />;
}

async function mount(onSubmit: Submit = async () => {}, items = [NAME, LOUD]) {
  server.use(
    http.get(api("/api/elements"), () => HttpResponse.json({ items, limit: 100 })),
    http.get(api("/api/skills"), () => HttpResponse.json({ skills: [1, 2, 3, 4, 5, 6].map(wireSkill), limit: 50 })),
  );
  renderWith(<Composer onSubmit={onSubmit} />, { auth: { user: makeUser() }, referenceData: true });
  const field = await screen.findByTestId("chat-composer");
  // Both lists are read: the gallery and the panel show them.
  await userEvent.click(screen.getByTestId("composer-skills"));
  await within(await screen.findByTestId("skills-gallery")).findByText("Skill 6");
  await userEvent.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByTestId("skills-gallery")).toBeNull());
  if (items.length > 0) {
    await userEvent.click(screen.getByTestId("composer-elements"));
    await within(await screen.findByTestId("elements-gallery")).findByRole("checkbox", { name: `Add ${items[0].name}` });
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByTestId("elements-gallery")).toBeNull());
  }
  return field as HTMLTextAreaElement;
}

beforeEach(() => {
  setNetworksCatalog(networksCatalog());
  vi.mocked(toast).mockClear();
});

describe("the @ menu's elements", () => {
  it("lists them on @ and on a letter that finds one, on nothing else; Enter then sends", async () => {
    const onSubmit = vi.fn<Submit>(async () => {});
    const field = await mount(onSubmit);
    for (const text of ["me@", " @5", " $br", " "]) {
      await userEvent.type(field, text);
      expect(screen.queryByTestId("connector-menu")).toBeNull();
    }
    expect(field).toHaveAttribute("aria-expanded", "false");
    await userEvent.type(field, "@");
    expect(within(screen.getByTestId("connector-menu")).getAllByRole("option")).toHaveLength(2);
    await userEvent.type(field, "br");
    expect(within(screen.getByTestId("connector-menu")).getAllByRole("option")).toHaveLength(1);
    expect(field).toHaveAttribute("aria-expanded", "true");
    expect(field).toHaveAttribute("aria-controls", screen.getByTestId("connector-menu").id);
    // Escape closes it until the query changes; with no menu Enter sends.
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByTestId("connector-menu")).toBeNull();
    expect(field).toHaveAttribute("aria-expanded", "false");
    await userEvent.keyboard("{Enter}");
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });

  it("puts the picked @slug in the text in colour, and the send names its items", async () => {
    const onSubmit = vi.fn<Submit>(async () => {});
    const field = await mount(onSubmit);
    await userEvent.type(field, "About @бр{Enter}");
    expect(field).toHaveValue("About @brand-name ");
    expect(onSubmit).not.toHaveBeenCalled();
    await userEvent.type(field, "{Backspace}, now");
    expect(within(screen.getByTestId("skill-text-mirror")).getByText("@brand-name")).toBeInTheDocument();
    await userEvent.keyboard("{Enter}");
    expect(onSubmit.mock.calls[0][0]).toMatchObject({ message: "About @brand-name, now", elementItems: [{ slug: "brand-name" }] });
  });

  it("is never open with the / menu", async () => {
    const field = await mount();
    await userEvent.type(field, "/(@br");
    expect(screen.getByTestId("skill-slash-menu")).toHaveTextContent(/^No matching skills/);
    expect(screen.queryByTestId("connector-menu")).toBeNull();
    expect(field).toHaveAttribute("aria-controls", screen.getByTestId("skill-slash-menu").id);
    await userEvent.clear(field);
    await userEvent.type(field, "@br");
    expect(screen.queryByTestId("skill-slash-menu")).toBeNull();
    expect(screen.getByTestId("connector-menu")).toBeInTheDocument();
  });

  it("lists an item changed in a chat, with no reload", async () => {
    const field = await mount();
    server.use(http.get(api("/api/elements"), () => HttpResponse.json({ items: [NAME, wireItem("logo", "Logo", "x")], limit: 100 })));
    announceElementsChanged();
    await waitFor(async () => {
      await userEvent.clear(field);
      await userEvent.type(field, "@lo");
      expect(screen.getByTestId("connector-menu")).toHaveTextContent("@logo");
    });
  });
});

describe("the gallery", () => {
  it("a tile's plus puts @slug in the text and takes it out, the gallery staying; the button counts it", async () => {
    const field = await mount();
    await userEvent.type(field, "Write");
    await userEvent.click(screen.getByTestId("composer-elements"));
    const toggle = await screen.findByRole("checkbox", { name: "Add Назва бренду" });
    await userEvent.click(toggle);
    expect(field).toHaveValue("Write @brand-name ");
    expect(toggle).toHaveAttribute("aria-checked", "true");
    expect(screen.getByTestId("elements-gallery-count")).toHaveTextContent("1 in this message");
    expect(screen.getByTestId("composer-elements")).toHaveAccessibleName("Elements: 1 in this message");
    await userEvent.click(toggle);
    expect(field).toHaveValue("Write ");
    expect(screen.getByTestId("elements-gallery")).toBeInTheDocument();
  });

  it("a tile's click puts @slug in the text and closes", async () => {
    const field = await mount();
    await userEvent.click(screen.getByTestId("composer-elements"));
    const gallery = await screen.findByTestId("elements-gallery");
    await userEvent.click(within(gallery).getByRole("button", { name: /^Loud voice, Other, @loud$/ }));
    await waitFor(() => expect(screen.queryByTestId("elements-gallery")).toBeNull());
    expect(field).toHaveValue("@loud ");
  });
});

describe("a elements that failed to load", () => {
  it("is said in the gallery, not shown as an empty kit, and read again by its button", async () => {
    server.use(http.get(api("/api/elements"), () => new HttpResponse(null, { status: 500 })));
    renderWith(<Composer onSubmit={async () => {}} />, { auth: { user: makeUser() }, referenceData: true });
    await userEvent.click(await screen.findByTestId("composer-elements"));
    const gallery = await screen.findByTestId("elements-gallery");
    expect(await within(gallery).findByText("Couldn’t load your elements")).toBeInTheDocument();
    server.use(http.get(api("/api/elements"), () => HttpResponse.json({ items: [NAME], limit: 100 })));
    await userEvent.click(within(gallery).getByTestId("elements-gallery-retry"));
    expect(await within(gallery).findByRole("checkbox", { name: "Add Назва бренду" })).toBeInTheDocument();
  });
});

describe("the skills an item brings", () => {
  it("take room among the five: a pick past it is refused, and typed past it the send waits", async () => {
    const onSubmit = vi.fn<Submit>(async () => {});
    const field = await mount(onSubmit);
    await userEvent.type(field, "/skill-3 /skill-4 /skill-5 /skill-6 @lou{Enter}");
    expect(field).toHaveValue("/skill-3 /skill-4 /skill-5 /skill-6 ");
    expect(toast).toHaveBeenCalledWith("Up to 5 skills per message, counting those your elements add");
    await userEvent.type(field, "@loud now{Enter}");
    expect(onSubmit).not.toHaveBeenCalled();
    expect(field).toHaveValue("/skill-3 /skill-4 /skill-5 /skill-6 @loud now");
    // A skill typed beside the item that brings it is one skill.
    await userEvent.clear(field);
    await userEvent.type(field, "/skill-1 /skill-2 /skill-3 /skill-4 /skill-5 @loud now{Enter}");
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });
});

describe("the server's refusals", () => {
  it.each([
    ["element_message_too_long", "With its elements this message is over 50,000 characters. Use fewer items or shorten it."],
    ["skill_limit_reached", "Up to 5 skills per message, counting those your elements add. Remove some to send it."],
    ["element_too_many_photos", "Up to 10 photos per message, counting element images (this one has 12). Remove photos or name fewer items."],
  ])("%s is said by its code, the text kept", async (code, words) => {
    const field = await mount(async () => {
      throw new ApiError(422, "No.", { body: { detail: "No.", code, limit: 10, count: 12 } });
    });
    await userEvent.type(field, "About @brand-name now{Enter}");
    await waitFor(() => expect(toast).toHaveBeenCalledWith(words));
    expect(field).toHaveValue("About @brand-name now");
  });
});
