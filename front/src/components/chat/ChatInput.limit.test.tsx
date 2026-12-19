/**
 * The chat message limit (`MAX_CHAT_MESSAGE_CHARS`, 50,000): the counter
 * shows the limit as the message nears it, Send is held past it with the reason under
 * the text, and the server's own length refusal is worded the same.
 */
import { fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { createIntl } from "react-intl";
import { describe, expect, it, vi } from "vitest";

import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { useChatInputState } from "@/hooks/useChatInputState";
import en from "@/locales/en.json";
import { ApiError } from "@/services/api";
import { makeReferenceData } from "@/test/factories/reference";
import { renderWithProviders, screen, waitFor } from "@/test/render";
import { makeReferenceValue } from "@/test/render/providers";

import { ChatInput, type ChatInputOptions } from "./ChatInput";
import { MAX_CHAT_MESSAGE_CHARS, isMessageTooLongRefusal } from "./chatMessageLimit";
import { chatSendErrorMessage } from "./chatSendError";

vi.mock("@/hooks/useAccessState", () => ({
  useAccessState: () => ({ state: "active", isReadOnly: false, plan: "pro", planFirst: () => false }),
}));

const TOO_LONG = "Messages can be up to 50,000 characters. Shorten this one to send it.";

function Composer({ onSubmit, footer }: { onSubmit: (options: ChatInputOptions) => Promise<void>; footer?: ReactNode }) {
  const state = useChatInputState({ scope: "posts" });
  return <ChatInput {...state} simple modeSlug="auto" onSubmit={onSubmit} footer={footer} />;
}

function mount(onSubmit: (options: ChatInputOptions) => Promise<void>, footer?: ReactNode) {
  const data = makeReferenceData();
  return renderWithProviders(
    <ReferenceDataContext.Provider value={makeReferenceValue({ data })}>
      <Composer onSubmit={onSubmit} footer={footer} />
    </ReferenceDataContext.Provider>,
  );
}

const paste = (length: number) => fireEvent.change(screen.getByRole("textbox"), { target: { value: "w".repeat(length) } });

describe("the chat message limit", () => {
  it("shows the plain count short of the limit, count / limit near it, and holds Send past it with the reason", async () => {
    const onSubmit = vi.fn<(options: ChatInputOptions) => Promise<void>>(async () => {});
    mount(onSubmit);

    paste(120);
    expect(screen.getByTestId("chat-composer-count")).toHaveTextContent(/^120$/);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    paste(46_000);
    expect(screen.getByTestId("chat-composer-count")).toHaveTextContent("46,000 / 50,000");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    paste(MAX_CHAT_MESSAGE_CHARS + 5);
    expect(screen.getByTestId("chat-composer-count")).toHaveTextContent("50,005 / 50,000");
    expect(screen.getByRole("alert")).toHaveTextContent(TOO_LONG);
    const send = screen.getByRole("button", { name: "Send message" });
    expect(send).toBeDisabled();

    // Enter never reaches the button: it is held too, and the text stays.
    const user = userEvent.setup();
    screen.getByRole("textbox").focus();
    await user.keyboard("{Enter}");
    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByRole("textbox")).toHaveValue("w".repeat(MAX_CHAT_MESSAGE_CHARS + 5));

    // Back at the limit: Send again, the reason gone.
    paste(MAX_CHAT_MESSAGE_CHARS);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Send message" })).toBeEnabled());
  });

  it("leaves the Formatter's composer (a footer host, its own limits) unlimited here", () => {
    mount(vi.fn(async () => {}), <div>footer</div>);
    paste(MAX_CHAT_MESSAGE_CHARS + 5);
    expect(screen.getByTestId("chat-composer-count")).toHaveTextContent(/^50005$/);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("the server's length refusal", () => {
  const detail = [{ type: "string_too_long", loc: ["body", "message"], msg: "String should have at most 50000 characters", ctx: { max_length: 50000 } }];
  const refusal = new ApiError(422, "String should have at most 50000 characters", { body: { detail } });

  it("is read by its type and field, never its words", () => {
    expect(isMessageTooLongRefusal(refusal)).toBe(true);
    const otherField = new ApiError(422, "x", { body: { detail: [{ ...detail[0], loc: ["body", "mode", "slug"] }] } });
    expect(isMessageTooLongRefusal(otherField)).toBe(false);
    expect(isMessageTooLongRefusal(new ApiError(422, "String should have at most 50000 characters"))).toBe(false);
  });

  it("is worded as the composer's reason", () => {
    const enIntl = createIntl({ locale: "en", messages: en as Record<string, string> });
    expect(chatSendErrorMessage(refusal, enIntl.formatMessage)).toBe(TOO_LONG);
  });
});
