/**
 * The Translate quick action: its sentence lands in the message box for the user
 * to read, and the send carries intent "translate" with the picked languages —
 * the server adds the copies from those, never from the sentence's words.
 * Erasing the sentence turns the chip off, and the send is then a
 * plain message.
 */
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { useChatInputState } from "@/hooks/useChatInputState";
import { makeReferenceData } from "@/test/factories/reference";
import { renderWithProviders, screen, waitFor } from "@/test/render";
import { makeReferenceValue } from "@/test/render/providers";

import { ChatInput, type ChatInputOptions } from "./ChatInput";

vi.mock("@/hooks/useAccessState", () => ({
  useAccessState: () => ({ state: "active", isReadOnly: false, plan: "pro", planFirst: () => false }),
}));

function Composer({ onSubmit }: { onSubmit: (options: ChatInputOptions) => Promise<void> }) {
  const state = useChatInputState({ scope: "posts" });
  return <ChatInput {...state} simple modeSlug="auto" onSubmit={onSubmit} />;
}

function mount(onSubmit: (options: ChatInputOptions) => Promise<void>) {
  const data = makeReferenceData();
  const wrap = (children: ReactNode) => (
    <ReferenceDataContext.Provider value={makeReferenceValue({ data })}>{children}</ReferenceDataContext.Provider>
  );
  return renderWithProviders(wrap(<Composer onSubmit={onSubmit} />));
}

async function pickUkrainian(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "Translate" }));
  await user.click(await screen.findByRole("menuitemcheckbox", { name: "Ukrainian" }));
  await user.keyboard("{Escape}");
}

describe("Translate quick action", () => {
  it("sends intent translate with the picked languages", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn<(options: ChatInputOptions) => Promise<void>>(async () => {});
    mount(onSubmit);
    await pickUkrainian(user);

    const box = screen.getByRole("textbox");
    await waitFor(() => expect(box).toHaveValue("Add Ukrainian translation."));
    await user.click(box);
    await user.keyboard("{Enter}");

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      message: "Add Ukrainian translation.",
      intent: "translate",
      translateLanguages: [{ slug: "uk", name: "Ukrainian" }],
    });
  });

  it("sends no intent once the user erased the sentence", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn<(options: ChatInputOptions) => Promise<void>>(async () => {});
    mount(onSubmit);
    await pickUkrainian(user);

    const box = screen.getByRole("textbox");
    await waitFor(() => expect(box).toHaveValue("Add Ukrainian translation."));
    await user.clear(box);
    await user.type(box, "Make it shorter");
    await user.keyboard("{Enter}");

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const options = onSubmit.mock.calls[0][0];
    expect(options.intent).toBeUndefined();
    expect(options.translateLanguages).toBeUndefined();
  });
});
