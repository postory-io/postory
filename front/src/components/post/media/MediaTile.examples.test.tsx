import { renderToString } from "react-dom/server";
import { IntlProvider } from "react-intl";
import { afterEach, expect, it, vi } from "vitest";

import { controllableIntersectionObserver } from "@/test/fakes/browser";
import { act, renderWithProviders } from "@/test/render";
import { AutoplayVideosContext } from "./autoplayVideos";
import { MediaTile } from "./MediaTile";

const item = { publicUrl: "/clip.mp4", mediaType: "video" as const, mimeType: "video/mp4" };
const example = (
  <AutoplayVideosContext.Provider value>
    <MediaTile item={item} />
  </AutoplayVideosContext.Provider>
);

afterEach(() => {
  vi.restoreAllMocks();
});

it("the page's HTML loads no example video; the app's own tile keeps its frame", () => {
  expect(renderToString(<IntlProvider locale="en" onError={() => {}}>{example}</IntlProvider>)).not.toContain("clip.mp4");
  expect(renderToString(<IntlProvider locale="en" onError={() => {}}><MediaTile item={item} /></IntlProvider>)).toContain("clip.mp4");
});

it("an example video loads and plays once its tile is near", () => {
  const observer = controllableIntersectionObserver();
  try {
    const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    const { container } = renderWithProviders(example);
    const video = container.querySelector("video")!;
    expect(video).not.toHaveAttribute("src");
    act(() => observer.trigger(true));
    expect(video).toHaveAttribute("src", "/clip.mp4#t=0.1");
    act(() => observer.trigger(true));
    expect(play).toHaveBeenCalled();
  } finally {
    observer.restore();
  }
});

it("an example's picture waits to come near and is never preloaded from the page's head; the app's own loads at once", () => {
  const picture = <MediaTile item={{ publicUrl: "/photo.jpg", mediaType: "image", mimeType: "image/jpeg" }} />;
  const page = (node: React.ReactNode) => renderToString(<IntlProvider locale="en" onError={() => {}}>{node}</IntlProvider>);
  const shown = page(<AutoplayVideosContext.Provider value>{picture}</AutoplayVideosContext.Provider>);
  expect(shown).toContain('loading="lazy"');
  expect(shown).not.toContain('rel="preload"');
  expect(page(picture)).not.toContain('loading="lazy"');
});
