import {
  connectThreads,
  connectX,
  connectLinkedIn,
  connectBluesky,
  getThreadsAuthUrl,
  getTikTokAuthUrl,
  connectTikTok,
  getXAuthUrl,
  getLinkedInAuthUrl,
  getBlueskyAuthUrl,
} from "@/services/connectors";
import type { ComponentType } from "react";
import type { IntlShape, MessageDescriptor } from "react-intl";
import type { ConnectorResponse } from "@/types/connector";
import type { ConnectKey, PlatformId } from "@/lib/connectablePlatforms";
import { META_CONNECT_CONFIG } from "@/components/connectors/metaConnectConfig";
import { PINTEREST_CONNECT_CONFIG } from "@/components/connectors/pinterestConnectConfig";
import { SNAPCHAT_CONNECT_CONFIG } from "@/components/connectors/snapchatConnectConfig";
import { GOOGLE_BUSINESS_CONNECT_CONFIG } from "@/components/connectors/googleBusinessConnectConfig";
import { MASTODON_CONNECT_CONFIG } from "@/components/connectors/mastodonConnectConfig";
import { TELEGRAM_CONNECT_CONFIG } from "@/components/connectors/telegramConnectConfig";
import { DISCORD_CONNECT_CONFIG } from "@/components/connectors/discordConnectConfig";
import { YOUTUBE_CONNECT_CONFIG } from "@/components/connectors/youtubeConnectConfig";

export type { ConnectKey, PlatformId };

export interface ConnectPermission {
  /** Bold label, e.g. "Profile details". */
  title: MessageDescriptor;
  /** Why we request it — rendered after an em dash. */
  detail: MessageDescriptor;
  /**
   * Asked only of admins and app reviewers while the platform's review of it
   * is open (back `registry.preview_access`): listed only to them.
   */
  previewOnly?: boolean;
}

export type CallbackResult =
  | { ok: true; connect: () => Promise<ConnectorResponse> }
  /** `reason` names a refusal that is neither a denial nor a missing code. */
  | { ok: false; denied: boolean; reason?: "missing_state" };

export interface PlatformConnectConfig {
  /** Modal heading, e.g. "Connect Threads". Every user-visible string here is a
   *  react-intl descriptor (`connectors.drawer.*`) the drawer resolves. */
  title: MessageDescriptor;
  /** Short description under the heading. */
  description: MessageDescriptor;
  /** Human-friendly platform name used in the redirect line + error toasts. */
  label: string;
  /**
   * Whose page the user signs in and authorizes on, when it is not `label`'s:
   * Instagram via Facebook signs in with Facebook. Absent → `label`.
   */
  authorizeOn?: string;
  /**
   * The name standing alone on a connect tile, where a bare "X" beside the
   * glyph does not read as a platform. Absent → `label`.
   */
  standaloneLabel?: string;
  /** A tile's name that needs translating (a way in: "Instagram (via Facebook)"). */
  tileName?: MessageDescriptor;
  /** The way in, short, under a compact tile's brand name (/welcome). */
  tileTag?: MessageDescriptor;
  /** What the account must be to connect (an Instagram professional account). */
  hint?: MessageDescriptor;
  /** The network's terms, linked, above the buttons (YouTube's API policies ask for them). */
  LegalNote?: ComponentType;
  /** Label on the primary button, e.g. "Connect with Threads". */
  connectLabel: MessageDescriptor;
  /**
   * The sign-in's own button branding: "google" draws Google's "Continue with
   * Google" button (its "G", neutral light/dark fill) — Google's branding rules
   * for a Google OAuth consent (YouTube, Google Business Profile). Absent: the app's button.
   */
  signInBrand?: "google";
  /** Named target for the OAuth popup window. */
  popupName: string;
  /** postMessage `type` the OAuth callback page posts back to us. */
  messageType: string;
  /**
   * The provider's own sign-in page. Offered when an authorization stalls: the
   * dominant cause is the user not being signed in to the provider *in this
   * browser*, so the provider swallows the `authorize` params behind its login
   * and never redirects back (see `PlatformConnectModal`).
   */
  loginUrl: string;
  /** Permissions shown to the user before they authorize. */
  permissions: ConnectPermission[];
  /**
   * Optional handle-hint field. When set, the connect modal renders an optional
   * text input whose value is forwarded to `getAuthUrl({ handle })`. Used by
   * Bluesky so custom-domain / self-hosted-PDS accounts resolve to their real
   * authorization server (OAuth `login_hint`); bsky.social users leave it blank
   * and get the default one-click entryway flow.
   */
  handleField?: {
    label: MessageDescriptor;
    /** A handle example, not prose: stays untranslated. */
    placeholder: string;
    helper: MessageDescriptor;
  };
  /**
   * A reconnect's handle field, from the account's own handle (Mastodon: its
   * server): a blank field signs in at the default server, as another account.
   */
  reconnectHandle?: (username: string) => string;
  /** Fetch the provider's OAuth authorization URL. */
  getAuthUrl: (opts?: { handle?: string }) => Promise<{ auth_url: string }>;
  /**
   * Turn the OAuth callback payload a popup relays into a connect call (or a
   * denial). Absent for a flow whose own callback page finishes it (Meta's).
   */
  parseCallback?: (data: Record<string, unknown>, entryPoint?: string) => CallbackResult;
}

const str = (value: unknown): string => (typeof value === "string" ? value : "");

export const PLATFORM_CONNECT_CONFIG: Record<ConnectKey, PlatformConnectConfig> = {
  tiktok: {
    label: "TikTok",
    title: { id: "connectors.drawer.tiktok.title", defaultMessage: "Connect TikTok" },
    connectLabel: { id: "connectors.drawer.tiktok.title", defaultMessage: "Connect TikTok" },
    description: { id: "connectors.drawer.tiktok.description", defaultMessage: "Connect your TikTok profile to Postory." },
    loginUrl: "https://www.tiktok.com/login",
    messageType: "tiktok_oauth_callback",
    popupName: "tiktok_oauth",
    permissions: [
      { title: { id: "connectors.drawer.tiktok.profile", defaultMessage: "Profile and analytics" },
        detail: { id: "connectors.drawer.tiktok.profile_detail", defaultMessage: "Show your profile, audience counts, public videos and their performance." } },
      { title: { id: "connectors.drawer.tiktok.publish", defaultMessage: "Publish or send to TikTok" },
        detail: { id: "connectors.drawer.tiktok.publish_detail", defaultMessage: "Publish the posts you send or schedule from Postory, or put them in your TikTok inbox to finish editing." } },
    ],
    getAuthUrl: getTikTokAuthUrl,
    parseCallback: (data, entryPoint) => {
      const code = str(data.code);
      const state = str(data.state);
      if (!data.error && code && !state) return { ok: false, denied: false, reason: "missing_state" };
      if (data.error || !code || !state) return { ok: false, denied: Boolean(data.error) };
      return { ok: true, connect: () => connectTikTok(code, state, entryPoint) };
    },
  },
  threads: {
    title: { id: "connectors.drawer.threads.title", defaultMessage: "Connect Threads" },
    description: {
      id: "connectors.drawer.threads.description",
      defaultMessage:
        "Connect your Threads channel to publish posts directly from Postory, and to analyze your profile, recent posts, replies, and their metrics to build your AI writer profile.",
    },
    label: "Threads",
    connectLabel: { id: "connectors.drawer.threads.connect", defaultMessage: "Connect with Threads" },
    popupName: "threads_oauth",
    messageType: "threads_oauth_callback",
    loginUrl: "https://www.threads.com/login",
    permissions: [
      {
        title: { id: "connectors.drawer.threads.perm_1.title", defaultMessage: "Profile details" },
        detail: {
          id: "connectors.drawer.threads.perm_1.detail",
          defaultMessage:
            "your username, name, profile picture, and bio, to set up and identify your channel.",
        },
      },
      {
        title: { id: "connectors.drawer.threads.perm_2.title", defaultMessage: "Recent posts and replies" },
        detail: {
          id: "connectors.drawer.threads.perm_2.detail",
          defaultMessage:
            "read your recent posts and replies, to build your AI writer profile so drafts fit this channel.",
        },
      },
      {
        title: { id: "connectors.drawer.threads.perm_3.title", defaultMessage: "Insights" },
        detail: {
          id: "connectors.drawer.threads.perm_3.detail",
          defaultMessage:
            "views, likes, replies, and reposts on your content, to surface your top-performing posts and measure results.",
        },
      },
      {
        title: { id: "connectors.drawer.threads.perm_4.title", defaultMessage: "Publish posts and replies" },
        detail: {
          id: "connectors.drawer.threads.perm_4.detail",
          defaultMessage:
            "create posts and replies on your behalf, so you can post to Threads directly from Postory, including multi-part thread posts (each part is published as a reply in the chain).",
        },
      },
      {
        // threads_delete: asked of admins and app reviewers until Meta grants it
        // (back threads_oauth.THREADS_ADMIN_SCOPES); drop previewOnly then.
        title: { id: "connectors.drawer.threads.perm_5.title", defaultMessage: "Delete posts" },
        detail: {
          id: "connectors.drawer.threads.perm_5.detail",
          defaultMessage:
            "delete from Threads a post Postory published, only when you choose Delete from Threads and confirm.",
        },
        previewOnly: true,
      },
    ],
    getAuthUrl: getThreadsAuthUrl,
    parseCallback: (data, entryPoint) => {
      const code = str(data.code);
      const state = str(data.state);
      if (data.error || !code) return { ok: false, denied: Boolean(data.error) };
      // Meta always echoes `state`, so a relayed callback without one (opener
      // postMessage or the BroadcastChannel claim) did not come from our
      // authorize URL — a crafted `?code=` link opened while this user's drawer
      // waits — posted bare, it would spend the server's per-user marker (the
      // state-less fallback, until 2026-10-05). Refused here, before any request.
      if (!state) return { ok: false, denied: false, reason: "missing_state" };
      return { ok: true, connect: () => connectThreads(code, state, entryPoint) };
    },
  },
  x: {
    title: { id: "connectors.drawer.x.title", defaultMessage: "Connect X/Twitter" },
    description: {
      id: "connectors.drawer.x.description",
      defaultMessage:
        "Connect your X channel to publish posts directly from Postory, and to analyze your profile, recent posts, replies, and their metrics to build your AI writer profile.",
    },
    label: "X",
    standaloneLabel: "X/Twitter",
    connectLabel: { id: "connectors.drawer.x.connect", defaultMessage: "Connect with X" },
    popupName: "x_oauth",
    messageType: "x_oauth_callback",
    loginUrl: "https://x.com/login",
    permissions: [
      {
        title: { id: "connectors.drawer.x.perm_1.title", defaultMessage: "Profile details" },
        detail: {
          id: "connectors.drawer.x.perm_1.detail",
          defaultMessage:
            "your username, name, profile picture, and bio, to set up and identify your channel.",
        },
      },
      {
        title: { id: "connectors.drawer.x.perm_2.title", defaultMessage: "Recent posts and replies" },
        detail: {
          id: "connectors.drawer.x.perm_2.detail",
          defaultMessage:
            "read your recent posts and replies with their metrics, to build your AI writer profile so drafts fit this channel.",
        },
      },
      {
        title: { id: "connectors.drawer.x.perm_3.title", defaultMessage: "Publish posts" },
        detail: {
          id: "connectors.drawer.x.perm_3.detail",
          defaultMessage:
            "create posts on your behalf, so you can post to X directly from Postory.",
        },
      },
    ],
    getAuthUrl: getXAuthUrl,
    parseCallback: (data, entryPoint) => {
      const code = str(data.code);
      const state = str(data.state);
      if (data.error || !code || !state) return { ok: false, denied: Boolean(data.error) };
      return { ok: true, connect: () => connectX(code, state, entryPoint) };
    },
  },
  linkedin: {
    title: { id: "connectors.drawer.linkedin.title", defaultMessage: "Connect LinkedIn Personal" },
    description: {
      id: "connectors.drawer.linkedin.description",
      defaultMessage:
        "Connect your personal LinkedIn profile to publish and schedule posts from Postory. Company pages can't be connected, and LinkedIn shares no posts with apps, so there is no profile analysis.",
    },
    label: "LinkedIn",
    standaloneLabel: "LinkedIn Personal",
    connectLabel: { id: "connectors.drawer.linkedin.connect", defaultMessage: "Connect with LinkedIn" },
    popupName: "linkedin_oauth",
    messageType: "linkedin_oauth_callback",
    loginUrl: "https://www.linkedin.com/login",
    permissions: [
      {
        title: { id: "connectors.drawer.linkedin.perm_1.title", defaultMessage: "Profile details" },
        detail: {
          id: "connectors.drawer.linkedin.perm_1.detail",
          defaultMessage:
            "your name, profile picture and email from LinkedIn sign-in, to set up and identify your channel.",
        },
      },
      {
        title: { id: "connectors.drawer.linkedin.perm_2.title", defaultMessage: "Publish posts" },
        detail: {
          id: "connectors.drawer.linkedin.perm_2.detail",
          defaultMessage:
            "create posts on your behalf, only when you publish or schedule one from Postory. We read none of your posts or connections.",
        },
      },
    ],
    getAuthUrl: getLinkedInAuthUrl,
    parseCallback: (data, entryPoint) => {
      const code = str(data.code);
      const state = str(data.state);
      if (data.error || !code || !state) return { ok: false, denied: Boolean(data.error) };
      return { ok: true, connect: () => connectLinkedIn(code, state, entryPoint) };
    },
  },
  bluesky: {
    title: { id: "connectors.drawer.bluesky.title", defaultMessage: "Connect Bluesky" },
    description: {
      id: "connectors.drawer.bluesky.description",
      defaultMessage:
        "Connect your Bluesky channel to publish posts from Postory and analyze your profile to build your AI writer profile.",
    },
    label: "Bluesky",
    connectLabel: { id: "connectors.drawer.bluesky.connect", defaultMessage: "Connect with Bluesky" },
    popupName: "bluesky_oauth",
    messageType: "bluesky_oauth_callback",
    loginUrl: "https://bsky.app",
    permissions: [
      {
        title: { id: "connectors.drawer.bluesky.perm_1.title", defaultMessage: "Profile details" },
        detail: {
          id: "connectors.drawer.bluesky.perm_1.detail",
          defaultMessage:
            "your handle, display name, avatar, and bio, to set up and identify your channel.",
        },
      },
      {
        title: { id: "connectors.drawer.bluesky.perm_2.title", defaultMessage: "Recent posts" },
        detail: {
          id: "connectors.drawer.bluesky.perm_2.detail",
          defaultMessage:
            "read your recent posts and engagement, so drafts fit this channel.",
        },
      },
      {
        title: { id: "connectors.drawer.bluesky.perm_3.title", defaultMessage: "Publish posts" },
        detail: {
          id: "connectors.drawer.bluesky.perm_3.detail",
          defaultMessage:
            "create posts and threads on your behalf from Postory.",
        },
      },
    ],
    handleField: {
      label: { id: "connectors.drawer.bluesky.handle_label", defaultMessage: "Bluesky handle (optional)" },
      placeholder: "name.bsky.social",
      helper: {
        id: "connectors.drawer.bluesky.handle_helper",
        defaultMessage:
          "Leave blank if you sign in at bsky.social. Enter your handle only if you're on a custom domain or self-hosted server.",
      },
    },
    reconnectHandle: (username) => username,
    getAuthUrl: async (opts) => getBlueskyAuthUrl(opts?.handle?.trim() || undefined),
    parseCallback: (data, entryPoint) => {
      const code = str(data.code);
      const state = str(data.state);
      const iss = str(data.iss) || undefined;
      if (data.error || !code || !state) return { ok: false, denied: Boolean(data.error) };
      return { ok: true, connect: () => connectBluesky(code, state, iss, entryPoint) };
    },
  },
  ...META_CONNECT_CONFIG,
  ...PINTEREST_CONNECT_CONFIG,
  ...SNAPCHAT_CONNECT_CONFIG,
  ...GOOGLE_BUSINESS_CONNECT_CONFIG,
  ...MASTODON_CONNECT_CONFIG,
  ...TELEGRAM_CONNECT_CONFIG,
  ...DISCORD_CONNECT_CONFIG,
  ...YOUTUBE_CONNECT_CONFIG,
};

/** A tile's name: its own translated one, else the brand standing alone. */
export function connectTileName(intl: IntlShape, key: ConnectKey): string {
  const config = PLATFORM_CONNECT_CONFIG[key];
  return config.tileName ? intl.formatMessage(config.tileName) : (config.standaloneLabel ?? config.label);
}

/** The connect flow's own toasts (`usePlatformConnect`), kept here beside the
 *  drawer copy so that hook stays under its line cap. */
export const CONNECT_TOASTS = {
  denied: { id: "connectors.connect.denied", defaultMessage: "Authorization was denied" },
  noData: { id: "connectors.connect.no_data", defaultMessage: "No authorization data received" },
  startFailed: {
    id: "connectors.connect.start_failed",
    defaultMessage: "Failed to start connection flow",
  },
  /** 503 `meta_not_configured`: the network's app keys are not set on this server. */
  notConfigured: {
    id: "connectors.connect.not_configured",
    defaultMessage: "Connecting this network is not set up yet.",
  },
} satisfies Record<string, MessageDescriptor>;

/** The toast for a failed code exchange, naming the platform. */
export const connectFailedMessage = (intl: IntlShape, platform: string): string =>
  intl.formatMessage(
    { id: "connectors.connect.failed", defaultMessage: "Failed to connect {platform}" },
    { platform },
  );

/** A reconnect's handle field from its account's handle, where the network asks for one (`reconnectHandle`). */
export function reconnectHandleFor(
  key: ConnectKey,
  connection: Pick<ConnectorResponse, "platform_username"> | undefined,
): string | undefined {
  const username = connection?.platform_username?.replace(/^@/, "");
  return username ? PLATFORM_CONNECT_CONFIG[key].reconnectHandle?.(username) : undefined;
}
