/**
 * A reply's media refs: `![name](ref)` resolves through the chat's resolver to the user's own
 * connector file or library file and shows as its picture, player or link; a ref no resolver knows, or one
 * the server did not find, never loads anything. A user's own pasted file link plays in their bubble.
 */
import { fireEvent } from "@testing-library/react";
import Markdown from "react-markdown";
import { describe, expect, it, vi } from "vitest";

import type { MediaRefItem } from "@/services/sessionMediaRefs";
import { renderWithProviders, screen, waitFor } from "@/test/render";

import { MediaRefContext, PastedFiles, pastedFileLinks } from "./ChatFileMedia";
import { AGENT_MARKDOWN_COMPONENTS, REMARK_PLUGINS } from "./MarkdownMedia";
import { chatUrlTransform, createMediaRefResolver, isMediaRef } from "./mediaRefResolver";
import { voiceStart } from "@/components/elements/voiceStart";

vi.mock("@/components/billing/BillingLimitProvider", async () =>
  (await import("@/test/fakes/billing")).billingProviderMock(() => ({ openBuyCredits: vi.fn() })));
vi.mock("@/components/billing/CreditReturnScope", () => ({ useCreditReturnPath: () => undefined }));

const FILE_ID = "3f2a9c1e-5b7d-4e2a-9c1f-0a1b2c3d4e5f";
const VIDEO: MediaRefItem = { ref: "1a2b3c4d:1", url: "https://d1.cloudfront.example/u/clip.mp4", kind: "video", name: "clip.mp4", host: "d1.cloudfront.example" };
const SONG: MediaRefItem = { ref: FILE_ID, url: "https://pub.r2.dev/u/song.mp3", kind: "audio", name: "song.mp3", host: "pub.r2.dev" };
const PAGE: MediaRefItem = { ref: "1a2b3c4d:3", url: "https://docs.example/page", kind: "link", name: "page", host: "docs.example" };

function reply(content: string, fetchRefs?: (refs: string[]) => Promise<MediaRefItem[]>) {
  const resolver = fetchRefs ? createMediaRefResolver(fetchRefs) : null;
  return renderWithProviders(
    <MediaRefContext.Provider value={resolver}>
      <Markdown remarkPlugins={REMARK_PLUGINS} components={AGENT_MARKDOWN_COMPONENTS} urlTransform={chatUrlTransform}>
        {content}
      </Markdown>
    </MediaRefContext.Provider>,
  );
}

describe("chatUrlTransform", () => {
  it("lets exactly the two ref shapes through and keeps the default for the rest", () => {
    expect(chatUrlTransform("1a2b3c4d:2")).toBe("1a2b3c4d:2");
    expect(chatUrlTransform(FILE_ID)).toBe(FILE_ID);
    expect(chatUrlTransform("javascript:alert(1)")).toBe("");
    expect(chatUrlTransform("1a2b3c4dx:2")).toBe("");
    expect(chatUrlTransform("https://a.example/x.png")).toBe("https://a.example/x.png");
    expect(isMediaRef("1a2b3c4d:123")).toBe(false);
  });
});

describe("a reply's media refs", () => {
  it("resolves every ref of a message in one call and shows each as its player or link", async () => {
    const fetchRefs = vi.fn(async () => [VIDEO, SONG, PAGE]);
    const { container } = reply(
      `Your files:\n\n![clip](1a2b3c4d:1)\n\n![song](${FILE_ID})\n\n![page](1a2b3c4d:3)\n\n![gone](1a2b3c4d:9)`,
      fetchRefs,
    );
    expect(await screen.findByTestId("inert-chat-media")).toHaveTextContent("gone · Media unavailable");
    expect(fetchRefs).toHaveBeenCalledExactlyOnceWith(["1a2b3c4d:1", FILE_ID, "1a2b3c4d:3", "1a2b3c4d:9"]);
    const video = container.querySelector("video")!;
    expect(video).toHaveAttribute("src", `${VIDEO.url}#t=0.1`);
    expect(video).toHaveAttribute("preload", "metadata");
    expect(container.querySelector("audio")).toHaveAttribute("src", SONG.url);
    // A library audio is the saved-file row: its name, and Media instead of the file's link.
    expect(screen.getByTestId("audio-row")).toHaveTextContent("song.mp3");
    expect(screen.getByRole("link", { name: "Open in Media" })).toHaveAttribute("href", "/media-library");
    const links = screen.getAllByTestId("chat-file-link");
    expect(links.map((a) => a.getAttribute("href"))).toEqual([VIDEO.url, PAGE.url]);
    expect(links[0]).toHaveTextContent("clip.mp4 · d1.cloudfront.example");
    expect(links[0]).toHaveAttribute("target", "_blank");
  });

  it("a file that cannot play falls back to its link with a short line", async () => {
    const { container } = reply("![clip](1a2b3c4d:1)", async () => [VIDEO]);
    await waitFor(() => expect(container.querySelector("video")).not.toBeNull());
    fireEvent.error(container.querySelector("video")!);
    expect(container.querySelector("video")).toBeNull();
    expect(screen.getByTestId("chat-file-link")).toHaveAttribute("href", VIDEO.url);
    expect(screen.getByText("Can't preview this here")).toBeInTheDocument();
  });

  it("a connector's audio is the same row with its link, and falls back to the link when it cannot load", async () => {
    const track: MediaRefItem = { ...SONG, ref: "1a2b3c4d:2" };
    const { container } = reply("![song](1a2b3c4d:2)", async () => [track]);
    expect(await screen.findByRole("link", { name: "Open link" })).toHaveAttribute("href", track.url);
    expect(screen.getByTestId("audio-row")).toHaveTextContent("song.mp3");
    fireEvent.error(container.querySelector("audio")!);
    expect(screen.queryByTestId("audio-row")).toBeNull();
    expect(screen.getByText("Can't preview this here")).toBeInTheDocument();
  });

  it("a connector's file is saved to Media once by Save to Media, then opens there and adds as an element without a second save", async () => {
    const track: MediaRefItem = { ...SONG, ref: "1a2b3c4d:2" };
    const save = vi.fn(async () => ({ asset_id: FILE_ID, name: "song.mp3", media_type: "audio", duplicate: false }));
    renderWithProviders(
      <MediaRefContext.Provider value={createMediaRefResolver(async () => [track], save)}>
        <Markdown remarkPlugins={REMARK_PLUGINS} components={AGENT_MARKDOWN_COMPONENTS} urlTransform={chatUrlTransform}>
          {"![song](1a2b3c4d:2)"}
        </Markdown>
      </MediaRefContext.Provider>,
    );
    expect(await screen.findByRole("link", { name: "Open link" })).toHaveAttribute("href", track.url);
    fireEvent.click(screen.getByRole("button", { name: "Save to Media" }));
    expect(await screen.findByRole("link", { name: "Open in Media" })).toHaveAttribute("href", "/media-library");
    expect(save).toHaveBeenCalledExactlyOnceWith("1a2b3c4d:2");
    fireEvent.click(screen.getByRole("button", { name: "Add as element" }));
    expect(save).toHaveBeenCalledTimes(1);
  });

  it("a voice a connector spoke opens as a voice Element named after it, its text saying which voice it is", async () => {
    const track: MediaRefItem = { ...SONG, ref: "1a2b3c4d:2" };
    const save = vi.fn(async () => ({ asset_id: FILE_ID, name: "song.mp3", media_type: "audio", duplicate: false,
      voice: { connector: "MiniMax", voice_id: "English_CalmWoman" } }));
    renderWithProviders(
      <MediaRefContext.Provider value={createMediaRefResolver(async () => [track], save)}>
        <Markdown remarkPlugins={REMARK_PLUGINS} components={AGENT_MARKDOWN_COMPONENTS} urlTransform={chatUrlTransform}>
          {"![song](1a2b3c4d:2)"}
        </Markdown>
      </MediaRefContext.Provider>,
    );
    expect(voiceStart({ connector: "MiniMax", voice_id: "English_CalmWoman" })).toEqual({
      name: "English CalmWoman", text: "MiniMax voice English_CalmWoman. " });
    expect(voiceStart(null)).toEqual({});
    fireEvent.click(await screen.findByRole("button", { name: "Add as element" }));
    await waitFor(() => expect(save).toHaveBeenCalledOnce());
  });

  it("a `[text](ref)` link opens the file once resolved", async () => {
    reply("Here is [the link](1a2b3c4d:1).", async () => [VIDEO]);
    expect(await screen.findByRole("link", { name: "the link" })).toHaveAttribute("href", VIDEO.url);
  });

  it("without the chat's resolver a ref loads nothing and reads unavailable", () => {
    const { container } = reply("![clip](1a2b3c4d:1)");
    expect(container.querySelectorAll("img, video, audio")).toHaveLength(0);
    expect(screen.getByTestId("inert-chat-media")).toHaveTextContent("clip · Media unavailable");
  });

  it("a failed call reads as not found and the next render asks again", async () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const fetchRefs = vi.fn<(refs: string[]) => Promise<MediaRefItem[]>>().mockRejectedValueOnce(new Error("down"));
    fetchRefs.mockResolvedValue([VIDEO]);
    const resolver = createMediaRefResolver(fetchRefs);
    expect(await resolver.get("1a2b3c4d:1")).toBeNull();
    expect(await resolver.get("1a2b3c4d:1")).toEqual(VIDEO);
    expect(resolver.peek("1a2b3c4d:1")).toEqual(VIDEO);
    expect(fetchRefs).toHaveBeenCalledTimes(2);
    error.mockRestore();
  });

  it("asks at most 20 refs per call", async () => {
    const fetchRefs = vi.fn(async (refs: string[]) => refs.map((ref) => ({ ...PAGE, ref })));
    const resolver = createMediaRefResolver(fetchRefs);
    await Promise.all(Array.from({ length: 25 }, (_, n) => resolver.get(`1a2b3c4d:${n}`)));
    expect(fetchRefs.mock.calls.map(([refs]) => refs.length)).toEqual([20, 5]);
  });
});

describe("a user's pasted file links", () => {
  it("finds direct image, video and audio links, not pages", () => {
    expect(pastedFileLinks("see https://cdn.example/a.mp4, https://site.example/post and https://cdn.example/b.mp3.")).toEqual([
      { url: "https://cdn.example/a.mp4", kind: "video" },
      { url: "https://cdn.example/b.mp3", kind: "audio" },
    ]);
  });

  it("plays them in the bubble with their link", () => {
    const { container } = renderWithProviders(<PastedFiles text="https://cdn.example/x/clip.mp4 and https://cdn.example/pic.png" />);
    expect(container.querySelector("video")).toHaveAttribute("src", "https://cdn.example/x/clip.mp4#t=0.1");
    expect(container.querySelector("img")).toHaveAttribute("src", "https://cdn.example/pic.png");
    expect(screen.getAllByTestId("chat-file-link")[0]).toHaveTextContent("clip.mp4 · cdn.example");
  });
});
