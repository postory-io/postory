/** A chat composer's typed, unsent message outlives a remount (a reload), per user and chat: cleared
 * by a send or an emptied field, kept when the send is refused, never a card's held turn, never read-only. */
import { StrictMode, useEffect, useState } from "react";
import { act, fireEvent, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { useChatInputState } from "@/hooks/useChatInputState";
import { dropUnsentExcept, unsentKey } from "@/lib/unsentDraft";
import { makeReferenceData } from "@/test/factories/reference";
import { renderWithProviders, screen } from "@/test/render";
import { makeReferenceValue } from "@/test/render/providers";
import { ChatInput, type ChatInputProps } from "./ChatInput";
import { useComposerImageSettings, type ComposerFill } from "./imageMode/useComposerImageSettings";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
const access = vi.hoisted(() => {
  const state = { isReadOnly: false, planFirst: vi.fn(() => state.isReadOnly) };
  return state;
});
vi.mock("@/hooks/useAccessState", () => ({ useAccessState: () => access }));
vi.mock("@/services/aiImages", () => ({ MATCH_ASPECT: "match", getAiImageModels: vi.fn(async () => { throw new Error("none"); }) }));

const CHAT = unsentKey("u1", { sessionId: "s1" })!;
const outside: { fill: ((fill: ComposerFill) => void) | null } = { fill: null };

function Composer(props: Partial<ChatInputProps>) {
  const state = useChatInputState({ scope: "posts" });
  const [value, onValueChange] = useState("");
  const imageSettings = useComposerImageSettings({ source: "composer_chat", enabled: false });
  useEffect(() => {
    outside.fill = imageSettings.fill;
  });
  return <ChatInput {...state} simple modeSlug="auto" value={value} onValueChange={onValueChange} imageSettings={imageSettings} {...props} />;
}

function mount(key: string | null = CHAT, props: Partial<ChatInputProps> = {}) {
  return renderWithProviders(
    <StrictMode>
      <ReferenceDataContext.Provider value={makeReferenceValue({ data: makeReferenceData() })}>
        <Composer unsent={{ key }} {...props} />
      </ReferenceDataContext.Provider>
    </StrictMode>,
  );
}

const box = async () => (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
const type = async (text: string) => fireEvent.change(await box(), { target: { value: text } });

/** What the composer holds after the page goes and another composer (the same by default) mounts. */
async function afterRemount(view: { unmount: () => void }, key: string | null = CHAT): Promise<string> {
  view.unmount();
  const again = mount(key);
  const value = (await box()).value;
  again.unmount();
  return value;
}

beforeEach(() => {
  access.isReadOnly = false;
  access.planFirst.mockClear();
  dropUnsentExcept(null);
});

describe("an unsent message", () => {
  it("comes back in its own composer only — not another chat's, another user's, or one that keeps none", async () => {
    const view = mount();
    await type("My half-typed idea");
    expect(await afterRemount(view)).toBe("My half-typed idea");
    expect(await afterRemount(mount(), unsentKey("u1", { sessionId: "s2" }))).toBe("");
    expect(await afterRemount(mount(), unsentKey("u1", "home"))).toBe("");
    expect(await afterRemount(mount(), unsentKey("u2", { sessionId: "s1" }))).toBe("");
    expect(await afterRemount(mount(), null)).toBe("");
    expect(await afterRemount(mount())).toBe("My half-typed idea");
  });

  it("is gone once the field is cleared", async () => {
    const view = mount();
    await type("My half-typed idea");
    await type("");
    expect(await afterRemount(view)).toBe("");
  });

  it("is gone once it went out", async () => {
    const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>(async () => true);
    const view = mount(CHAT, { onSubmit });
    await type("Write it");
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
    expect(await afterRemount(view)).toBe("");
  });

  it.each([
    ["refused by the page", async () => false],
    ["refused by the server", async () => { throw new Error("busy"); }],
  ])("is still there when its send was %s", async (_, answer) => {
    const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>(answer);
    const view = mount(CHAT, { onSubmit });
    await type("Write it");
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(async () => expect(await box()).toHaveValue("Write it"));
    expect(onSubmit).toHaveBeenCalledOnce();
    expect(await afterRemount(view)).toBe("Write it");
  });

  it("is never a card's held turn; its words edited are a message", async () => {
    const recreate = { text: "Recreate post 2", recreate: { postId: "p2" } };
    const view = mount();
    await box();
    act(() => outside.fill!(recreate));
    await waitFor(async () => expect(await box()).toHaveValue("Recreate post 2"));
    expect(await afterRemount(view)).toBe("");

    const edited = mount();
    await box();
    act(() => outside.fill!(recreate));
    await type("Recreate post 2 but shorter");
    expect(await afterRemount(edited)).toBe("Recreate post 2 but shorter");
  });

  it("never lands over words already in the field", async () => {
    const view = mount();
    await type("Older words");
    view.unmount();
    mount(CHAT, { value: "Seeded", onValueChange: vi.fn() });
    expect((await box()).value).toBe("Seeded");
  });

  it("view mode keeps the half-typed words too", async () => {
    const view = mount();
    await type("My half-typed idea");
    view.unmount();
    access.isReadOnly = true;
    mount();
    expect((await box()).value).toBe("My half-typed idea");
  });
});
