/**
 * URL detection + the preview fan-out. `extractUrls` runs on EVERY chat bubble
 * on every render, and each unique hit costs a `/api/link-preview` round trip —
 * so the 3-URL cap and the dedupe are cost controls, not cosmetics.
 *
 */
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { api } from "@/test/msw/base";
import { requestSpy } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { renderWithProviders, screen, waitFor } from "@/test/render";
import { deferred } from "@/test/support/deferred";

import { extractUrls, isPublicUrl, LinkPreviews } from "./LinkPreviewCard";

/** Unique per call: `fetchLinkPreview` memoises by URL in a module-level Map. */
let seq = 0;
const freshUrl = () => `https://example${Date.now()}-${seq++}.com/post`;

function previewHandler(body?: Record<string, unknown>) {
  return http.get(api("/api/link-preview"), ({ request }) => {
    const url = new URL(request.url).searchParams.get("url") ?? "";
    return HttpResponse.json({
      url,
      title: "A title",
      description: null,
      image: null,
      site_name: "Example",
      favicon: null,
      ...body,
    });
  });
}

describe("extractUrls", () => {
  it("finds every http(s) url in a message", () => {
    expect(extractUrls("a https://x.com/p b http://y.io")).toEqual([
      "https://x.com/p",
      "http://y.io",
    ]);
  });

  it("stops at a closing paren so a parenthesised link is not fetched with the bracket", () => {
    expect(extractUrls("see (https://x.com/p)")).toEqual(["https://x.com/p"]);
  });

  it("keeps a ')' that closes a '(' inside the url — wiki/Bun_(software) is not cut to a 404", () => {
    expect(extractUrls("try https://en.wikipedia.org/wiki/Bun_(software) now")).toEqual([
      "https://en.wikipedia.org/wiki/Bun_(software)",
    ]);
  });

  it("keeps the url's own paren and drops the one closing the prose around it", () => {
    expect(extractUrls("(https://en.wikipedia.org/wiki/Bun_(software))")).toEqual([
      "https://en.wikipedia.org/wiki/Bun_(software)",
    ]);
  });

  it("drops trailing sentence punctuation from every url", () => {
    expect(
      extractUrls("Read https://x.com/p. Then https://en.wikipedia.org/wiki/Bun_(software)!"),
    ).toEqual(["https://x.com/p", "https://en.wikipedia.org/wiki/Bun_(software)"]);
  });

  it("returns [] for text with no url, so no effect fires for ordinary chat", () => {
    expect(extractUrls("no links here at all")).toEqual([]);
  });
});

describe("LinkPreviews", () => {
  it("caps the fan-out at three requests no matter how many urls the message holds", async () => {
    server.use(previewHandler());
    const spy = requestSpy("/api/link-preview");
    const urls = [freshUrl(), freshUrl(), freshUrl(), freshUrl(), freshUrl()];

    renderWithProviders(<LinkPreviews text={urls.join(" ")} />);

    // Every fetched preview renders a card, so 3 cards == the cap held.
    await waitFor(() => expect(screen.getAllByRole("link")).toHaveLength(3));
    expect(await spy.count()).toBe(3);
  });

  it("deduplicates a url repeated in one message into a single request", async () => {
    server.use(previewHandler());
    const spy = requestSpy("/api/link-preview");
    const url = freshUrl();

    renderWithProviders(<LinkPreviews text={`${url} and again ${url}`} />);

    await waitFor(() => expect(screen.getAllByRole("link")).toHaveLength(1));
    expect(await spy.count()).toBe(1);
  });

  it("renders nothing when every preview comes back empty — no stray container", async () => {
    // No title/description/image => fetchLinkPreview returns null.
    server.use(previewHandler({ title: null, description: null, image: null }));
    const spy = requestSpy("/api/link-preview");

    const { container } = renderWithProviders(<LinkPreviews text={freshUrl()} />);

    await waitFor(async () => expect(await spy.count()).toBe(1));
    expect(container).toBeEmptyDOMElement();
  });

  it("does not commit a preview that resolves after unmount", async () => {
    const gate = deferred<void>();
    server.use(
      http.get(api("/api/link-preview"), async ({ request }) => {
        await gate.promise;
        return HttpResponse.json({
          url: new URL(request.url).searchParams.get("url") ?? "",
          title: "Late", description: null, image: null, site_name: null, favicon: null,
        });
      }),
    );

    const { unmount, container } = renderWithProviders(<LinkPreviews text={freshUrl()} />);
    unmount();
    gate.resolve();

    await waitFor(() => expect(container).toBeEmptyDOMElement());
    expect(screen.queryByText("Late")).not.toBeInTheDocument();
  });

  it("loads the preview image and favicon with no Referer — pbs.twimg.com answers 403 to one from postory.io", async () => {
    server.use(
      previewHandler({
        image: "https://pbs.twimg.com/media/abc.jpg",
        favicon: "https://abs.twimg.com/favicons/twitter.3.ico",
      }),
    );

    const { container } = renderWithProviders(<LinkPreviews text={freshUrl()} />);

    await waitFor(() => expect(container.querySelectorAll("img")).toHaveLength(2));
    for (const img of container.querySelectorAll("img")) {
      expect(img).toHaveAttribute("referrerpolicy", "no-referrer");
    }
  });
});

describe("isPublicUrl (no /api/link-p for a page shared from a local address)", () => {
  it.each([
    "http://127.0.0.1:8000/notes", "http://localhost:3000/a", "http://10.0.0.5/x", "http://192.168.1.2/",
    "http://172.20.0.1/", "http://169.254.169.254/latest", "http://[::1]:8000/", "http://[fd00::1]/",
    "http://printer.local/", "http://app.localhost/", "http://intranet/",
  ])("refuses %s", (url) => {
    expect(isPublicUrl(url)).toBe(false);
  });

  it.each(["https://www.python.org/downloads/", "http://8.8.8.8/", "https://172.32.0.1/", "https://[2606:4700::1111]/"])(
    "keeps %s", (url) => {
      expect(isPublicUrl(url)).toBe(true);
    },
  );

  it("fetches no preview for a private address in a bubble", async () => {
    server.use(previewHandler());
    const spy = requestSpy("/api/link-preview");
    const url = freshUrl();
    renderWithProviders(<LinkPreviews text={`from http://127.0.0.1:8000/notes and ${url}`} />);
    await waitFor(() => expect(screen.getAllByRole("link")).toHaveLength(1));
    expect((await spy.requests()).map((r) => r.searchParams.url)).toEqual([url]);
  });
});
