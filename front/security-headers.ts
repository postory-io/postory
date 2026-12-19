/**
 * The security headers next.config.ts sends on every route: HSTS, framing,
 * the enforcing and report-only CSPs. Split out of next.config.ts.
 */

// Where a <video>/<audio> in this app may load from. Kept as one constant
// because it is sent twice: enforcing, and (unchanged) in the report-only
// policy so a violation is still reported as well as blocked.
// https:: the chat plays a user's own connector files, and a
// connector's CDN is any host (Higgsfield's CloudFront, ElevenLabs' storage…),
// and a direct file link the user pastes. The guard for media is now the
// component gate, as it already was for img-src: a model-written URL loads
// only on an allowlisted host (components/chat/chatMediaPolicy.ts), a reply's
// media ref only after the server resolved it to the user's own file
// (components/chat/mediaRefResolver.ts).
// http://*.localhost:* is the e2e stack's MinIO (it stands in for R2 and runs a
// production build); loopback over http cannot exfiltrate anywhere.
const MEDIA_SRC = [
  "media-src 'self' blob: data: https:",
  "http://localhost:* http://*.localhost:*",
].join(" ");

/**
 * The pages a third-party OAuth popup passes through on Postory: the MCP
 * consent page, sign-in and sign-up on the way to it, and the Google/X login
 * callbacks. They send `Cross-Origin-Opener-Policy: unsafe-none` instead of
 * `same-origin-allow-popups`: a cross-origin popup that navigates into a
 * document with any other COOP is moved to a new browsing-context group and
 * loses `window.opener` for good. Make.com's MCP Client opens our OAuth in a
 * popup and its callback page hands the result to the editor through
 * `window.opener`; with it null the user got "OAuth flow incomplete: Access
 * token is missing" although the token exchange succeeded. `unsafe-none` does
 * not break the Google sign-in popup on /login (only had to leave
 * `same-origin`). next.config.ts emits this AFTER the security-header rules:
 * for the same key on the same path, the later rule wins.
 */
export const OPENER_KEPT_SOURCES = [
  "/ai-apps/connect",
  "/login",
  "/register",
  "/auth/:path*",
];
export const OPENER_KEPT_HEADERS = [
  { key: "Cross-Origin-Opener-Policy", value: "unsafe-none" },
];

/**
 * The seven security headers, in one place: add a header here and it lands on
 * every route.
 */
export function securityHeaders() {
  return [
      {
        key: "Strict-Transport-Security",
        value: "max-age=31536000",
      },
      { key: "X-Frame-Options", value: "SAMEORIGIN" },
      {
        key: "Cross-Origin-Opener-Policy",
        value: "same-origin-allow-popups",
      },
      {
        key: "X-Content-Type-Options",
        value: "nosniff",
      },
      {
        key: "Referrer-Policy",
        value: "strict-origin-when-cross-origin",
      },
      {
        key: "Permissions-Policy",
        value: "camera=(), microphone=(), geolocation=()",
      },
      {
        // A small ENFORCING policy alongside the report-only one below.
        //
        // The report-only policy has never blocked anything, and until now
        // it had no reporting endpoint either — so it enforced nothing and
        // collected nothing. Turning that whole policy on today
        // is still not safe — see the two hold-outs at the bottom.
        //
        // These four directives cannot affect rendering — no image, script,
        // style or XHR is governed by them — and they are exactly the ones
        // that matter against an injected-content exfiltration attempt:
        //   object-src 'none'  — no plugin/embed channel
        //   base-uri 'self'    — an injected <base> cannot re-point every
        //                        relative URL on the page at another host
        //   form-action        — an injected form cannot POST elsewhere
        //                        ('self', plus x.com for the X authorize form)
        //   frame-ancestors    — clickjacking (mirrors X-Frame-Options)
        //
        // media-src is enforced at https: rather than a host allowlist: it
        // still refuses http: off loopback and every other scheme, while
        // which https host a chat <video>/<audio> may load is the component
        // gate's call (chatMediaPolicy.ts for a model-written URL,
        // mediaRefResolver.ts for a reply's media ref) — the same split
        // img-src relies on below.
        //
        // NOT promoted, with reasons — do not "finish the job" without
        // fixing the cause first:
        //
        // * img-src — chat renders link-preview cards, and their og:image
        //   and favicon come from whatever URL the user pasted
        //   (components/chat/LinkPreviewCard.tsx). That is every host on the
        //   internet; no allowlist covers it, and narrowing to the
        //   remotePatterns families blanks every preview. Same for the
        //   per-source favicons in KbSourcesButton. Enforcing img-src needs
        //   /api/link-preview to return a same-origin proxied image URL
        //   first. Until then a model-written image URL is gated at the
        //   component level instead (components/chat/chatMediaPolicy.ts).
        //
        // * connect-src — the report-only value ('self') is simply wrong, so
        //   there is no clean data to promote on. The browser PUTs uploads
        //   straight to R2's S3 endpoint (services/media.ts), Google
        //   Sign-In XHRs to accounts.google.com, and outside production
        //   NEXT_PUBLIC_API_URL is a DIFFERENT origin (localhost:5551 in
        //   dev, :5561 in the e2e gate) so 'self' would break every API
        //   call there. An <img> is governed by img-src, never by
        //   connect-src, so it would not gate images either. The report-only
        //   value below has been corrected to the real set so /api/csp-report
        //   starts producing signal instead of firing on every legitimate
        //   request.
        key: "Content-Security-Policy",
        value: [
          "object-src 'none'",
          "base-uri 'self'",
          // https://x.com: on Android, X's authorize page is reached by a GET
          // form submit — X's app claims every plain navigation to x.com, a
          // form submit stays in the browser (lib/oauthLaunch.ts).
          // An injected form still can only reach this origin or
          // x.com, never an attacker's host.
          "form-action 'self' https://x.com",
          "frame-ancestors 'self'",
          MEDIA_SRC,
        ].join("; "),
      },
      {
        key: "Content-Security-Policy-Report-Only",
        value: [
          "default-src 'self'",
          "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://accounts.google.com",
          "style-src 'self' 'unsafe-inline'",
          "font-src 'self' data:",
          // Still wide: link-preview og:image/favicon can be any host on the
          // internet (see the enforcing block above). Narrowing this even in
          // report-only would just fill /api/csp-report with one report per
          // pasted link — the blocker is architectural, not a missing host.
          "img-src 'self' data: blob: https: https://img.youtube.com",
          MEDIA_SRC,
          // blob: = a PDF viewer that frames a blob URL fetched from an
          // authed endpoint (an <iframe> is the only option — object-src is
          // 'none' in the enforcing policy).
          "frame-src blob: https://www.youtube.com https://www.youtube-nocookie.com https://accounts.google.com",
          // Product analytics is same-origin via the /ingest/* rewrites above, so the
          // browser never connects to the analytics host directly. The rest
          // are the real cross-origin XHR targets: presigned uploads go
          // straight to R2's S3 endpoint, Google Sign-In talks
          // to its own host, and outside production the API lives on a
          // different origin (localhost:5551 dev / :5561 e2e). Listing them
          // is what makes a report here mean something.
          // blob: = the Tweet preview's PNG download reads the visitor's own
          // local images (object URLs) to draw them into the file.
          // cdn.jsdelivr.net = the composer's emoji picker (frimousse) reads
          // its emoji data there.
          "connect-src 'self' blob: https://*.r2.cloudflarestorage.com https://*.r2.dev https://accounts.google.com https://cdn.jsdelivr.net https://i.ytimg.com http://localhost:* http://*.localhost:*",
          "frame-ancestors 'self'",
          "base-uri 'self'",
          // Same as the enforcing policy: X's authorize page by form on Android.
          "form-action 'self' https://x.com",
          "object-src 'none'",
          // Without this the report-only policy was inert in both
          // directions — nothing blocked and nothing recorded, so there was
          // never any data on which to decide to enforce it. report-uri is
          // deprecated but still the only directive Safari honours, so both
          // are sent.
          "report-uri /api/csp-report",
          "report-to csp",
        ].join("; "),
      },
      {
        key: "Reporting-Endpoints",
        value: 'csp="/api/csp-report"',
      },
  ];
}
