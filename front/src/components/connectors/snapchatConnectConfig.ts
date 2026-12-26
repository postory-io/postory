import type { PlatformConnectConfig } from "@/components/connectors/platformConnectConfig";
import { connectSnapchat, getSnapchatAuthUrl } from "@/services/snapchat";

const str = (value: unknown): string => (typeof value === "string" ? value : "");

/** The Snapchat tile's drawer: a popup OAuth like Pinterest's; the sign-in posts to its own Public Profile. */
export const SNAPCHAT_CONNECT_CONFIG = {
  snapchat: {
    label: "Snapchat",
    title: { id: "connectors.drawer.snapchat.title", defaultMessage: "Connect Snapchat" },
    connectLabel: { id: "connectors.drawer.snapchat.connect", defaultMessage: "Connect with Snapchat" },
    description: {
      id: "connectors.drawer.snapchat.description",
      defaultMessage: "Connect your Snapchat Public Profile to publish and schedule Spotlights, Stories and Saved Stories from Postory.",
    },
    loginUrl: "https://accounts.snapchat.com/",
    messageType: "snapchat_oauth_callback",
    popupName: "snapchat_oauth",
    permissions: [
      {
        title: { id: "connectors.drawer.snapchat.perm_profile.title", defaultMessage: "Public Profile details" },
        detail: {
          id: "connectors.drawer.snapchat.perm_profile.detail",
          defaultMessage: "your username, display name and profile picture, to set up and identify your channel.",
        },
      },
      {
        title: { id: "connectors.drawer.snapchat.perm_posts.title", defaultMessage: "Posts" },
        detail: {
          id: "connectors.drawer.snapchat.perm_posts.detail",
          defaultMessage: "publish the videos and photos you send from Postory, and delete a Spotlight or Saved Story when you ask.",
        },
      },
    ],
    getAuthUrl: getSnapchatAuthUrl,
    parseCallback: (data, entryPoint) => {
      const code = str(data.code);
      const state = str(data.state);
      if (!data.error && code && !state) return { ok: false, denied: false, reason: "missing_state" };
      if (data.error || !code || !state) return { ok: false, denied: Boolean(data.error) };
      return { ok: true, connect: () => connectSnapchat(code, state, entryPoint) };
    },
  },
} satisfies Record<"snapchat", PlatformConnectConfig>;
