/* Postory card kit — window.PostoryKit, inlined after the bridge by build.py
 * (the template's kit marker). Needs window.PostoryBridge (B).
 *
 * Walls (widgets/__init__.py docstring; the lint tests enforce them): every
 * third-party string goes in through textContent (B.el) — never markup; SVG
 * is built node by node from the constants below; links open only on a user
 * click through B.openLink; calls only through B.callTool (read tools); an
 * image only from an https URL (the card CSP decides which origins load) or
 * an inline data:image raster or data:video/mp4 (the dev harness's fixtures).
 *
 * ------------------------------------------------------------------------
 * The look (v3, 2026-11 — the landing's loops, motion/components/apps/
 * postory.tsx): a widget panel with the Postory mark, post cards, a strip.
 * Both themes follow the host (the bridge sets <html data-theme>), from the
 * app's tokens (_base.css, the pk- classes).
 *
 *   K.widget(header, ...children)   -> <div.pk-widget>  the panel; children
 *                                      are nodes (falsy ones skipped)
 *   K.header(title, summary, action?) -> <div.pk-head>  the P mark, the title
 *                                      ("Postory"), the summary ("3 posts ·
 *                                      9 deliveries scheduled"); action =
 *                                      {label, url} opens a Postory page;
 *                                      none: the card's own (B.page())
 *   K.postCard(post, opts?)         -> <article.pk-post>  one post (below)
 *   K.cardStrip(cards)              -> <div.pk-strip>  cards in a row that
 *                                      scrolls sideways with snap; at any
 *                                      width the next card peeks (390px: a
 *                                      220px card and ~120px of the next)
 *   K.netIcon(platform, size?)      -> <span.pk-net>  a network's own tile
 *                                      (NET_ICONS); a known network with no
 *                                      icon: its first letter; else a globe
 *   K.avatar(account, size?, opts?) -> <span.pk-av>  avatar_url, else (or on
 *                                      a failed load) initials on a tone;
 *                                      the network badge bottom-right unless
 *                                      opts.badge === false
 *   K.stateIcon(state, size?)       -> <span.pk-state>  scheduled (lime
 *                                      calendar-check) · draft (grey page) ·
 *                                      published (lime check) · failed (red)
 *                                      · publishing (spinner)
 *   K.emptyState(message, hint?)    -> <div.pk-empty>
 *   K.errorState(message)           -> <div.pk-error>
 *   K.postSkeleton(n?)              -> <div.pk-strip> of n ghost cards (3)
 *   K.fmtWhen(iso, tz?)             -> "Mon, Nov 23 · 10:00" in tz (an IANA
 *                                      zone, e.g. the payload's), else the
 *                                      user's (B.timeZone: the payload's),
 *                                      else the browser's; the time from
 *                                      K.fmtTime; the year only when not
 *                                      this year; "" for a bad date
 *   K.previewText(text)             -> the words as one run (whitespace and
 *                                      line breaks one space) for a clamp
 *   K.copyText(text)                -> the post's own lines with no blank line
 *   K.fillText(node, text)          -> the same lines, a gap between paragraphs
 *   K.copy(text)                    -> a feed card's .pk-copy, filled so
 *                                      between them: a clamped .pk-copy or
 *                                      .pk-quote-text never ends on a lone "…"
 *   K.looksOld(freshness)           -> true when a stale read's data is over a
 *                                      day old or of unknown age (a card says
 *                                      "may be out of date" only then: an
 *                                      hours-old "Updated …" speaks itself)
 *   K.fmtTime(when, tz?)            -> "10:00" / "10:00 AM": THE time
 *                                      format of every card (B.fmtTime: the
 *                                      user's country's 12/24-hour clock)
 *   K.clockParts(when, tz?)         -> {time, meridiem} of the same
 *   K.netName(platform)             -> the network's name (NETWORKS)
 *   K.netId(platform)               -> its registry id (aliases resolved), else null
 *   K.netRank(platform)             -> its place in the registry's order (an
 *                                      unknown one last): how a group's accounts sort
 *   K.who(platform, handle)         -> "@handle", or the bare name where the
 *                                      network's "handle" is one (LinkedIn)
 *   K.imageUrl(url)                 -> url when a card may set it as an
 *                                      img src (https, or the harness's
 *                                      inline raster), else null
 *   K.STATES                        -> {state: label} for the five states
 *   K.metricIcon(kind, size?)       -> <span.pk-mi>  views (eye) · likes
 *                                      (heart) · replies (bubble) · reposts
 *                                      (repeat) · quotes · engagement (pulse)
 *   K.metricRow(counts, opts?)      -> <div.pk-metrics>  an icon and a
 *                                      compact number per count present
 *                                      ({views, likes, replies, reposts,
 *                                      quotes, engagement}); opts: keys (the
 *                                      order; default the first five),
 *                                      active (a key, or "engagement" = the
 *                                      four that sum to it: drawn in the
 *                                      accent), views: false (Bluesky: "n/a",
 *                                      never 0), none: "…" (no counts at all:
 *                                      that line instead); null when empty
 *   K.byline(account, opts?)        -> <div.pk-byline>  a feed row's head:
 *                                      avatar (its network badge), name,
 *                                      "@handle · Nov 18", and a "View on X"
 *                                      button when opts.permalink is a post
 *                                      link;
 *                                      opts: when (iso), size (32), extra (a
 *                                      node after the name), label (instead
 *                                      of "@handle")
 *
 * The payload shapes postCard reads (a builder sends only these keys; any
 * may be missing, nothing else is read):
 *
 *   account  { platform: a network id (NETWORKS), handle: "kiln_studio"
 *              (no @), name: "Kiln Studio",
 *              avatar_url: an https URL (pbs.twimg.com, cdn.bsky.app…) }
 *   post     { account: account,           the account the card shows
 *              networks: ["x","threads","bluesky"],  every network the post
 *                                          goes to (tiles, in this order;
 *                                          past four: three and "+N";
 *                                          absent: account.platform;
 *                                          []: no tile)
 *              label: "Collection teaser", the grey line under the name
 *                                          (default "@handle")
 *              text: "…",                  the (first version's) text
 *              media: [{url, thumb_url?, type?: "image"|"video", alt?}],
 *                                          the first one is shown (thumb_url
 *                                          before url; a video only by its
 *                                          thumb_url, with a play mark); "+N"
 *                                          for the rest; none = no gap
 *              when: "2026-11-23T10:00:00Z", tz?: "Europe/Kyiv",
 *              when_label: "Goes out now",  shown in place of the time
 *              state: "scheduled"|"draft"|"published"|"failed"|"publishing",
 *              parts: 4,                   a thread's part count: "1/4"
 *              first_comment: true | ["x"],  a "First comment" tag (the
 *                                          networks that send it, when
 *                                          another of the card's takes none)
 *              own_text: true | ["threads"],  an "Own text" tag (the
 *                                          networks whose version differs)
 *              cut: 280,                   a "Cut to fit 280" tag (Studio
 *                                          cut its end to fit that limit)
 *              error: "…",                 a failed delivery's reason
 *              rest: ["part 2", …],        a thread's next parts, under
 *                                          "Show more"
 *              text_cut: true,             the text was cut to fit the card
 *              link: a Postory page URL,  the card's click: this
 *                                          Postory page (the payload's own,
 *                                          links.py)
 *              permalinks: {x: <post URL>, …}  published: each tile
 *                                          opens its network's post }
 *   opts     { lines: 2,                   text lines (default 2, as the
 *                                          landing's; the words run on:
 *                                          K.previewText; more than 2: the post's
 *                                          own lines, to be read)
 *              imageHeight: 120, tz: "…" (default for post.tz),
 *              more: true                  "Show more" under a cut text
 *              open: "Open draft"          a button to the post's page
 *              link: false                 no click target }
 *
 * Small helpers:
 *
 *   K.clamp(text, n, cls?)          -> <div.text-block>  text cut at n
 *                                      characters with a "Show more" toggle
 *   K.linkButton(label, url)        -> <button.link>  opens a post on its
 *                                      network (B.postLink), else null
 *   K.notice(node, text, retry?, bad?)  fills a .banner strip (none hides
 *                                      it); retry adds "Check again"; bad =
 *                                      the red problem rule
 *   K.append(parent, child)         -> appends child unless it is falsy
 *   K.isObj(v)                      -> a plain object, not null or an array
 *   K.freshLine(freshness)          -> the data's age and what this read
 *                                      paid ("Updated 21 Nov, 14:32",
 *                                      "Updated just now · 1 credit"), or ""
 *                                      (payload_common._freshness's keys)
 *   K.raw                           -> the raw-mode readers a card's fromRaw
 *                                      uses (str, text, num, obj, rows,
 *                                      handle, platform, account, freshness,
 *                                      importNeeded; below)
 * ------------------------------------------------------------------------
 */
(function () {
  "use strict";

  var B = window.PostoryBridge;
  var SVG_NS = "http://www.w3.org/2000/svg";

  function isObj(v) { return v !== null && typeof v === "object" && !Array.isArray(v); }

  function append(parent, child) { if (child) parent.appendChild(child); return child; }

  /* Text cut at n characters with a "Show more" / "Show less" toggle. */
  function clamp(text, n, cls) {
    var full = typeof text === "string" ? text : "";
    var wrap = B.el("div", cls || "text-block");
    var body = B.el("p", "text-full", full);
    wrap.appendChild(body);
    var chars = Array.from(full);
    if (chars.length <= n) return wrap;
    var short = chars.slice(0, n).join("").replace(/\s+\S*$/, "") + "…";
    body.textContent = short;
    var more = B.el("button", "link", "Show more");
    more.type = "button";
    var open = false;
    more.addEventListener("click", function () {
      open = !open;
      body.textContent = open ? full : short;
      more.textContent = open ? "Show less" : "Show more";
    });
    wrap.appendChild(more);
    return wrap;
  }

  /* A link to a post on its network (B.postLink); null when the URL is not one. */
  function linkButton(label, url) {
    var href = B.postLink(url);
    if (!href) return null;
    var btn = B.el("button", "link", label);
    btn.type = "button";
    btn.addEventListener("click", function () { B.openLink(href); });
    return btn;
  }

  /* A card's .banner strip: `text` (none hides it), a "Check again" link
   * when `retry` is given, the red problem rule when `bad`. */
  function notice(node, text, retry, bad) {
    B.clear(node);
    node.classList.toggle("banner-bad", !!bad);
    if (!text) { node.hidden = true; return; }
    node.hidden = false;
    node.appendChild(B.el("span", null, text));
    if (retry) {
      var btn = B.el("button", "link", "Check again");
      btn.type = "button";
      btn.addEventListener("click", retry);
      node.appendChild(btn);
    }
  }

  /* ---------------------------------------------------------------------- */
  /* The components — the API in the header above.                          */
  /* ---------------------------------------------------------------------- */

  /* Each network's icon — THE one place a card names a network:
   * [viewBox, stroked?, [[tag, attrs], …]], keyed by its registry id, with its
   * tile's colour in _base.css (.pk-net-<id>). The marks are the motion kit's
   * (simple-icons: X, Threads, Bluesky) and the app's (react-icons: Facebook,
   * LinkedIn, Instagram, TikTok — front reactIconsSubset.ts). A network with no icon
   * here still draws: a tile with its name's first letter (netIcon). */
  var NET_ICONS = {
    x: ["0 0 24 24", false, [["path", { d: "M14.234 10.162 22.977 0h-2.072l-7.591 8.824L7.251 0H.258l9.168 13.343L.258 24H2.33l8.016-9.318L16.749 24h6.993zm-2.837 3.299-.929-1.329L3.076 1.56h3.182l5.965 8.532.929 1.329 7.754 11.09h-3.182z" }]]],
    threads: ["0 0 24 24", false, [["path", { d: "M12.186 24h-.007c-3.581-.024-6.334-1.205-8.184-3.509C2.35 18.44 1.5 15.586 1.472 12.01v-.017c.03-3.579.879-6.43 2.525-8.482C5.845 1.205 8.6.024 12.18 0h.014c2.746.02 5.043.725 6.826 2.098 1.677 1.29 2.858 3.13 3.509 5.467l-2.04.569c-1.104-3.96-3.898-5.984-8.304-6.015-2.91.022-5.11.936-6.54 2.717C4.307 6.504 3.616 8.914 3.589 12c.027 3.086.718 5.496 2.057 7.164 1.43 1.783 3.631 2.698 6.54 2.717 2.623-.02 4.358-.631 5.8-2.045 1.647-1.613 1.618-3.593 1.09-4.798-.31-.71-.873-1.3-1.634-1.75-.192 1.352-.622 2.446-1.284 3.272-.886 1.102-2.14 1.704-3.73 1.79-1.202.065-2.361-.218-3.259-.801-1.063-.689-1.685-1.74-1.752-2.964-.065-1.19.408-2.285 1.33-3.082.88-.76 2.119-1.207 3.583-1.291a13.853 13.853 0 0 1 3.02.142c-.126-.742-.375-1.332-.75-1.757-.513-.586-1.308-.883-2.359-.89h-.029c-.844 0-1.992.232-2.721 1.32L7.734 7.847c.98-1.454 2.568-2.256 4.478-2.256h.044c3.194.02 5.097 1.975 5.287 5.388.108.046.216.094.321.142 1.49.7 2.58 1.761 3.154 3.07.797 1.82.871 4.79-1.548 7.158-1.85 1.81-4.094 2.628-7.277 2.65Zm1.003-11.69c-.242 0-.487.007-.739.021-1.836.103-2.98.946-2.916 2.143.067 1.256 1.452 1.839 2.784 1.767 1.224-.065 2.818-.543 3.086-3.71a10.5 10.5 0 0 0-2.215-.221z" }]]],
    bluesky: ["0 0 24 24", false, [["path", { d: "M5.202 2.857C7.954 4.922 10.913 9.11 12 11.358c1.087-2.247 4.046-6.436 6.798-8.501C20.783 1.366 24 .213 24 3.883c0 .732-.42 6.156-.667 7.037-.856 3.061-3.978 3.842-6.755 3.37 4.854.826 6.089 3.562 3.422 6.299-5.065 5.196-7.28-1.304-7.847-2.97-.104-.305-.152-.448-.153-.327 0-.121-.05.022-.153.327-.568 1.666-2.782 8.166-7.847 2.97-2.667-2.737-1.432-5.473 3.422-6.3-2.777.473-5.899-.308-6.755-3.369C.42 10.04 0 4.615 0 3.883c0-3.67 3.217-2.517 5.202-1.026" }]]],
    facebook: ["0 0 24 24", false, [["path", { d: "M14 13.5H16.5L17.5 9.5H14V7.5C14 6.47062 14 5.5 16 5.5H17.5V2.1401C17.1743 2.09685 15.943 2 14.6429 2C11.9284 2 10 3.65686 10 6.69971V9.5H7V13.5H10V22H14V13.5Z" }]]],
    linkedin: ["0 0 24 24", false, [["path", { d: "M6.94048 4.99993C6.94011 5.81424 6.44608 6.54702 5.69134 6.85273C4.9366 7.15845 4.07187 6.97605 3.5049 6.39155C2.93793 5.80704 2.78195 4.93715 3.1105 4.19207C3.43906 3.44699 4.18654 2.9755 5.00048 2.99993C6.08155 3.03238 6.94097 3.91837 6.94048 4.99993ZM7.00048 8.47993H3.00048V20.9999H7.00048V8.47993ZM13.3205 8.47993H9.34048V20.9999H13.2805V14.4299C13.2805 10.7699 18.0505 10.4299 18.0505 14.4299V20.9999H22.0005V13.0699C22.0005 6.89993 14.9405 7.12993 13.2805 10.1599L13.3205 8.47993Z" }]]],
    instagram: ["0 0 24 24", true, [["path", { d: "M4 8a4 4 0 0 1 4 -4h8a4 4 0 0 1 4 4v8a4 4 0 0 1 -4 4h-8a4 4 0 0 1 -4 -4l0 -8" }],
                                    ["path", { d: "M9 12a3 3 0 1 0 6 0a3 3 0 0 0 -6 0" }], ["path", { d: "M16.5 7.5v.01" }]]],
    pinterest: ["0 0 24 24", false, [["path", { d: "M13.3717 2.09442C8.42512 1.41268 3.73383 4.48505 2.38064 9.29256C1.02745 14.1001 3.42711 19.1692 8.00271 21.1689C7.94264 20.4008 7.99735 19.628 8.16502 18.8761C8.34964 18.0374 9.46121 13.4132 9.46121 13.4132C9.23971 12.9173 9.12893 12.379 9.13659 11.8359C9.13659 10.3509 9.99353 9.24295 11.0597 9.24295C11.4472 9.23718 11.8181 9.40028 12.0758 9.68981C12.3335 9.97934 12.4526 10.3667 12.402 10.751C12.402 11.6512 11.8236 13.0131 11.5228 14.2903C11.4014 14.7656 11.5131 15.2703 11.8237 15.65C12.1343 16.0296 12.6069 16.2389 13.0967 16.2139C14.9944 16.2139 16.2675 13.7825 16.2675 10.9126C16.2675 8.71205 14.8098 7.0655 12.1243 7.0655C10.826 7.01531 9.56388 7.4996 8.63223 8.40543C7.70057 9.31126 7.18084 10.5595 7.19423 11.859C7.16563 12.5722 7.39566 13.2717 7.84194 13.8287C8.01361 13.9564 8.07985 14.1825 8.00425 14.3827C7.9581 14.5673 7.84194 15.0059 7.79578 15.1675C7.77632 15.278 7.70559 15.3728 7.60516 15.4228C7.50473 15.4729 7.38651 15.4724 7.28654 15.4214C5.9019 14.8674 5.24957 13.3439 5.24957 11.6051C5.24957 8.75822 7.63424 5.3497 12.4036 5.3497C16.1998 5.3497 18.723 8.1273 18.723 11.0972C18.723 15.0059 16.5468 17.9451 13.3298 17.9451C12.3526 17.9761 11.4273 17.5061 10.8759 16.6986C10.8759 16.6986 10.2974 19.0146 10.1835 19.4531C9.95101 20.2099 9.60779 20.9281 9.16505 21.5844C10.0877 21.8643 11.0471 22.0044 12.0113 22C14.6636 22.0017 17.2078 20.9484 19.0829 19.072C20.958 17.1957 22.0099 14.6504 22.0069 11.9975C22.004 7.00306 18.3183 2.77616 13.3717 2.09442Z" }]]],
    snapchat: ["0 0 24 24", false, [["path", { d: "M12.206.793c.99 0 4.347.276 5.93 3.821.529 1.193.403 3.219.299 4.847l-.003.06c-.012.18-.022.345-.03.51.075.045.203.09.401.09.3-.016.659-.12 1.033-.301.165-.088.344-.104.464-.104.182 0 .359.029.509.09.45.149.734.479.734.838.015.449-.39.839-1.213 1.168-.089.029-.209.075-.344.119-.45.135-1.139.36-1.333.81-.09.224-.061.524.12.868l.015.015c.06.136 1.526 3.475 4.791 4.014.255.044.435.27.42.509 0 .075-.015.149-.045.225-.24.569-1.273.988-3.146 1.271-.059.091-.12.375-.164.57-.029.179-.074.36-.134.553-.076.271-.27.405-.555.405h-.03c-.135 0-.313-.031-.538-.074-.36-.075-.765-.135-1.273-.135-.3 0-.599.015-.913.074-.6.104-1.123.464-1.723.884-.853.599-1.826 1.288-3.294 1.288-.06 0-.119-.015-.18-.015h-.149c-1.468 0-2.427-.675-3.279-1.288-.599-.42-1.107-.779-1.707-.884-.314-.045-.629-.074-.928-.074-.54 0-.958.089-1.272.149-.211.043-.391.074-.54.074-.374 0-.523-.224-.583-.42-.061-.192-.09-.389-.135-.567-.046-.181-.105-.494-.166-.57-1.918-.222-2.95-.642-3.189-1.226-.031-.063-.052-.15-.055-.225-.015-.243.165-.465.42-.509 3.264-.54 4.73-3.879 4.791-4.02l.016-.029c.18-.345.224-.645.119-.869-.195-.434-.884-.658-1.332-.809-.121-.029-.24-.074-.346-.119-1.107-.435-1.257-.93-1.197-1.273.09-.479.674-.793 1.168-.793.146 0 .27.029.383.074.42.194.789.3 1.104.3.234 0 .384-.06.465-.105l-.046-.569c-.098-1.626-.225-3.651.307-4.837C7.392 1.077 10.739.807 11.727.807l.419-.015h.06z" }]]],
    google_business: ["0 0 24 24", false, [["path", { d: "m21.9 8.89-1.05-4.37c-.22-.9-1-1.52-1.91-1.52H5.05c-.9 0-1.69.63-1.9 1.52L2.1 8.89c-.24 1.02-.02 2.06.62 2.88.08.11.19.19.28.29V19c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2v-6.94c.09-.09.2-.18.28-.28.64-.82.87-1.87.62-2.89m-2.99-3.9 1.05 4.37c.1.42.01.84-.25 1.17-.14.18-.44.47-.94.47-.61 0-1.14-.49-1.21-1.14L16.98 5zM13 5h1.96l.54 4.52c.05.39-.07.78-.33 1.07-.22.26-.54.41-.95.41-.67 0-1.22-.59-1.22-1.31zM8.49 9.52 9.04 5H11v4.69c0 .72-.55 1.31-1.29 1.31-.34 0-.65-.15-.89-.41a1.42 1.42 0 0 1-.33-1.07m-4.45-.16L5.05 5h1.97l-.58 4.86c-.08.65-.6 1.14-1.21 1.14-.49 0-.8-.29-.93-.47-.27-.32-.36-.75-.26-1.17M5 19v-6.03c.08.01.15.03.23.03.87 0 1.66-.36 2.24-.95.6.6 1.4.95 2.31.95.87 0 1.65-.36 2.23-.93.59.57 1.39.93 2.29.93.84 0 1.64-.35 2.24-.95.58.59 1.37.95 2.24.95.08 0 .15-.02.23-.03V19z" }]]],
    youtube: ["0 0 24 24", false, [["path", { d: "M12.2439 4C12.778 4.00294 14.1143 4.01586 15.5341 4.07273L16.0375 4.09468C17.467 4.16236 18.8953 4.27798 19.6037 4.4755C20.5486 4.74095 21.2913 5.5155 21.5423 6.49732C21.942 8.05641 21.992 11.0994 21.9982 11.8358L21.9991 11.9884L21.9991 11.9991C21.9991 11.9991 21.9991 12.0028 21.9991 12.0099L21.9982 12.1625C21.992 12.8989 21.942 15.9419 21.5423 17.501C21.2878 18.4864 20.5451 19.261 19.6037 19.5228C18.8953 19.7203 17.467 19.8359 16.0375 19.9036L15.5341 19.9255C14.1143 19.9824 12.778 19.9953 12.2439 19.9983L12.0095 19.9991L11.9991 19.9991C11.9991 19.9991 11.9956 19.9991 11.9887 19.9991L11.7545 19.9983C10.6241 19.9921 5.89772 19.941 4.39451 19.5228C3.4496 19.2573 2.70692 18.4828 2.45587 17.501C2.0562 15.9419 2.00624 12.8989 2 12.1625V11.8358C2.00624 11.0994 2.0562 8.05641 2.45587 6.49732C2.7104 5.51186 3.45308 4.73732 4.39451 4.4755C5.89772 4.05723 10.6241 4.00622 11.7545 4H12.2439ZM9.99911 8.49914V15.4991L15.9991 11.9991L9.99911 8.49914Z" }]]],
    tiktok: ["0 0 24 24", false, [["path", { d: "M16 8.24537V15.5C16 19.0899 13.0899 22 9.5 22C5.91015 22 3 19.0899 3 15.5C3 11.9101 5.91015 9 9.5 9C10.0163 9 10.5185 9.06019 11 9.17393V12.3368C10.5454 12.1208 10.0368 12 9.5 12C7.567 12 6 13.567 6 15.5C6 17.433 7.567 19 9.5 19C11.433 19 13 17.433 13 15.5V2H16C16 4.76142 18.2386 7 21 7V10C19.1081 10 17.3696 9.34328 16 8.24537Z" }]]],
    mastodon: ["0 0 24 24", false, [["path", { d: "M23.268 5.313c-.35-2.578-2.617-4.61-5.304-5.004C17.51.242 15.792 0 11.813 0h-.03c-3.98 0-4.835.242-5.288.309C3.882.692 1.496 2.518.917 5.127.64 6.412.61 7.837.661 9.143c.074 1.874.088 3.745.26 5.611.118 1.24.325 2.47.62 3.68.55 2.237 2.777 4.098 4.96 4.857 2.336.792 4.849.923 7.256.38.265-.061.527-.132.786-.213.585-.184 1.27-.39 1.774-.753a.057.057 0 0 0 .023-.043v-1.809a.052.052 0 0 0-.02-.041.053.053 0 0 0-.046-.01 20.282 20.282 0 0 1-4.709.545c-2.73 0-3.463-1.284-3.674-1.818a5.593 5.593 0 0 1-.319-1.433.053.053 0 0 1 .066-.054c1.517.363 3.072.546 4.632.546.376 0 .75 0 1.125-.01 1.57-.044 3.224-.124 4.768-.422.038-.008.077-.015.11-.024 2.435-.464 4.753-1.92 4.989-5.604.008-.145.03-1.52.03-1.67.002-.512.167-3.63-.024-5.545zm-3.748 9.195h-2.561V8.29c0-1.309-.55-1.976-1.67-1.976-1.23 0-1.846.79-1.846 2.35v3.403h-2.546V8.663c0-1.56-.617-2.35-1.848-2.35-1.112 0-1.668.668-1.67 1.977v6.218H4.822V8.102c0-1.31.337-2.35 1.011-3.12.696-.77 1.608-1.164 2.74-1.164 1.311 0 2.302.5 2.962 1.498l.638 1.06.638-1.06c.66-.999 1.65-1.498 2.96-1.498 1.13 0 2.043.395 2.74 1.164.675.77 1.012 1.81 1.012 3.12z" }]]],
    telegram: ["22 36 74 63", false, [["path", { d: "M28.9700376,63.3244248 C47.6273373,55.1957357 60.0684594,49.8368063 66.2934036,47.2476366 C84.0668845,39.855031 87.7600616,38.5708563 90.1672227,38.528 C90.6966555,38.5191258 91.8804274,38.6503351 92.6472251,39.2725385 C93.294694,39.7979149 93.4728387,40.5076237 93.5580865,41.0057381 C93.6433345,41.5038525 93.7494885,42.63857 93.6651041,43.5252052 C92.7019529,53.6451182 88.5344133,78.2034783 86.4142057,89.5379542 C85.5170662,94.3339958 83.750571,95.9420841 82.0403991,96.0994568 C78.3237996,96.4414641 75.5015827,93.6432685 71.9018743,91.2836143 C66.2690414,87.5912212 63.0868492,85.2926952 57.6192095,81.6896017 C51.3004058,77.5256038 55.3966232,75.2369981 58.9976911,71.4967761 C59.9401076,70.5179421 76.3155302,55.6232293 76.6324771,54.2720454 C76.6721165,54.1030573 76.7089039,53.4731496 76.3346867,53.1405352 C75.9604695,52.8079208 75.4081573,52.921662 75.0095933,53.0121213 C74.444641,53.1403447 65.4461175,59.0880351 48.0140228,70.8551922 C45.4598218,72.6091037 43.1463059,73.4636682 41.0734751,73.4188859 C38.7883453,73.3695169 34.3926725,72.1268388 31.1249416,71.0646282 C27.1169366,69.7617838 23.931454,69.0729605 24.208838,66.8603276 C24.3533167,65.7078514 25.9403832,64.5292172 28.9700376,63.3244248 Z" }]]],
    discord: ["0 0 24 24", false, [["path", { d: "M20.317 4.3698a19.7913 19.7913 0 00-4.8851-1.5152.0741.0741 0 00-.0785.0371c-.211.3753-.4447.8648-.6083 1.2495-1.8447-.2762-3.68-.2762-5.4868 0-.1636-.3933-.4058-.8742-.6177-1.2495a.077.077 0 00-.0785-.037 19.7363 19.7363 0 00-4.8852 1.515.0699.0699 0 00-.0321.0277C.5334 9.0458-.319 13.5799.0992 18.0578a.0824.0824 0 00.0312.0561c2.0528 1.5076 4.0413 2.4228 5.9929 3.0294a.0777.0777 0 00.0842-.0276c.4616-.6304.8731-1.2952 1.226-1.9942a.076.076 0 00-.0416-.1057c-.6528-.2476-1.2743-.5495-1.8722-.8923a.077.077 0 01-.0076-.1277c.1258-.0943.2517-.1923.3718-.2914a.0743.0743 0 01.0776-.0105c3.9278 1.7933 8.18 1.7933 12.0614 0a.0739.0739 0 01.0785.0095c.1202.099.246.1981.3728.2924a.077.077 0 01-.0066.1276 12.2986 12.2986 0 01-1.873.8914.0766.0766 0 00-.0407.1067c.3604.698.7719 1.3628 1.225 1.9932a.076.076 0 00.0842.0286c1.961-.6067 3.9495-1.5219 6.0023-3.0294a.077.077 0 00.0313-.0552c.5004-5.177-.8382-9.6739-3.5485-13.6604a.061.061 0 00-.0312-.0286zM8.02 15.3312c-1.1825 0-2.1569-1.0857-2.1569-2.419 0-1.3332.9555-2.4189 2.157-2.4189 1.2108 0 2.1757 1.0952 2.1568 2.419 0 1.3332-.9555 2.4189-2.1569 2.4189zm7.9748 0c-1.1825 0-2.1569-1.0857-2.1569-2.419 0-1.3332.9554-2.4189 2.1569-2.4189 1.2108 0 2.1757 1.0952 2.1568 2.419 0 1.3332-.946 2.4189-2.1568 2.4189Z" }]]],
  };

  /* Every other glyph: [viewBox, stroked?, [[tag, attrs], …]]; the state
   * icons are lucide's, as the app draws them. */
  var GLYPHS = {
    globe: ["0 0 24 24", true, [["circle", { cx: "12", cy: "12", r: "10" }],
                                ["path", { d: "M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20" }], ["path", { d: "M2 12h20" }]]],
    scheduled: ["0 0 24 24", true, [["path", { d: "M8 2v3" }], ["path", { d: "M16 2v3" }],
                                    ["rect", { x: "3", y: "3", width: "18", height: "18", rx: "2" }],
                                    ["path", { d: "M3 9h18" }], ["path", { d: "m9 15 2 2 4-4" }]]],
    draft: ["0 0 24 24", true, [["path", { d: "M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z" }],
                                ["path", { d: "M14 2v5a1 1 0 0 0 1 1h5" }], ["path", { d: "M10 9H8" }],
                                ["path", { d: "M16 13H8" }], ["path", { d: "M16 17H8" }]]],
    published: ["0 0 24 24", true, [["path", { d: "M20 6 9 17l-5-5" }]]],
    failed: ["0 0 24 24", true, [["circle", { cx: "12", cy: "12", r: "10" }],
                                 ["path", { d: "M12 8v4" }], ["path", { d: "M12 16h.01" }]]],
    publishing: ["0 0 24 24", true, [["path", { d: "M21 12a9 9 0 1 1-6.219-8.56" }]]],
    /* The counts, lucide's: eye, heart, message-circle, repeat-2, quote, activity. */
    views: ["0 0 24 24", true, [["path", { d: "M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0" }],
                                ["circle", { cx: "12", cy: "12", r: "3" }]]],
    likes: ["0 0 24 24", true, [["path", { d: "M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z" }]]],
    replies: ["0 0 24 24", true, [["path", { d: "M7.9 20A9 9 0 1 0 4 16.1L2 22Z" }]]],
    reposts: ["0 0 24 24", true, [["path", { d: "m2 9 3-3 3 3" }], ["path", { d: "M13 18H7a2 2 0 0 1-2-2V6" }],
                                  ["path", { d: "m22 15-3 3-3-3" }], ["path", { d: "M11 6h6a2 2 0 0 1 2 2v10" }]]],
    quotes: ["0 0 24 24", true, [["path", { d: "M16 3a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2 1 1 0 0 1 1 1v1a2 2 0 0 1-2 2 1 1 0 0 0-1 1v2a1 1 0 0 0 1 1 6 6 0 0 0 6-6V5a2 2 0 0 0-2-2z" }],
                                 ["path", { d: "M5 3a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2 1 1 0 0 1 1 1v1a2 2 0 0 1-2 2 1 1 0 0 0-1 1v2a1 1 0 0 0 1 1 6 6 0 0 0 6-6V5a2 2 0 0 0-2-2z" }]]],
    engagement: ["0 0 24 24", true, [["path", { d: "M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2" }]]],
    /* lucide's users. */
    followers: ["0 0 24 24", true, [["path", { d: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" }], ["circle", { cx: "9", cy: "7", r: "4" }],
                                    ["path", { d: "M22 21v-2a4 4 0 0 0-3-3.87" }], ["path", { d: "M16 3.13a4 4 0 0 1 0 7.75" }]]],
    play: ["0 0 24 24", false, [["path", { d: "M5 5a2 2 0 0 1 3.008-1.728l11.997 6.998a2 2 0 0 1 .003 3.458l-12 7A2 2 0 0 1 5 19z" }]]],
    /* The Postory mark (motion/public/postory-mark.svg, its points rounded). */
    mark: ["0 0 316 469", false, [["path", { d: "M171 1C172 1 172 1 173 1C186 1 199 2 212 5C213 5 214 5 214 6C217 6 219 7 221 7C222 7 222 8 223 8C240 12 257 20 271 31C272 32 272 32 273 32C295 50 307 73 313 100C316 130 311 159 292 183C285 193 276 201 266 207C265 208 264 209 263 209C226 231 179 235 138 225C137 225 135 225 134 224C133 224 133 224 132 224C128 223 123 221 119 220C119 219 119 218 119 217C120 217 120 217 122 217C149 216 178 211 203 199C204 199 204 199 205 198C228 188 247 170 257 146C260 139 262 131 262 123C262 122 262 121 262 121C263 100 256 82 243 67C231 55 215 47 198 42C198 42 197 42 196 42C182 38 167 38 152 38C150 38 148 38 146 38C142 38 137 38 132 38C127 38 122 38 117 37C107 37 98 37 88 37C88 67 88 97 88 127C88 131 88 135 88 138C88 139 88 140 88 140C88 152 88 163 88 175C88 186 88 198 88 210C88 216 88 223 88 230C89 236 89 242 89 248C89 251 89 253 89 255C89 286 93 317 108 344C109 347 109 348 108 350C107 353 105 355 103 357C95 369 89 381 83 394C83 395 82 396 82 398C74 416 69 435 65 455C65 456 65 457 64 458C64 459 64 460 64 461C63 464 62 466 60 468C59 469 58 469 57 469C57 467 57 465 57 463C56 463 56 463 55 462C56 462 56 462 57 462C57 462 56 461 56 460C56 457 56 454 56 452C56 450 56 448 56 446C56 444 56 443 56 442C56 438 56 434 56 429C56 422 56 414 56 406C56 402 56 398 56 393C56 389 56 384 56 380C56 378 56 377 56 375C56 365 57 358 64 350C65 349 66 347 67 345C67 345 66 344 66 343C62 337 58 331 55 325C52 329 50 333 47 337C47 337 46 338 46 339C44 342 44 342 43 347C44 350 46 352 48 354C52 358 53 361 53 367C53 367 53 368 53 369C53 370 53 371 53 372C53 373 53 374 53 375C53 379 53 382 53 385C53 388 53 390 53 392C53 397 53 402 53 407C53 414 53 420 53 426C53 431 53 436 53 441C53 443 53 445 53 448C53 451 53 454 53 457C53 458 53 459 53 460C53 461 53 462 53 463C53 464 53 465 53 465C53 467 53 467 51 469C46 464 45 456 43 448C36 415 24 376 1 350C0 348 0 348 1 346C1 345 1 345 2 343C3 342 3 341 4 339C4 338 4 338 5 337C21 299 23 259 23 218C23 216 23 214 23 211C23 205 23 198 23 192C23 186 23 180 23 174C23 162 23 150 23 138C23 126 23 115 23 103C23 103 23 102 23 101C23 98 23 94 23 90C23 61 23 31 23 1C39 1 55 1 71 1C78 1 86 1 93 1C150 0 150 0 171 1Z" }]]]
  };

  /* Each network the registry knows, in its order — written in when the card
   * is built (build.py): {id: {name, prefix, handle (a regex or
   * null), lower, hosts, aliases, views}}. Nothing else here names one. */
  var NETWORKS = /* @networks */ {};
  var STATES = { scheduled: "Scheduled", draft: "Draft", published: "Published",
                 failed: "Failed", publishing: "Publishing" };
  var TONES = ["clay", "blush", "lavender", "mint", "sage"];

  function glyph(name, cls) {
    var g = has(NET_ICONS, name) ? NET_ICONS[name] : GLYPHS[name];
    var svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", g[0]);
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    if (cls) svg.setAttribute("class", cls);
    if (g[1]) {
      svg.setAttribute("fill", "none");
      svg.setAttribute("stroke", "currentColor");
      svg.setAttribute("stroke-width", "2");
      svg.setAttribute("stroke-linecap", "round");
      svg.setAttribute("stroke-linejoin", "round");
    } else {
      svg.setAttribute("fill", "currentColor");
    }
    for (var i = 0; i < g[2].length; i++) {
      var node = document.createElementNS(SVG_NS, g[2][i][0]);
      var attrs = g[2][i][1];
      for (var k in attrs) { if (Object.prototype.hasOwnProperty.call(attrs, k)) node.setAttribute(k, attrs[k]); }
      svg.appendChild(node);
    }
    return svg;
  }

  function px(n, fallback) { return typeof n === "number" && isFinite(n) && n > 0 ? n : fallback; }

  function size(node, n) { node.style.width = n + "px"; node.style.height = n + "px"; return node; }

  function has(o, k) { return Object.prototype.hasOwnProperty.call(o, k); }

  /* A network's registry id, through its aliases ("x-premium" is X); an
   * unknown id is null. */
  function netId(platform) {
    var p = typeof platform === "string" ? platform.toLowerCase() : "";
    if (has(NETWORKS, p)) return p;
    for (var id in NETWORKS) {
      if (has(NETWORKS, id) && (NETWORKS[id].aliases || []).indexOf(p) >= 0) return id;
    }
    return null;
  }

  function netName(platform) { var id = netId(platform); return id ? NETWORKS[id].name : "Another network"; }

  function netRank(platform) {
    var ids = Object.keys(NETWORKS), at = ids.indexOf(netId(platform));
    return at < 0 ? ids.length : at;
  }

  function who(platform, handle) {
    var h = typeof handle === "string" ? handle.replace(/^@/, "") : "";
    if (!h) return "";
    var id = netId(platform);
    return (id && typeof NETWORKS[id].prefix === "string" ? NETWORKS[id].prefix : "@") + h;
  }

  function netIcon(platform, n) {
    var id = netId(platform);
    var icon = id && has(NET_ICONS, id);
    var tile = size(B.el("span", "pk-net pk-net-" + (icon ? id : "other")), px(n, 17));
    tile.setAttribute("role", "img");
    tile.setAttribute("aria-label", netName(platform));
    tile.title = netName(platform);
    if (icon) tile.appendChild(glyph(id));
    // A network the registry knows but the kit has no icon for: its initial.
    else if (id) {
      var letter = tile.appendChild(B.el("span", "pk-net-letter", (Array.from(netName(id))[0] || "?").toUpperCase()));
      letter.style.fontSize = Math.round(px(n, 17) * 0.62) + "px";
    }
    else tile.appendChild(glyph("globe"));
    return tile;
  }

  /* A picture's or clip's URL a card may set: https (the CSP picks the
   * origins), or an inline raster or mp4 (the harness). Anything else is null. */
  function imageUrl(url) {
    if (typeof url !== "string" || /[\\\s]/.test(url)) return null;
    if (/^data:(image\/(png|jpeg|webp|gif)|video\/mp4|audio\/wav);base64,[A-Za-z0-9+\/=]+$/.test(url)) return url;
    var u;
    try { u = new URL(url); } catch (e) { return null; }
    return u.protocol === "https:" && !u.username && !u.password ? u.href : null;
  }

  function initials(account) {
    var name = typeof account.name === "string" ? account.name.trim() : "";
    var words = name ? name.split(/\s+/).filter(function (w) { return /[\p{L}\p{N}]/u.test(w); }) : [];
    var letters;
    if (words.length >= 2) letters = Array.from(words[0])[0] + Array.from(words[1])[0];
    else {
      var base = (words[0] || (typeof account.handle === "string" ? account.handle : "")).replace(/^@/, "");
      letters = Array.from(base.replace(/[^\p{L}\p{N}]/gu, "")).slice(0, 2).join("");
    }
    return (letters || "?").toUpperCase();
  }

  function tone(account) {
    var key = String(account.handle || account.name || "");
    var h = 0;
    for (var i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0;
    return TONES[h % TONES.length];
  }

  function avatar(account, n, opts) {
    var a = isObj(account) ? account : {};
    var s = px(n, 24);
    var box = size(B.el("span", "pk-av"), s);
    var face = box.appendChild(B.el("span", "pk-av-face pk-av-" + tone(a)));
    face.style.fontSize = Math.round(s * 0.38) + "px";
    var letters = initials(a);
    var src = imageUrl(a.avatar_url);
    if (src) {
      var img = face.appendChild(B.el("img"));
      img.alt = "";
      img.decoding = "async";
      img.referrerPolicy = "no-referrer";
      img.addEventListener("error", function () {
        if (img.parentNode) img.parentNode.removeChild(img);
        face.textContent = letters;
      });
      img.src = src;
    } else {
      face.textContent = letters;
    }
    if (!(isObj(opts) && opts.badge === false) && a.platform) {
      var badge = box.appendChild(B.el("span", "pk-av-badge"));
      badge.appendChild(netIcon(a.platform, Math.round(s * 0.5)));
    }
    return box;
  }

  function stateIcon(state, n) {
    var st = Object.prototype.hasOwnProperty.call(STATES, state) ? state : "draft";
    var dot = size(B.el("span", "pk-state pk-state-" + st), px(n, 22));
    dot.setAttribute("role", "img");
    dot.setAttribute("aria-label", STATES[st]);
    dot.title = STATES[st];
    dot.appendChild(glyph(st));
    return dot;
  }

  function validZone(tz) {
    if (typeof tz !== "string" || !tz) return undefined;
    try { new Intl.DateTimeFormat("en-US", { timeZone: tz }); return tz; } catch (e) { return undefined; }
  }

  /* A post's words for a few-line preview: every run of spaces, tabs and
   * line breaks one space (a clamp counts a blank line as one of its lines). */
  function previewText(text) {
    return typeof text === "string" ? text.replace(/\s+/g, " ").trim() : "";
  }

  /* A post's text under a clamp that keeps its line breaks: a blank line would
   * spend a line and put the clamp's "…" alone on it. */
  function copyText(text) {
    return typeof text === "string" ? text.replace(/\s*\n\s*/g, "\n").trim() : "";
  }

  /* A post's own lines in `node` with a small gap where its paragraphs part: the gap is a margin, not a line, so a
   * clamp spends nothing on it and its "…" never stands there alone. */
  function fillText(node, text) {
    B.clear(node);
    (typeof text === "string" ? text : "").trim().split(/\n[^\S\n]*\n\s*/).forEach(function (part) {
      node.appendChild(B.el("span", "pk-para", copyText(part)));
    });
    return node;
  }

  function copy(text) { return fillText(B.el("p", "pk-copy"), text); }

  function looksOld(f) {
    if (!isObj(f) || !f.stale) return false;
    var at = typeof f.as_of === "string" ? new Date(f.as_of).getTime() : NaN;
    return isNaN(at) || Date.now() - at > 24 * 3600 * 1000;
  }

  /* [date, time] of an instant on the user's clock: "Mon, Nov 23" (no
   * weekday with short) and K.fmtTime's "10:00"; null for a bad date. */
  function whenParts(iso, tz, short) {
    if (typeof iso !== "string" || !iso) return null;
    var d = new Date(iso);
    if (isNaN(d.getTime())) return null;
    var zone = validZone(tz) || B.timeZone();
    var dateOpts = short ? { month: "short", day: "numeric" } : { weekday: "short", month: "short", day: "numeric" };
    var yearOpts = { year: "numeric" };
    if (zone) { dateOpts.timeZone = zone; yearOpts.timeZone = zone; }
    try {
      var year = new Intl.DateTimeFormat("en-US", yearOpts).format(d);
      if (year !== new Intl.DateTimeFormat("en-US", yearOpts).format(new Date())) dateOpts.year = "numeric";
      return [new Intl.DateTimeFormat(B.locale(), dateOpts).format(d), B.fmtTime(d, zone)];
    } catch (e) {
      return [d.toISOString().slice(0, 10), d.toISOString().slice(11, 16)];
    }
  }

  function fmtWhen(iso, tz) {
    var w = whenParts(iso, tz);
    return w ? w.join(" · ") : "";
  }

  function header(title, summary, action) {
    var head = B.el("div", "pk-head");
    var mark = head.appendChild(B.el("span", "pk-mark"));
    mark.appendChild(glyph("mark"));
    var words = head.appendChild(B.el("div", "pk-head-text"));
    words.appendChild(B.el("span", "pk-title", title || "Postory"));
    if (summary) words.appendChild(B.el("span", "pk-sub", summary));
    action = isObj(action) && action.url ? action : B.page();
    var href = isObj(action) ? B.allowOrigin(action.url) : null;
    if (href) {
      var btn = head.appendChild(B.el("button", "link pk-head-link", action.label || "Open in Postory"));
      btn.type = "button";
      btn.addEventListener("click", function () { B.openLink(href); });
    }
    return head;
  }

  function widget(head) {
    var box = B.el("div", "pk-widget");
    for (var i = 0; i < arguments.length; i++) append(box, arguments[i]);
    return box;
  }

  function cardStrip(cards) {
    var strip = B.el("div", "pk-strip");
    var list = Array.isArray(cards) ? cards : [];
    for (var i = 0; i < list.length; i++) append(strip, list[i]);
    return strip;
  }

  function tag(text, icon) {
    var t = B.el("span", "pk-tag");
    if (icon) t.appendChild(glyph(icon));
    t.appendChild(B.el("span", null, text));
    return t;
  }

  function uniqueNets(list, fallback) {
    var out = [];
    // An explicit [] is "no network": a scheduled post every account refused;
    // only a missing list falls back to the account's.
    var src = Array.isArray(list) ? list : (fallback ? [fallback] : []);
    for (var i = 0; i < src.length; i++) {
      var p = typeof src[i] === "string" ? src[i] : (isObj(src[i]) ? src[i].platform : null);
      var id = netId(p) || (typeof p === "string" && p ? "other:" + p : null);
      if (id && out.indexOf(id) < 0) out.push(id);
    }
    return out.slice(0, 6);
  }

  /* "Show more" under a post card's text: shown when the clamp cut something
   * or a thread has more parts; open, the whole post as it was written, each
   * next part under its number. */
  function wholeText(card, copy, p, own, preview, lines) {
    var rest = Array.isArray(p.rest) ? p.rest.filter(function (t) { return typeof t === "string"; }) : [];
    var total = rest.length + 1;
    var box = card.appendChild(B.el("div", "pk-more"));
    var btn = box.appendChild(B.el("button", "link", "Show more"));
    btn.type = "button";
    btn.setAttribute("aria-expanded", "false");
    var open = false, added = [];
    function clipped() { return rest.length > 0 || p.text_cut === true || copy.scrollHeight > copy.clientHeight + 2; }
    function check() { if (!open) box.hidden = !clipped(); }
    function show(text, cls) {
      var el = card.insertBefore(B.el("div", cls, text), box);
      el.addEventListener("click", function (ev) { if (open) ev.stopPropagation(); });
      added.push(el);
    }
    btn.addEventListener("click", function (ev) {
      ev.stopPropagation();
      open = !open;
      if (open || own) fillText(copy, p.text); else copy.textContent = preview;
      copy.style.webkitLineClamp = open ? "none" : String(lines);
      copy.classList.toggle("is-read", open || own);
      copy.classList.toggle("is-whole", open);
      added.forEach(function (el) { card.removeChild(el); });
      added = [];
      if (open) {
        rest.forEach(function (text, i) {
          show((i + 2) + "/" + total, "pk-part");
          show(text.trim(), "pk-text is-read is-whole");
        });
        if (p.text_cut === true) show("The rest is in Postory.", "pk-part");
      }
      btn.textContent = open ? "Show less" : "Show more";
      btn.setAttribute("aria-expanded", String(open));
      check();
    });
    copy.addEventListener("click", function (ev) { if (open) ev.stopPropagation(); });
    check();
    if (window.ResizeObserver) new ResizeObserver(check).observe(copy);
  }

  /* The landing's post card (postory.tsx PostCard) — the API above. */
  function postCard(post, opts) {
    var p = isObj(post) ? post : {};
    var o = isObj(opts) ? opts : {};
    var account = isObj(p.account) ? p.account : (Array.isArray(p.accounts) && isObj(p.accounts[0]) ? p.accounts[0] : {});
    var state = Object.prototype.hasOwnProperty.call(STATES, p.state) ? p.state : "draft";
    var card = B.el("article", "pk-post pk-post-" + state);

    var top = card.appendChild(B.el("div", "pk-post-top"));
    var nets = uniqueNets(p.networks, account.platform);
    var face = isObj(account) ? account : {};
    if (!face.platform && nets[0] && nets[0].indexOf("other:") !== 0) face = { name: face.name, handle: face.handle, avatar_url: face.avatar_url, platform: nets[0] };
    // A draft aimed at no account yet says so, under a neutral globe: never
    // "Your account" with a "?" face, which reads as a broken account.
    var aimless = !account.handle && !account.name && !account.platform && !nets.length;
    top.appendChild(aimless ? netIcon(null, 24) : avatar(face, 24));
    var whoEl = top.appendChild(B.el("div", "pk-who"));
    var handle = who(account.platform || (nets[0] && nets[0].indexOf("other:") !== 0 ? nets[0] : null), account.handle);
    var name = (typeof account.name === "string" && account.name.trim()) || handle || (nets[0] ? netName(nets[0]) + " account" : state === "draft" ? "No channel yet" : "Your account");
    whoEl.appendChild(B.el("div", "pk-name", name));
    var label = (typeof p.label === "string" && p.label) || (name !== handle ? handle : "");
    if (label) whoEl.appendChild(B.el("div", "pk-label", label));
    var tiles = top.appendChild(B.el("div", "pk-nets"));
    var links = isObj(p.permalinks) ? p.permalinks : {};
    // Four tiles at most beside the name: past four, three and a "+N" tile
    // that names the rest (the name keeps its room on a 220px card).
    var rest = nets.length > 4 ? nets.slice(3) : [];
    if (rest.length) nets = nets.slice(0, 3);
    nets.forEach(function (id) {
      var platform = id.indexOf("other:") === 0 ? id.slice(6) : id;
      var tile = netIcon(platform, 17);
      var href = Object.prototype.hasOwnProperty.call(links, platform) ? B.postLink(links[platform]) : null;
      if (href) {
        var btn = B.el("button", "pk-net-link");
        btn.type = "button";
        btn.setAttribute("aria-label", "View on " + netName(platform));
        btn.title = "View on " + netName(platform);
        btn.appendChild(tile);
        btn.addEventListener("click", function (ev) { ev.stopPropagation(); B.openLink(href); });
        tiles.appendChild(btn);
      } else {
        tiles.appendChild(tile);
      }
    });
    if (rest.length) {
      var more = size(tiles.appendChild(B.el("span", "pk-net pk-net-more", "+" + rest.length)), 17);
      more.title = rest.map(function (id) { return netName(id.indexOf("other:") === 0 ? id.slice(6) : id); }).join(", ");
    }

    var media = Array.isArray(p.media) ? p.media.filter(isObj) : [];
    var first = media[0];
    var clip = first && first.type === "video" ? imageUrl(first.url) : null;
    var src = first ? imageUrl(first.thumb_url) || (first.type === "video" ? null : imageUrl(first.url)) : null;
    if (src || clip) {
      var frame = card.appendChild(B.el("div", "pk-media"));
      frame.style.height = px(o.imageHeight, 120) + "px";
      // A video with no poster (none is kept): its own first frame, as in the media card.
      var img = frame.appendChild(B.el(src ? "img" : "video"));
      if (src) {
        img.alt = typeof first.alt === "string" ? first.alt.slice(0, 300) : "";
        img.loading = "lazy";
        img.decoding = "async";
        img.referrerPolicy = "no-referrer";
      } else {
        img.muted = true;
        img.playsInline = true;
        img.preload = "metadata";
        img.tabIndex = -1;
      }
      // A missing or blocked image leaves no gap (and the text takes its lines).
      img.addEventListener("error", function () {
        if (frame.parentNode) frame.parentNode.removeChild(frame);
      });
      img.src = src || clip + "#t=0.1";
      if (first.type === "video") frame.appendChild(B.el("span", "pk-media-play")).appendChild(glyph("play"));
      if (media.length > 1) frame.appendChild(B.el("span", "pk-media-more", "+" + (media.length - 1)));
    }

    // The landing's preview (motion postory.tsx PostCard): the words as one
    // run, two lines, the clamp's "…" at the end of the second — never a lone
    // "…" on the blank line a paragraph break leaves.
    // A card with room for more (o.lines) keeps the post's own lines, to be read.
    var most = px(o.lines, 2), text = previewText(p.text);
    if (text) {
      var copy = card.appendChild(B.el("div", "pk-text" + (most > 2 ? " is-read" : ""), text));
      if (most > 2) fillText(copy, p.text);
      copy.style.webkitLineClamp = String(most);
      if (o.more === true) wholeText(card, copy, p, most > 2, text, most);
    }

    var tags = B.el("div", "pk-tags");
    var parts = typeof p.parts === "number" && isFinite(p.parts) ? Math.floor(p.parts) : 0;
    if (parts > 1) tags.appendChild(tag("1/" + parts));
    if (p.first_comment === true) tags.appendChild(tag("First comment"));
    else if (Array.isArray(p.first_comment) && p.first_comment.length) {
      tags.appendChild(tag("First comment · " + p.first_comment.slice(0, 3).map(netName).join(", ")));
    }
    if (p.own_text === true) tags.appendChild(tag("Own text"));
    else if (Array.isArray(p.own_text) && p.own_text.length) {
      tags.appendChild(tag("Own text · " + p.own_text.slice(0, 3).map(netName).join(", ")));
    }
    if (typeof p.cut === "number" && isFinite(p.cut) && p.cut > 0) {
      tags.appendChild(tag("Cut to fit " + Math.floor(p.cut).toLocaleString("en-US")));
    }
    if (tags.firstChild) card.appendChild(tags);

    if (typeof p.error === "string" && p.error) card.appendChild(B.el("div", "pk-problem", p.error));

    var foot = card.appendChild(B.el("div", "pk-foot"));
    // A draft says so: "Draft", or "Draft · <its planned day>" — never a time
    // that reads like a slot (the builder sends a draft's date only when one
    // was planned, post_card_facts.planned_date).
    // Each bit is unbroken and the line wraps between them, so a narrow card
    // never cuts the time ("10:…"); a draft's day drops its weekday.
    var fixed = typeof p.when_label === "string" && p.when_label ? p.when_label : "";
    var bits = fixed ? [fixed] : (whenParts(p.when, p.tz || o.tz, state === "draft") || []);
    if (!fixed && state === "draft") bits.unshift(STATES.draft);
    var whenText = bits.join(" · ");
    var whenEl = foot.appendChild(B.el("span", "pk-when" + (whenText ? "" : " is-none")));
    if (!bits.length) whenEl.textContent = STATES[state];
    bits.forEach(function (bit, i) {
      whenEl.appendChild(B.el("span", "pk-when-bit", bit + (i < bits.length - 1 ? " ·" : "")));
      if (i < bits.length - 1) whenEl.appendChild(document.createTextNode(" "));
    });
    foot.appendChild(stateIcon(state, 22));

    var href = o.link === false ? null : B.allowOrigin(p.link);
    if (href && typeof o.open === "string" && o.open) {
      var act = card.appendChild(B.el("div", "pk-post-act"));
      var go = act.appendChild(B.el("button", "pk-btn", o.open));
      go.type = "button";
      go.addEventListener("click", function (ev) { ev.stopPropagation(); B.openLink(href); });
    }
    if (href) {
      card.classList.add("is-link");
      card.tabIndex = 0;
      card.setAttribute("role", "link");
      card.setAttribute("aria-label", name + " · " + STATES[state] + (whenText ? " · " + whenText : "") + " — open in Postory");
      card.addEventListener("click", function () {
        var picked = window.getSelection && window.getSelection();
        if (!picked || picked.isCollapsed) B.openLink(href);  // selecting its words opens nothing
      });
      card.addEventListener("keydown", function (ev) {
        if (ev.target === card && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); B.openLink(href); }
      });
    }
    return card;
  }

  /* The counts a row can show: [key, one, many]. */
  var METRICS = [["views", "view", "views"], ["likes", "like", "likes"], ["replies", "reply", "replies"],
                 ["reposts", "repost", "reposts"], ["quotes", "quote", "quotes"],
                 ["engagement", "engagement", "engagements"]];
  var ENGAGED = { likes: 1, replies: 1, reposts: 1, quotes: 1, engagement: 1 };

  function metricIcon(kind, n) {
    var known = kind === "followers" || METRICS.some(function (m) { return m[0] === kind; });
    var box = size(B.el("span", "pk-mi"), px(n, 14));
    box.setAttribute("aria-hidden", "true");
    box.appendChild(glyph(known ? kind : "engagement"));
    return box;
  }

  function metricRow(counts, opts) {
    var c = isObj(counts) ? counts : {};
    var o = isObj(opts) ? opts : {};
    var row = B.el("div", "pk-metrics");
    if (typeof o.none === "string" && o.none) {
      row.appendChild(B.el("span", "pk-metric is-none", o.none));
      return row;
    }
    var keys = Array.isArray(o.keys) ? o.keys : ["views", "likes", "replies", "reposts", "quotes"];
    METRICS.forEach(function (m) {
      if (keys.indexOf(m[0]) < 0) return;
      var n = c[m[0]];
      var na = m[0] === "views" && o.views === false;
      if (!na && (typeof n !== "number" || !isFinite(n))) return;
      var on = o.active === m[0] || (o.active === "engagement" && ENGAGED[m[0]] && m[0] !== "engagement");
      var item = row.appendChild(B.el("span", "pk-metric" + (on ? " is-on" : "") + (na ? " is-none" : "")));
      item.appendChild(metricIcon(m[0]));
      item.appendChild(B.el("span", "pk-metric-n", na ? "n/a" : B.fmtNum(n)));
      item.title = na ? "No view counts on Bluesky"
        : (n === 1 ? "1 " + m[1] : new Intl.NumberFormat(B.locale()).format(n) + " " + m[2]);
      item.setAttribute("aria-label", item.title);
    });
    return row.firstChild ? row : null;
  }

  function byline(account, opts) {
    var a = isObj(account) ? account : {};
    var o = isObj(opts) ? opts : {};
    var row = B.el("div", "pk-byline");
    row.appendChild(avatar(a, px(o.size, 32)));
    var whoEl = row.appendChild(B.el("div", "pk-who"));
    var handle = who(a.platform || o.platform, a.handle);
    var name = (typeof a.name === "string" && a.name.trim()) || handle || (a.platform ? netName(a.platform) + " account" : "Someone");
    var line = whoEl.appendChild(B.el("div", "pk-name"));
    line.appendChild(B.el("span", "pk-name-text", name));
    if (o.extra) line.appendChild(o.extra);
    var label = typeof o.label === "string" ? o.label : (name !== handle ? handle : "");
    var whenText = typeof o.when === "string" && o.when ? fmtWhen(o.when, o.tz) : "";
    if (label || whenText) {
      // A long handle gives way, never the date: the date is its own span.
      var meta = whoEl.appendChild(B.el("div", "pk-label"));
      if (label) meta.appendChild(B.el("span", "pk-label-who", label));
      if (whenText) meta.appendChild(B.el("span", "pk-label-when", (label ? " · " : "") + whenText));
    }
    var href = B.postLink(o.permalink);
    var platform = a.platform || o.platform;
    if (href) {
      var btn = row.appendChild(B.el("button", "pk-view"));
      btn.type = "button";
      btn.title = "View on " + netName(platform);
      btn.setAttribute("aria-label", "View on " + netName(platform));
      btn.appendChild(netIcon(platform, 18));
      btn.appendChild(B.el("span", "pk-view-text", "View"));
      btn.addEventListener("click", function (ev) { ev.stopPropagation(); B.openLink(href); });
    }
    return row;
  }

  function emptyState(message, hint) {
    var box = B.el("div", "pk-empty");
    box.appendChild(B.el("span", "pk-ico")).appendChild(glyph("draft"));
    box.appendChild(B.el("p", "pk-empty-title", message || "Nothing here yet."));
    if (hint) box.appendChild(B.el("p", "pk-empty-hint", hint));
    return box;
  }

  function errorState(message) {
    var box = B.el("div", "pk-error");
    box.setAttribute("role", "alert");
    box.appendChild(B.el("span", "pk-ico")).appendChild(glyph("failed"));
    box.appendChild(B.el("p", "pk-empty-title", message || "Postory couldn't load this."));
    return box;
  }

  function postSkeleton(n) {
    var cards = [];
    for (var i = 0; i < px(n, 3); i++) {
      var card = B.el("div", "pk-post pk-skel");
      card.setAttribute("aria-hidden", "true");
      var top = card.appendChild(B.el("div", "pk-post-top"));
      size(top.appendChild(B.el("span", "pk-bone pk-bone-round")), 24);
      var who = top.appendChild(B.el("div", "pk-who"));
      who.appendChild(B.el("span", "pk-bone")).style.width = "60%";
      who.appendChild(B.el("span", "pk-bone pk-bone-thin")).style.width = "40%";
      card.appendChild(B.el("div", "pk-media pk-bone-block")).style.height = "120px";
      var lines = card.appendChild(B.el("div", "pk-text"));
      lines.appendChild(B.el("span", "pk-bone")).style.width = "92%";
      lines.appendChild(B.el("span", "pk-bone")).style.width = "70%";
      var foot = card.appendChild(B.el("div", "pk-foot"));
      foot.appendChild(B.el("span", "pk-bone")).style.width = "45%";
      size(foot.appendChild(B.el("span", "pk-bone pk-bone-round")), 22);
      cards.push(card);
    }
    var strip = cardStrip(cards);
    strip.setAttribute("aria-busy", "true");
    strip.setAttribute("aria-label", "Loading");
    return strip;
  }

  /* A credit amount as words: "1 credit", "2 credits". */
  function creditWords(n) { return n + (n === 1 ? " credit" : " credits"); }

  /* The data's age and what this read paid — payload_common._freshness's
   * keys: refreshed (+ credits, only above 0), refreshing, needs_credit
   * (the refresh's price), as_of; own replies: newest_saved ("" = none), their
   * only age. The time is on the user's clock (B.fmtDate). */
  function freshLine(f) {
    var fr = isObj(f) ? f : {};
    if (typeof fr.newest_saved === "string") {
      return fr.newest_saved ? "Newest saved reply " + B.fmtDate(fr.newest_saved) : "No saved replies";
    }
    var when = typeof fr.as_of === "string" ? B.fmtDate(fr.as_of) : "";
    var paid = typeof fr.credits === "number" && fr.credits > 0 ? fr.credits : 0;
    if (fr.refreshed) return "Updated just now" + (paid ? " · " + creditWords(paid) : "");
    if (fr.refreshing) return "Refresh still running" + (when ? " · showing data from " + when : "");
    if (typeof fr.needs_credit === "number" && fr.needs_credit > 0) {
      return "Showing saved data" + (when ? " from " + when : "") + "; a fresh read costs " +
        creditWords(fr.needs_credit);
    }
    return when ? "Updated " + when : "";
  }

  /* Raw mode — a host dropped _meta, so the bridge hands a card's fromRaw the
   * tool's own JSON. What a fromRaw keeps: TEXT and validated platform links.
   * Never a Postory page or approval link (the raw body's approval, report
   * and web URLs are never read), never a poll or a load_more; `raw: true`
   * marks the payload. */
  function str(v, cap) {
    if (typeof v !== "string" || !v) return undefined;
    var chars = Array.from(v);
    return chars.length > (cap || 1000) ? chars.slice(0, cap || 1000).join("") : v;
  }
  /* Prose within `cap`, cut as common.cap_text cuts it: under the
   * cap unchanged; else before a whitespace — the last one after . ! ? in the
   * second half (marked " …"), else the last one (marked "…"), else hard
   * ("…"); the mark counts toward the cap. Punctuation only.
   * str() stays a plain slice for ids, codes and timestamps. */
  function text(v, cap) {
    if (typeof v !== "string" || !v) return undefined;
    var limit = cap || 1000, chars = Array.from(v);
    if (chars.length <= limit) return v;
    var sentence = 0, word = 0, end = 0;
    for (var i = 0; i < limit; i++) {
      if (!/\s/.test(chars[i])) { end = i + 1; continue; }
      var stop = /[.!?]/.test(chars[end - 1] || "");
      if (!end || end + (stop ? 2 : 1) > limit) continue;
      word = end;
      if (stop && end >= limit / 2) sentence = end;
    }
    var kept = sentence || word;
    if (!kept) return chars.slice(0, limit - 1).join("") + "…";
    return chars.slice(0, kept).join("") + (/[.!?]/.test(chars[kept - 1]) ? " …" : "…");
  }
  function num(v) { return typeof v === "number" && isFinite(v) ? v : undefined; }
  function obj(v) { return isObj(v) ? v : {}; }
  function rows(v) { return Array.isArray(v) ? v.filter(isObj) : []; }
  /* A handle valid for its network's rule (NETWORKS: a regex, else any short
   * plain text — a name); with no known network, the first rule there is.
   * networks.display_handle is the same rule in Python. */
  function handleOf(v, platform) {
    if (typeof v !== "string" || v.length > 254) return undefined;
    var h = v.trim().replace(/^@/, "");
    if (!h || /[\u0000-\u001f]/.test(h)) return undefined;
    var id = netId(platform), net = id ? NETWORKS[id] : null;
    if (!net) {
      for (var k in NETWORKS) { if (has(NETWORKS, k) && NETWORKS[k].handle) { net = NETWORKS[k]; break; } }
    }
    if (!net || !net.handle) return h.slice(0, 100);
    if (!new RegExp("^(?:" + net.handle + ")$").test(h)) return undefined;
    return net.lower ? h.toLowerCase() : h;
  }
  function postPlatform(url) {
    var link = B.postLink(url);
    if (!link) return undefined;
    var host = new URL(link).hostname;
    for (var id in NETWORKS) {
      if (has(NETWORKS, id) && (NETWORKS[id].hosts || []).indexOf(host) >= 0) return id;
    }
    return undefined;
  }
  /* The network acting_as names the account on (its first registry key with
   * a value), else the registry's first. */
  function actingPlatform(acting) {
    var a = obj(acting);
    for (var id in NETWORKS) { if (has(NETWORKS, id) && typeof a[id] === "string" && a[id]) return id; }
    for (var first in NETWORKS) { if (has(NETWORKS, first)) return first; }
    return undefined;
  }
  /* Whether the network's posts carry a view count (Bluesky's do not). */
  function viewsOf(platform) { var id = netId(platform); return !id || NETWORKS[id].views !== false; }
  var raw = {
    str: str, text: text, num: num, obj: obj, rows: rows, handle: handleOf, platform: postPlatform,
    acting: actingPlatform, views: viewsOf,
    /* acting_as names the connected account by platform; never show its email. */
    account: function (body) {
      var a = obj(body.acting_as), h;
      for (var id in NETWORKS) { if (has(NETWORKS, id) && !h) h = handleOf(a[id], id); }
      h = h || handleOf(obj(body.account).handle);
      return h ? { handle: h } : {};
    },
    /* payload_common._freshness, from the tool's own block. */
    freshness: function (body) {
      var f = obj(body.freshness);
      if (!isObj(body.freshness)) return {};
      var asOf = str(f.last_refreshed_at, 40);
      for (var k in f) { if (!asOf && has(f, k) && isObj(f[k])) asOf = str(f[k].last_refresh_at, 40); }
      var out = { stale: !!f.stale };
      if (asOf) out.as_of = asOf;
      if (has(f, "newest_saved_reply_at")) out.newest_saved = str(f.newest_saved_reply_at, 40) || "";
      var done = obj(f.refreshed);
      if (isObj(f.refreshed) && done.failed !== true) {
        out.refreshed = true;
        if (num(done.credits_charged) > 0) out.credits = done.credits_charged;
      }
      if (isObj(f.refreshing)) out.refreshing = true;
      if (num(obj(f.refresh_needs_credit).price) > 0) out.needs_credit = f.refresh_needs_credit.price;
      return out;
    },
    /* "Not imported" only when nothing is held and no import walks. */
    importNeeded: function (body) {
      var f = obj(body.freshness), saved = obj(f.saved), held = false;
      for (var k in saved) { if (has(saved, k) && num(saved[k]) > 0) held = true; }
      return f.initial_import_needed === true && isObj(f.saved) && !held && !isObj(f.refreshing);
    }
  };

  window.PostoryKit = {
    /* the landing look (the API in the header) */
    widget: widget,
    header: header,
    postCard: postCard,
    cardStrip: cardStrip,
    netIcon: netIcon,
    netName: netName,
    netId: netId,
    netRank: netRank,
    who: who,
    avatar: avatar,
    stateIcon: stateIcon,
    emptyState: emptyState,
    errorState: errorState,
    postSkeleton: postSkeleton,
    fmtWhen: fmtWhen,
    previewText: previewText,
    fmtTime: B.fmtTime,
    clockParts: B.clockParts,
    imageUrl: imageUrl,
    STATES: STATES,
    metricIcon: metricIcon,
    metricRow: metricRow,
    byline: byline,
    /* small helpers */
    clamp: clamp,
    linkButton: linkButton,
    notice: notice,
    append: append,
    isObj: isObj,
    freshLine: freshLine,
    copyText: copyText,
    fillText: fillText,
    copy: copy,
    looksOld: looksOld,
    raw: raw
  };
})();
