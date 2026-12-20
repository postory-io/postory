/** The composer with a saved post attached: Send waits for words, the post goes by id and comes back when a send fails. */
import { useEffect, useState } from "react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { useChatInputState } from "@/hooks/useChatInputState";
import { makeReferenceData } from "@/test/factories/reference";
import { renderWithProviders, screen, waitFor } from "@/test/render";
import { makeReferenceValue } from "@/test/render/providers";
import { ChatInput, type ChatInputProps } from "./ChatInput";
import { useChatAttachments } from "./attachments/useChatAttachments";

vi.mock("@/hooks/useAccessState", () => ({ useAccessState: () => ({ isReadOnly: false, planFirst: () => false }) }));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const post = { id: "p1", status: "draft", text: "Hello", media_url: null, media_type: null, attachable: true };

function Composer(props: Partial<ChatInputProps>) {
  const state = useChatInputState({ scope: "posts" });
  const [value, onValueChange] = useState("");
  const attachments = useChatAttachments({ enabled: true, documents: true, posts: true });
  const { add } = attachments.posts;
  useEffect(() => { add(post); }, [add]);
  return <ChatInput {...state} value={value} onValueChange={onValueChange} attachments={attachments} {...props} />;
}

it("holds Send until there are words, sends the post, and puts it back when the send fails", async () => {
  const user = userEvent.setup();
  const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>(async () => { throw new Error("offline"); });
  renderWithProviders(
    <ReferenceDataContext.Provider value={makeReferenceValue({ data: makeReferenceData() })}>
      <Composer onSubmit={onSubmit} />
    </ReferenceDataContext.Provider>,
  );
  expect(await screen.findByTestId("chat-attached-post")).toBeInTheDocument();
  const send = screen.getByRole("button", { name: "Send message" });
  expect(send).toBeDisabled();
  await user.type(screen.getByRole("textbox"), "{Enter}");
  expect(onSubmit).not.toHaveBeenCalled();

  await user.type(screen.getByRole("textbox"), "shorter please");
  await waitFor(() => expect(send).toBeEnabled());
  await user.click(send);
  await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
  expect(onSubmit.mock.calls[0][0]).toMatchObject({ message: "shorter please", attachedPosts: [{ id: "p1" }] });
  await waitFor(() => expect(screen.getByTestId("chat-attached-post")).toBeInTheDocument());
});
