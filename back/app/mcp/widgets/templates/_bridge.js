/* Postory card bridge — inlined into every card by build.py.
 *
 * The documented MCP Apps postMessage protocol (JSON-RPC 2.0 with the host
 * window, spec 2026-01-26), with ChatGPT's window.openai as the fallback.
 * No SDK, no network: a card reaches Postory ONLY through the host's
 * tools/call, and only for READ_TOOLS (and confirm(): START_TOOLS with a price's token) (Python: widgets.WIDGET_READ_TOOLS; the
 * lint test holds the two equal). Third-party text goes through textContent
 * (el()), never markup. Links open only from a user click (openLink), only
 * https, and only to a network's own post hosts (postLink) or the origin of
 * a Postory link the payload carries (allowOrigin). POST_HOSTS is written in
 * when the card is built, from the network registry (build.py);
 * ARG_KEYS and ARG_MAX_LEN mirror payloads' ARG_KEYS / ARG_MAX_LEN (lint test). Lookups use hasOwnProperty, so "constructor" is no host.
 *
 * The theme is the host's: MCP Apps hostContext.theme (ui/initialize, then
 * every ui/notifications/host-context-changed), ChatGPT's window.openai.theme
 * (and each openai:set_globals event's globals.theme); the latest a host said
 * wins, prefers-color-scheme only when no host names one. It lands as
 * <html data-theme="light|dark">, which _base.css paints from.
 *
 * The clock is the USER's: a payload's tz (their saved zone) and
 * region (its country, payload_common.stamp_clock) are adopted for every
 * date and time any card draws — timeZone(), fmtDate(), and the one time
 * formatter, clockParts()/fmtTime(): 24-hour or 12-hour as that country
 * writes it (Warsaw "9:00", New York "9:00 AM"), the host's locale only when
 * the payload names no country.
 */
(function () {
  "use strict";

  var READ_TOOLS = ["list_posts", "search_posts", "list_scheduled", "list_received_replies", "list_replies",
                    "get_image_generation", "get_video_generation"];
  var START_TOOLS = ["generate_image", "generate_video", "upscale_video", "change_video", "generate_voice"];
  var ACT_ARGS = {"save_element": ["name", "category", "asset_ids"], "create_draft": ["asset_ids", "connection_id"], "upscale_video": ["video_id"]};
  var PAYLOAD_KEY = "postory.io/widget";
  var PROTOCOL = "2026-01-26";
  var POST_HOSTS = /* @post_hosts */ {};
  /* The card's own Postory page {label, url} (widgets/pages.py HOME), written in when the card is built; a payload
   * names a closer one (its `page`). _kit.js header draws it. */
  var HOME = /* @home */ null;
  var ARG_KEYS = {"list_posts": ["limit", "days", "since", "until", "q", "connection_id", "sort", "include_total", "refresh", "selection", "post_id"], "search_posts": ["query", "limit", "min_similarity", "days", "since", "until", "connection_id", "refresh"], "list_scheduled": ["status", "connection_id", "since", "until", "limit", "tag", "include"], "list_received_replies": ["connection_id", "unanswered_only", "days", "since", "until", "post_id", "run_id", "include_low_quality", "under_my_posts_only", "limit", "refresh", "selection", "q", "author", "reply_id", "full_context"], "list_replies": ["limit", "days", "since", "until", "q", "connection_id", "sort", "include_total", "parent_post_id", "refresh"], "get_image_generation": ["generation_id", "wait_s"], "get_video_generation": ["generation_id", "wait_s"]};
  var ARG_MAX_LEN = {"list_posts": {"since": 40, "until": 40, "q": 200, "connection_id": 36, "sort": 10, "selection": 8, "post_id": 200}, "search_posts": {"query": 500, "since": 40, "until": 40, "connection_id": 36}, "list_scheduled": {"status": 9, "connection_id": 36, "since": 40, "until": 40, "tag": 40, "include": 2}, "list_received_replies": {"connection_id": 36, "since": 40, "until": 40, "post_id": 200, "run_id": 36, "selection": 8, "q": 200, "author": 256, "reply_id": 200}, "list_replies": {"since": 40, "until": 40, "q": 200, "connection_id": 36, "sort": 10, "parent_post_id": 100}, "get_image_generation": {"generation_id": 36}, "get_video_generation": {"generation_id": 36}};

  var ARG_ITEM_MAX_LEN = 40;

  var oa = window.openai || null;
  var nextId = 1;
  var pending = {};
  var hooks = {};
  var ctx = {};
  var mcpReady = false;
  var hostCaps = null;
  var toolArgs = null;
  var origins = {};
  var lastHeight = 0;
  var lastKey = null;
  var seenMeta;
  var seenOutput;
  var userZone = null;
  var userRegion = null;
  var page = HOME;

  function has(obj, key) { return Object.prototype.hasOwnProperty.call(obj, key); }

  function send(msg) { window.parent.postMessage(msg, "*"); }

  function request(method, params, waitMs) {
    var id = nextId++;
    send({ jsonrpc: "2.0", id: id, method: method, params: params || {} });
    return new Promise(function (resolve, reject) {
      pending[id] = { resolve: resolve, reject: reject };
      setTimeout(function () {
        if (pending[id]) { delete pending[id]; reject(new Error("timeout")); }
      }, waitMs || 30000);
    });
  }

  function notify(method, params) {
    send({ jsonrpc: "2.0", method: method, params: params || {} });
  }

  function isObj(v) { return v !== null && typeof v === "object" && !Array.isArray(v); }

  function isTheme(v) { return v === "light" || v === "dark"; }

  function applyTheme() {
    var theme = isTheme(ctx.theme) ? ctx.theme : (oa && oa.theme);
    if (!isTheme(theme)) {
      var mq = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)");
      theme = mq && mq.matches ? "dark" : "light";
    }
    document.documentElement.setAttribute("data-theme", theme);
    // The ONE host style a card takes (app palette otherwise).
    var vars = isObj(ctx.styles) && isObj(ctx.styles.variables) ? ctx.styles.variables : {};
    var font = vars["--font-sans"];
    if (typeof font === "string" && font.length < 300 && font.indexOf("(") < 0) {
      document.documentElement.style.setProperty("--font-sans", font);
    }
  }

  function mergeContext(next) {
    if (!isObj(next)) return;
    for (var k in next) { if (Object.prototype.hasOwnProperty.call(next, k)) ctx[k] = next[k]; }
    applyTheme();
    if (hooks.onContext) hooks.onContext(ctx);
  }

  /* The card's data from any result shape: _meta payload, else
   * structuredContent, else the JSON text content run through fromRaw. */
  function extract(result) {
    if (!isObj(result)) return { error: "No result." };
    var text = Array.isArray(result.content) && result.content[0] && result.content[0].text;
    var body = null;
    if (typeof text === "string") { try { body = JSON.parse(text); } catch (e) { body = null; } }
    if (result.isError) {
      var msg = isObj(body) ? (body.message || body.error) : text;
      return { error: typeof msg === "string" && msg ? msg : "Postory couldn't load this.", code: isObj(body) ? body.code : undefined, body: body };
    }
    var meta = isObj(result._meta) ? result._meta : (isObj(result.meta) ? result.meta : {});
    if (isObj(meta[PAYLOAD_KEY])) return { payload: meta[PAYLOAD_KEY] };
    var sc = result.structuredContent;
    if (isObj(sc) && sc.widget) return { payload: sc };
    if (isObj(sc)) body = sc;
    var part = body === null && typeof text === "string" ? wholeItems(text) : null;
    if (isObj(part || body) && hooks.fromRaw) return { payload: hooks.fromRaw(part || body, toolArgs || {}), cut: part !== null };
    return { error: "Postory couldn't read this result." };
  }

  /* The whole items of a list the host cut short: Grok Bot hands a card the first ~20,000 characters of the text and no
   * _meta (seen live 2026-12-24), so a long list ended inside an item and drew as an error. The text up to the last
   * whole item of the outer list it was cut in, closed; null when it holds none (never an empty list instead). */
  function wholeItems(text) {
    if (text[0] !== "{") return null;
    for (var i = 0, open = [], list = 0, end = 0, closers = "", quoted = false; i < text.length; i++) {
      var c = text[i];
      if (quoted) { if (c === "\\") i++; else if (c === '"') quoted = false; }
      else if (c === '"') quoted = true;
      else if (c === "{" || c === "[") {
        open.push(c === "{" ? "}" : "]");
        if (!list && c === "[") { list = open.length; end = 0; }
      } else if (c === "}" || c === "]") {
        open.pop();
        if (open.length < list) list = 0;
        else if (list && open.length === list) { end = i + 1; closers = open.slice().reverse().join(""); }
      }
    }
    if (!list || !end) return null;
    try { return JSON.parse(text.slice(0, end) + closers); } catch (e) { return null; }
  }

  /* Under a card drawn from a cut list, outside #root so a redraw keeps it: what is missing is said, never hidden. */
  var cutNote = null;
  function noteCut(cut) {
    if (cut && !cutNote) {
      cutNote = document.createElement("p");
      cutNote.className = "pk-hint";
      cutNote.style.paddingTop = "6px";
      cutNote.textContent = "This app shortened the list. Open Postory to see all of it.";
    }
    if (cut) document.body.appendChild(cutNote);
    else if (cutNote && cutNote.parentNode) cutNote.parentNode.removeChild(cutNote);
  }

  /* A result is handed to the card ONCE. ChatGPT can send the same result
   * both as ui/notifications/tool-result and through window.openai, and a
   * re-delivery resets the card (loaded pages, sort, week, an in-flight
   * load-more's busy) — so a payload equal to the last one delivered is
   * dropped, whichever path brings it. */
  function resultKey(got) {
    try { return JSON.stringify(got.payload !== undefined ? got.payload : { error: got.error }); }
    catch (e) { return null; }
  }

  function deliver(result) {
    var got = extract(result);
    var key = resultKey(got);
    if (key !== null && key === lastKey) return;
    lastKey = key;
    if (got.payload) adoptClock(got.payload);
    noteCut(got.cut === true);
    if (got.payload && hooks.onResult) hooks.onResult(got.payload);
    else if (got.error && hooks.onError) hooks.onError(got.error);
  }

  function onMessage(ev) {
    if (ev.source !== window.parent) return;
    var m = ev.data;
    if (!isObj(m) || m.jsonrpc !== "2.0") return;
    if (m.id !== undefined && !m.method) {
      var p = pending[m.id];
      if (!p) return;
      delete pending[m.id];
      if (m.error) p.reject(new Error(m.error.message || "host error"));
      else p.resolve(m.result);
      return;
    }
    var params = isObj(m.params) ? m.params : {};
    switch (m.method) {
      case "ui/notifications/tool-input":
        toolArgs = isObj(params.arguments) ? params.arguments : {};
        if (hooks.onInput) hooks.onInput(toolArgs);
        break;
      case "ui/notifications/tool-result":
        deliver(params);
        break;
      case "ui/notifications/tool-cancelled":
        if (hooks.onError) hooks.onError("The request was cancelled.");
        break;
      case "ui/notifications/host-context-changed":
        mergeContext(params);
        break;
      case "ui/resource-teardown":
        if (m.id !== undefined) send({ jsonrpc: "2.0", id: m.id, result: {} });
        break;
      case "ping":
        if (m.id !== undefined) send({ jsonrpc: "2.0", id: m.id, result: {} });
        break;
      default:
        if (m.id !== undefined) {
          send({ jsonrpc: "2.0", id: m.id, error: { code: -32601, message: "Method not found" } });
        }
    }
  }

  /* openai:set_globals also fires on theme, display-mode and size changes,
   * each carrying the SAME tool response: toolArgs and the theme follow every
   * event, the result only when its objects actually changed. */
  function fromOpenAIGlobals() {
    if (!oa) return;
    if (isObj(oa.toolInput)) toolArgs = oa.toolInput;
    var meta = oa.toolResponseMetadata;
    var output = oa.toolOutput;
    if (meta === seenMeta && output === seenOutput) return;
    seenMeta = meta;
    seenOutput = output;
    if (meta || output) deliver({ _meta: meta, structuredContent: output });
  }

  function reportSize() {
    var h = Math.ceil(document.documentElement.getBoundingClientRect().height);
    if (h === lastHeight) return;
    lastHeight = h;
    if (mcpReady) notify("ui/notifications/size-changed", { width: document.documentElement.scrollWidth, height: h });
    else if (oa && typeof oa.notifyIntrinsicHeight === "function") oa.notifyIntrinsicHeight(h);
  }

  function watchSize() {
    if (window.ResizeObserver) new ResizeObserver(reportSize).observe(document.documentElement);
    reportSize();
  }

  function start(options) {
    hooks = options || {};
    window.addEventListener("message", onMessage);
    applyTheme();
    if (window.matchMedia) {
      var mq = window.matchMedia("(prefers-color-scheme: dark)");
      if (mq.addEventListener) mq.addEventListener("change", applyTheme);
    }
    if (oa) {
      window.addEventListener("openai:set_globals", function (ev) {
        // The event's own globals first: a host that answered ui/initialize
        // too must not keep painting the theme it reported then.
        var g = ev && isObj(ev.detail) && isObj(ev.detail.globals) ? ev.detail.globals : null;
        if (g && isTheme(g.theme)) ctx.theme = g.theme;
        else if (oa && isTheme(oa.theme)) ctx.theme = oa.theme;
        applyTheme();
        fromOpenAIGlobals();
      });
      fromOpenAIGlobals();
    }
    request("ui/initialize", {
      protocolVersion: PROTOCOL,
      appInfo: { name: "postory-" + (hooks.name || "card"), version: "1" },
      appCapabilities: {}
    }).then(function (res) {
      mcpReady = true;
      hostCaps = isObj(res) && isObj(res.hostCapabilities) ? res.hostCapabilities : null;
      mergeContext(isObj(res) ? res.hostContext : null);
      notify("ui/notifications/initialized", {});
      // The first reports ran before the host listened: say the height again.
      lastHeight = 0;
      reportSize();
    }, function () { /* not an MCP Apps host: window.openai or nothing */ });
    watchSize();
  }

  /* Re-call a READ tool for the card (sort, load more). Resolves to the
   * card payload; rejects on anything else, including a non-read tool. */
  function callTool(name, args) {
    if (READ_TOOLS.indexOf(name) < 0) return Promise.reject(new Error("not a read tool"));
    // A card only reads the saved archive. The model's call may refresh for
    // credits; card paging, sorting and re-reading must never start that work.
    args = Object.assign({}, args || {});
    if (has(ARG_KEYS, name) && ARG_KEYS[name].indexOf("refresh") >= 0) args.refresh = false;
    return hostCall(name, args);
  }

  /* Start ONE thing the user was shown the price of, from their own click on the button that names it (the event, which
   * must be trusted): its tool with the one-time token of that price and no other argument. A second press replays. */
  function confirm(ev, name, token) {
    if (!ev || ev.isTrusted !== true || START_TOOLS.indexOf(name) < 0 || typeof token !== "string" || !token) {
      return Promise.reject(new Error("not a confirmed start"));
    }
    // A voice is made inside the call (about 20 s, up to the tool's own 100 s).
    return hostCall(name, { confirmation_token: token }, 110000);
  }

  /* What a spent token made, asked again with no press (a chat opened again): only where this browser saw it made
   * (`keep` under `card`), and a spent token answers what it made and starts nothing. */
  function again(name, token, card) {
    if (!kept(card) || START_TOOLS.indexOf(name) < 0 || typeof token !== "string" || !token) {
      return Promise.reject(new Error("nothing was made here"));
    }
    return hostCall(name, { confirmation_token: token }, 110000);
  }

  /* Do ONE free thing with the file the card shows, from the user's own click on the button that names it: save it as an
   * element, put it on a new draft, or price its 1080p. Nothing but ACT_ARGS passes, so a card can't schedule or pay. */
  function act(ev, name, args) {
    if (!ev || ev.isTrusted !== true || !has(ACT_ARGS, name) || !isObj(args) ||
        Object.keys(args).some(function (k) { return ACT_ARGS[name].indexOf(k) < 0; })) {
      return Promise.reject(new Error("not a card's act"));
    }
    return hostCall(name, args, 60000);
  }

  /* Postory's own refusal ({"code": …}) inside a host's error. ChatGPT answers a card's refused call with a failed
   * request whose words hold our JSON printed as a Python string (live 2026-12-12), so every refusal read as a lost
   * connection: the JSON is cut out whole and parsed, never read as words. Null when there is none. */
  function refusalIn(err) {
    var text = err && typeof err.message === "string" ? err.message : "";
    try { var outer = JSON.parse(text); if (isObj(outer) && typeof outer.detail === "string") text = outer.detail; } catch (e) { /* plain words */ }
    var at = text.indexOf('{"code":');
    if (at < 0) return null;
    text = text.slice(at);
    var printed = text.replace(/\\(x[0-9a-f]{2}|u[0-9a-f]{4}|[\\'])/g, function (all, c) {
      return c.length > 1 ? String.fromCharCode(parseInt(c.slice(1), 16)) : c;
    });
    return firstObject(printed) || firstObject(text);
  }

  /* The JSON object `text` opens with, whatever follows it. */
  function firstObject(text) {
    for (var i = 0, depth = 0, quoted = false; i < text.length; i++) {
      var c = text[i];
      if (quoted) { if (c === "\\") i++; else if (c === '"') quoted = false; }
      else if (c === '"') quoted = true;
      else if (c === "{") depth++;
      else if (c === "}" && --depth === 0) {
        try { return JSON.parse(text.slice(0, i + 1)); } catch (e) { return null; }
      }
    }
    return null;
  }

  function failure(message, body) {
    return Object.assign(new Error(message), { code: isObj(body) ? body.code : undefined, body: isObj(body) ? body : {} });
  }

  function hostCall(name, args, waitMs) {
    var call;
    if (mcpReady) call = request("tools/call", { name: name, arguments: args }, waitMs);
    else if (oa && typeof oa.callTool === "function") call = oa.callTool(name, args);
    else return Promise.reject(new Error("no host"));
    return Promise.resolve(call).catch(function (err) {
      var body = refusalIn(err);
      throw body ? failure(typeof body.message === "string" ? body.message : "refused", body) : err;
    }).then(function (result) {
      var saved = toolArgs;
      toolArgs = args;
      var got = extract(result);
      toolArgs = saved;
      if (got.error) throw failure(got.error, got.body);
      return got.payload;
    });
  }

  function canCall() { return mcpReady || !!(oa && typeof oa.callTool === "function"); }

  /* Tell the MODEL one fixed line of OUR text, silently — never a chat
   * message, never user content (the upload and generation cards). MCP Apps:
   * ui/update-model-context, only when the host's ui/initialize result
   * advertises hostCapabilities.updateModelContext (each update replaces the
   * last; the host hands it to the model on the next turn). ChatGPT:
   * window.openai.setWidgetState (state the model sees). Neither: nothing —
   * the card itself shows the result. Resolves true when a host took it. */
  function tellModel(text) {
    if (typeof text !== "string" || !text) return Promise.resolve(false);
    // The turn that follows may be ChatGPT's image maker's, which reads this and has no Postory tool (live 2026-12-12:
    // "…" after a saved character): it can at least say how to come back.
    if (mention()) text += " If this reply has no Postory tool, ChatGPT gave the message to its own image tool: the user's message has to start with @Postory. Tell them so in one line.";
    try {
      if (mcpReady && isObj(hostCaps) && isObj(hostCaps.updateModelContext)) {
        return request("ui/update-model-context", { content: [{ type: "text", text: text }] }).then(
          function () { return true; }, function () { return false; });
      }
      if (oa && typeof oa.setWidgetState === "function") {
        return Promise.resolve(oa.setWidgetState({ postory_note: text })).then(
          function () { return true; }, function () { return false; });
      }
    } catch (e) { /* silent by design */ }
    return Promise.resolve(false);
  }

  /* What a card started, kept in the user's browser under the card's own id (its first price or take): a chat opened
   * again draws the card as it first was (both claude.ai and ChatGPT, live 2026-12-13), and it shows at once what came of
   * it instead of asking for a press. Ids of ours alone; a browser that keeps nothing, or another one, has none. */
  function keep(card, started) {
    try { if (card) window.localStorage.setItem("postory:" + card, JSON.stringify(started)); } catch (e) { /* not kept */ }
  }

  function kept(card) {
    try { var v = card ? JSON.parse(window.localStorage.getItem("postory:" + card)) : null; return isObj(v) ? v : null; } catch (e) { return null; }
  }

  /* How the user names Postory in this app's chat. ChatGPT gives a message about a picture to its own image maker, and
   * Postory never sees it, unless the message mentions @Postory (live 2026-12-12); other apps need no name. A card never
   * writes into the chat itself: ChatGPT answers a card's line (sendFollowUpMessage, ui/message) with no Postory tool at
   * hand, and claude.ai's model takes it for the app's words. */
  function mention() { return oa ? "@Postory " : ""; }

  /* An https URL no parser reads two ways (no backslash, whitespace,
   * userinfo or port — payloads._x_link drops the same), else null. */
  function safeUrl(url) {
    if (typeof url !== "string" || /[\\\s]/.test(url)) return null;
    var u;
    try { u = new URL(url); } catch (e) { return null; }
    if (u.protocol !== "https:" || u.username || u.password || u.port) return null;
    return u;
  }

  /* url when it lands on X's, Threads' or Bluesky's own hosts (a delivered
   * post's permalink on the calendar card), else null. */
  function postLink(url) {
    var u = safeUrl(url);
    return u && has(POST_HOSTS, u.hostname) ? u.href : null;
  }

  /* Let openLink reach this link's origin (the payload's calendar link). */
  function allowOrigin(url) {
    var u = safeUrl(url);
    if (u) origins[u.origin] = 1;
    return u ? u.href : null;
  }

  /* The call's replayable filters — mirrors payloads._args: scalars and short string lists,
   * keys named in ARG_KEYS, so a stale cursor is never replayed. A string
   * over the tool's own limit (ARG_MAX_LEN) is dropped, never cut. */
  function pickArgs(tool, args) {
    var out = {};
    var keys = has(ARG_KEYS, tool) ? ARG_KEYS[tool] : [];
    var caps = has(ARG_MAX_LEN, tool) ? ARG_MAX_LEN[tool] : {};
    for (var i = 0; i < keys.length; i++) {
      var v = isObj(args) && has(args, keys[i]) ? args[keys[i]] : undefined;
      var cap = has(caps, keys[i]) ? caps[keys[i]] : 0;
      if (typeof v === "boolean" || (typeof v === "number" && isFinite(v))) out[keys[i]] = v;
      // Code points, as pydantic's max_length counts them (not UTF-16 units).
      else if (typeof v === "string" && v && Array.from(v).length <= cap) out[keys[i]] = v;
      // A list key (include): at most cap items, each a short string (ARG_ITEM_MAX_LEN).
      else if (Array.isArray(v) && v.length && v.length <= cap && v.every(function (s) {
        return typeof s === "string" && s && Array.from(s).length <= ARG_ITEM_MAX_LEN;
      })) out[keys[i]] = v.slice();
    }
    return out;
  }

  /* Open a link the user clicked — through the host, never window.open. */
  function openLink(url) {
    var u = safeUrl(url);
    if (!u || u.protocol !== "https:") return;
    if (!has(POST_HOSTS, u.hostname) && !has(origins, u.origin)) return;
    if (mcpReady) request("ui/open-link", { url: u.href }).catch(function () {});
    else if (oa && typeof oa.openExternal === "function") oa.openExternal({ href: u.href });
  }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }

  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); return node; }

  function selection(body) {
    var v = body && body.selection;
    if (!v || ["latest", "unique"].indexOf(v.mode) < 0 || ["matched", "ambiguous", "not_found"].indexOf(v.status) < 0) return null;
    var f = v.filters && typeof v.filters === "object" ? v.filters : {};
    return { mode: v.mode, status: v.status, filters: f,
      hint: typeof v.hint === "string" ? v.hint.slice(0, 300) : "" };
  }

  function validZone(tz) {
    if (typeof tz !== "string" || !tz) return undefined;
    try { new Intl.DateTimeFormat("en-US", { timeZone: tz }); return tz; } catch (e) { return undefined; }
  }

  /* The user's clock from a payload: its tz and that zone's country. */
  function adoptClock(p) {
    if (!isObj(p)) return;
    if (validZone(p.tz)) userZone = p.tz;
    if (typeof p.region === "string" && /^[A-Z]{2}$/.test(p.region)) userRegion = p.region;
    page = isObj(p.page) && safeUrl(p.page.url) ? p.page : HOME;
  }

  function timeZone() { return userZone || validZone(ctx.timeZone); }

  function locale() { return typeof ctx.locale === "string" && ctx.locale ? ctx.locale : undefined; }

  /* The locale whose clock the cards keep: the host's language in the user's
   * country ("en" in PL -> "en-PL", 24-hour), else the host's locale. */
  function clockLocale() {
    var loc = locale() || (typeof navigator !== "undefined" && navigator.language) || "en";
    if (!userRegion) return loc;
    return (String(loc).split(/[-_]/)[0] || "en") + "-" + userRegion;
  }

  function hour12() {
    try {
      var hc = new Intl.DateTimeFormat(clockLocale(), { hour: "numeric" }).resolvedOptions().hourCycle;
      return hc === "h12" || hc === "h11";
    } catch (e) { return false; }
  }

  /* THE time formatter every card uses: {time: "9:05", meridiem: "AM" | ""}
   * on the user's clock (tz overrides the zone); null for a bad date. */
  function clockParts(when, tz) {
    var d = when instanceof Date ? when : new Date(when);
    if (isNaN(d.getTime())) return null;
    var h12 = hour12();
    var o = { hour: "numeric", minute: "2-digit", hourCycle: h12 ? "h12" : "h23", numberingSystem: "latn" };
    var zone = validZone(tz) || timeZone();
    if (zone) o.timeZone = zone;
    var hh = "", mm = "", ap = "";
    try {
      new Intl.DateTimeFormat(h12 ? clockLocale() : "en-US", o).formatToParts(d).forEach(function (p) {
        if (p.type === "hour") hh = p.value;
        else if (p.type === "minute") mm = p.value;
        else if (p.type === "dayPeriod") ap += p.value;
      });
    } catch (e) { return { time: d.toISOString().slice(11, 16), meridiem: "" }; }
    return { time: String(Number(hh) % 24) + ":" + mm, meridiem: h12 ? ap.trim() : "" };
  }

  function fmtTime(when, tz) {
    var c = clockParts(when, tz);
    return c ? c.time + (c.meridiem ? " " + c.meridiem : "") : "";
  }

  /* A date on the user's clock; with an hour in opts, its time comes from
   * fmtTime ("Nov 18, 9:05" / "Nov 18, 9:05 AM"). */
  function fmtDate(iso, opts) {
    var d = new Date(iso);
    if (isNaN(d.getTime())) return "";
    var o = opts || { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" };
    var tz = timeZone();
    var dateOpts = {};
    Object.keys(o).forEach(function (k) {
      if (["hour", "minute", "second", "hour12", "hourCycle", "timeZoneName", "timeZone"].indexOf(k) < 0) dateOpts[k] = o[k];
    });
    if (tz) dateOpts.timeZone = tz;
    try {
      var date = Object.keys(dateOpts).some(function (k) { return k !== "timeZone"; })
        ? new Intl.DateTimeFormat(locale(), dateOpts).format(d) : "";
      if (!o.hour) return date;
      var out = [date, fmtTime(d)].filter(Boolean).join(", ");
      if (o.timeZoneName) {
        var zn = new Intl.DateTimeFormat("en-US", { timeZoneName: "short", timeZone: tz })
          .formatToParts(d).filter(function (p) { return p.type === "timeZoneName"; });
        if (zn.length) out += " " + zn[0].value;
      }
      return out;
    } catch (e) { return d.toISOString(); }
  }

  function fmtNum(n) {
    if (typeof n !== "number") return "–";
    try { return new Intl.NumberFormat(locale(), { notation: "compact", maximumFractionDigits: 1 }).format(n); }
    catch (e) { return String(n); }
  }

  window.PostoryBridge = {
    start: start,
    callTool: callTool,
    confirm: confirm,
    canCall: canCall,
    tellModel: tellModel,
    keep: keep,
    kept: kept,
    again: again,
    mention: mention,
    act: act,
    openLink: openLink,
    postLink: postLink,
    allowOrigin: allowOrigin,
    page: function () { return page; },
    pickArgs: pickArgs,
    selection: selection,
    el: el,
    clear: clear,
    timeZone: timeZone,
    locale: locale,
    hour12: hour12,
    clockParts: clockParts,
    fmtTime: fmtTime,
    fmtDate: fmtDate,
    fmtNum: fmtNum
  };
})();
