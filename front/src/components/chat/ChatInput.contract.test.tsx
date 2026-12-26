import { useState } from "react";
import { act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { useChatInputState } from "@/hooks/useChatInputState";
import { makeReferenceData } from "@/test/factories/reference";
import { renderWithProviders, screen, waitFor } from "@/test/render";
import { makeReferenceValue } from "@/test/render/providers";
import { ChatInput, type ChatInputProps } from "./ChatInput";

const access = vi.hoisted(() => {
  const state = { isReadOnly: false, planFirst: vi.fn(() => state.isReadOnly) };
  return state;
});
vi.mock("@/hooks/useAccessState", () => ({ useAccessState: () => access }));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

function ControlledComposer(props: Partial<ChatInputProps>) {
  const state = useChatInputState({ scope: "posts" });
  const [value, onValueChange] = useState("A controlled request");
  return <ChatInput {...state} value={value} onValueChange={onValueChange} {...props} />;
}

function mount(props: Partial<ChatInputProps>) {
  return renderWithProviders(
    <ReferenceDataContext.Provider value={makeReferenceValue({ data: makeReferenceData() })}>
      <ControlledComposer {...props} />
    </ReferenceDataContext.Provider>,
  );
}

beforeEach(() => {
  access.isReadOnly = false;
  access.planFirst.mockClear();
});

describe.each([false, true])("controlled composer (simple=%s)", (simple) => {
  it("keeps the host footer and restores controlled text when submission fails", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>(async () => { throw new Error("offline"); });
    mount({ simple, footer: <button>Host action</button>, hideModelDropdown: true, onSubmit });
    const input = await screen.findByTestId("chat-composer");
    await waitFor(() => expect(screen.getByRole("button", { name: "Send message" })).toBeEnabled());
    expect(screen.getByRole("button", { name: "Host action" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Translate" })).not.toBeInTheDocument();

    await user.click(input);
    await user.keyboard("{Enter}");

    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
    expect(onSubmit.mock.calls[0][0].message).toBe("A controlled request");
    await waitFor(() => expect(input).toHaveValue("A controlled request"));
  });

  it("routes Stop to the host without submitting", async () => {
    const user = userEvent.setup();
    const onStop = vi.fn();
    const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>();
    mount({ simple, isLoading: true, onStop, onSubmit });
    await user.click(await screen.findByRole("button", { name: "Stop" }));
    expect(onStop).toHaveBeenCalledOnce();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("view mode: one may type, Send opens the plans and the words stay", async () => {
    access.isReadOnly = true;
    const user = userEvent.setup();
    const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>();
    mount({ simple, onSubmit });
    const input = await screen.findByTestId("chat-composer");
    await user.type(input, " about tea");
    await waitFor(() => expect(screen.getByRole("button", { name: "Send message" })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Send message" }));
    await user.click(input);
    await user.keyboard("{Enter}");
    expect(access.planFirst).toHaveBeenCalledTimes(2);
    expect(onSubmit).not.toHaveBeenCalled();
    expect(input).toHaveValue("A controlled request about tea");
  });
});

describe("a controlled composer whose send did not go", () => {
  it("keeps the text when the host sends nothing (a refused Recreate select, R2-18)", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>(async () => false);
    mount({ simple: true, hideModelDropdown: true, onSubmit });
    const input = await screen.findByTestId("chat-composer");
    await waitFor(() => expect(screen.getByRole("button", { name: "Send message" })).toBeEnabled());

    await user.click(input);
    await user.keyboard("{Enter}");

    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
    await waitFor(() => expect(input).toHaveValue("A controlled request"));
  });

  it.each([
    ["fails", (reject: (err: Error) => void) => reject(new Error("offline"))],
    ["is refused by the host", (_reject: (err: Error) => void, resolve: (sent: false) => void) => resolve(false)],
  ])("keeps words typed while the send is out when it %s", async (_, end) => {
    const user = userEvent.setup();
    let finish: () => void = () => {};
    const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>(() => new Promise<boolean>((resolve, reject) => { finish = () => end(reject, resolve); }));
    mount({ simple: true, hideModelDropdown: true, onSubmit });
    const input = await screen.findByTestId("chat-composer");
    await waitFor(() => expect(screen.getByRole("button", { name: "Send message" })).toBeEnabled());

    await user.click(input);
    await user.keyboard("{Enter}");
    await waitFor(() => expect(input).toHaveValue(""));
    await user.type(input, "and one more thing");
    await act(async () => finish());

    await waitFor(() => expect(input).toHaveValue("A controlled request\nand one more thing"));
  });
});
