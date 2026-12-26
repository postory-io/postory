/**
 * The four permission rows an AI app connection shows, in order — one list for
 * the consent page (`app/ai-apps/connect`) and the Connected apps card
 * (`components/mcp/McpGrantCard`), so the two can never describe access
 * differently.
 *
 * The backend is the authority on what each scope reaches
 * (`back/app/mcp/scopes.py`, `registry.TOOL_MANIFEST`); change the copy only
 * with the code. Facts the hints state:
 * - publishing reaches X, Threads, Bluesky, LinkedIn, Instagram, Facebook, TikTok, YouTube, Pinterest, Mastodon
 *   and Telegram
 *   (`networks.publish_platforms`; the first TikTok post to an account needs
 *   its audience named, by a key too), and the publish scope also
 *   changes an account's posting slots and finisher (`update_publish_settings`),
 *   repeats a post (`set_repeat`), sets a post's Auto-plug (`set_auto_plug`) and
 *   arms an RSS feed's automatic scheduling (`create_feed`/`update_feed` mode
 *   `auto_publish`), and edits the text of a post that went out on a network that
 *   takes an edit (`edit_published_post`), and comments under a
 *   post that went out (`comment_on_published_post`; no delete from a
 *   network). An API key's publish scope also deletes a sent post
 *   from its network and disconnects an account (REST-only `delete_published_post`,
 *   `disconnect_account`): `keyNote`, shown on the key
 *   card only, never to an AI app;
 * - the drafts row (`postory:read` + `postory:drafts`) also restores and duplicates
 *   drafts, makes and revokes a post's preview link and client review link
 *   (`create_preview_link`, `request_review`), edits their media, saves and deletes skills, sets the default account,
 *   manages webhooks and RSS feeds (each new article a feed drafts uses one Studio
 *   message's credits, `feeds.cost_rule`), manages tool connectors (`update_tool_connector`,
 *   `disconnect_tool_connector`; "Always allow" on a write tool stays in-app), changes the AI instructions (`update_instructions`), chooses which emails and Telegram alerts
 *   the user gets (`update_notification_settings`) and
 *   organises the media library: folders, files, the default folder and the
 *   auto-delete periods, longer only (`update_media_settings`; no library delete);
 *   and acts on a Postory draft (`publish_ops.PUBLISHABLE_STATUSES`), so the
 *   AI saves a draft first;
 * - the user's ask, a scheduled task's too, is the approval of a publish or a
 *   reply; with `users.mcp_require_browser_approval`
 *   on, an immediate one waits in Postory (`preflight_publish` → `/ai-apps/approve`);
 *   a schedule can be cancelled in the calendar; every
 *   delivery goes out through that connection's official API;
 * - account data is the saved data of X, Threads, Bluesky, Instagram, Facebook, TikTok and Pinterest accounts
 *   (`accounts.ARCHIVE_PLATFORMS`), read from the last refresh;
 * - a refresh of one account's data costs 1 credit on every network, 0 within
 *   the hour; the AI is told to say what it cost. No
 *   auto-update and no full import exist any more. The same permission
 *   rebuilds an account's writing profile for 1 credit, the app's price, when
 *   the user asks (`refresh_voice_profile`).
 *
 * **Every row carries its English text as well as its id.** The ids are read
 * from data, so a `formatMessage({ id: labelId })` has no literal
 * `defaultMessage` the catalogue test can see, and a missing key would render
 * the raw id to a user (`locales/callSites.test.ts`). `en.json` stays the
 * source of truth: these strings are copies of it and must stay byte-identical.
 *
 * `requires` is the FE half of `scopes.PREREQUISITES`: the backend drops a
 * scope whose prerequisite is not in the same list (`scopes.drop_unmet`, at
 * consent and at PATCH), so a row left ticked without its requirement would be
 * a box that silently saves nothing. Both UIs read it from here rather than
 * naming a pair in their own code.
 *
 * **The note differs by what the person in front of the screen can do, not by
 * surface** (— the earlier split said Settings must always
 * say "reconnect the app", which was never true and named an action Postory
 * cannot start). `requiresNote` is the sentence for a requirement that cannot
 * be turned on where the row is shown — the always-on drafts row, or a scope
 * the app never registered for — and it names re-adding the app, the only thing
 * that works. `requiresConsentNote` is the sentence for a requirement that IS a
 * box on the same screen: the consent page always, and the Connected apps card
 * whenever the requirement is in `grantable_scopes`.
 */
import {
  MCP_SCOPE_DATA,
  MCP_SCOPE_DRAFTS,
  MCP_SCOPE_IMPORT,
  MCP_SCOPE_PUBLISH,
} from "@/services/mcp";

/** The drafts row once an AI app can have Postory write posts. */
const DRAFTS_HINT_GENERATION =
  "Create (and have Postory’s AI write, when you ask, for credits), read, edit, archive, restore and duplicate drafts in Postory, with their images and video, and make or revoke a post’s preview link and a client approval link. Also organise your media library (folders, files, the default folder and auto-delete settings), save and delete your skills, elements and tags, set your default account, choose which emails and Telegram alerts you get, manage webhooks and RSS feeds (each article a feed drafts uses credits), turn your Connectors (Notion, Canva…) on or off, rename or remove them and set when their tools ask, send the Postory team your bug report, feature request or support message when you ask, and change your AI instructions and each account’s bio, writing profile and posting language. Always on — the connection can’t work without it.";

export interface McpPermission {
  /** The scope this row turns on. The drafts row also carries `postory:read`. */
  scope: string;
  labelId: string;
  /** `labelId`'s English text, byte-identical to `en.json`. */
  label: string;
  hintId: string;
  /** `hintId`'s English text, byte-identical to `en.json`. */
  hint: string;
  /** One line on the consent page, where `hint` opens under "Everything it covers". */
  briefId: string;
  /** `briefId`'s English text, byte-identical to `en.json`. */
  brief: string;
  /** Always granted — shown ticked and disabled, never sent as a choice. */
  locked: boolean;
  /** The scope this row does not work without (`scopes.PREREQUISITES`). */
  requires?: string;
  /** The line while `requires` is not held AND cannot be turned on here. */
  requiresNoteId?: string;
  requiresNote?: string;
  /** The line for the same state where `requires` IS a box on this screen. */
  requiresConsentNoteId?: string;
  requiresConsentNote?: string;
  /** The hint on an API key's screens where an AI app's would be wrong (a key asks for no approval). */
  keyHintId?: string;
  keyHint?: string;
  /** What an API key with this scope does beyond an AI app (REST-only operations): the key card only. */
  keyNoteId?: string;
  keyNote?: string;
}

export const MCP_PERMISSIONS: readonly McpPermission[] = [
  {
    scope: MCP_SCOPE_DRAFTS,
    labelId: "mcp.scope.drafts.label",
    label: "Postory drafts",
    briefId: "mcp.scope.drafts.brief",
    brief: "Write and edit drafts, make images and videos, and manage your media, skills and settings.",
    hintId: "mcp.scope.drafts.hint_generation",
    hint: DRAFTS_HINT_GENERATION,
    locked: true,
  },
  {
    scope: MCP_SCOPE_PUBLISH,
    labelId: "mcp.scope.publish.label",
    label: "Publish & schedule posts to your connected channels",
    briefId: "mcp.scope.publish.brief",
    brief: "Publish and schedule posts when you ask, and change your posting slots and repeats.",
    hintId: "mcp.scope.publish.hint",
    hint: "When you ask your AI to publish or schedule, it first saves the post as a Postory draft. Postory then publishes or schedules it through the platform's official API (X, Threads, Bluesky, LinkedIn, Instagram, Facebook, TikTok, YouTube, Pinterest, Mastodon, Telegram or Discord). It publishes and replies when you ask it to, or when a task you scheduled does. To approve each one in Postory, turn on manual approval. A scheduled post goes out at its time, and you can cancel it in your Postory calendar. Your AI can also change an account’s posting slots and its finisher, repeat a post, set a post’s Auto-plug, set an RSS feed to schedule its drafts automatically, and edit the text of a post already published or comment under it where the network allows it.",
    locked: false,
    requires: MCP_SCOPE_DRAFTS,
    keyHintId: "mcp.keys.publish_hint",
    keyHint: "Postory publishes or schedules posts through the platform's official API (X, Threads, Bluesky, LinkedIn, Instagram, Facebook, TikTok, YouTube, Pinterest, Mastodon, Telegram or Discord). A key publishes without asking for approval. A scheduled post goes out at its time, and you can cancel it in your Postory calendar. The key can also change an account’s posting slots and its finisher, repeat a post, set a post’s Auto-plug, set an RSS feed to schedule its drafts automatically, and edit the text of a post already published or comment under it where the network allows it.",
    keyNoteId: "mcp.keys.publish_note",
    keyNote: "With an API key, it also deletes a sent post from its network and disconnects an account.",
    requiresNoteId: "mcp.scope.publish_needs_drafts",
    requiresNote: "Publishing also needs Postory drafts, which this agent doesn’t have. To turn it on, remove Postory in your AI agent and add it again.",
  },
  {
    scope: MCP_SCOPE_DATA,
    labelId: "mcp.scope.data.label",
    label: "Read your channel data",
    briefId: "mcp.scope.data.brief",
    brief: "Your posts, their numbers and the replies people left.",
    hintId: "mcp.scope.data.hint",
    hint: "Your posts on X, Threads, Bluesky, Instagram, Facebook, TikTok and Pinterest, your replies and the replies people left on your posts, for each connected channel.",
    locked: false,
  },
  {
    scope: MCP_SCOPE_IMPORT,
    labelId: "mcp.scope.import.label",
    label: "Refresh channel data",
    briefId: "mcp.scope.import.brief",
    brief: "Get fresh numbers and comments.",
    hintId: "mcp.scope.import.hint",
    hint: "Refresh a channel’s data from X, Threads, Bluesky, Instagram, Facebook, TikTok or Pinterest — its posts from the last 90 days with their numbers, its follower count and the comments on its posts — and rebuild its writing profile. Your AI asks before a rebuild.",
    locked: false,
    requires: MCP_SCOPE_DATA,
    requiresNoteId: "mcp.scope.import_needs_data",
    requiresNote: "Getting channel data also needs Read your channel data, which this agent doesn’t have. To turn it on, remove Postory in your AI agent and add it again.",
    requiresConsentNoteId: "mcp.scope.import_needs_data_consent",
    requiresConsentNote: "Tick Read your channel data to use this.",
  },
];

/**
 * What a connection asked at Claude's directory address (`/mcp/claude`) can do is narrower: nothing paid, no AI
 * media, data refresh, RSS feeds or repeats (`back/app/mcp/claude_catalog.py`), so its consent rows say only that,
 * and the refresh row, which nothing there uses, is not offered.
 */
const LISTING_COPY: Record<string, Pick<McpPermission, "briefId" | "brief" | "hintId" | "hint">> = {
  [MCP_SCOPE_DRAFTS]: {
    briefId: "mcp.scope.drafts.brief_listing",
    brief: "Write and edit drafts, and manage your media, skills and settings.",
    hintId: "mcp.scope.drafts.hint_listing",
    hint: "Create, read, edit, archive, restore and duplicate drafts in Postory, with their images and video, and make or revoke a post’s preview link and a client approval link. Also organise your media library (folders, files, the default folder and auto-delete settings), save and delete your skills, sets and tags, set your default account, choose which emails and Telegram alerts you get, manage webhooks, send the Postory team your bug report, feature request or support message when you ask, and change your AI instructions and each account’s bio, writing profile and posting language. Always on — the connection can’t work without it.",
  },
  [MCP_SCOPE_PUBLISH]: {
    briefId: "mcp.scope.publish.brief_listing",
    brief: "Publish and schedule posts when you ask, and change your posting slots.",
    hintId: "mcp.scope.publish.hint_listing",
    hint: "When you ask your AI to publish or schedule, it first saves the post as a Postory draft. Postory then publishes or schedules it through the platform's official API (X, Threads, Bluesky, LinkedIn, Instagram, Facebook, TikTok, YouTube, Pinterest, Mastodon, Telegram or Discord). It publishes and replies when you ask it to, or when a task you scheduled does. To approve each immediate publish or reply in Postory, turn on manual approval. A scheduled post goes out at its time, and you can cancel it in your Postory calendar. Your AI can also change an account’s posting slots and its finisher, and edit the text of a post already published or comment under it where the network allows it. An X post that would cost credits is not sent from here: send it in Postory.",
  },
};

/** The rows a consent screen shows: `listing` for a connection asked at the directory address. */
export function permissionRows(listing: boolean): readonly McpPermission[] {
  if (!listing) return MCP_PERMISSIONS;
  return MCP_PERMISSIONS.filter((row) => row.scope !== MCP_SCOPE_IMPORT).map((row) => ({ ...row, ...LISTING_COPY[row.scope] }));
}

/** The rows granted whatever the consent page sends (`REQUIRED_SCOPES`). */
const LOCKED_SCOPES = MCP_PERMISSIONS.filter((row) => row.locked).map(
  (row) => row.scope
);

/** The row for a scope, if this list models it (`postory:read` is not a row). */
export function permissionFor(scope: string): McpPermission | undefined {
  return MCP_PERMISSIONS.find((item) => item.scope === scope);
}

/** Every row that cannot work without `scope`. */
export function dependentsOf(scope: string): readonly McpPermission[] {
  return MCP_PERMISSIONS.filter((item) => item.requires === scope);
}

/**
 * The list with every row whose `requires` is missing taken out, in the caller's
 * order — the FE twin of `scopes.drop_unmet`, so unticking "Read your channel
 * data" unticks "Refresh channel data" here instead of letting the
 * server drop it silently on save.
 *
 * `held` is what the grant holds TODAY, and it mirrors `_legacy_unmet` in
 * `services/mcp_grants.py` exactly: a scope is kept despite an unmet
 * requirement only when it is already held AND the missing requirement is a
 * LOCKED row. That is the grant made before "Postory drafts" became always-on —
 * publishing already cannot work there, the user cannot re-tick drafts from
 * this UI (it is a reconnect), and dropping publish would cancel the deliveries
 * that grant has queued (`services/publish/mcp_authorization` needs read +
 * publish, not drafts) as a side effect of an unrelated box. A row that is NOT
 * held gets no such pass: ticking publish on where drafts is missing must not
 * appear to work.
 *
 * A scope this list does not model (the always-on `postory:read`, or one the
 * backend adds before this file learns about it) is kept: narrowing a grant
 * nobody asked to narrow is worse than leaving it.
 *
 * Iterated to a fixed point for the same reason the backend does it: dropping
 * one row can leave another's requirement unmet.
 */
export function dropUnmetScopes(
  scopes: readonly string[],
  held: readonly string[] = []
): string[] {
  let kept = [...new Set(scopes)];
  for (;;) {
    const next = kept.filter((scope) => {
      const row = permissionFor(scope);
      if (!row?.requires || kept.includes(row.requires)) return true;
      return (
        permissionFor(row.requires)?.locked === true && held.includes(scope)
      );
    });
    if (next.length === kept.length) return next;
    kept = next;
  }
}

/**
 * The scope list a grant should hold after one box was ticked or unticked —
 * what the PATCH sends. Unticking a row takes its dependents with it.
 */
export function nextGrantScopes(
  current: readonly string[],
  scope: string,
  enabled: boolean
): string[] {
  const next = enabled
    ? [...current, scope]
    : current.filter((held) => held !== scope);
  return dropUnmetScopes(next, current);
}

/**
 * The optional scopes still ticked on the consent screen, after a change.
 *
 * The locked rows are granted whatever this page sends (`REQUIRED_SCOPES`), so
 * they count as present here exactly as they do in the set the backend runs
 * `drop_unmet` over — otherwise publishing would look unavailable on a screen
 * where drafts is always on. Only optional scopes are returned: they are the
 * only ones the request body carries.
 */
export function consentScopes(approved: readonly string[]): string[] {
  const kept = dropUnmetScopes([...LOCKED_SCOPES, ...approved]);
  return approved.filter((scope) => kept.includes(scope));
}
