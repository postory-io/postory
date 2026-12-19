import type { Metadata } from "next";

/**
 * This route exists ONLY to set a document-level `no-referrer` policy.
 *
 * X's video CDN refuses hotlinking by `Referer`. Measured 2026-09-11 against
 * `video.twimg.com/amplify_video/.../vid/avc1/3840x2160/*.mp4`, same URL, same
 * byte range, only the header varying:
 *
 *     no Referer                -> 206
 *     Referer: https://x.com/   -> 206
 *     Referer: http://localhost:5570/ -> 403
 *     Referer: https://postory.io/    -> 403
 *
 * The site-wide `Referrer-Policy: strict-origin-when-cross-origin`
 * (`next.config.ts`, `securityHeaders`) therefore makes every `<video>` on this
 * page send `Referer: <our origin>` and get a 403. The symptom was a player
 * stuck at 0:00 with its poster painted. Since 2026-10-30 `pbs.twimg.com`
 * (posters, avatars) refuses our Referer too (no Referer -> 200,
 * `Referer: https://postory.io/` -> 403); this document policy covers both on
 * this page, and an `<img>` elsewhere carries `referrerPolicy="no-referrer"`.
 * It is NOT a size or codec problem:
 * a 150 MB 4K H.264 file plays fine in Chrome when the request carries no
 * Referer. (The 1080p variant cap in `x_connector_video.py` is a start-up-time
 * and bandwidth improvement, not this fix.)
 *
 * `<video>` takes no `referrerpolicy` attribute — that attribute exists on
 * `img`, `iframe`, `script`, `link` and `a`, not on media elements — so the
 * policy has to come from the document. `metadata.referrer` renders
 * `<meta name="referrer" content="no-referrer">`, which the HTML parser applies
 * to the document AFTER the response header, so it wins here and nowhere else.
 * Every other route keeps `strict-origin-when-cross-origin`.
 *
 * A layout rather than the page because the page is a client component and
 * cannot export `metadata`. Deliberately the document route and not a scoped
 * `headers()` entry in `next.config.ts`: that would put two different
 * `Referrer-Policy` values on one response and leave which one wins to the
 * browser.
 *
 * It renders `ConnectorInsightsView` -> `ConnectorPostItem`, the only
 * component in the app that puts an X `video_urls` mp4 in a `<video src>`.
 */
export const metadata: Metadata = {
  referrer: "no-referrer",
};

export default function AccountDataLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
