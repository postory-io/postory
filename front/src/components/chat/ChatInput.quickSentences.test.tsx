/**
 * The Hook, CTA and Shorten to quick actions: each toggle writes its sentence into
 * the message box, and toggling it off takes out exactly that sentence, whatever
 * else is in the box.
 */
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { useChatInputState } from "@/hooks/useChatInputState";
import { makeReferenceData } from "@/test/factories/reference";
import { renderWithProviders, screen, waitFor } from "@/test/render";
import { makeReferenceValue } from "@/test/render/providers";

import { ChatInput } from "./ChatInput";

vi.mock("@/hooks/useAccessState", () => ({
  useAccessState: () => ({ state: "active", isReadOnly: false, plan: "pro", planFirst: () => false }),
}));

const HOOK =
  "Rewrite only the opening line to lead with the strongest fact or claim already in this post. Change nothing else and add no new facts.";
const CTA = "Add one natural call to action at the end that follows from this post. Change nothing else.";

const onSubmit = vi.fn(async () => {});

function Composer() {
  const state = useChatInputState({ scope: "posts" });
  return <ChatInput {...state} simple modeSlug="auto" onSubmit={onSubmit} />;
}

async function mount() {
  renderWithProviders(
    <ReferenceDataContext.Provider value={makeReferenceValue({ data: makeReferenceData() })}>
      <Composer />
    </ReferenceDataContext.Provider>,
  );
  await screen.findByRole("button", { name: "Hook" });
  return {
    user: userEvent.setup(),
    box: screen.getByRole("textbox"),
    button: (name: string) => screen.getByRole("button", { name }),
  };
}

describe("quick action sentences", () => {
  it("adds and takes out each sentence among the others, whichever goes first", async () => {
    const { user, box, button } = await mount();
    await user.click(button("Hook"));
    await waitFor(() => expect(box).toHaveValue(HOOK));
    await user.click(button("CTA"));
    await waitFor(() => expect(box).toHaveValue(`${HOOK}\n${CTA}`));
    await user.click(button("Shorten to"));
    await user.click(await screen.findByRole("menuitem", { name: "280 (X)" }));
    const cut = "Make it up to 280 characters.";
    await waitFor(() => expect(box).toHaveValue(`${HOOK}\n${CTA}\n${cut}`));

    await user.click(button("Hook"));
    await waitFor(() => expect(box).toHaveValue(`${CTA}\n${cut}`));
    await user.click(button("CTA"));
    await waitFor(() => expect(box).toHaveValue(cut));
    await user.click(button("Shorten to"));
    await user.click(await screen.findByRole("menuitem", { name: "280 (X)" }));
    await waitFor(() => expect(box).toHaveValue(""));
  });

  it("says a message of ready sentences alone holds none of the user's words", async () => {
    const { user, box, button } = await mount();
    await user.click(button("Hook"));
    await user.click(button("CTA"));
    await waitFor(() => expect(box).toHaveValue(`${HOOK}\n${CTA}`));
    await user.type(box, "{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenLastCalledWith(expect.objectContaining({ readyText: true })));

    await user.type(box, "Post 1 only.");
    await user.click(button("Hook"));
    await waitFor(() => expect(box).toHaveValue(`Post 1 only.\n${HOOK}`));
    await user.type(box, "{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenLastCalledWith(expect.objectContaining({ message: `Post 1 only.\n${HOOK}` })));
    expect(onSubmit).toHaveBeenLastCalledWith(expect.not.objectContaining({ readyText: true }));
  });

  it("keeps the user's own words, and an edited sentence turns its chip off", async () => {
    const { user, box, button } = await mount();
    await user.type(box, "Post 1 only.");
    await user.click(button("CTA"));
    await waitFor(() => expect(box).toHaveValue(`Post 1 only.\n${CTA}`));
    await user.click(button("CTA"));
    await waitFor(() => expect(box).toHaveValue("Post 1 only."));

    await user.click(button("CTA"));
    await user.type(box, "{Backspace}");
    // The chip is off: the next press adds the sentence again rather than hunting for the edited one.
    await user.click(button("CTA"));
    await waitFor(() => expect(box).toHaveValue(`Post 1 only.\n${CTA.slice(0, -1)}\n${CTA}`));
  });

  it("keeps the blank lines of the user's own text when a chip goes on and off", async () => {
    const { user, box, button } = await mount();
    await user.click(box);
    await user.paste("Post 1 only.\n\nKeep the second paragraph.");
    await user.click(button("Hook"));
    await waitFor(() => expect(box).toHaveValue(`Post 1 only.\n\nKeep the second paragraph.\n${HOOK}`));
    await user.click(button("Hook"));
    await waitFor(() => expect(box).toHaveValue("Post 1 only.\n\nKeep the second paragraph."));
  });
});
