/** The composer with photos: photos alone may be sent, a failed send puts them back, read-only and the Formatter have no paperclip. */
import { useState } from "react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { useChatInputState } from "@/hooks/useChatInputState";
import { uploadChatPhoto } from "@/services/chatAttachments";
import { jpegFile, makeFile } from "@/test/fakes/files";
import { makeReferenceData } from "@/test/factories/reference";
import { renderWithProviders, screen, waitFor } from "@/test/render";
import { makeReferenceValue } from "@/test/render/providers";
import { ChatInput, type ChatInputProps } from "./ChatInput";
import { useChatAttachments } from "./attachments/useChatAttachments";

const access = vi.hoisted(() => {
  const state = { isReadOnly: false, planFirst: vi.fn(() => state.isReadOnly) };
  return state;
});
vi.mock("@/hooks/useAccessState", () => ({ useAccessState: () => access }));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
vi.mock("@/services/chatAttachments", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/chatAttachments")>()),
  uploadChatPhoto: vi.fn(),
  deleteChatPhoto: vi.fn(async () => {}),
}));
vi.mock("@/lib/imageProcessing", () => ({ processImage: vi.fn(async (file: File) => file) }));

function Composer({ withPhotos = true, ...props }: Partial<ChatInputProps> & { withPhotos?: boolean }) {
  const state = useChatInputState({ scope: "posts" });
  const [value, onValueChange] = useState("");
  const attachments = useChatAttachments({ enabled: true, documents: true });
  return <ChatInput {...state} value={value} onValueChange={onValueChange} attachments={withPhotos ? attachments : undefined} {...props} />;
}

function mount(props: Partial<ChatInputProps> & { withPhotos?: boolean }) {
  return renderWithProviders(
    <ReferenceDataContext.Provider value={makeReferenceValue({ data: makeReferenceData() })}>
      <Composer {...props} />
    </ReferenceDataContext.Provider>,
  );
}

beforeEach(() => {
  access.isReadOnly = false;
  access.planFirst.mockClear();
  Object.defineProperty(URL, "createObjectURL", { configurable: true, value: vi.fn(() => "blob:local") });
  Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
  vi.mocked(uploadChatPhoto).mockReset().mockResolvedValue({
    id: "ph1", url: "https://cdn.test/ph1.jpg", mime_type: "image/jpeg", file_size: 9, width: 2, height: 1,
  });
});
afterEach(() => {
  Reflect.deleteProperty(URL, "createObjectURL");
  Reflect.deleteProperty(URL, "revokeObjectURL");
});

describe.each([false, true])("composer with photos (simple=%s)", (simple) => {
  it("sends photos alone and puts them back with the text when the send fails", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>(async () => { throw new Error("offline"); });
    mount({ simple, requireMessage: true, onSubmit });
    const send = await screen.findByRole("button", { name: "Send message" });
    if (!simple) expect(send).toBeDisabled();

    await user.upload(screen.getByTestId("chat-attach-input"), jpegFile(1000, "sunrise.jpg"));
    await waitFor(() => expect(screen.getByTestId("chat-attachment")).toHaveAttribute("data-status", "ready"));
    await waitFor(() => expect(send).toBeEnabled());

    await user.click(send);
    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
    expect(onSubmit.mock.calls[0][0]).toMatchObject({ message: "", photos: [{ id: "ph1", url: "https://cdn.test/ph1.jpg" }] });
    // The failure put the photo back, ready to send again.
    await waitFor(() => expect(screen.getByTestId("chat-attachment")).toHaveAttribute("data-status", "ready"));
  });

  it("holds Send while the strip has only failed photos and no words — no empty send (a Studio Recreate)", async () => {
    const user = userEvent.setup();
    vi.mocked(uploadChatPhoto).mockRejectedValueOnce(new TypeError("Failed to fetch"));
    const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>(async () => {});
    mount({ simple, modeSlug: "auto", onSubmit });
    const send = await screen.findByRole("button", { name: "Send message" });

    await user.upload(screen.getByTestId("chat-attach-input"), jpegFile(1000, "net.jpg"));
    await waitFor(() => expect(screen.getByTestId("chat-attachment")).toHaveAttribute("data-status", "error"));
    expect(send).toBeDisabled();
    await user.type(screen.getByRole("textbox"), "{Enter}");
    expect(onSubmit).not.toHaveBeenCalled();

    // Words make it a message: it goes out without the failed tile, which leaves the strip.
    await user.type(screen.getByRole("textbox"), "Hello");
    await waitFor(() => expect(send).toBeEnabled());
    await user.click(send);
    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
    expect(onSubmit.mock.calls[0][0]).toMatchObject({ message: "Hello" });
    expect(onSubmit.mock.calls[0][0].photos).toBeUndefined();
    expect(screen.queryByTestId("chat-attachment")).not.toBeInTheDocument();
  });

  it("view mode: a picked file opens the plans and nothing uploads", async () => {
    access.isReadOnly = true;
    const user = userEvent.setup();
    mount({ simple });
    expect(await screen.findByRole("button", { name: /^Attach photos/ })).toBeEnabled();
    await user.upload(screen.getByTestId("chat-attach-input"), jpegFile(1000, "sunrise.jpg"));
    expect(access.planFirst).toHaveBeenCalled();
    expect(uploadChatPhoto).not.toHaveBeenCalled();
    expect(screen.queryByTestId("chat-attachment")).not.toBeInTheDocument();
  });

  it("has no paperclip where the host takes no photos (the Formatter)", async () => {
    mount({ simple, withPhotos: false });
    await screen.findByRole("button", { name: "Send message" });
    expect(screen.queryByRole("button", { name: "Attach photos or videos" })).not.toBeInTheDocument();
  });
});

it("sends documents alone, as documents, and puts them back when the send fails", async () => {
  const user = userEvent.setup();
  vi.mocked(uploadChatPhoto).mockResolvedValue({ id: "d1", url: "", mime_type: "text/markdown", file_size: 9, name: "notes.md", pages: null, chars: 120 });
  const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>(async () => { throw new Error("offline"); });
  mount({ simple: true, requireMessage: true, onSubmit });
  const send = await screen.findByRole("button", { name: "Send message" });

  await user.upload(screen.getByTestId("chat-attach-input"), makeFile("notes.md", { type: "" }));
  await waitFor(() => expect(screen.getByTestId("chat-attachment")).toHaveAttribute("data-status", "ready"));
  expect(screen.getByTestId("chat-attachment-document")).toHaveTextContent("notes.md");
  expect(vi.mocked(uploadChatPhoto).mock.calls[0][0].type).toBe("text/markdown");
  await waitFor(() => expect(send).toBeEnabled());

  await user.click(send);
  await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
  expect(onSubmit.mock.calls[0][0]).toMatchObject({ message: "", photos: [{ id: "d1", document: { name: "notes.md", pages: null, chars: 120 } }] });
  await waitFor(() => expect(screen.getByTestId("chat-attachment-document")).toHaveTextContent("notes.md"));
});

it("refuses a photo with the Translate request rather than sending the pair", async () => {
  const { toast } = await import("sonner");
  const user = userEvent.setup();
  const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>();
  mount({ simple: true, modeSlug: "auto", onSubmit });
  await user.upload(await screen.findByTestId("chat-attach-input"), jpegFile());
  await waitFor(() => expect(screen.getByTestId("chat-attachment")).toHaveAttribute("data-status", "ready"));
  await user.click(screen.getByRole("button", { name: "Translate" }));
  await user.click(await screen.findByRole("menuitemcheckbox", { name: "Ukrainian" }));
  await user.keyboard("{Escape}");

  await user.click(screen.getByRole("button", { name: "Send message" }));
  expect(onSubmit).not.toHaveBeenCalled();
  expect(toast).toHaveBeenCalledWith("Files can't be sent with Translate. Send them on their own.");
  expect(screen.getByTestId("chat-attachment")).toHaveAttribute("data-status", "ready");
});
