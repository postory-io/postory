import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalog, networksCatalogWithout } from "@/test/factories/networks";
import { showcaseHandler } from "@/test/msw/handlers";
import { server } from "@/test/msw/server";
import { renderWithProviders } from "@/test/render";
import { mockRouter } from "@/test/setup";
import type { ShowcaseItem } from "@/services/showcase";

import { AGENT_TASKS } from "./agentTasks";
import { Gallery, columnsFor, placeCards, visiblePosts } from "./Gallery";
import { GALLERY_POSTS, type GalleryPlatform, type GalleryPost } from "./galleryData";
import { GalleryPostCard } from "./GalleryPostCard";

const items = () => screen.getAllByTestId("start-gallery-item");
const item = (id: string) => items().find((li) => li.getAttribute("data-id") === id)!;
const tab = (name: string) => screen.getByRole("button", { name });
const ids = () => items().map((li) => li.getAttribute("data-id"));
const PREVIEW: GalleryPlatform[] = ["instagram", "facebook", "tiktok"];
const ROUND_2 = ["g29", "g30", "g02", "g01", "g03", "g17", "g04", "g05", "g09", "g06", "g07", "g13", "g08", "g18", "g12", "g10", "g14", "g11", "g16", "g15"];

/** The catalog `GET /api/networks` serves an admin or app reviewer: the preview networks too (`only`: just these of them). */
function asAdmin(only: GalleryPlatform[] = PREVIEW) {
  const catalog = networksCatalog();
  const instagram = catalog.networks.find((n) => n.platform === "instagram")!;
  catalog.networks.push({ ...structuredClone(instagram), platform: "tiktok", label: "TikTok", name: "TikTok", order: 55 });
  catalog.networks = catalog.networks.filter((n) => !PREVIEW.includes(n.platform as GalleryPlatform) || only.includes(n.platform as GalleryPlatform));
  setNetworksCatalog(catalog);
}

const mixed = (posts: readonly GalleryPost[]) =>
  posts.slice(1).forEach((p, i) => expect(p.platform, `${posts[i].id} → ${p.id}`).not.toBe(posts[i].platform));

describe("Gallery", () => {
  it("opens on All, every example and agent task, and splits by the kind of task", () => {
    renderWithProviders(<Gallery onUsePrompt={vi.fn()} />);
    expect(tab("All")).toHaveAttribute("aria-pressed", "true");
    expect(items()).toHaveLength(visiblePosts(true).length + AGENT_TASKS.length);

    fireEvent.click(tab("Agent"));
    expect(items().map((li) => li.getAttribute("data-id"))).toEqual(AGENT_TASKS.map((a) => a.id));
    fireEvent.click(tab("Text posts"));
    expect(items().map((li) => li.getAttribute("data-id"))).toEqual(
      visiblePosts(true).filter((g) => g.category === "text").map((g) => g.id),
    );
    fireEvent.click(tab("Media posts"));
    expect(items().every((li) => li.querySelector("img"))).toBe(true);
    expect(tab("Media posts")).toHaveAttribute("aria-pressed", "true");
  });

  it("a user sees every released network's posts, Instagram and Facebook among them; TikTok waits", () => {
    renderWithProviders(<Gallery />);
    const shown = GALLERY_POSTS.filter((p) => p.platform !== "tiktok").map((p) => p.id);
    expect(ids().filter((id) => id!.startsWith("g"))).toEqual(shown);
    expect(screen.getByTestId("start-gallery").textContent ?? "").not.toMatch(/TikTok/i);
    mixed(visiblePosts(true));
  });

  it("a user without the preview networks sees round 2's gallery: X, Threads, Bluesky and LinkedIn, mixed", () => {
    setNetworksCatalog(networksCatalogWithout("instagram", "facebook"));
    renderWithProviders(<Gallery />);
    expect(screen.getByTestId("start-gallery").textContent ?? "").not.toMatch(/TikTok|Instagram|Facebook/i);
    expect(ids().filter((id) => id!.startsWith("g"))).toEqual(ROUND_2);
    // The first row, at four columns: the Threads and X carousels, a thread, an agent task.
    expect(ids().slice(0, 4)).toEqual(["g29", "g30", "g02", "a1"]);
    mixed(visiblePosts(true));
  });

  it("an admin or app reviewer sees Instagram, TikTok and Facebook mixed in — as everyone will the day a network is released", () => {
    asAdmin();
    renderWithProviders(<Gallery />);
    expect(ids().filter((id) => id!.startsWith("g"))).toEqual(GALLERY_POSTS.map((p) => p.id));
    const count = (platform: GalleryPlatform) => GALLERY_POSTS.filter((p) => p.platform === platform).length;
    expect([count("instagram"), count("tiktok"), count("facebook")]).toEqual([5, 3, 2]);
    mixed(GALLERY_POSTS);
    // The first row: the three carousels (all three at three columns), an agent task beside them at four.
    expect(ids().slice(0, 4)).toEqual(["g29", "g28", "g30", "a1"]);
    // The agent tasks spread through the longer list.
    expect(ids().filter((id) => id!.startsWith("a"))).toHaveLength(AGENT_TASKS.length);
    expect(ids().indexOf("a6")).toBeGreaterThan(18);
    // One network released alone, or two: still no two of one network side by side.
    for (const only of [["instagram"], ["tiktok"], ["facebook"], ["instagram", "tiktok"], ["instagram", "facebook"], ["tiktok", "facebook"]] as GalleryPlatform[][]) {
      asAdmin(only);
      const shown = visiblePosts(true);
      expect(new Set(shown.map((p) => p.platform)), only.join()).toEqual(new Set(["x", "threads", "bluesky", "linkedin", ...only]));
      mixed(shown);
    }
  });

  it("a preview network's post waits for the catalog; before it loads, only the open networks", () => {
    expect(visiblePosts(false).map((p) => p.id)).toEqual(ROUND_2);
  });

  it("hands a TikTok or Instagram caption prompt over with the picker, for the creator's own video or photo", () => {
    asAdmin();
    const onUsePrompt = vi.fn();
    renderWithProviders(<Gallery onUsePrompt={onUsePrompt} />);
    const noodles = item("g23");
    expect(within(noodles).getByText("From your video")).toBeInTheDocument();
    expect(within(noodles).getByText("original sound - hanacooks")).toBeInTheDocument();
    fireEvent.click(within(noodles).getByRole("button", { name: "Recreate" }));
    expect(onUsePrompt).toHaveBeenLastCalledWith(
      "g23",
      "Write a TikTok caption for my video with 4 hashtags: 10-minute crispy chili oil noodles, the sizzle at the end.",
      { withPhoto: true, network: "tiktok" },
    );
    fireEvent.click(within(item("g19")).getByRole("button", { name: "Recreate" }));
    expect(onUsePrompt).toHaveBeenLastCalledWith("g19", expect.stringMatching(/^Write an Instagram caption for my photo/), { withPhoto: true, network: "instagram" });
    // An AI image: no picker.
    fireEvent.click(within(item("g20")).getByRole("button", { name: "Recreate" }));
    expect(onUsePrompt).toHaveBeenLastCalledWith("g20", expect.stringMatching(/^Write an Instagram post .* with an image of/), { network: "instagram" });
    expect(within(item("g20")).getByText("AI image in one click")).toBeInTheDocument();
    // Every prompt names its network; only a post drawn with its slides asks for a carousel.
    for (const post of GALLERY_POSTS.filter((p) => PREVIEW.includes(p.platform))) {
      const prompt = within(item(post.id)).getByRole("button", { name: "Recreate" }).getAttribute("title") ?? "";
      expect(prompt, post.id).toContain({ instagram: "Instagram", facebook: "Facebook", tiktok: "TikTok" }[post.platform as "instagram"]);
      if (!post.slides) expect(prompt, post.id).not.toMatch(/carousel|slides/i);
    }
  });

  it("hands a link example over with its link selected; one post for every network shows each version", () => {
    const onUsePrompt = vi.fn();
    renderWithProviders(<Gallery onUsePrompt={onUsePrompt} />);
    const prompt = "Write a post about this article: https://quillpike.app/changelog";
    fireEvent.click(within(item("g06")).getByRole("button", { name: "Recreate" }));
    expect(onUsePrompt).toHaveBeenLastCalledWith("g06", prompt, { select: [prompt.indexOf("https://"), prompt.length], network: "x" });
    // A prompt with nothing to replace: the caret at its end, as before.
    fireEvent.click(within(item("g02")).getByRole("button", { name: "Recreate" }));
    expect(onUsePrompt).toHaveBeenLastCalledWith("g02", "Write a Threads post with one running tip for beginners.", { network: "threads" });

    const a6 = item("a6");
    // One text on every network: the same words beside each network's mark.
    expect(within(a6).getAllByText("We now open at 7 AM on weekdays ☕ Same beans, earlier start.")).toHaveLength(3);
    expect(within(a6).getByText("The same post on 3 networks")).toBeInTheDocument();
    expect([...a6.querySelectorAll("[data-platform]")].map((b) => b.getAttribute("data-platform"))).toEqual(
      expect.arrayContaining(["x", "threads", "bluesky"]),
    );
  });

  it("hands each example's prompt over with Recreate, never writing the prompt over the post", () => {
    const onUsePrompt = vi.fn();
    renderWithProviders(<Gallery onUsePrompt={onUsePrompt} />);
    const glaze = item("g07");
    expect(within(glaze).queryByText("Show my new glaze tests with a photo and ask which one to make.")).toBeNull();
    expect(within(glaze).getByRole("button", { name: "Recreate" })).toHaveAttribute("title", "Show my new glaze tests with a photo and ask which one to make.");
    fireEvent.click(within(glaze).getByRole("button", { name: "Recreate" }));
    // The user's own photo: handed over with the picker to open.
    expect(onUsePrompt).toHaveBeenCalledWith("g07", "Show my new glaze tests with a photo and ask which one to make.", expect.objectContaining({ withPhoto: true }));

    fireEvent.click(within(item("a1")).getByRole("button", { name: "Recreate" }));
    expect(onUsePrompt).toHaveBeenLastCalledWith("a1", "Plan 5 posts for next week at my best times", {});
  });

  it("labels the examples made from the user's own photo, and an AI image as one", () => {
    renderWithProviders(<Gallery onUsePrompt={vi.fn()} />);
    for (const id of ["g07", "g10", "g14"]) expect(within(item(id)).getByText("From your photo")).toBeInTheDocument();
    expect(within(item("g01")).getByText("AI image in one click")).toBeInTheDocument();
  });

  it("shows the source of a text post: a YouTube video with its length", () => {
    renderWithProviders(<Gallery />);
    const video = item("g08");
    expect(within(video).getByText("From a YouTube video")).toBeInTheDocument();
    expect(within(video).getByText("· 12:48")).toBeInTheDocument();
  });

  it("a tap on a touch screen toggles the prompt and hands nothing over; a mouse click does not toggle", () => {
    const onUsePrompt = vi.fn();
    renderWithProviders(<Gallery onUsePrompt={onUsePrompt} />);
    const card = item("g01");
    const tap = within(card).getByTestId("start-gallery-tap");
    const touch = () => {
      fireEvent.pointerDown(tap, { pointerType: "touch" });
      fireEvent.pointerUp(tap, { pointerType: "touch" });
      fireEvent.click(tap);
    };
    touch();
    expect(card).toHaveAttribute("data-open", "true");
    fireEvent.pointerUp(tap, { pointerType: "mouse" });
    expect(card).toHaveAttribute("data-open", "true");
    touch();
    expect(card).toHaveAttribute("data-open", "false");
    expect(onUsePrompt).not.toHaveBeenCalled();
  });

  it("a tap on a carousel's or strip's slides toggles Recreate too; a tap on the open Recreate's row keeps it", () => {
    asAdmin();
    const onUsePrompt = vi.fn();
    renderWithProviders(<Gallery onUsePrompt={onUsePrompt} />);
    const tapOn = (el: Element) => {
      fireEvent.pointerDown(el, { pointerType: "touch" });
      fireEvent.pointerUp(el, { pointerType: "touch" });
      fireEvent.click(el);
    };
    const threads = item("g29");
    tapOn(within(threads).getByTestId("gallery-slides").querySelector("img")!);
    expect(threads).toHaveAttribute("data-open", "true");
    tapOn(within(threads).getByTestId("start-gallery-prompt"));
    expect(threads).toHaveAttribute("data-open", "true");
    tapOn(within(threads).getByTestId("gallery-slides").querySelector("img")!);
    expect(threads).toHaveAttribute("data-open", "false");
    const ig = item("g28");
    tapOn(within(ig).getByTestId("gallery-carousel"));
    expect(ig).toHaveAttribute("data-open", "true");
    expect(onUsePrompt).not.toHaveBeenCalled();
  });

  it("a mouse click anywhere on a card hands its prompt over, once, as its button does", () => {
    const onUsePrompt = vi.fn();
    renderWithProviders(<Gallery onUsePrompt={onUsePrompt} />);
    const mouse = (el: Element) => {
      fireEvent.pointerDown(el, { pointerType: "mouse" });
      fireEvent.click(el);
    };
    mouse(within(item("a1")).getByTestId("start-gallery-tap"));
    expect(onUsePrompt).toHaveBeenCalledTimes(1);
    expect(onUsePrompt).toHaveBeenLastCalledWith("a1", "Plan 5 posts for next week at my best times", {});
    // Anywhere on another card: the card too.
    const glaze = item("g07");
    mouse(within(glaze).getByTestId("start-gallery-tap"));
    // The user's own photo: handed over with the picker to open.
    expect(onUsePrompt).toHaveBeenLastCalledWith("g07", "Show my new glaze tests with a photo and ask which one to make.", expect.objectContaining({ withPhoto: true }));
    // The button itself: one hand-over, not two.
    onUsePrompt.mockClear();
    mouse(within(glaze).getByRole("button", { name: "Recreate" }));
    expect(onUsePrompt).toHaveBeenCalledTimes(1);
  });

  it("draws each post with its author's picture and names its network in the footer, not the header", () => {
    asAdmin();
    renderWithProviders(<Gallery />);
    for (const post of GALLERY_POSTS) {
      const card = item(post.id);
      expect(card.querySelector(`img[src*="${encodeURIComponent(post.author.avatar!)}"], img[src="${post.author.avatar}"]`)).not.toBeNull();
      const network = within(card).getByTestId("start-gallery-network");
      expect(network.querySelector(`[data-platform="${post.platform}"]`)).not.toBeNull();
      expect(card.querySelectorAll("[data-platform]")).toHaveLength(1);
    }
    expect(within(item("g17")).getByText("Head of Product at Brightloop")).toBeInTheDocument();
    expect(within(item("g18")).getByText("14 comments · 9 reposts")).toBeInTheDocument();
    expect(within(item("g06")).getByText("From quillpike.app")).toBeInTheDocument();
    expect(within(item("g26")).getByText("38 comments · 21 shares")).toBeInTheDocument();
    // Instagram: the counts beside the heart and the comment.
    expect(within(item("g21")).getByText("6.7K")).toBeInTheDocument();
    expect(within(item("g21")).getByText("132")).toBeInTheDocument();
  });

  it("draws a TikTok post on its 9:16 cover with the rail's counts and the sound", () => {
    const tiktok: GalleryPost = {
      ...GALLERY_POSTS.find((p) => p.id === "g07")!,
      id: "t1",
      platform: "tiktok",
      stats: { replies: 96, likes: 12400, shares: 310, saves: 845 },
    };
    renderWithProviders(<GalleryPostCard post={tiktok} />);
    expect(screen.getByText("12.4K")).toBeInTheDocument();
    expect(screen.getByText("845")).toBeInTheDocument();
    expect(screen.getByText("original sound - ana.ceramics")).toBeInTheDocument();
    expect(screen.getByText("Posted on TikTok")).toBeInTheDocument();
  });

  it("draws a carousel as each network shows it: Instagram turns slide by slide, Threads scrolls a row, X shows four in a grid", () => {
    asAdmin();
    const onUsePrompt = vi.fn();
    renderWithProviders(<Gallery onUsePrompt={onUsePrompt} />);
    const ig = item("g28");
    const carousel = within(ig).getByTestId("gallery-carousel");
    const counter = within(ig).getByTestId("gallery-carousel-counter");
    const current = () => [...within(ig).getByTestId("gallery-carousel-dots").children].findIndex((d) => d.getAttribute("data-current") === "true");
    expect(carousel.querySelectorAll("img")).toHaveLength(5);
    expect(counter).toHaveTextContent("1/5");
    expect(current()).toBe(0);
    expect(within(ig).queryByRole("button", { name: "Previous" })).toBeNull();
    fireEvent.click(within(ig).getByRole("button", { name: "Next" }));
    expect(counter).toHaveTextContent("2/5");
    expect(current()).toBe(1);
    // The arrows turn the slide and hand nothing over.
    expect(onUsePrompt).not.toHaveBeenCalled();
    fireEvent.keyDown(carousel, { key: "ArrowRight" });
    fireEvent.keyDown(carousel, { key: "ArrowRight" });
    fireEvent.keyDown(carousel, { key: "ArrowRight" });
    fireEvent.keyDown(carousel, { key: "ArrowRight" });
    expect(counter).toHaveTextContent("5/5");
    expect(within(ig).queryByRole("button", { name: "Next" })).toBeNull();
    fireEvent.click(within(ig).getByRole("button", { name: "Previous" }));
    expect(counter).toHaveTextContent("4/5");
    expect(current()).toBe(3);
    // A drag past the threshold turns it; its click hands nothing over.
    fireEvent.pointerDown(carousel, { pointerType: "mouse", button: 0, clientX: 200 });
    fireEvent.pointerMove(carousel, { pointerType: "mouse", clientX: 260 });
    fireEvent.pointerUp(carousel, { pointerType: "mouse", clientX: 260 });
    fireEvent.click(carousel);
    expect(counter).toHaveTextContent("3/5");
    expect(onUsePrompt).not.toHaveBeenCalled();
    fireEvent.click(within(ig).getByRole("button", { name: "Recreate" }));
    expect(onUsePrompt).toHaveBeenLastCalledWith("g28", "Make a 5-slide Instagram carousel: 5 mistakes that keep your sourdough flat", { network: "instagram" });

    const threads = within(item("g29")).getByTestId("gallery-slides");
    expect(threads).toHaveAttribute("data-layout", "strip");
    expect(threads.querySelectorAll("img")).toHaveLength(4);

    const x = within(item("g30")).getByTestId("gallery-slides");
    expect(x).toHaveAttribute("data-layout", "grid");
    expect(x.style.gridTemplateColumns.match(/minmax/g)).toHaveLength(2);
    expect(x.style.gridTemplateRows.match(/minmax/g)).toHaveLength(2);
    expect(x.querySelectorAll("img")).toHaveLength(4);
    expect(within(item("g30")).queryByTestId("media-more")).toBeNull();
  });

  it("lays the masonry out row by row: cards 1..N make the first row, each next one under the card N before it", () => {
    expect([390, 575, 576, 895, 896, 1151, 1152, 2000].map(columnsFor)).toEqual([1, 1, 2, 2, 3, 3, 4, 4]);
    const heights = [300, 500, 200, 400, 100, 250, 350, 150, 120];
    const { columns, cardWidth, places, height } = placeCards(1216, heights);
    expect([columns, cardWidth]).toEqual([4, 292]);
    expect(places.slice(0, 4).map((p) => [p.column, p.left, p.top])).toEqual([[0, 0, 0], [1, 308, 0], [2, 616, 0], [3, 924, 0]]);
    expect(places.slice(4).map((p) => [p.column, p.top])).toEqual([[0, 316], [1, 516], [2, 216], [3, 416], [0, 432]]);
    expect(height).toBe(766);
    expect(placeCards(390, [10, 20]).places.map((p) => [p.left, p.top])).toEqual([[0, 0], [0, 26]]);
  });

  it("read-only: a click on a card does nothing", () => {
    renderWithProviders(<Gallery />);
    expect(() => fireEvent.click(within(item("g07")).getByTestId("start-gallery-tap"))).not.toThrow();
    expect(item("g07")).not.toHaveClass("cursor-pointer");
  });

  it("read-only: no Recreate, nothing is handed over", () => {
    renderWithProviders(<Gallery />);
    expect(screen.queryByRole("button", { name: "Recreate" })).toBeNull();
    expect(screen.queryByTestId("start-gallery-prompt")).toBeNull();
  });

});
