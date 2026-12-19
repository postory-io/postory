/**
 * A Studio post written for several accounts shows an "All" tab first — the shared
 * text, edited on the card, the tab it opens on (as the composer's
 * "All channels") — then one tab per account, its text read-only.
 */
import type { ReactElement } from "react";
import { toast } from "sonner";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { makeConnector } from "@/test/factories/connectors";
import { makePostMedia } from "@/test/factories/posts";
import { stubClipboard } from "@/test/fakes/browser";
import { fireEvent, screen, userEvent, waitFor, within } from "@/test/render";
import { renderWith } from "@/test/render/providers";
import type { ConnectorResponse } from "@/types/connector";
import type { PostMedia } from "@/types/post";
import type { ScheduledPost } from "@/types/scheduled-post";
import type { SessionPost } from "@/types/session";

import { CopyTextButton } from "./PostCardQuickBar";
import { useSessionPostVersions } from "./useSessionPostVersions";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const x = makeConnector({ platform: "x", platform_username: "main" });
const bluesky = makeConnector({ platform: "bluesky", platform_username: "sky", text_limits: null });
const threads = makeConnector({ platform: "threads", platform_username: "th", text_limits: null });
const instagram = makeConnector({ platform: "instagram", platform_username: "ig", text_limits: null });

const post = (settings: SessionPost["perConnectionSettings"]) => ({
  id: "p1", post: "Shared text for X.", parts: null, socialConnectionId: x.id, perConnectionSettings: settings,
}) as unknown as SessionPost;

const render = (ui: ReactElement) => renderWith(ui, { auth: true, referenceData: true });
const flushed = vi.fn();
/** The open own-version editor's fields. */
const partBoxes = () => within(screen.getByTestId("session-post-version-text")).getAllByRole("textbox");

function Card({ value, rows = [], beforeLeave, partMedia, onUseShared, onSaveParts, canEdit = false, locked }: {
  value: SessionPost; rows?: ScheduledPost[]; beforeLeave?: () => Promise<boolean>; partMedia?: PostMedia[][];
  onUseShared?: (accountId: string) => void; onSaveParts?: (accountId: string, parts: string[], options: { quiet: boolean }) => Promise<boolean>; canEdit?: boolean;
  locked?: boolean;
}) {
  const connectors: ConnectorResponse[] = [x, bluesky, threads, instagram];
  const versions = useSessionPostVersions({
    post: value, connectors, primaryId: value.socialConnectionId, scheduledRows: rows, beforeLeaveEditable: beforeLeave, partMedia, onUseShared, onSaveParts, canEdit, locked,
  });
  return (
    <div>
      {versions.banner ?? <span>no tabs</span>}
      {versions.slot ?? <p data-testid="shown-text">{versions.content ?? value.post}</p>}
      <span data-testid="shown-platform">{versions.connector?.platform ?? "primary"}</span>
      <span data-testid="shown-editable">{versions.count && !versions.connector ? "editable" : "read-only"}</span>
      <span data-testid="editing-account">{versions.editingAccountId ?? "none"}</span>
      <span data-testid="shown-media">{(versions.media ?? []).map((item) => item.fileName).join(",")}</span>
      <CopyTextButton text={versions.liveText ?? versions.content ?? value.post} />
      <button type="button" aria-label={`Plus ${versions.addPartReason ?? "on"}`} disabled={!!versions.addPartReason || !versions.addPart} onClick={versions.addPart} />
      <button type="button" onClick={() => void versions.flush?.().then((ok) => flushed(ok))}>Flush</button>
      <span data-testid="shown-live">{versions.live ? versions.live.parts.join(" | ") : "none"}</span>
      <span data-testid="shown-meta">{versions.meta ? `${versions.meta.partCount} parts` : "no meta"}</span>
    </div>
  );
}

describe("useSessionPostVersions", () => {
  it("draws no tabs for a one-account post", () => {
    render(<Card value={post({})} />);
    expect(screen.getByText("no tabs")).toBeInTheDocument();
  });

  it("opens on All: the shared text, editable, before one tab per account", () => {
    const value = post({ [bluesky.id]: { target: true, partsOverride: ["Sky version."] }, [threads.id]: { target: true } });
    render(<Card value={value} />);
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((t) => t.getAttribute("aria-label"))).toEqual([
      "All channels", "@main version, draft", "@th version, draft", "@sky version, draft",
    ]);
    expect(tabs[0]).toHaveTextContent("All");
    expect(tabs[0]).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("shown-text")).toHaveTextContent("Shared text for X.");
    expect(screen.getByTestId("shown-editable")).toHaveTextContent("editable");
    expect(screen.queryByTestId("session-post-version-note")).not.toBeInTheDocument();
  });

  // An Instagram/Facebook caption emptied on a media
  // post is stored as "", the account's own blank — never the shared text.
  it("shows an Instagram account's stored blank caption as its own empty text", async () => {
    const value = post({
      [instagram.id]: { target: true, contentOverride: "" },
      [threads.id]: { target: true, contentOverride: null },
    });
    render(<Card value={value} />);
    await userEvent.click(screen.getByRole("tab", { name: "@ig version, draft" }));
    expect(screen.getByTestId("shown-text")).toHaveTextContent(/^$/);
    expect(screen.getByText("Custom text for @ig")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "@th version, draft" }));
    expect(screen.getByTestId("shown-text")).toHaveTextContent("Shared text for X.");
    expect(screen.getByText("@th gets the text from All channels.")).toBeInTheDocument();
  });

  it("shows an account's own version on its tab, marked and editable, with the shared text offered back", async () => {
    const onUseShared = vi.fn();
    const value = post({
      [bluesky.id]: { target: true, partsOverride: ["Sky version."] },
      [threads.id]: { target: true },
    });
    render(<Card value={value} onUseShared={onUseShared} canEdit />);
    const skyTab = screen.getByRole("tab", { name: "@sky version, draft" });
    expect(skyTab.querySelector("[data-testid=version-tab-custom]")).not.toBeNull();
    expect(screen.getByRole("tab", { name: "@th version, draft" }).querySelector("[data-testid=version-tab-custom]")).toBeNull();

    await userEvent.click(skyTab);
    // Its own text, edited right there (stored as parts, so saved as parts).
    expect(partBoxes()[0]).toHaveValue("Sky version.");
    // One own post is no thread: no part count for a "Thread · 1 part" badge.
    expect(screen.getByTestId("shown-meta")).toHaveTextContent("no meta");
    expect(screen.getByTestId("shown-platform")).toHaveTextContent("bluesky");
    expect(screen.getByText("Custom text for @sky")).toBeInTheDocument();
    // The undo is an icon on the same line, named by its label.
    const useShared = screen.getByRole("button", { name: "Use shared text again" });
    expect(useShared).toHaveAttribute("data-testid", "session-post-version-use-shared");
    expect(useShared).not.toHaveTextContent("Use shared text again");
    expect(screen.getByText("Custom text for @sky")).toContainElement(useShared);
    await userEvent.click(useShared);
    expect(onUseShared).toHaveBeenCalledWith(bluesky.id);

    // No own text: the shared text, and it says where it comes from.
    await userEvent.click(screen.getByRole("tab", { name: "@th version, draft" }));
    expect(screen.getByTestId("shown-text")).toHaveTextContent("Shared text for X.");
    expect(screen.getByText("@th gets the text from All channels.")).toBeInTheDocument();
    expect(screen.queryByTestId("session-post-version-use-shared")).not.toBeInTheDocument();
  });

  // Copy right after typing takes the text shown, not the last save.
  it("copies an own one post as typed, before its save lands", async () => {
    let landSave: (ok: boolean) => void = () => {};
    const onSaveParts = vi.fn(() => new Promise<boolean>((resolve) => { landSave = resolve; }));
    const value = post({ [bluesky.id]: { target: true, partsOverride: ["Line one."] }, [threads.id]: { target: true } });
    render(<Card value={value} onSaveParts={onSaveParts} canEdit />);
    await userEvent.click(screen.getByRole("tab", { name: "@sky version, draft" }));
    await userEvent.type(partBoxes()[0], "{Enter}Line two.");
    const clipboard = stubClipboard();
    await userEvent.click(screen.getByTestId("post-card-copy"));
    expect(clipboard.writeText).toHaveBeenLastCalledWith("Line one.\nLine two.");
    // Off the own version, Copy takes the tab's text as before.
    const leave = userEvent.click(screen.getByRole("tab", { name: "@th version, draft" }));
    await waitFor(() => expect(onSaveParts).toHaveBeenCalled());
    landSave(true);
    await leave;
    await userEvent.click(screen.getByTestId("post-card-copy"));
    expect(clipboard.writeText).toHaveBeenLastCalledWith("Shared text for X.");
  });

  // Versions adapt only what a network needs; an override with the shared words is the shared text.
  it("treats an override holding the shared words as the shared text", async () => {
    const value = post({
      [threads.id]: { target: true },
      [bluesky.id]: { target: true, partsOverride: ["Shared text for X. "] },
    });
    render(<Card value={value} />);
    expect(screen.queryByTestId("version-tab-custom")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "@sky version, draft" }));
    expect(screen.getByText("@sky gets the text from All channels.")).toBeInTheDocument();
  });

  it("keeps All the shared text when the composer customized the main account", async () => {
    const value = post({ [x.id]: { partsOverride: ["X's own version."] }, [bluesky.id]: { target: true } });
    render(<Card value={value} />);
    expect(screen.getByTestId("shown-text")).toHaveTextContent("Shared text for X.");
    expect(screen.getByTestId("shown-editable")).toHaveTextContent("editable");
    await userEvent.click(screen.getByRole("tab", { name: "@main version, draft" }));
    expect(screen.getByTestId("shown-text")).toHaveTextContent("X's own version.");
    expect(screen.getByText("Custom text for @main")).toBeInTheDocument();
  });

  it("Edit only for: the tab gets its own copy of the shared text, edited by the card, and gives it back unsaved", async () => {
    const onUseShared = vi.fn();
    render(<Card value={post({ [threads.id]: { target: true } })} onUseShared={onUseShared} canEdit />);
    await userEvent.click(screen.getByRole("tab", { name: "@th version, draft" }));
    expect(screen.getByTestId("editing-account")).toHaveTextContent("none");
    // A pencil icon on the same line as the words, named by its label.
    const editOnly = screen.getByRole("button", { name: "Edit only for @th" });
    expect(editOnly).not.toHaveTextContent("Edit only for");
    expect(screen.getByText("@th gets the text from All channels.")).toContainElement(editOnly);
    await userEvent.click(editOnly);
    expect(screen.getByText("Custom text for @th")).toBeInTheDocument();
    expect(screen.getByTestId("editing-account")).toHaveTextContent(threads.id);
    expect(screen.getByRole("tab", { name: "@th version, draft" }).querySelector("[data-testid=version-tab-custom]")).not.toBeNull();
    // Nothing was saved yet: back to the shared text with no call.
    await userEvent.click(screen.getByTestId("session-post-version-use-shared"));
    expect(onUseShared).not.toHaveBeenCalled();
    expect(screen.getByText("@th gets the text from All channels.")).toBeInTheDocument();
    expect(screen.getByTestId("editing-account")).toHaveTextContent("none");
  });

  // The agent's "use the shared text again for X" dropped X's version on the
  // server; the open card kept "Custom text" until a reload.
  it("follows the server when an account's saved own version goes, and keeps one still being typed", async () => {
    const plain = post({ [threads.id]: { target: true }, [bluesky.id]: { target: true } });
    const { rerender } = render(<Card value={plain} canEdit />);
    await userEvent.click(screen.getByRole("tab", { name: "@th version, draft" }));
    await userEvent.click(screen.getByRole("button", { name: "Edit only for @th" }));
    const saved = post({ [threads.id]: { target: true, contentOverride: "Mine." }, [bluesky.id]: { target: true } });
    rerender(<Card value={saved} canEdit />);
    expect(screen.getByText("Custom text for @th")).toBeInTheDocument();
    // An unrelated refresh (another account's version) leaves a version not saved yet as it is.
    await userEvent.click(screen.getByRole("tab", { name: "@sky version, draft" }));
    await userEvent.click(screen.getByRole("button", { name: "Edit only for @sky" }));
    rerender(<Card value={{ ...saved, post: "Shared text for X." } as SessionPost} canEdit />);
    expect(screen.getByText("Custom text for @sky")).toBeInTheDocument();
    // The agent's turn drops Threads' version: its tab gets the shared text again, no reload.
    rerender(<Card value={plain} canEdit />);
    expect(screen.getByText("Custom text for @sky")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "@th version, draft" }));
    expect(screen.getByText("@th gets the text from All channels.")).toBeInTheDocument();
    expect(screen.getByTestId("editing-account")).toHaveTextContent("none");
    expect(screen.getByRole("tab", { name: "@th version, draft" }).querySelector("[data-testid=version-tab-custom]")).toBeNull();
  });

  it("offers no editing where the card can't save, and none on a version already sent", async () => {
    const { unmount } = render(<Card value={post({ [threads.id]: { target: true } })} />);
    await userEvent.click(screen.getByRole("tab", { name: "@th version, draft" }));
    expect(screen.queryByRole("button", { name: "Edit only for @th" })).toBeNull();
    unmount();
    const sent = { ...post({ [threads.id]: { target: true, contentOverride: "Threads words" } }), placement: { state: "published", at: null, connectionIds: [threads.id], postId: "d1" } } as SessionPost;
    render(<Card value={sent} canEdit />);
    await userEvent.click(screen.getByRole("tab", { name: "@th version, published" }));
    expect(screen.getByText("Sent to this channel, so its text can't change.")).toBeInTheDocument();
    expect(screen.getByTestId("shown-editable")).toHaveTextContent("read-only");
    expect(screen.getByTestId("editing-account")).toHaveTextContent("none");
  });

  it("edits an own thread version part by part and saves it as that account's parts", async () => {
    const onSaveParts = vi.fn(async () => true);
    const value = { ...post({ [bluesky.id]: { target: true } }), parts: ["A.", "B."] } as SessionPost;
    render(<Card value={value} onSaveParts={onSaveParts} canEdit />);
    await userEvent.click(screen.getByRole("tab", { name: "@sky version, draft" }));
    await userEvent.click(screen.getByRole("button", { name: "Edit only for @sky" }));
    const parts = partBoxes();
    expect(parts.map((part) => (part as HTMLTextAreaElement).value)).toEqual(["A.", "B."]);
    // An own thread keeps its "Thread · N parts" count.
    expect(screen.getByTestId("shown-meta")).toHaveTextContent("2 parts");
    await userEvent.type(parts[1], " Sky");
    parts[1].blur();
    expect(onSaveParts).toHaveBeenCalledWith(bluesky.id, ["A.", "B. Sky"], { quiet: false });
  });

  // Two own versions stored as parts (the agent's "just for @x", a dictated
  // text): moving between their tabs and All never wrote one account's text onto the other.
  it("never saves one account's own text as another's when moving between their tabs", async () => {
    const onSaveParts = vi.fn(async () => true);
    const value = post({
      [threads.id]: { target: true, partsOverride: ["Threads own."] },
      [bluesky.id]: { target: true, partsOverride: ["Sky own."] },
    });
    render(<Card value={value} onSaveParts={onSaveParts} canEdit />);
    for (let round = 0; round < 3; round += 1) {
      await userEvent.click(screen.getByRole("tab", { name: "@sky version, draft" }));
      expect(partBoxes()[0]).toHaveValue("Sky own.");
      await userEvent.click(screen.getByRole("tab", { name: "@th version, draft" }));
      expect(partBoxes()[0]).toHaveValue("Threads own.");
      await userEvent.click(screen.getByRole("tab", { name: "All channels" }));
    }
    expect(onSaveParts).not.toHaveBeenCalled();
    // A text typed on one tab is saved for that account alone.
    await userEvent.click(screen.getByRole("tab", { name: "@th version, draft" }));
    await userEvent.type(partBoxes()[0], " Edited.");
    await userEvent.click(screen.getByRole("tab", { name: "@sky version, draft" }));
    expect(onSaveParts).toHaveBeenCalledTimes(1);
    expect(onSaveParts).toHaveBeenCalledWith(threads.id, ["Threads own. Edited."], { quiet: false });
    expect(partBoxes()[0]).toHaveValue("Sky own.");
  });

  it("says when the shared text changed under an own version: Keep mine, or Update to the shared text", async () => {
    const onUseShared = vi.fn();
    const before = post({ [bluesky.id]: { target: true, contentOverride: "Sky words." }, [threads.id]: { target: true, contentOverride: "Threads words." } });
    const { rerender } = render(<Card value={before} onUseShared={onUseShared} canEdit />);
    expect(screen.queryByTestId("session-post-version-stale-all")).toBeNull();
    rerender(<Card value={{ ...before, post: "New shared text." } as SessionPost} onUseShared={onUseShared} canEdit />);
    // On All: the accounts this change misses, named.
    expect(screen.getByTestId("session-post-version-stale-all")).toHaveTextContent("@th, @sky keep their own text, so this change isn't there.");
    await userEvent.click(screen.getByRole("tab", { name: "@sky version, draft" }));
    expect(screen.getByText("The shared text changed since you customised this one.")).toBeInTheDocument();
    await userEvent.click(screen.getByTestId("session-post-version-stale-keep"));
    expect(screen.queryByTestId("session-post-version-stale")).toBeNull();
    expect(onUseShared).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("tab", { name: "@th version, draft" }));
    await userEvent.click(screen.getByTestId("session-post-version-stale-update"));
    expect(onUseShared).toHaveBeenCalledWith(threads.id);
  });

  describe("a chat edit of the shared text", () => {
    const at = (shared: string, sky: string | null, th: string | null = null) => ({
      ...post({
        [bluesky.id]: { target: true, ...(sky === null ? {} : { partsOverride: sky.split("|") }) },
        [threads.id]: { target: true, ...(th === null ? {} : { contentOverride: th }) },
      }), post: shared,
    }) as SessionPost;
    const line = () => screen.queryByTestId("session-post-version-stale-all");
    const start = (value: SessionPost) => {
      const { rerender } = render(<Card value={value} canEdit />);
      return (next: SessionPost) => rerender(<Card value={next} canEdit />);
    };

    it("a version changed with it is made from the new text: no line, on All or its own tab", async () => {
      const update = start(at("Old text.", "Old|sky."));
      update(at("New text.", "New|sky."));
      expect(line()).toBeNull();
      await userEvent.click(screen.getByRole("tab", { name: "@sky version, draft" }));
      expect(screen.queryByTestId("session-post-version-stale")).toBeNull();
      // Undone: both go back, still no line.
      update(at("Old text.", "Old|sky."));
      expect(screen.queryByTestId("session-post-version-stale")).toBeNull();
      // Its new base holds: a later change of the shared text alone (a hand edit on All) is missed by it.
      update(at("Newer text.", "Old|sky."));
      expect(screen.getByTestId("session-post-version-stale")).toBeInTheDocument();
    });

    it("names only the account whose version it left as it was", () => {
      const update = start(at("Old text.", "Old|sky.", "Threads words."));
      update(at("New text.", "New|sky.", "Threads words."));
      expect(line()).toHaveTextContent("@th keeps its own text, so this change isn't there.");
    });

    it("a refetch, or outer spaces alone, changes nothing: the line stays, or stays away", () => {
      const update = start(at("Old text.", "Old|sky."));
      update(at("Old text.", "Old|sky."));
      expect(line()).toBeNull();
      update(at("New text.", "Old | sky. "));
      expect(line()).toHaveTextContent("@sky keeps its own text");
      update(at("New text.", "Old|sky."));
      expect(line()).toHaveTextContent("@sky keeps its own text");
    });

    it("a version's own edit leaves the line of an earlier shared change; a re-adapted one clears it", () => {
      const update = start(at("Old text.", "Old|sky."));
      update(at("New text.", "Old|sky."));
      update(at("New text.", "Typed|sky."));
      expect(line()).toHaveTextContent("@sky keeps its own text");
      update(at("Newer text.", "Newer|sky."));
      expect(line()).toBeNull();
    });

    it("a version dropped with it gets the shared text; one made again starts from the text then", () => {
      const update = start(at("Old text.", "Old|sky."));
      update(at("New text.", null));
      expect(line()).toBeNull();
      expect(screen.getByRole("tab", { name: "@sky version, draft" }).querySelector("[data-testid=version-tab-custom]")).toBeNull();
      update(at("New text.", "Again|sky."));
      expect(line()).toBeNull();
      update(at("Newer text.", "Again|sky."));
      expect(line()).toHaveTextContent("@sky keeps its own text");
    });

    it("an Edit only for not saved yet takes a version saved with it as made from it", async () => {
      const update = start(at("Old text.", null));
      await userEvent.click(screen.getByRole("tab", { name: "@sky version, draft" }));
      await userEvent.click(screen.getByRole("button", { name: "Edit only for @sky" }));
      update(at("New text.", "New|sky."));
      expect(screen.getByText("Custom text for @sky")).toBeInTheDocument();
      expect(screen.queryByTestId("session-post-version-stale")).toBeNull();
    });

    it("a version typed back to the shared words, then rewritten with it, shows no line", async () => {
      const onSaveParts = vi.fn(async () => true);
      const first = at("Old text.", "Old|sky.");
      const { rerender } = render(<Card value={first} onSaveParts={onSaveParts} canEdit />);
      const update = (next: SessionPost) => rerender(<Card value={next} onSaveParts={onSaveParts} canEdit />);
      await userEvent.click(screen.getByRole("tab", { name: "@sky version, draft" }));
      fireEvent.change(partBoxes()[0], { target: { value: "Old text." } });
      fireEvent.change(partBoxes()[1], { target: { value: "" } });
      await userEvent.click(screen.getByRole("button", { name: "Flush" }));
      expect(onSaveParts).toHaveBeenCalledWith(bluesky.id, ["Old text."], expect.anything());
      update(at("Old text.", null));
      expect(screen.getByText("Custom text for @sky")).toBeInTheDocument();
      update(at("New text.", "New|sky."));
      expect(screen.queryByTestId("session-post-version-stale")).toBeNull();
    });
  });

  // A running turn's refreshes show the new shared text first (the session GET lays the staged text over the
  // board) and the versions it re-adapted once it ends: judged as one change, as it ends.
  describe("the updates of one chat turn, as they come", () => {
    const at = (shared: string, sky: string | null, th: string | null = "Threads words.") => ({
      ...post({
        [bluesky.id]: { target: true, ...(sky === null ? {} : { partsOverride: sky.split("|") }) },
        [threads.id]: { target: true, ...(th === null ? {} : { contentOverride: th }) },
      }), post: shared,
    }) as SessionPost;
    const line = () => screen.queryByTestId("session-post-version-stale-all");
    const start = (value: SessionPost) => {
      const { rerender } = render(<Card value={value} canEdit />);
      return (next: SessionPost, running: boolean) => rerender(<Card value={next} canEdit locked={running} />);
    };

    it("the shared text first, the versions as it ends: names only the one left as it was, and nothing while it runs", () => {
      const update = start(at("Old text.", "Old|sky."));
      update(at("Old text.", "Old|sky."), true);
      update(at("New text.", "Old|sky."), true);
      expect(line()).toBeNull();
      update(at("New text, corrected.", "Old|sky."), true);
      update(at("New text, corrected.", "New|sky."), true);
      expect(line()).toBeNull();
      update(at("New text, corrected.", "New|sky."), false);
      expect(line()).toHaveTextContent("@th keeps its own text, so this change isn't there.");
    });

    // A stopped turn saved the shared text and left the versions; the board still held the old text as its one part.
    it("a one-entry parts list left old under the text says the change all the same", () => {
      const stale = (value: SessionPost) => ({ ...value, parts: ["Old text."] }) as SessionPost;
      const update = start(stale(at("Old text.", "Old|sky.")));
      update(stale(at("New text.", "Old|sky.")), true);
      expect(screen.getByTestId("shown-text")).toHaveTextContent("New text.");
      update(stale(at("New text.", "Old|sky.")), false);
      expect(line()).toHaveTextContent("@th, @sky keep their own text");
      update(stale(at("Newer text.", "Newer|sky.", "Newer threads.")), false);
      expect(line()).toBeNull();
    });

    it("the versions first, then the shared text", () => {
      const update = start(at("Old text.", "Old|sky.", null));
      update(at("Old text.", "New|sky.", null), true);
      update(at("New text.", "New|sky.", null), true);
      update(at("New text.", "New|sky.", null), false);
      expect(line()).toBeNull();
    });

    it("the shared text alone: the line as the turn ends, not before", () => {
      const update = start(at("Old text.", "Old|sky."));
      update(at("New text.", "Old|sky."), true);
      expect(line()).toBeNull();
      update(at("New text.", "Old|sky."), false);
      expect(line()).toHaveTextContent("@th, @sky keep their own text");
      // Keep mine pressed while the next turn runs keeps it to the text it was said for: that turn's is a new change.
      update(at("Newer text.", "Old|sky."), true);
      fireEvent.click(screen.getByTestId("session-post-version-stale-all-keep"));
      expect(line()).toBeNull();
      update(at("Newer text.", "Old|sky."), false);
      expect(line()).toHaveTextContent("@th, @sky keep their own text");
    });

    it("a staged text taken back by the turn says nothing", () => {
      const update = start(at("Old text.", "Old|sky."));
      update(at("New text.", "Old|sky."), true);
      update(at("Old text.", "Old|sky."), false);
      expect(line()).toBeNull();
    });

    it("a hand edit between two turns marks the versions; the next turn clears the one it re-adapts", () => {
      const update = start(at("Old text.", "Old|sky."));
      update(at("New text.", "Old|sky."), true);
      update(at("New text.", "New|sky.", "New threads."), false);
      expect(line()).toBeNull();
      update(at("Typed text.", "New|sky.", "New threads."), false);
      expect(line()).toHaveTextContent("@th, @sky keep their own text");
      update(at("Newer text.", "New|sky.", "New threads."), true);
      expect(line()).toHaveTextContent("@th, @sky keep their own text");
      update(at("Newer text.", "Newer|sky.", "New threads."), false);
      expect(line()).toHaveTextContent("@th keeps its own text");
    });

    it("a version first seen while a turn runs is made from the text that turn leaves", () => {
      const update = start(at("Old text.", null, null));
      update(at("New text.", "New|sky.", null), true);
      update(at("New text, corrected.", "New|sky.", null), false);
      expect(line()).toBeNull();
      update(at("Typed text.", "New|sky.", null), false);
      expect(line()).toHaveTextContent("@sky keeps its own text");
    });
  });

  it("keeps a part typed while an earlier part's save is on its way", async () => {
    let finish: (ok: boolean) => void = () => {};
    const onSaveParts = vi.fn(() => new Promise<boolean>((resolve) => { finish = resolve; }));
    const value = { ...post({ [bluesky.id]: { target: true, partsOverride: ["One.", "Two."] } }), parts: ["A.", "B."] } as SessionPost;
    const { rerender } = render(<Card value={value} onSaveParts={onSaveParts} canEdit />);
    await userEvent.click(screen.getByRole("tab", { name: "@sky version, draft" }));
    let parts = partBoxes();
    await userEvent.type(parts[0], " slow");
    parts[0].blur();
    expect(onSaveParts).toHaveBeenCalledWith(bluesky.id, ["One. slow", "Two."], { quiet: false });
    // Part 2 is typed before that save comes back with part 2's old text.
    await userEvent.type(parts[1], " typed");
    rerender(<Card value={{ ...value, perConnectionSettings: { [bluesky.id]: { target: true, partsOverride: ["One. slow", "Two."] } } } as SessionPost} onSaveParts={onSaveParts} canEdit />);
    finish(true);
    parts = partBoxes();
    await waitFor(() => expect(parts[1]).toHaveValue("Two. typed"));
    expect(parts[0]).toHaveValue("One. slow");
  });

  it("stays on an own thread's tab, its text kept, when its save fails; leaves once it saves", async () => {
    const onSaveParts = vi.fn().mockResolvedValueOnce(false).mockResolvedValue(true);
    const value = { ...post({ [bluesky.id]: { target: true, partsOverride: ["One.", "Two."] } }), parts: ["A.", "B."] } as SessionPost;
    render(<Card value={value} onSaveParts={onSaveParts} canEdit />);
    const skyTab = screen.getByRole("tab", { name: "@sky version, draft" });
    await userEvent.click(skyTab);
    await userEvent.type(partBoxes()[1], " kept");
    // Leaving saves it (the blur); that save fails: the tab stays.
    await userEvent.click(screen.getByRole("tab", { name: "All channels" }));
    await waitFor(() => expect(onSaveParts).toHaveBeenCalledTimes(1));
    expect(skyTab).toHaveAttribute("aria-selected", "true");
    expect(partBoxes()[1]).toHaveValue("Two. kept");
    // The retry goes through: now it leaves.
    await userEvent.click(screen.getByRole("tab", { name: "All channels" }));
    await waitFor(() => expect(screen.getByRole("tab", { name: "All channels" })).toHaveAttribute("aria-selected", "true"));
    expect(onSaveParts).toHaveBeenCalledTimes(2);
    expect(onSaveParts).toHaveBeenLastCalledWith(bluesky.id, ["One.", "Two. kept"], { quiet: false });
  });

  it("leaves a version already sent out of All's Update", async () => {
    const onUseShared = vi.fn();
    const before = {
      ...post({ [bluesky.id]: { target: true, contentOverride: "Sky words." }, [threads.id]: { target: true, contentOverride: "Threads words." } }),
      placement: { state: "published", at: null, connectionIds: [threads.id], postId: "d1" },
    } as SessionPost;
    const { rerender } = render(<Card value={before} onUseShared={onUseShared} canEdit />);
    rerender(<Card value={{ ...before, post: "New shared text." } as SessionPost} onUseShared={onUseShared} canEdit />);
    // Only the account still to go is named; Update reaches it alone.
    expect(screen.getByTestId("session-post-version-stale-all")).toHaveTextContent("@sky keeps its own text, so this change isn't there.");
    await userEvent.click(screen.getByTestId("session-post-version-stale-all-update"));
    expect(onUseShared).toHaveBeenCalledTimes(1);
    expect(onUseShared).toHaveBeenCalledWith(bluesky.id);
  });

  it("saves the open editor before leaving All, and stays when it can't", async () => {
    const value = post({ [bluesky.id]: { target: true, partsOverride: ["Sky version."] } });
    const beforeLeave = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    render(<Card value={value} beforeLeave={beforeLeave} />);
    const skyTab = screen.getByRole("tab", { name: "@sky version, draft" });

    await userEvent.click(skyTab);
    expect(beforeLeave).toHaveBeenCalledTimes(1);
    expect(screen.getAllByRole("tab")[0]).toHaveAttribute("aria-selected", "true");

    await userEvent.click(skyTab);
    expect(beforeLeave).toHaveBeenCalledTimes(2);
    expect(await screen.findByText("Sky version.")).toBeInTheDocument();
    // Leaving a read-only version needs no save.
    await userEvent.click(screen.getAllByRole("tab")[0]);
    expect(beforeLeave).toHaveBeenCalledTimes(2);
  });

  it("moves between All and the accounts by arrow keys", async () => {
    const value = post({ [bluesky.id]: { target: true } });
    render(<Card value={value} />);
    screen.getAllByRole("tab")[0].focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "@main version, draft" })).toHaveAttribute("aria-selected", "true");
    await userEvent.keyboard("{ArrowLeft}");
    expect(screen.getByRole("tab", { name: "All channels" })).toHaveAttribute("aria-selected", "true");
  });

  it("shows a thread version part by part", async () => {
    const value = post({
      [bluesky.id]: { target: true, partsOverride: ["One.", "Two."] },
      [threads.id]: { target: true },
    });
    render(<Card value={value} />);
    await userEvent.click(screen.getByRole("tab", { name: "@sky version, draft" }));
    expect(screen.getByTestId("session-post-version-text").querySelectorAll("[data-part-kind], li")).toHaveLength(2);
    // Each part after the first under its account and number, as All draws a thread (it read as one post).
    expect(screen.getByTestId("session-post-version-text")).toHaveTextContent("2/2");
  });

  // Media belongs to the shared parts by position: another network's version
  // publishes part N with part N's media, so its tab shows it (live).
  it("shows each part's media on another network's thread version", async () => {
    const value = { ...post({ [bluesky.id]: { target: true, partsOverride: ["One.", "Two."] } }), parts: ["A.", "B."] } as SessionPost;
    // An image is named by its alt text, never its file name (MediaGallery).
    const image = makePostMedia({ fileName: "planner.png", altText: "A paper planner" });
    render(<Card value={value} partMedia={[[image], []]} />);
    await userEvent.click(screen.getByRole("tab", { name: "@sky version, draft" }));
    const parts = screen.getByTestId("session-post-version-text").querySelectorAll("[data-part-kind], li");
    expect(parts[0].querySelector("img")).toHaveAttribute("alt", "A paper planner");
    expect(parts[1].querySelector("img")).toBeNull();
  });

  it("hands a one-post version part 1's media for the card to show", async () => {
    const value = { ...post({ [bluesky.id]: { target: true, partsOverride: ["Sky only."] } }), parts: ["A.", "B."] } as SessionPost;
    render(<Card value={value} partMedia={[[makePostMedia({ fileName: "planner.png" })], []]} />);
    await userEvent.click(screen.getByRole("tab", { name: "@sky version, draft" }));
    expect(screen.getByTestId("shown-text")).toHaveTextContent("Sky only.");
    expect(screen.getByTestId("shown-media")).toHaveTextContent("planner.png");
  });

  it("marks a version's delivery state on its tab", () => {
    const value = post({ [bluesky.id]: { target: true, partsOverride: ["Sky."] } });
    const rows = [{ socialConnectionId: bluesky.id, status: "failed" }] as ScheduledPost[];
    render(<Card value={value} rows={rows} />);
    expect(screen.getByRole("tab", { name: "@sky version, failed" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "@main version, draft" })).toBeInTheDocument();
  });

  it("follows the saved draft's placement once published, with no row loaded", () => {
    const value = {
      ...post({ [bluesky.id]: { target: true }, [threads.id]: { target: true } }),
      placement: { state: "published", at: null, connectionIds: [x.id, threads.id], postId: "d1" },
    } as SessionPost;
    const rows = [{ socialConnectionId: threads.id, status: "failed" }] as ScheduledPost[];
    render(<Card value={value} rows={rows} />);
    expect(screen.getByRole("tab", { name: "@main version, published" })).toBeInTheDocument();
    // A settled row keeps that account's own outcome; an account the placement does not name stays a draft.
    expect(screen.getByRole("tab", { name: "@th version, failed" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "@sky version, draft" })).toBeInTheDocument();
  });

  // A publish under way is its own state, never "queued".
  it("names a version going out publishing, from its row or its placement", () => {
    const value = {
      ...post({ [bluesky.id]: { target: true }, [threads.id]: { target: true } }),
      placement: { state: "publishing", at: null, connectionIds: [threads.id], postId: "d1" },
    } as SessionPost;
    const rows = [{ socialConnectionId: bluesky.id, status: "publishing" }] as ScheduledPost[];
    render(<Card value={value} rows={rows} />);
    expect(screen.getByRole("tab", { name: "@th version, publishing" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "@sky version, publishing" })).toBeInTheDocument();
  });
});

// An account's own version is edited as the composer edits a channel's tab.
describe("an own version's part editor", () => {
  const thread = (own: string[] | null, extra: Partial<SessionPost> = {}) => ({
    ...post({ [bluesky.id]: own ? { target: true, partsOverride: own } : { target: true }, [threads.id]: { target: true } }),
    parts: ["A.", "B."], ...extra,
  }) as SessionPost;
  const open = async (value: SessionPost, props: Partial<Parameters<typeof Card>[0]> = {}) => {
    const onSaveParts = vi.fn(async () => true);
    const view = render(<Card value={value} onSaveParts={onSaveParts} canEdit {...props} />);
    await userEvent.click(screen.getByRole("tab", { name: "@sky version, draft" }));
    return { onSaveParts, view, again: (next: SessionPost, more: Partial<Parameters<typeof Card>[0]> = {}) => view.rerender(<Card value={next} onSaveParts={onSaveParts} canEdit {...props} {...more} />) };
  };
  const type = (box: HTMLElement, value: string) => fireEvent.change(box, { target: { value } });
  const flush = async () => userEvent.click(screen.getByRole("button", { name: "Flush" }));
  beforeEach(() => {
    flushed.mockClear();
    vi.mocked(toast.error).mockClear();
  });

  it("gives every part the composer's bar, its shared media buttons off with their reason", async () => {
    await open(thread(["One.", "Two."]));
    const editor = within(screen.getByTestId("session-post-version-text"));
    expect(editor.getAllByRole("button", { name: /Bold/ })).toHaveLength(2);
    expect(editor.getAllByRole("button", { name: /emoji/i })).toHaveLength(2);
    for (const name of ["Media", "AI image"]) {
      for (const button of editor.getAllByRole("button", { name })) expect(button).toBeDisabled();
    }
    await userEvent.hover(editor.getAllByRole("button", { name: "Media" })[0].parentElement as HTMLElement);
    expect(await screen.findByRole("tooltip")).toHaveTextContent("Media is shared by every channel: add it under All channels");
    // A thread's parts move and go.
    expect(editor.getAllByTestId("thread-part")).toHaveLength(2);
    expect(editor.getAllByRole("button", { name: /^Remove/ }).length).toBeGreaterThan(0);
  });

  it("saves no empty part at the end, and holds an empty one in the middle with its message", async () => {
    const { onSaveParts } = await open(thread(["One.", "Two."]));
    await userEvent.click(screen.getByRole("button", { name: "Plus on" }));
    expect(partBoxes()).toHaveLength(3);
    expect(screen.getByTestId("shown-meta")).toHaveTextContent("3 parts");
    await flush();
    expect(flushed).toHaveBeenLastCalledWith(true);
    expect(onSaveParts).not.toHaveBeenCalled();

    type(partBoxes()[2], "Three.");
    type(partBoxes()[1], "");
    await userEvent.click(screen.getByRole("tab", { name: "All channels" }));
    expect(toast.error).toHaveBeenCalledWith("Fill in or remove the empty post in the thread.");
    expect(screen.getByRole("tab", { name: "@sky version, draft" })).toHaveAttribute("aria-selected", "true");
    expect(onSaveParts).not.toHaveBeenCalled();

    type(partBoxes()[1], "Two again.");
    expect(screen.getByTestId("shown-live")).toHaveTextContent("One. | Two again. | Three.");
    await flush();
    expect(onSaveParts).toHaveBeenCalledExactlyOnceWith(bluesky.id, ["One.", "Two again.", "Three."], { quiet: false });
  });

  it("saves on its own a moment after the last change, saying nothing on a failure", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const { onSaveParts } = await open(thread(["One.", "Two."]));
      type(partBoxes()[0], "One typed.");
      await vi.advanceTimersByTimeAsync(1600);
      expect(onSaveParts).toHaveBeenCalledExactlyOnceWith(bluesky.id, ["One typed.", "Two."], { quiet: true });
    } finally {
      vi.useRealTimers();
    }
  });

  it("its own save coming back keeps the field, its focus and what is typed since", async () => {
    const { again } = await open(thread(["One.", "Two."]));
    const box = partBoxes()[0];
    box.focus();
    type(box, "One typed.");
    await flush();
    box.focus();
    again(thread(["One typed.", "Two."]));
    expect(partBoxes()[0]).toBe(box);
    expect(box).toHaveFocus();
    expect(box).toHaveValue("One typed.");
  });

  it("takes the agent's change of it only with nothing typed over it", async () => {
    const { again } = await open(thread(["One.", "Two."]));
    again(thread(["Agent one.", "Agent two."]));
    expect(partBoxes().map((box) => (box as HTMLTextAreaElement).value)).toEqual(["Agent one.", "Agent two."]);
    type(partBoxes()[0], "Typed over.");
    again(thread(["Agent again.", "Agent two."]));
    expect(partBoxes()[0]).toHaveValue("Typed over.");
  });

  it("is not typed in while the agent runs; what was typed is kept and saved after", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const value = thread(["One.", "Two."]);
      const { onSaveParts, again } = await open(value);
      type(partBoxes()[0], "One typed.");
      again(value, { locked: true });
      expect(partBoxes()[0]).toBeDisabled();
      await vi.advanceTimersByTimeAsync(3000);
      expect(onSaveParts).not.toHaveBeenCalled();
      again(value, { locked: false });
      expect(partBoxes()[0]).toHaveValue("One typed.");
      await vi.advanceTimersByTimeAsync(1600);
      expect(onSaveParts).toHaveBeenCalledExactlyOnceWith(bluesky.id, ["One typed.", "Two."], { quiet: true });
    } finally {
      vi.useRealTimers();
    }
  });

  it("the card going away saves what is typed, an empty part left out", async () => {
    const { onSaveParts, view } = await open(thread(["One.", "Two.", "Three."]));
    type(partBoxes()[2], "Three typed.");
    type(partBoxes()[1], "");
    view.unmount();
    await waitFor(() => expect(onSaveParts).toHaveBeenCalledExactlyOnceWith(bluesky.id, ["One.", "Three typed."], { quiet: false }));
  });

  it("a version the agent dropped saves nothing as its editor closes", async () => {
    const { onSaveParts, again } = await open(thread(["One.", "Two."]));
    again(thread(null));
    expect(screen.getByTestId("shown-editable")).toHaveTextContent("read-only");
    expect(screen.getByText("@sky gets the text from All channels.")).toBeInTheDocument();
    expect(onSaveParts).not.toHaveBeenCalled();
  });

  it("Use shared text again drops what is typed, with no save after it", async () => {
    const onUseShared = vi.fn();
    const { onSaveParts, again } = await open(thread(["One.", "Two."]), { onUseShared });
    type(partBoxes()[0], "One typed.");
    fireEvent.click(screen.getByTestId("session-post-version-use-shared"));
    await waitFor(() => expect(onUseShared).toHaveBeenCalledExactlyOnceWith(bluesky.id));
    again(thread(null));
    await userEvent.click(screen.getByRole("tab", { name: "All channels" }));
    expect(onSaveParts).not.toHaveBeenCalled();
  });

  it("cut to one post and back to several keeps the tab and the field", async () => {
    const { onSaveParts, again } = await open(thread(["One.", "Two."]));
    const first = partBoxes()[0];
    await userEvent.click(screen.getAllByRole("button", { name: /^Remove/ }).at(-1) as HTMLElement);
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: /^Remove/ }));
    await waitFor(() => expect(screen.getByTestId("shown-meta")).toHaveTextContent("no meta"));
    await flush();
    expect(onSaveParts).toHaveBeenLastCalledWith(bluesky.id, ["One."], { quiet: false });
    again(thread(["One."]));
    expect(partBoxes()).toEqual([first]);
    // Nothing a lone post can't do: no move, no remove.
    expect(within(screen.getByTestId("session-post-version-text")).queryByRole("button", { name: /^Remove/ })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Plus on" }));
    expect(partBoxes()[0]).toBe(first);
    expect(screen.getByTestId("shown-meta")).toHaveTextContent("2 parts");
  });

  it("typed back to the shared words it stays the account's own tab", async () => {
    const { again } = await open(thread(["One.", "B."]));
    type(partBoxes()[0], "A.");
    await flush();
    again(thread(null));
    expect(screen.getByText("Custom text for @sky")).toBeInTheDocument();
    expect(partBoxes()[0]).toHaveValue("A.");
  });

  it("the + on an own one post opens its parts for that account alone, its text saved first", async () => {
    const beforeLeave = vi.fn(async () => true);
    const value = post({ [bluesky.id]: { target: true, contentOverride: "Sky words." }, [threads.id]: { target: true } });
    const { onSaveParts } = await open(value, { beforeLeave });
    expect(screen.getByTestId("editing-account")).toHaveTextContent(bluesky.id);
    await userEvent.click(screen.getByRole("button", { name: "Plus on" }));
    await waitFor(() => expect(beforeLeave).toHaveBeenCalled());
    await waitFor(() => expect(partBoxes()).toHaveLength(2));
    expect(partBoxes()[0]).toHaveValue("Sky words.");
    type(partBoxes()[1], "Sky two.");
    await flush();
    expect(onSaveParts).toHaveBeenLastCalledWith(bluesky.id, ["Sky words.", "Sky two."], { quiet: false });
  });

  it("an inherited or sent tab's + is off and says why", async () => {
    await open(thread(null));
    expect(screen.getByRole("button", { name: "Plus @sky gets the text from All channels." })).toBeDisabled();
  });
});
