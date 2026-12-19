import type { PlatformConnectConfig } from "@/components/connectors/platformConnectConfig";
import { connectMastodon, getMastodonAuthUrl } from "@/services/mastodon";

const str = (value: unknown): string => (typeof value === "string" ? value : "");

/** The Mastodon tile's drawer: the user names their server
 *  (blank: mastodon.social), then a popup OAuth on that server. */
export const MASTODON_CONNECT_CONFIG = {
  mastodon: {
    label: "Mastodon",
    title: { id: "connectors.drawer.mastodon.title", defaultMessage: "Connect Mastodon" },
    connectLabel: { id: "connectors.drawer.mastodon.connect", defaultMessage: "Connect with Mastodon" },
    description: {
      id: "connectors.drawer.mastodon.description",
      defaultMessage: "Connect your Mastodon account on any server to publish and schedule posts from Postory.",
    },
    loginUrl: "https://mastodon.social/auth/sign_in",
    messageType: "mastodon_oauth_callback",
    popupName: "mastodon_oauth",
    permissions: [
      {
        title: { id: "connectors.drawer.mastodon.perm_profile.title", defaultMessage: "Profile details" },
        detail: {
          id: "connectors.drawer.mastodon.perm_profile.detail",
          defaultMessage: "your username, name, avatar and bio, to set up and identify your channel.",
        },
      },
      {
        title: { id: "connectors.drawer.mastodon.perm_posts.title", defaultMessage: "Posts" },
        detail: {
          id: "connectors.drawer.mastodon.perm_posts.detail",
          defaultMessage: "publish and delete posts and threads you send from Postory, with their images and videos.",
        },
      },
    ],
    handleField: {
      label: { id: "connectors.drawer.mastodon.server_label", defaultMessage: "Your Mastodon server" },
      placeholder: "mastodon.social",
      helper: {
        id: "connectors.drawer.mastodon.server_helper",
        defaultMessage: "Leave blank for mastodon.social, or enter your server or full address (@you@server).",
      },
    },
    // A connection's handle is `user@server`: a reconnect signs in on that server.
    reconnectHandle: (username) => (username.includes("@") ? username.slice(username.lastIndexOf("@") + 1) : ""),
    getAuthUrl: async (opts) => getMastodonAuthUrl(opts?.handle?.trim() || undefined),
    parseCallback: (data, entryPoint) => {
      const code = str(data.code);
      const state = str(data.state);
      if (!data.error && code && !state) return { ok: false, denied: false, reason: "missing_state" };
      if (data.error || !code || !state) return { ok: false, denied: Boolean(data.error) };
      return { ok: true, connect: () => connectMastodon(code, state, entryPoint) };
    },
  },
} satisfies Record<"mastodon", PlatformConnectConfig>;
