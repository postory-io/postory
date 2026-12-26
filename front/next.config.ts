import type { NextConfig } from "next";
import path from "node:path";
import { devMediaImages } from "./dev-media-images";
import { DEV_TUNNEL_HOST, IMAGE_HOSTS, PROXY_REWRITES, withEdition } from "@/edition/nextConfig";
import { redirects } from "@/edition/redirects";
import { localeRewrites } from "./locale-routing";
import {
  OPENER_KEPT_HEADERS,
  OPENER_KEPT_SOURCES,
  securityHeaders,
} from "./security-headers";

// Next's build workers ("Collecting page data", "Generating static pages") in
// the prod image only: front/Dockerfile.prod sets POSTORY_BUILD_CPUS to the
// bounded builder's CPU quota, so static generation stays within it instead
// of os.cpus() - 1 workers. Unset everywhere else, so local builds keep Next's
// default. The workers are not the build's memory peak; the Turbopack compile is.
// A value that is not a whole number >= 1 ("2abc", "0") fails the build.
const rawBuildCpus = process.env.POSTORY_BUILD_CPUS;
if (rawBuildCpus && !/^[1-9][0-9]*$/.test(rawBuildCpus)) {
  throw new Error(`POSTORY_BUILD_CPUS=${rawBuildCpus} is not a whole number >= 1`);
}
const buildCpus = rawBuildCpus ? Number(rawBuildCpus) : undefined;

const devMedia = devMediaImages(process.env.NODE_ENV);

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  // `next dev`'s floating "N" badge sat bottom-left over the rail's account
  // avatar, and on a phone over the start page's Format text chip.
  // Off: a build or runtime error still opens Next's error overlay.
  devIndicators: false,
  trailingSlash: false,
  // opengraph-image and homeMedia read public/ by a name known only at run time, so tracing took all of it
  // (1 GB) into standalone, and Dockerfile.prod copies public/ beside standalone anyway: two layers of it in
  // every image, each compressed and sent to the engine on each deploy.
  outputFileTracingExcludes: { "/*": ["./public/**/*"] },
  // The translations are read from disk (src/lib/i18n/localeFile.ts), so the standalone server carries them.
  outputFileTracingIncludes: { "/*": ["./src/locales/*.json", "./src/locales/public/**/*.json"] },
  // The `stale-while-revalidate` window on ISR responses: Next emits
  // `expireTime - revalidate` seconds of it. Left at Next's default (31536000)
  // the blog served `s-maxage=300, stale-while-revalidate=31535700` — a browser
  // could keep showing a year-old copy of a post we had since rewritten. That
  // default was never a choice; 3600 is.
  // Note the edge case: Next emits the directive only while
  // `revalidate < expireTime` (`next/dist/server/lib/cache-control.js`), so a
  // route whose own `revalidate` *equals* 3600 loses `stale-while-revalidate`
  // entirely rather than getting a shorter window. `src/app/(cloud)/sitemap.ts` and
  // `src/app/(cloud)/llms.txt/route.ts` are both at 3600 — neither emits an ISR header
  // today, so this costs nothing, but a new route at exactly 3600 would.
  // It also backfills the `default` cacheLife profile's `expire`
  // (`next/dist/server/config.js:927`) — inert until `cacheComponents` is on,
  // which it is not; nothing here uses `use cache`.
  expireTime: 3600,
  // front/Dockerfile.prod type-checks in its own RUN (`next typegen` +
  // scripts/typecheck-build.mjs, Next's own check and filter) and only then runs
  // `next build` with POSTORY_TYPECHECKED=1, so Next skips its second pass.
  // Inside a memory-bounded builder Next's "Running TypeScript" phase is the
  // build's memory peak: its checker worker runs while the build still holds
  // its compile. Everywhere
  // else — local `next build`, dev — the variable is unset and
  // Next checks types as before. A type error still fails the prod image: it
  // fails the RUN before the build.
  typescript: {
    ignoreBuildErrors: process.env.POSTORY_TYPECHECKED === "1",
  },
  // Do not let a second lockfile in the repository root widen Turbopack's
  // resolver/watcher scope beyond the actual Next application.
  turbopack: {
    root: path.resolve(__dirname),
  },
  // Dev-only. Next treats a request whose Host is not the origin the dev server
  // was reached on as cross-origin and refuses to serve its dev endpoints — the
  // HMR websocket 503s and the client runtime never hydrates. Over the ngrok
  // tunnel that produced a page which SSR'd fine but rendered BLANK for every
  // route whose content is client-gated: the whole (auth) group (login,
  // register, forgot/reset password, verify email), because their layout renders
  // nothing until the auth state resolves on the client.
  //
  // Needed for any OAuth provider that requires an HTTPS redirect URI and so has
  // to be tested through the tunnel — Threads, and "Continue with X".
  allowedDevOrigins: [
    ...[process.env.NGROK_DOMAIN || DEV_TUNNEL_HOST].filter(Boolean),
    // Bluesky redirects local OAuth back to the loopback IP. Allow its dev
    // runtime so the callback hydrates and can hand the code to localhost.
    "127.0.0.1",
  ],
  async rewrites() {
    // Local dev exposes only the frontend on a tunnel (see docker-compose.yml),
    // so Telegram's webhook callbacks need to be forwarded from FE → backend.
    // Where a reverse proxy routes /api/* to the backend directly, this
    // rewrite is a no-op.
    const backendUrl = process.env.API_URL || "http://back:5551";
    return [
      ...PROXY_REWRITES,
      {
        source: "/api/telegram/webhook/:path*",
        destination: `${backendUrl}/api/telegram/webhook/:path*`,
      },
      // Same reason: every lifecycle email links to
      // `{FRONTEND_URL}/api/unsubscribe?...` (services/lifecycle_emails/render.py),
      // and locally there is no reverse proxy and no front/src/app/api/ — so the
      // link a delivered email actually contains 404s. In production the reverse
      // proxy routes /api first, which makes this a no-op there.
      {
        source: "/api/unsubscribe",
        destination: `${backendUrl}/api/unsubscribe`,
      },
      // DEV ONLY, and the generalisation of the two rewrites above. With
      // NEXT_PUBLIC_API_URL empty the browser calls /api/* same-origin and this
      // proxies it to the backend — which is how production already works
      // (the reverse proxy routes /api before Next sees it, so this stays a no-op there).
      //
      // Needed because an absolute http://localhost:5551 base is unreachable
      // from any origin that isn't localhost: over the HTTPS ngrok tunnel the
      // browser blocks it outright. Connector OAuth never noticed — its callback
      // is a popup that hands the code back to the localhost opener — but a
      // sign-in that redirects the whole page has to call the API from the
      // tunnel origin itself.
      ...(process.env.NODE_ENV === "development"
        ? [
            // The two collection endpoints FastAPI registers WITH a trailing
            // slash. Next normalises the path before a rewrite runs (and `:path*`
            // drops the empty last segment anyway), so `/api/v1/scheduled-posts/`
            // would reach the backend slashless — a path it has no route for.
            // redirect_slashes then answers 307 with an ABSOLUTE Location built
            // from the Host it saw, `http://back:5551/...`, a name that only
            // resolves inside the compose network: the browser follows it and
            // dies on ERR_NAME_NOT_RESOLVED. The reverse proxy forwards /api
            // byte-for-byte in production, so this only ever bites dev. Restore the slash
            // explicitly — these must stay ahead of the catch-all below.
            {
              source: "/api/v1/scheduled-posts",
              destination: `${backendUrl}/api/v1/scheduled-posts/`,
            },
            {
              source: "/api/publish-tasks",
              destination: `${backendUrl}/api/publish-tasks/`,
            },
            { source: "/api/:path*", destination: `${backendUrl}/api/:path*` },
            // The MCP server and its OAuth discovery, same reason:
            // one tunnel origin then serves the connector AND the upload card's
            // /api/mcp/uploads, as production does behind its reverse proxy. Set
            // MCP_PUBLIC_BASE_URL and FRONTEND_URL to that origin. A big video
            // through this dev proxy may be slow; production never takes it.
            { source: "/mcp", destination: `${backendUrl}/mcp` },
            { source: "/mcp/:path*", destination: `${backendUrl}/mcp/:path*` },
            { source: "/.well-known/:path*", destination: `${backendUrl}/.well-known/:path*` },
          ]
        : []),
      // Last: every page, to its language's render.
      ...localeRewrites(),
    ];
  },
  redirects,
  async headers() {
    return [
      // The security headers on every route.
      //
      // `ingest/` with the slash, not a bare `ingest` prefix: the exclusion is
      // for the product analytics proxy at /ingest/*, and a bare prefix would silently
      // strip all seven headers from any future route whose path merely
      // STARTS with those letters (/ingestion-guide).
      {
        source: "/((?!ingest/).*)",
        headers: securityHeaders(),
      },
      // Third-party OAuth popups keep their opener here (see
      // OPENER_KEPT_SOURCES); after the rule above so it overrides COOP.
      ...OPENER_KEPT_SOURCES.map((source) => ({ source, headers: OPENER_KEPT_HEADERS })),
      // A shared post preview (/p/<token>) is for the person the
      // owner sent it to: never indexed, never cached past a revoke.
      {
        source: "/p/:token",
        headers: [
          { key: "X-Robots-Tag", value: "noindex, nofollow" },
          { key: "Cache-Control", value: "no-store" },
        ],
      },
      // A client review link (/r/<token>): someone's unpublished
      // draft for the person they sent it to. Never indexed, never cached past
      // a revoke, and never a referrer to the pages it links to.
      {
        source: "/r/:token",
        headers: [
          { key: "X-Robots-Tag", value: "noindex, nofollow" },
          { key: "Cache-Control", value: "no-store" },
          { key: "Referrer-Policy", value: "no-referrer" },
        ],
      },
      // A public chat (/share/<token>): for whoever its owner sent the
      // link to. Never indexed, never cached past private again, never a referrer.
      {
        source: "/share/:token",
        headers: [
          { key: "X-Robots-Tag", value: "noindex, nofollow" },
          { key: "Cache-Control", value: "no-store" },
          { key: "Referrer-Policy", value: "no-referrer" },
        ],
      },
      {
        source: "/:path*.mp4",
        headers: [
          { key: "Cache-Control", value: "public, max-age=31536000, immutable" },
        ],
      },
      {
        source: "/:path*.webm",
        headers: [
          { key: "Cache-Control", value: "public, max-age=31536000, immutable" },
        ],
      },
      {
        source: "/images/:path*",
        headers: [
          { key: "Cache-Control", value: "public, max-age=31536000, immutable" },
        ],
      },
      {
        source: "/:path*.png",
        headers: [
          { key: "Cache-Control", value: "public, max-age=31536000, immutable" },
        ],
      },
      {
        source: "/:path*.jpg",
        headers: [
          { key: "Cache-Control", value: "public, max-age=31536000, immutable" },
        ],
      },
      {
        source: "/:path*.webp",
        headers: [
          { key: "Cache-Control", value: "public, max-age=31536000, immutable" },
        ],
      },
      {
        source: "/:path*.woff2",
        headers: [
          { key: "Cache-Control", value: "public, max-age=31536000, immutable" },
        ],
      },
    ];
  },
  images: {
    // A `formats` entry here also needs its line wherever a reverse proxy caches images keyed on Accept.
    qualities: [75, 90],
    // `hostname: "**"` made /_next/image an unauthenticated open image proxy:
    // anyone could hand it any https URL and have our server fetch those bytes
    // and pipe them through sharp/libvips. Two problems at once —
    // arbitrary SSRF-ish fetches billed to us, and attacker-chosen input into a
    // native decoder with a live advisory history.
    //
    // The list below is every host that actually appears in an image-bearing
    // column on production, by family. Verified against the prod database
    // (social_connections.platform_avatar_url, users.avatar_url,
    // post_media.public_url, blog_posts.cover_image,
    // support_ticket_media.public_url) rather than guessed — narrowing this on a
    // guess is how you blank every avatar in the app.
    //
    // Adding a connector means adding its CDN here. The symptom of a missing
    // entry is a 400 from /_next/image for that one URL.
    remotePatterns: [
      // Our own media storage + the site itself.
      ...IMAGE_HOSTS,
      // Meta — Threads/Instagram avatars.
      { protocol: "https", hostname: "**.fbcdn.net" },
      { protocol: "https", hostname: "**.cdninstagram.com" },
      { protocol: "https", hostname: "**.fbsbx.com" },
      // TikTok Display API avatars and six-hour video covers.
      { protocol: "https", hostname: "**.tiktokcdn.com" },
      { protocol: "https", hostname: "**.tiktokcdn-us.com" },
      { protocol: "https", hostname: "**.tiktokcdn-eu.com" },
      // Pinterest avatars and Pin images.
      { protocol: "https", hostname: "i.pinimg.com" },
      // Snapchat Public Profile pictures.
      { protocol: "https", hostname: "cf-st.sc-cdn.net" },
      // Discord server icons.
      { protocol: "https", hostname: "cdn.discordapp.com" },
      // X — avatars (pbs/abs).
      { protocol: "https", hostname: "**.twimg.com" },
      // Bluesky avatars and post images; a video post's poster is on its
      // video CDN (`x_data/pages_bluesky.video_links`).
      { protocol: "https", hostname: "cdn.bsky.app" },
      { protocol: "https", hostname: "video.cdn.bsky.app" },
      // Google sign-in avatars.
      { protocol: "https", hostname: "**.googleusercontent.com" },
      // YouTube thumbnails (channel and video images).
      { protocol: "https", hostname: "i.ytimg.com" },
      { protocol: "https", hostname: "img.youtube.com" },
      // Seeded fixtures for the browser gate, which runs a production build.
      { protocol: "https", hostname: "**.test.postory" },
      // Dev only: the local MinIO's media (dev-media-images.ts); empty in prod.
      ...devMedia.remotePatterns,
    ],
    ...(devMedia.dangerouslyAllowLocalIP ? { dangerouslyAllowLocalIP: true } : {}),
  },
  experimental: {
    // Every page is under `app/[lang]/`, so no one layout holds the 404 of an unknown URL (app/global-not-found.tsx).
    globalNotFound: true,
    // Off: from /pl the router takes /login or /cookies for another `/[lang]` page and asks the server for the home
    // page's part of it. locale-routing.ts serves those names by rewrite, so each such link would cost a 404.
    optimisticRouting: false,
    // In the prod image (the one place POSTORY_BUILD_CPUS is set) also no
    // persistent cache for `next build` (on by default since Next 16.4):
    // Dockerfile.prod builds from a fresh `COPY . .` and .dockerignore drops
    // .next, so nothing ever read what it wrote; turning it off makes the
    // build faster and lighter at its memory peak.
    ...(buildCpus ? { cpus: buildCpus, turbopackFileSystemCacheForBuild: false } : {}),
    // Dev source maps are held in Turbopack's native graph, outside V8's
    // `--max-old-space-size` ceiling. Keep them off locally: the browser still
    // reports component/file locations, while long HMR sessions no longer
    // retain gigabytes of generated mapping data.
    //
    // Dev ONLY. The flag is not dev-scoped despite the name, and `next build`
    // then emits no maps at all — at which point `withAnalyticsConfig`'s
    // runAfterProductionCompile hook uploads nothing, reports "no source files
    // found" and fails the production build outright.
    ...(process.env.NODE_ENV === "production" ? {} : { turbopackSourceMaps: false }),
    // Turbopack's persistent dev cache (on by default in Next 16) grows without
    // bound in `.next/dev/cache`, and its compaction pass then blocks the dev
    // server for up to a minute at a time, which makes local dev crawl after a
    // long editing session. Inside Docker the cache also sits on a virtiofs
    // volume, so every write costs far more than on a native FS. Trading a
    // slower cold `next dev` (routes recompile on first hit) for a dev server
    // that never stalls is the right side of that deal.
    turbopackFileSystemCacheForDev: false,
    // How long the dev rewrite proxy (the `/api/:path*` → back rule below) waits
    // for the backend. Next's default is 30s, and a long-running request (a
    // database restore: dump + download + pg_restore) can take longer: the proxy
    // would hang up with "socket hang up" while the work ran on to completion,
    // reporting a 500 for something that had in fact worked. Only affects how
    // long a proxied request MAY take; nothing normal comes near it, and in
    // production a reverse proxy (not this one) fronts /api.
    proxyTimeout: 15 * 60 * 1000,
  },
};

export default withEdition(nextConfig);
